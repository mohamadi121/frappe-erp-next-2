import json

import frappe
from frappe import _
from frappe.model.naming import make_autoname
from frappe.utils import cint, now_datetime

from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.jalali import current_jalali_year
from asoud_erp.services.modules import MODULE_DOCTYPES, normalize_module_key
from asoud_erp.services.open_tasks import accessible_companies
from asoud_erp.services.request_access import require_company
from asoud_erp.services.workflow_contract import (
    ALLOWED_WORKFLOW_STATUSES,
    START_ROUTE,
    design_details_summary,
    serialize_workflow,
)
from asoud_erp.services.workflow_layout import new_stage_position_below
from asoud_erp.services.workflow_stage_policy import (
    REQUEST_CATEGORIES,
    ROLE_BASED_TYPES,
    normalize_stage_config,
    resolve_document_access,
)
from asoud_erp.services.workflow_user_action_policy import condition_fields as action_condition_fields

ALLOWED_STATUSES = ALLOWED_WORKFLOW_STATUSES
STAGE_TITLES = {
    "User Task": "بررسی یا ویرایش سند",
    "Approval": "تأیید یا رد",
    "Condition": "شرط و مسیر",
    "System Action": "اقدام خودکار",
    "Wait": "انتظار و زمان‌بندی",
    "End": "پایان فرایند",
}


def _stage_dict(row: dict) -> dict:
    result = dict(row)
    result["config"] = json.loads(result.pop("config_json") or "{}")
    return result


def _transition_dict(row: dict) -> dict:
    result = dict(row)
    result["condition"] = json.loads(result.pop("condition_json") or "{}")
    return result


def _design_payload(definition: str) -> dict:
    workflow = frappe.get_doc("ASOUD Workflow Definition", definition)
    stages = frappe.get_all(
        "ASOUD Workflow Stage",
        filters={"workflow_definition": definition},
        fields=[
            "name", "stage_key", "stage_type", "stage_subtype", "stage_title",
            "sequence_no", "config_json", "configuration_status", "position_x", "position_y",
        ],
        order_by="sequence_no asc",
        limit_page_length=0,
    )
    transitions = frappe.get_all(
        "ASOUD Workflow Transition",
        filters={"workflow_definition": definition},
        fields=["name", "from_stage", "to_stage", "transition_label", "condition_json", "sequence_no"],
        order_by="sequence_no asc",
        limit_page_length=0,
    )
    return {
        "workflow": serialize_workflow(workflow.as_dict()),
        "stages": [_stage_dict(row) for row in stages],
        "transitions": [_transition_dict(row) for row in transitions],
        "details_summary": design_details_summary(stages, transitions),
    }


@frappe.whitelist()
def list_workflows(
    search: str | None = None,
    status: str | None = None,
    company: str | None = None,
    order_by: str = "modified desc",
    start: int = 0,
    page_length: int = 50,
    paged: bool = False,
) -> dict:
    if not company:
        from asoud_erp.services.office_permission_scope import managed

        if managed(frappe.session.user):
            company = business.active_office()
            if not company:
                frappe.throw('دفتر فعال را انتخاب کنید.', frappe.PermissionError)
    if company:
        business.require(company, 'workflow.design', ("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    else:
        require_roles(("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    if status and status not in ALLOWED_STATUSES:
        frappe.throw(_("وضعیت گردش‌کار نامعتبر است."))
    allowed_order = {
        "modified desc": "modified desc",
        "modified asc": "modified asc",
        "title asc": "workflow_title asc",
        "code asc": "workflow_code asc",
    }
    use_page = bool(cint(paged))
    start = max(0, cint(start)) if use_page else 0
    size = max(1, min(cint(page_length) or 50, 200)) if use_page else 200
    filters: dict = {}
    if status:
        filters["status"] = status
    if company:
        require_company(company)
        filters["company"] = company
    else:
        companies = accessible_companies(frappe.session.user)
        if not companies:
            data = {"items": [], "next_cursor": None, "total": 0} if use_page else []
            return success(data, meta={"total": 0})
        filters["company"] = ["in", companies]
    or_filters = None
    if search:
        term = f"%{search.strip()}%"
        or_filters = {"workflow_title": ["like", term], "workflow_code": ["like", term]}
    rows = frappe.get_all(
        "ASOUD Workflow Definition",
        filters=filters,
        or_filters=or_filters,
        fields=[
            "name", "workflow_code", "workflow_title", "company", "target_doctype",
            "process_description", "module_key", "creation_mode",
            "frappe_workflow", "status", "readiness_status", "pending_reason",
            "missing_requirements_json", "version_no", "version_root", "published_version", "steps_count", "icon_key",
            "color_hex", "short_title", "request_category", "show_in_request_list",
            "allow_user_submission", "modified", "modified_by", "is_system_template", "template_key",
        ],
        order_by=allowed_order.get(order_by, "modified desc") + ", name asc",
        limit_start=start,
        limit_page_length=size + int(use_page),
    )
    next_cursor = start + size if len(rows) > size else None
    rows = rows[:size]
    from asoud_erp.services.workflow_contract import is_system_workflow

    can_delete = bool(frappe.has_permission('ASOUD Workflow Definition', 'delete'))
    starts = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': ['in', [r.name for r in rows] or ['']],
        'stage_type': 'Start'}, fields=['workflow_definition', 'config_json'], limit_page_length=0)
    start_configs = {}
    for start in starts:
        try:
            config = json.loads(start.config_json or '{}')
        except (TypeError, ValueError):
            config = {}
        start_configs[start.workflow_definition] = config if isinstance(config, dict) else {}
    user_roles = set(frappe.get_roles())
    for row in rows:
        row['can_delete'] = can_delete and not is_system_workflow(row)
        config = start_configs.get(row.name, {})
        allowed_roles = config.get('initiator_roles')
        allowed_roles = [role for role in allowed_roles if isinstance(role, str)] if isinstance(allowed_roles, list) else []
        row['can_start_manual'] = (row.status == 'Active' and row.readiness_status == 'Ready'
            and config.get('start_settings_version') == 1 and config.get('trigger_type') == 'Manual'
            and bool(user_roles.intersection(allowed_roles)))
    items = [serialize_workflow(row) for row in rows]
    if not use_page:
        return success(items, meta={"total": len(items)})
    total = frappe.get_all("ASOUD Workflow Definition", filters=filters, or_filters=or_filters,
                          fields=["count(name) as total"])[0].total
    return success({"items": items, "next_cursor": next_cursor, "total": total}, meta={"total": total})


@frappe.whitelist()
def workflow_form_options() -> dict:
    business.require(business.active_office(), 'workflow.design', ("System Manager", "Accounts Manager", "HR Manager"))
    modules = []
    for key, doctypes in MODULE_DOCTYPES.items():
        options = [
            {"name": doctype, "available": bool(frappe.db.exists("DocType", doctype))}
            for doctype in doctypes
        ]
        modules.append({"key": key, "doctypes": options})
    companies = frappe.get_all("Company", pluck="name", order_by="name asc")
    roles = frappe.get_all(
        "Role",
        filters={"disabled": 0, "name": ["not in", ["All", "Guest"]]},
        pluck="name",
        order_by="name asc",
    )
    departments = frappe.get_all(
        "Department",
        filters={"disabled": 0},
        fields=["name", "department_name", "company", "parent_department", "is_group"],
        order_by="lft asc",
        limit_page_length=0,
    )
    employees = frappe.get_all(
        "Employee",
        filters={"status": "Active"},
        fields=["name", "employee_name", "department", "company", "user_id", "designation"],
        order_by="employee_name asc",
        limit_page_length=0,
    )
    return success({
        "modules": modules,
        "companies": companies,
        "roles": roles,
        "departments": departments,
        "employees": employees,
    })


@frappe.whitelist(methods=["POST"])
def create_workflow_draft(
    workflow_title: str, module_key: str, target_doctype: str, company: str | None = None,
    process_description: str | None = None, creation_mode: str = 'Custom',
    icon_key: str | None = None, color_hex: str | None = None, start_settings=None, request_id: str | None = None,
) -> dict:
    from asoud_erp.api.v1.workflow_operations import run_design

    business.require(company, 'workflow.design', ('System Manager', 'Accounts Manager'))
    values = (workflow_title, module_key, target_doctype, company, process_description,
              creation_mode, icon_key, color_hex, start_settings)
    return run_design(company, "draft", request_id, values, lambda: _draft_with_start(*values))


def _draft_with_start(workflow_title, module_key, target_doctype, company, process_description,
                      creation_mode, icon_key, color_hex, start_settings):
    if start_settings is not None:
        from asoud_erp.services.workflow_start_settings import validate_selection

        validate_selection(company, start_settings)
    frappe.db.savepoint('workflow_draft_with_start')
    try:
        result = _create_workflow_draft(workflow_title, module_key, target_doctype, company,
            process_description, creation_mode, icon_key, color_hex)
        if start_settings is not None:
            from asoud_erp.services.workflow_start_settings import save

            start = save(result['data']['name'], start_settings)
            result['data']['start_settings'] = json.loads(start.config_json)
        return result
    except Exception:
        frappe.db.rollback(save_point='workflow_draft_with_start')
        raise


def _create_workflow_draft(
    workflow_title: str,
    module_key: str,
    target_doctype: str,
    company: str | None = None,
    process_description: str | None = None,
    creation_mode: str = "Custom",
    icon_key: str | None = None,
    color_hex: str | None = None,
) -> dict:
    business.require(company, 'workflow.design', ("System Manager", "Accounts Manager"))
    title = (workflow_title or "").strip()
    if len(title) < 3:
        frappe.throw(_("عنوان گردش‌کار باید دست‌کم ۳ نویسه باشد."))
    module_key = normalize_module_key(module_key)
    if module_key not in MODULE_DOCTYPES:
        frappe.throw(_("ماژول گردش‌کار نامعتبر است."))
    if target_doctype != "ASOUD Workflow Request" and target_doctype not in MODULE_DOCTYPES[module_key]:
        frappe.throw(_("نوع سند انتخاب‌شده متعلق به این ماژول نیست."))
    if not frappe.db.exists("DocType", target_doctype):
        frappe.throw(_("نوع سند انتخاب‌شده در سیستم نصب نیست."))
    if company:
        if not frappe.db.exists("Company", company):
            frappe.throw(_("شرکت انتخاب‌شده وجود ندارد."))
        require_company(company)
    if creation_mode not in {"Custom", "Template"}:
        frappe.throw(_("حالت ایجاد گردش‌کار نامعتبر است."))

    code = make_autoname(f"WF-{current_jalali_year()}-.###")
    doc = frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Definition",
            "workflow_code": code,
            "workflow_title": title,
            "process_description": (process_description or "").strip(),
            "company": company,
            "module_key": module_key,
            "creation_mode": creation_mode,
            "target_doctype": target_doctype,
            "status": "Inactive",
            "readiness_status": "Pending",
            "pending_reason": _("مراحل و مسیرهای گردش‌کار کامل نیستند."),
            "missing_requirements_json": '["Workflow stages", "Transitions", "Frappe Workflow"]',
            "icon_key": icon_key,
            "color_hex": color_hex,
        }
    )
    doc.insert()
    frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Stage",
            "workflow_definition": doc.name,
            "stage_key": f"start-{frappe.generate_hash(length=10)}",
            "stage_type": "Start",
            "stage_title": "شروع فرایند",
            "sequence_no": 0,
            "configuration_status": "Pending",
            "config_json": json.dumps(
                {
                    "trigger_type": "Manual",
                    "initiator_roles": [],
                    "subject_source": "Referenced Document",
                    "pass_mode": "Direct",
                }
            ),
        }
    ).insert()
    return success(serialize_workflow(doc.as_dict()))


@frappe.whitelist()
def get_workflow_design(definition: str) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    doc = frappe.get_doc("ASOUD Workflow Definition", definition)
    require_company(doc.company)
    return success(_design_payload(definition))


@frappe.whitelist(methods=["POST"])
def save_start_settings(
    definition: str,
    trigger_type: str,
    initiator_roles: str | list[str],
    subject_source: str,
    pass_mode: str = "Direct",
    settings: str | dict | None = None,
    validate_only: int | str = 0,
    company: str | None = None,
) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    if str(validate_only) == '1':
        from asoud_erp.services.workflow_start_settings import validate_selection

        validate_selection(company, settings, definition or None)
        return success({'valid': True})
    if settings is not None:
        from asoud_erp.services.workflow_start_settings import save

        return success(_stage_dict(save(definition, settings).as_dict()))
    frappe.db.sql('select name from `tabASOUD Workflow Definition` where name=%s for update', (definition,))
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    if trigger_type not in {"Manual", "Document Event", "System", "API"}:
        frappe.throw(_("راه‌انداز شروع گردش‌کار نامعتبر است."))
    if subject_source not in {"Referenced Document", "ASOUD Record", "General Subject"}:
        frappe.throw(_("منبع عنوان گردش‌کار نامعتبر است."))
    if pass_mode not in {"Direct", "Conditional"}:
        frappe.throw(_("حالت عبور شروع نامعتبر است."))
    values = json.loads(initiator_roles) if isinstance(initiator_roles, str) else initiator_roles
    roles = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
    missing_roles = [role for role in roles if not frappe.db.exists("Role", role)]
    if missing_roles:
        frappe.throw(_("یکی یا چند نقش آغازگر وجود ندارد."))
    stage_name = frappe.db.get_value(
        "ASOUD Workflow Stage", {"workflow_definition": definition, "stage_type": "Start"}, "name"
    )
    if not stage_name:
        frappe.throw(_("مرحلهٔ شروع گردش‌کار وجود ندارد."))
    stage = frappe.get_doc("ASOUD Workflow Stage", stage_name)
    if json.loads(stage.config_json or '{}').get('start_settings_version') == 1:
        frappe.throw('تنظیمات این شروع با فرم جدید مدیریت می‌شود؛ نسخهٔ برنامه را به‌روزرسانی کنید.')
    stage.config_json = json.dumps(
        {
            "trigger_type": trigger_type,
            "initiator_roles": roles,
            "subject_source": subject_source,
            "pass_mode": pass_mode,
        },
        ensure_ascii=False,
    )
    stage.configuration_status = "Complete" if roles or trigger_type != "Manual" else "Pending"
    stage.save()
    return success(_stage_dict(stage.as_dict()))


@frappe.whitelist(methods=["POST"])
def add_workflow_stage(definition: str, stage_type: str, after_stage: str) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    if stage_type not in STAGE_TITLES:
        frappe.throw(_("نوع مرحلهٔ گردش‌کار نامعتبر است."))
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    previous = frappe.get_doc("ASOUD Workflow Stage", after_stage)
    if previous.workflow_definition != definition:
        frappe.throw(_("مرحلهٔ قبلی انتخاب‌شده متعلق به گردش‌کار دیگری است."))
    if previous.stage_type == "End":
        frappe.throw(_("نمی‌توان مرحله‌ای پس از مرحلهٔ پایان افزود."))
    existing_next = frappe.db.exists("ASOUD Workflow Transition", {"from_stage": previous.name})
    if existing_next:
        frappe.throw(_("طراح خطی از پیش مرحله‌ای پس از مرحلهٔ انتخاب‌شده دارد."))
    sequence = int(previous.sequence_no or 0) + 1
    # Same column as the previous stage, one row below its drawn position.
    position_x, position_y = new_stage_position_below(
        previous.position_x, previous.position_y, previous.sequence_no
    )
    stage = frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Stage",
            "workflow_definition": definition,
            "stage_key": f"stage-{frappe.generate_hash(length=10)}",
            "stage_type": stage_type,
            "stage_title": STAGE_TITLES[stage_type],
            "sequence_no": sequence,
            "configuration_status": "Pending" if stage_type != "End" else "Complete",
            "config_json": "{}",
            "position_x": position_x,
            "position_y": position_y,
        }
    )
    stage.insert()
    transition = frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Transition",
            "workflow_definition": definition,
            "from_stage": previous.name,
            "to_stage": stage.name,
            "sequence_no": sequence,
            "condition_json": "{}",
        }
    )
    transition.insert()
    definition_doc = frappe.get_doc("ASOUD Workflow Definition", definition)
    definition_doc.steps_count = frappe.db.count(
        "ASOUD Workflow Stage", {"workflow_definition": definition, "stage_type": ["!=", "Start"]}
    )
    definition_doc.version_no = int(definition_doc.version_no or 1) + 1
    definition_doc.save()
    return success(_design_payload(definition))


def _assert_stage_in_definition(stage_name: str, definition: str):
    stage = frappe.get_doc("ASOUD Workflow Stage", stage_name)
    if stage.workflow_definition != definition:
        frappe.throw(_("این مرحله متعلق به گردش‌کار انتخاب‌شده نیست."))
    return stage


def _touch_workflow(definition: str) -> None:
    workflow = frappe.get_doc("ASOUD Workflow Definition", definition)
    workflow.steps_count = frappe.db.count(
        "ASOUD Workflow Stage",
        {"workflow_definition": definition, "stage_type": ["!=", "Start"]},
    )
    workflow.version_no = int(workflow.version_no or 1) + 1
    workflow.save()


@frappe.whitelist(methods=["POST"])
def update_stage_positions(definition: str, positions: str | dict) -> dict:
    """Persist designer coordinates without changing workflow semantics."""
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    owner = frappe.get_doc("ASOUD Workflow Definition", definition)
    require_company(owner.company)
    owner.check_permission("write")
    values = json.loads(positions) if isinstance(positions, str) else positions
    if not isinstance(values, dict) or len(values) > 250:
        frappe.throw(_("موقعیت‌های مراحل نامعتبر است."))
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    for stage_name, point in values.items():
        if not isinstance(point, dict):
            frappe.throw(_("موقعیت مرحله نامعتبر است."))
        stage = _assert_stage_in_definition(stage_name, definition)
        try:
            x = float(point.get("x", 0))
            y = float(point.get("y", 0))
        except (TypeError, ValueError):
            frappe.throw(_("موقعیت مرحله نامعتبر است."))
        if not (-10000 <= x <= 10000 and -10000 <= y <= 10000):
            frappe.throw(_("موقعیت مرحله خارج از بوم مجاز است."))
        stage.db_set({"position_x": x, "position_y": y}, update_modified=False)
    return success(_design_payload(definition))


@frappe.whitelist(methods=["POST"])
def connect_workflow_stages(
    definition: str,
    from_stage: str,
    to_stage: str,
    action: str,
    condition: str | dict | None = None,
) -> dict:
    """Create a named route; backward routes are deliberately supported."""
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    action = (action or "").strip()
    if not action or len(action) > 140 or from_stage == to_stage:
        frappe.throw(_("مسیر (ترنزیشن) گردش‌کار نامعتبر است."))
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    source = _assert_stage_in_definition(from_stage, definition)
    if source.stage_type == 'Condition':
        raw = json.loads(condition) if isinstance(condition, str) else condition
        if not isinstance(raw, dict) or type(raw.get('result')) is not bool:
            frappe.throw('خروجی شرط باید برقرار یا برقرار نیست باشد.')
        if to_stage:
            destination = _assert_stage_in_definition(to_stage, definition)
            if destination.stage_type == 'Start':
                frappe.throw('خروجی شرط نمی‌تواند به شروع فرایند متصل شود.')
        existing = frappe.get_all('ASOUD Workflow Transition',
            filters={'workflow_definition': definition, 'from_stage': from_stage},
            fields=['name', 'condition_json'], limit_page_length=1001)
        matches = [row for row in existing if json.loads(row.condition_json or '{}').get('result') is raw['result']]
        if len(matches) > 1 or len(existing) > 1000:
            frappe.throw('مسیرهای خروجی شرط تکراری یا نامعتبرند؛ ابتدا طراحی را بازبینی کنید.')
        if matches:
            edge = frappe.get_doc('ASOUD Workflow Transition', matches[0].name)
            if to_stage:
                edge.to_stage = to_stage
                edge.save()
            else:
                edge.delete()
        elif to_stage:
            frappe.get_doc(dict(doctype='ASOUD Workflow Transition', workflow_definition=definition,
                from_stage=from_stage, to_stage=to_stage, condition_json=json.dumps({'result': raw['result']}),
                transition_label='شرط برقرار است' if raw['result'] else 'شرط برقرار نیست',
                sequence_no=1 if raw['result'] else 2)).insert()
        _touch_workflow(definition)
        return success(_design_payload(definition))
    destination = _assert_stage_in_definition(to_stage, definition)
    if destination.stage_type == "Start":
        frappe.throw(START_ROUTE)
    if source.stage_type == "End":
        frappe.throw(_("مرحلهٔ پایان نمی‌تواند مسیر خروجی داشته باشد."))
    if frappe.db.exists(
        "ASOUD Workflow Transition",
        {
            "workflow_definition": definition,
            "from_stage": from_stage,
            "transition_label": action,
        },
    ):
        frappe.throw(_("این عمل از مرحلهٔ انتخاب‌شده از پیش مسیری دارد."))
    raw_condition = json.loads(condition) if isinstance(condition, str) else (condition or {})
    if not isinstance(raw_condition, dict):
        frappe.throw(_("شرط مسیر باید یک شیء باشد."))
    from asoud_erp.services.workflow_routes import action_code

    raw_condition["action"] = action_code(raw_condition.get("action") or action)
    sequence = frappe.db.count(
        "ASOUD Workflow Transition",
        {"workflow_definition": definition, "from_stage": from_stage},
    ) + 1
    frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Transition",
            "workflow_definition": definition,
            "from_stage": from_stage,
            "to_stage": to_stage,
            "transition_label": action,
            "condition_json": json.dumps(raw_condition, ensure_ascii=False),
            "sequence_no": sequence,
        }
    ).insert()
    _touch_workflow(definition)
    return success(_design_payload(definition))


@frappe.whitelist(methods=["POST"])
def insert_workflow_stage(
    definition: str, transition: str, stage_type: str, draft_edit: int = 0
) -> dict:
    """Split one existing route into source -> new stage -> old destination."""
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    if str(draft_edit) == '1':
        from asoud_erp.api.v1.workflow_paths import editable

        editable(definition, lock=True)
    if stage_type not in STAGE_TITLES:
        frappe.throw(_("نوع مرحلهٔ گردش‌کار نامعتبر است."))
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    edge = frappe.get_doc("ASOUD Workflow Transition", transition)
    if edge.workflow_definition != definition:
        frappe.throw(_("مسیر انتخاب‌شده متعلق به گردش‌کار انتخاب‌شده نیست."))
    source = _assert_stage_in_definition(edge.from_stage, definition)
    destination = _assert_stage_in_definition(edge.to_stage, definition)
    sequence = max(int(source.sequence_no or 0) + 1, 1)
    stage = frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Stage",
            "workflow_definition": definition,
            "stage_key": f"stage-{frappe.generate_hash(length=10)}",
            "stage_type": stage_type,
            "stage_title": STAGE_TITLES[stage_type],
            "sequence_no": sequence,
            "configuration_status": "Complete" if stage_type == "End" else "Pending",
            "config_json": "{}",
            "position_x": (float(source.position_x or 0) + float(destination.position_x or 0)) / 2,
            "position_y": (float(source.position_y or 0) + float(destination.position_y or 0)) / 2,
        }
    ).insert()
    original = {
        "label": edge.transition_label,
        "condition": edge.condition_json or "{}",
        "sequence": edge.sequence_no,
    }
    edge.delete()
    frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Transition",
            "workflow_definition": definition,
            "from_stage": source.name,
            "to_stage": stage.name,
            "transition_label": original["label"],
            "condition_json": original["condition"],
            "sequence_no": original["sequence"],
        }
    ).insert()
    frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Transition",
            "workflow_definition": definition,
            "from_stage": stage.name,
            "to_stage": destination.name,
            "transition_label": _("ادامه"),
            "condition_json": "{}",
            "sequence_no": 1,
        }
    ).insert()
    _touch_workflow(definition)
    result = _design_payload(definition)
    if str(draft_edit) == '1':
        from time import time

        from frappe.utils.password import encrypt

        result['insertion_token'] = encrypt(json.dumps({'definition': definition,
            'stage': stage.name, 'actor': frappe.session.user, 'issued': time(), 'original': {
                'from_stage': source.name, 'to_stage': destination.name,
                'transition_label': original['label'], 'condition': json.loads(original['condition']),
                'sequence_no': original['sequence']}}))
    return success(result)


@frappe.whitelist()
def workflow_condition_fields(definition: str, stage: str | None = None,
        value_field: str | None = None, value_source_kind: str = 'Original',
        value_source_stage: str = '', query: str = '') -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager", "HR Manager"))
    company = frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
    require_company(company)
    target_doctype = frappe.db.get_value("ASOUD Workflow Definition", definition, "target_doctype")
    if not target_doctype or not frappe.db.exists("DocType", target_doctype):
        frappe.throw(_("نوع سند هدف گردش‌کار وجود ندارد."))
    allowed_types = {"Data", "Select", "Link", "Int", "Float", "Currency", "Check", "Date", "Datetime"}
    fields = [
        {"fieldname": field.fieldname, "label": field.label or field.fieldname, "fieldtype": field.fieldtype, "source": "Document"}
        for field in frappe.get_meta(target_doctype).fields
        if field.fieldname and field.fieldtype in allowed_types and not field.hidden
    ]
    stage_filters = {"workflow_definition": definition, "stage_type": "User Task"}
    if stage:
        condition = frappe.get_doc("ASOUD Workflow Stage", stage)
        if condition.workflow_definition != definition or condition.stage_type != "Condition":
            frappe.throw(_("مرحلهٔ انتخاب‌شده در این گردش‌کار یک شرط نیست."))
        stage_filters["sequence_no"] = ["<", condition.sequence_no]
    stage_rows = frappe.get_all(
        "ASOUD Workflow Stage",
        filters=stage_filters,
        fields=["config_json"],
        order_by="sequence_no asc",
        limit_page_length=0,
    )
    for row in stage_rows:
        fields.extend(action_condition_fields(json.loads(row.config_json or '{}')))
        for field in json.loads(row.config_json or "{}").get("form_fields", []):
            if field.get("type") in {
                "Short Text", "Long Text", "Number", "Currency", "Date", "Choice", "Checkbox",
                "User", "Department",
            }:
                fields.append({
                    "fieldname": field.get("key"),
                    "label": field.get("label") or field.get("key"),
                    "fieldtype": field.get("type"),
                    "source": "Form",
                })
    from asoud_erp.services.workflow_submission_source import condition_fields

    source_fields = condition_fields(definition)
    if frappe.db.get_value('ASOUD Workflow Definition', definition, 'source_form'):
        fields = [item for item in fields if item['source'] != 'Document']
    fields.extend(source_fields)
    fields = list({(item["source"], item["fieldname"]): item for item in fields}.values())
    result = {"doctype": target_doctype, "fields": fields}
    if stage:
        from asoud_erp.services.workflow_condition_binding import catalog, reference_choices

        result['condition_fields_v2'] = catalog(definition, stage)
        if value_field:
            field = next((item for item in result['condition_fields_v2'] if
                (item['source_kind'], item['source_stage'], item['source_field']) ==
                (value_source_kind, value_source_stage, value_field)), None)
            if not field or not field.get('link_doctype'):
                frappe.throw('فیلد مرجع در این مسیر معتبر نیست؛ دوباره انتخاب کنید.')
            result['value_options'] = reference_choices(field, query)
    return success(result)


@frappe.whitelist(methods=["POST"])
def test_workflow_condition(definition: str, stage: str, config: str | dict, samples: str | dict) -> dict:
    """Evaluate a condition with caller-supplied sample values; it never writes anything."""
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager", "HR Manager"))
    if not frappe.db.exists('ASOUD Workflow Definition', definition):
        frappe.throw('گردش‌کار انتخاب‌شده پیدا نشد؛ صفحه را دوباره دریافت کنید.')
    company = frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
    require_company(company)
    try:
        raw = json.loads(config) if isinstance(config, str) else config
        raw_samples = json.loads(samples) if isinstance(samples, str) else samples
    except (ValueError, TypeError):
        frappe.throw('ساختار تنظیمات یا مقدارهای نمونه معتبر نیست؛ دوباره بررسی کنید.')
    if not isinstance(raw, dict):
        frappe.throw('تنظیمات شرط معتبر نیست.')
    if not isinstance(raw_samples, dict):
        frappe.throw('نمونه‌ها باید یک شیء با کلید شناسهٔ شرط باشند.')
    from asoud_erp.services.workflow_condition import EMPTY_OPERATORS, evaluate_group, normalize_group
    from asoud_erp.services.workflow_condition_binding import catalog, validate_bindings, validate_field_value

    try:
        normalized = normalize_group(raw)
        available = catalog(definition, stage)
        validate_bindings(normalized, available, check_reference_permissions=True)
    except ValueError as error:
        frappe.throw(str(error))
    frappe.db.savepoint('asoud_condition_test')
    try:
        rows, errored = [], False
        for row in normalized['conditions']:
            # The app sends a sample for every row; a blank one is missing data, not an empty value.
            if row['operator'] not in EMPTY_OPERATORS:
                sample = raw_samples.get(row['id'])
                if sample is None or (isinstance(sample, str) and not sample.strip()):
                    rows.append(dict(id=row['id'], result=None, error='برای این شرط مقدار نمونه وارد نشده است.'))
                    errored = True
                    continue
            one_row = dict(normalized, conditions=[row])
            try:
                field = next(item for item in available if (item['source_kind'], item['source_stage'], item['source_field']) ==
                    (row['source_kind'], row['source_stage'], row['source_field']))
                validate_field_value(field, raw_samples.get(row['id']))
                result = evaluate_group(one_row, lambda rule, _row=row: raw_samples.get(_row['id']))
                rows.append(dict(id=row['id'], result=result, error=None))
            except ValueError as error:
                rows.append(dict(id=row['id'], result=None, error=str(error)))
                errored = True
        final = None if errored else evaluate_group(normalized, lambda rule: raw_samples.get(rule['id']))
        return success({"result": final, "rows": rows})
    finally:
        frappe.db.rollback(save_point='asoud_condition_test')


@frappe.whitelist(methods=["POST"])
def add_condition_branch(
    definition: str,
    condition_stage: str,
    stage_type: str,
    result: int | bool | str,
) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    if stage_type not in STAGE_TITLES:
        frappe.throw(_("نوع مرحلهٔ گردش‌کار نامعتبر است."))
    truthy = result is True or str(result).lower() in {"1", "true"}
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    condition = frappe.get_doc("ASOUD Workflow Stage", condition_stage)
    if condition.workflow_definition != definition or condition.stage_type != "Condition":
        frappe.throw(_("مرحلهٔ انتخاب‌شده در این گردش‌کار یک شرط نیست."))
    transitions = frappe.get_all(
        "ASOUD Workflow Transition",
        filters={"workflow_definition": definition, "from_stage": condition.name},
        fields=["condition_json"],
        limit_page_length=0,
    )
    if any(json.loads(row.condition_json or "{}").get("result") is truthy for row in transitions):
        frappe.throw(_("این نتیجهٔ شرط از پیش شاخه‌ای دارد."))
    sequence = int(condition.sequence_no or 0) + 1
    stage = frappe.get_doc({
        "doctype": "ASOUD Workflow Stage",
        "workflow_definition": definition,
        "stage_key": f"stage-{frappe.generate_hash(length=10)}",
        "stage_type": stage_type,
        "stage_title": STAGE_TITLES[stage_type],
        "sequence_no": sequence,
        "configuration_status": "Pending" if stage_type != "End" else "Complete",
        "config_json": "{}",
        "position_x": 180 if truthy else -180,
        "position_y": sequence * 180,
    }).insert()
    frappe.get_doc({
        "doctype": "ASOUD Workflow Transition",
        "workflow_definition": definition,
        "from_stage": condition.name,
        "to_stage": stage.name,
        "transition_label": _("بله") if truthy else _("خیر"),
        "condition_json": json.dumps({"result": truthy}),
        "sequence_no": 1 if truthy else 2,
    }).insert()
    workflow = frappe.get_doc("ASOUD Workflow Definition", definition)
    workflow.steps_count = frappe.db.count(
        "ASOUD Workflow Stage", {"workflow_definition": definition, "stage_type": ["!=", "Start"]}
    )
    workflow.version_no = int(workflow.version_no or 1) + 1
    workflow.save()
    return success(_design_payload(definition))


def _assert_form_is_editable(definition: str, stage) -> None:
    """The form of a system template is owned by its code spec; approvers stay editable."""
    if not frappe.db.get_value("ASOUD Workflow Definition", definition, "is_system_template"):
        return
    from asoud_erp.api.v1.workflow_request import form_stage_name

    if form_stage_name(definition) == stage.name:
        frappe.throw(_("فرم این نوع درخواست توسط سیستم مدیریت می‌شود"))


def _validate_supplementary_binding(definition: str, raw: dict, *, company=None) -> dict | None:
    """Validate an Approval stage's ``supplementary_form`` binding and return it with a title."""
    from asoud_erp.services import stage_supplementary_form as ssf

    binding = ssf.read_binding(raw)
    if binding is None:
        return None
    try:
        binding = ssf.validate_binding_shape(binding)
    except ValueError as error:
        frappe.throw(_(str(error)))
    form = frappe.db.get_value(
        "ASOUD Form", binding["form"],
        ["name", "company", "kind", "disabled"], as_dict=True)
    if not form:
        frappe.throw(_("فرم تکمیلی مرحله پیدا نشد."))
    if form.kind != "Stage":
        frappe.throw(_("فرم تکمیلی مرحله باید از نوع فرم مرحله باشد."))
    company = company or frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
    if company and form.company != company:
        frappe.throw(_("فرم تکمیلی مرحله باید متعلق به همین دفتر باشد."))
    if form.disabled:
        frappe.throw(_("فرم تکمیلی مرحله غیرفعال است."))
    revision = frappe.db.get_value(
        "ASOUD Form Revision", binding["revision"], ["name", "form", "schema_json"], as_dict=True)
    if not revision or revision.form != binding["form"]:
        frappe.throw(_("نسخهٔ انتخاب‌شده متعلق به این فرم نیست."))
    schema = json.loads(revision.schema_json)
    return {**binding, "title": schema.get("title", "")}


@frappe.whitelist(methods=["POST"])
def save_stage_settings(definition: str, stage: str, config: str | dict) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    frappe.db.sql('select name from `tabASOUD Workflow Definition` where name=%s for update', (definition,))
    # Saving any stage design must never mutate a live execution: recheck
    # editability under the definition lock (PA-015).
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    doc = frappe.get_doc("ASOUD Workflow Stage", stage)
    if doc.workflow_definition != definition:
        frappe.throw(_("این مرحله متعلق به گردش‌کار انتخاب‌شده نیست."))
    if doc.stage_type == "Start":
        frappe.throw(_("برای مرحلهٔ شروع از اندپوینت تنظیمات شروع استفاده کنید."))
    _assert_form_is_editable(definition, doc)
    try:
        raw = json.loads(config) if isinstance(config, str) else config
    except json.JSONDecodeError:
        if doc.stage_type == 'End':
            frappe.throw('قالب تنظیمات پایان عملیات معتبر نیست.')
        raise
    if not isinstance(raw, dict):
        frappe.throw(_("تنظیمات پایان عملیات معتبر نیست.") if doc.stage_type == 'End' else _("تنظیمات مرحله باید یک شیء باشد."))
    supplementary = None
    if "supplementary_form" in raw:
        if doc.stage_type != "Approval":
            frappe.throw(_("فرم تکمیلی فقط برای مرحلهٔ تأیید قابل تنظیم است."))
        supplementary = _validate_supplementary_binding(definition, raw)
        if supplementary is not None and (raw.get("form_fields") or raw.get("form_layout")):
            frappe.throw(_("با انتخاب فرم تکمیلی، فیلدهای درون‌خطی مرحله باید خالی باشند."))
    if (doc.stage_type == 'Condition' and json.loads(doc.config_json or '{}').get('condition_version') == 2
            and raw.get('condition_version') != 2):
        frappe.throw('برای حفظ شروط ترکیبی، این مرحله را با نسخهٔ به‌روز برنامه ویرایش کنید.')
    if doc.stage_type == 'User Task' and raw.get('submission_source'):
        start_config = frappe.db.get_value('ASOUD Workflow Stage',
            {'workflow_definition': definition, 'stage_type': 'Start'}, 'config_json')
        if json.loads(start_config or '{}').get('start_settings_version') == 1:
            frappe.throw('انتخاب درخواست یا سند فقط از تنظیمات شروع فرایند انجام می‌شود.')
    if doc.stage_type == 'User Task' and 'submission_source' not in raw:
        previous_source = json.loads(doc.config_json or '{}').get('submission_source')
        if previous_source:
            raw = {**raw, 'submission_source': previous_source}
    access_notice = None
    try:
        normalized = normalize_stage_config(doc.stage_type, raw)
        if doc.stage_type in {'User Task', 'Approval'}:
            # PA-066: a stored «ویرایش محدود» (Limited Edit) is never silently rewritten to
            # Edit by an app that re-sends it untouched, and Limited Edit is no longer offered
            # as a new choice. The document_access_changed flag is not stored.
            stored_access = json.loads(doc.config_json or '{}').get('document_access')
            normalized['document_access'] = resolve_document_access(
                stored_access, raw.get('document_access'), bool(raw.get('document_access_changed')))
            # App 0.31.0 normalizes a stored Limited Edit to Edit on load and offers only
            # Read Only / Edit, so it cannot express "the user really picked Edit" versus
            # "the user only changed another setting" — both send Edit without the flag.
            # When we therefore keep Limited Edit against an unflagged Edit, surface a notice
            # so the save is not a silent no-op. Read Only is unambiguous, so it is applied
            # without a notice.
            if (stored_access == 'Limited Edit' and raw.get('document_access') == 'Edit'
                    and not raw.get('document_access_changed')):
                access_notice = (
                    'تنظیم «ویرایش محدود» این مرحله حفظ شد؛ برای تغییر آن، اپ را به‌روزرسانی کنید.')
        if doc.stage_type == 'Wait' and normalized.get('wait_version') == 1:
            from asoud_erp.services.workflow_wait import validate_design

            validate_design(definition, doc.name, normalized)
        if normalized.get('form_fields'):
            from asoud_erp.services.form_execution.stage_validation import validate_for_workflow

            validate_for_workflow(definition, normalized['form_fields'])
    except ValueError as error:
        frappe.throw(_(str(error)))
    if supplementary is not None:
        normalized["supplementary_form"] = supplementary

    role_field = ROLE_BASED_TYPES.get(doc.stage_type)
    if doc.stage_type == "User Task":
        if normalized.get('action_contract_version') == 1:
            from asoud_erp.services.workflow_user_action import validate_design

            validate_design(definition, normalized)
        from asoud_erp.services.workflow_submission_source import bind

        bind(definition, doc.name, normalized)
        from asoud_erp.services.user_task_output import validate_target
        validate_target(definition, normalized)
    roles = normalized.get(role_field, []) if role_field else normalized.get("target_roles", [])
    if roles and any(not frappe.db.exists("Role", role) for role in roles):
        frappe.throw(_("یکی یا چند نقش انتخاب‌شده وجود ندارد."))
    if doc.stage_type in ROLE_BASED_TYPES:
        prefix = "assignee" if doc.stage_type == "User Task" else "approver"
        departments = normalized.get(f"{prefix}_departments", [])
        employees = normalized.get(f"{prefix}_employees", [])
        if departments and any(not frappe.db.exists("Department", value) for value in departments):
            frappe.throw(_("یکی یا چند واحد سازمانی انتخاب‌شده وجود ندارد."))
        if employees:
            active_employees = frappe.get_all(
                "Employee",
                filters={"name": ["in", employees], "status": "Active"},
                fields=["name", "user_id"],
            )
            if {row.name for row in active_employees} != set(employees):
                frappe.throw(_("یکی یا چند کارمند انتخاب‌شده وجود ندارد یا غیرفعال است."))
            if any(not row.user_id for row in active_employees):
                frappe.throw(_("کارمندان انتخاب‌شده برای ارجاع به کارتابل باید حساب کاربری فعال داشته باشند."))
            company = frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
            if company and frappe.db.count(
                "Employee", {"name": ["in", employees], "company": ["!=", company]}
            ):
                frappe.throw(_("کارمندان انتخاب‌شده باید متعلق به شرکت گردش‌کار باشند."))
    if doc.stage_type == "Condition":
        if normalized.get('condition_version') == 2:
            from asoud_erp.services.workflow_condition_binding import (
                assert_editable,
                catalog,
                validate_bindings,
            )

            assert_editable(definition)
            try:
                validate_bindings(normalized, catalog(definition, stage), check_reference_permissions=True)
            except ValueError as error:
                frappe.throw(str(error))
        elif normalized["source_kind"] == "Document":
            target_doctype = frappe.db.get_value("ASOUD Workflow Definition", definition, "target_doctype")
            meta = frappe.get_meta(target_doctype)
            field = meta.get_field(normalized["source_field"])
            allowed_types = {"Data", "Select", "Link", "Int", "Float", "Currency", "Check", "Date", "Datetime"}
            if not field or field.fieldtype not in allowed_types or field.hidden:
                frappe.throw(_("فیلد شرط انتخاب‌شده مجاز نیست."))
        else:
            configs = frappe.get_all(
                "ASOUD Workflow Stage",
                filters={
                    "workflow_definition": definition,
                    "stage_type": "User Task",
                    "sequence_no": ["<", doc.sequence_no],
                },
                pluck="config_json",
                limit_page_length=0,
            )
            form_keys = {
                field.get("key")
                for config in configs
                for field in json.loads(config or "{}").get("form_fields", [])
            }
            for config in configs:
                form_keys.update(item['fieldname'] for item in action_condition_fields(json.loads(config or '{}')))
            from asoud_erp.services.workflow_submission_source import condition_fields

            form_keys.update(item['fieldname'] for item in condition_fields(definition))
            if normalized["source_field"] not in form_keys:
                frappe.throw(_("فیلد فرم انتخاب‌شده در این گردش‌کار وجود ندارد."))

    if doc.stage_type == "System Action" and normalized.get("schema_version") == 2:
        from asoud_erp.services.automatic_action_metadata import validate_config

        validate_config(definition, stage, normalized)
    if (doc.stage_type == "System Action" and normalized.get("schema_version") != 2
            and normalized["action_type"] == "Create Document"):
        company = frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
        template = frappe.db.get_value(
            "ASOUD Document Template", normalized["document_template"], ["company", "status"], as_dict=True
        )
        if not template or template.status != "Active" or (company and template.company != company):
            frappe.throw(_("قالب سند انتخاب‌شده برای این شرکت فعال نیست."))

    doc.stage_title = normalized.pop("title")
    doc.config_json = json.dumps(normalized, ensure_ascii=False)
    doc.configuration_status = "Complete"
    doc.save()
    workflow = frappe.get_doc("ASOUD Workflow Definition", definition)
    workflow.version_no = int(workflow.version_no or 1) + 1
    workflow.save()
    payload = _design_payload(definition)
    # The app reads the notice from the design payload (data), not from meta; keep it in
    # both so the fixed app (data.notice) and any meta-aware consumer both see it.
    if access_notice:
        payload['notice'] = access_notice
    return success(payload, meta={'notice': access_notice} if access_notice else None)


ROUTE_ACTIONS = {
    "Approval": ("Approve", "Reject", "Return"),
    "User Task": ("Complete", "Reject", "Return"),
    "System Action": ("Success", "Error"),
}
ROUTE_LABELS = {
    "Approve": "تأیید",
    "Reject": "رد",
    "Return": "بازگشت برای اصلاح",
    "Complete": "ادامه",
    "Success": "موفقیت",
    "Error": "خطا",
}


@frappe.whitelist(methods=["POST"])
def save_stage_routes(definition: str, stage: str, routes: str | dict) -> dict:
    """Set a stage's exit routes by decision, e.g. {"Approve": stage, "Reject": ""}.

    An empty target removes the route: Reject then ends the request as rejected,
    Return goes back to the latest editable task and Error stops the instance.
    Setting the main route (Approve/Complete/Success) replaces the unlabeled
    default route the designer created.
    """
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager"))
    owner = frappe.get_doc('ASOUD Workflow Definition', definition)
    require_company(owner.company)
    owner.check_permission('write')
    frappe.db.sql(
        "select name from `tabASOUD Workflow Definition` where name = %s for update",
        (definition,),
    )
    # Recheck editability under the lock: rerouting a live stage would change a
    # running instance's path (PA-015).
    from asoud_erp.services.workflow_condition_binding import assert_editable

    assert_editable(definition)
    source = _assert_stage_in_definition(stage, definition)
    allowed = ROUTE_ACTIONS.get(source.stage_type)
    if not allowed:
        frappe.throw(_("این مرحله مسیر تصمیمی ندارد."))
    from asoud_erp.services.workflow_routes import action_code, route_action

    raw = json.loads(routes) if isinstance(routes, str) else routes
    normalized = {action_code(action): target for action, target in raw.items()} if isinstance(raw, dict) else {}
    if not isinstance(raw, dict) or len(normalized) != len(raw) or set(normalized) - set(allowed):
        frappe.throw(_("مسیرهای گردش‌کار نامعتبر است."))
    raw = normalized
    existing = frappe.get_all(
        "ASOUD Workflow Transition",
        filters={"workflow_definition": definition, "from_stage": stage},
        fields=["name", "transition_label", "condition_json"],
        limit_page_length=0,
    )
    removed = set()
    predecessors = set()
    if source.stage_type == 'Approval':
        from asoud_erp.services.workflow_history import preceding_stages

        predecessors = preceding_stages(stage, frappe.get_all('ASOUD Workflow Transition',
            filters={'workflow_definition': definition},
            fields=['from_stage', 'to_stage', 'condition_json', 'transition_label'], limit_page_length=0))
    # Validate the whole selection first; an invalid later item must not remove
    # a previously saved route when called from an in-process client.
    for action, target in raw.items():
        target = str(target or "").strip()
        if target:
            if not frappe.db.exists('ASOUD Workflow Stage', target):
                frappe.throw('مرحلهٔ مقصد حذف شده یا وجود ندارد؛ مقصد را دوباره انتخاب کنید.')
            destination = _assert_stage_in_definition(target, definition)
            if target == stage or destination.stage_type == "Start":
                frappe.throw(_("مسیر (ترنزیشن) گردش‌کار نامعتبر است."))
            if action == "Return" and destination.stage_type in {"End", "Wait"}:
                frappe.throw(_("مسیر بازگشت برای اصلاح باید به یک ایستگاه قابل‌اجرای قبلی برود."))
            if (source.stage_type == 'Approval' and action == 'Approve'
                    and destination.stage_type == 'End'
                    and json.loads(destination.config_json or '{}').get('outcome', 'Completed') != 'Completed'):
                frappe.throw('مسیر تأیید نمی‌تواند به پایان رد یا توقف فرایند متصل شود.')
            if source.stage_type == 'Approval' and (
                    (action == 'Return' and target not in predecessors)
                    or (action == 'Approve' and target in predecessors)):
                frappe.throw('مقصد انتخاب‌شده معتبر نیست؛ تأیید باید رو به جلو و اصلاح به یک مرحلهٔ قبلی متصل شود.')
            if source.stage_type == 'Approval' and action == 'Return' and destination.stage_type not in {'User Task', 'Approval'}:
                frappe.throw('مقصد اصلاح باید یک مرحلهٔ انسانی قبلی باشد.')
            if (source.stage_type == "System Action" and action == "Error"
                    and json.loads(source.config_json or "{}").get("schema_version") == 2
                    and destination.stage_type not in {"User Task", "End"}):
                frappe.throw(_("مسیر خطا فقط به یک وظیفهٔ انسانی یا مرحلهٔ پایان می‌تواند برسد."))
    for action, target in raw.items():
        target = str(target or '').strip()
        for row in existing:
            if row.name in removed:
                continue
            row_action = route_action(row)
            if row_action.casefold() == action.casefold() or (action == allowed[0] and not row_action):
                frappe.delete_doc("ASOUD Workflow Transition", row.name, ignore_permissions=True)
                removed.add(row.name)
        if target:
            frappe.get_doc(
                {
                    "doctype": "ASOUD Workflow Transition",
                    "workflow_definition": definition,
                    "from_stage": stage,
                    "to_stage": target,
                    "transition_label": ROUTE_LABELS[action],
                    "condition_json": json.dumps({"action": action}),
                    "sequence_no": allowed.index(action) + 1,
                }
            ).insert()
    _touch_workflow(definition)
    return success(_design_payload(definition))


@frappe.whitelist(methods=["POST"])
def update_request_type_info(
    name: str,
    workflow_title: str,
    short_title: str | None = None,
    process_description: str | None = None,
    request_category: str | None = None,
    icon_key: str | None = None,
    color_hex: str | None = None,
    show_in_request_list: int | str = 1,
    allow_user_submission: int | str = 1,
    module_key: str | None = None,
) -> dict:
    business.require(business.workflow_office(name), 'workflow.design', ("System Manager", "Accounts Manager"))
    doc = frappe.get_doc("ASOUD Workflow Definition", name)
    require_company(doc.company)
    doc.check_permission("write")
    # Also used by the start-node metadata editor. Never change its reference
    # DocType, company, graph or start permissions when editing presentation.
    if module_key is not None:
        module_key = normalize_module_key(module_key)
        if module_key not in MODULE_DOCTYPES:
            frappe.throw(_("ماژول گردش‌کار نامعتبر است."))
    title = (workflow_title or "").strip()
    if len(title) < 3:
        frappe.throw(_("عنوان گردش‌کار باید دست‌کم ۳ نویسه باشد."))
    if request_category and request_category not in REQUEST_CATEGORIES:
        frappe.throw(_("دستهٔ درخواست نامعتبر است."))
    doc.workflow_title = title
    doc.process_description = (process_description or "").strip()
    if module_key is not None:
        doc.module_key = module_key
    doc.icon_key = icon_key
    doc.color_hex = color_hex
    if doc.target_doctype == "ASOUD Workflow Request":
        doc.short_title = (short_title or "").strip()[:140]
        doc.request_category = request_category or ""
        doc.show_in_request_list = cint(show_in_request_list)
        doc.allow_user_submission = cint(allow_user_submission)
    doc.save()
    return success(serialize_workflow(doc.as_dict()))


@frappe.whitelist(methods=["POST"])
def set_workflow_status(name: str, status: str) -> dict:
    business.require(business.workflow_office(name), 'workflow.design', ("System Manager", "Accounts Manager"))
    if not isinstance(status, str) or status not in ALLOWED_STATUSES:
        frappe.throw('وضعیت انتخاب‌شده برای گردش‌کار معتبر نیست.')
    if not isinstance(name, str) or not name.strip() or len(name) > 140:
        frappe.throw('گردش‌کار انتخاب‌شده معتبر نیست.')
    if not frappe.db.exists('ASOUD Workflow Definition', name):
        frappe.throw('گردش‌کار انتخاب‌شده دیگر در دسترس نیست.')
    doc = frappe.get_doc("ASOUD Workflow Definition", name, for_update=True)
    require_company(doc.company)
    doc.check_permission('write')
    doc.status = status
    doc.archived_on = now_datetime() if status == "Archived" else None
    doc.save()
    from asoud_erp.services.workflow_contract import is_system_workflow

    row = doc.as_dict()
    row['can_delete'] = bool(doc.has_permission('delete')) and not is_system_workflow(row)
    return success(serialize_workflow(row))


@frappe.whitelist(methods=["POST"])
def delete_workflow(name=None) -> dict:
    business.require(business.workflow_office(name), 'workflow.design', ("System Manager", "Accounts Manager"))
    if not isinstance(name, str) or not name.strip() or len(name) > 140:
        frappe.throw('شناسهٔ گردش‌کار معتبر نیست.')
    if not frappe.db.exists("ASOUD Workflow Definition", name):
        frappe.throw('گردش‌کار موردنظر یافت نشد.')
    doc = frappe.get_doc("ASOUD Workflow Definition", name)
    if doc.company:
        require_company(doc.company)
    doc.check_permission('delete')
    # Native on_trash owns authorization, serialization, history and cleanup.
    frappe.db.savepoint('delete_workflow_api')
    try:
        frappe.delete_doc("ASOUD Workflow Definition", name)
        # A durable audit receipt shares the deletion savepoint: if it cannot be
        # written, the whole deletion rolls back (AGENTS.md section 11).
        from asoud_erp.services import security_audit

        receipt = security_audit.build_row(
            actor=frappe.session.user, action='workflow.definition.deleted',
            target_type='ASOUD Workflow Definition', target=name,
            company=doc.company or '', occurred_on=now_datetime(),
            details={'workflow_code': doc.workflow_code, 'workflow_title': doc.workflow_title})
        frappe.get_doc(receipt).insert(ignore_permissions=True)
    except frappe.LinkExistsError:
        frappe.db.rollback(save_point='delete_workflow_api')
        frappe.clear_messages()
        frappe.throw('این گردش‌کار یا مراحل آن وابستگی دارد؛ برای حفظ اطلاعات، حذف انجام نشد.')
    except Exception:
        frappe.db.rollback(save_point='delete_workflow_api')
        raise
    return success({"name": name, "deleted": True})


def assert_design_valid(definition: str) -> None:
    """Refuse to start an execution whose stored graph is structurally broken.

    Activation already validates the design, but a design can be corrupted after
    it is Active (a stage deleted at the DB level, a route left dangling). An
    invalid design must never run, so the start path re-checks the saved graph
    under the definition lock (PA-015). Saving Inactive drafts is unaffected.

    Only *structural* breakage is checked (``structural_issues``): the designer's
    Start trigger/initiator rules and other activation-only config rules are NOT
    applied, because the system request types are started through
    ``create_request`` and their Start has no ``trigger_type``/``initiator_roles``.
    """
    from asoud_erp.services.workflow_contract import structural_issues

    stages, transitions = _graph_rows(definition)
    from asoud_erp.services.secretariat_workflow_guard import forbid_run

    forbid_run(stages)
    if structural_issues(stages, transitions):
        frappe.throw('این گردش‌کار معتبر نیست و تا اصلاح طراحی قابل اجرا نیست.')


def _graph_rows(definition: str):
    """Raw stage/transition rows (with config_json) for the pure check/simulation services."""
    stages = frappe.get_all(
        "ASOUD Workflow Stage",
        filters={"workflow_definition": definition},
        fields=["name", "stage_type", "stage_title", "configuration_status", "config_json", "sequence_no"],
        order_by="sequence_no asc",
        limit_page_length=0,
    )
    transitions = frappe.get_all(
        "ASOUD Workflow Transition",
        filters={"workflow_definition": definition},
        fields=["name", "from_stage", "to_stage", "transition_label", "condition_json", "sequence_no"],
        order_by="sequence_no asc",
        limit_page_length=0,
    )
    return stages, transitions


@frappe.whitelist()
def validate_workflow(definition: str) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    doc = frappe.get_doc("ASOUD Workflow Definition", definition)
    require_company(doc.company)
    from asoud_erp.services.workflow_check import validate_workflow as check

    stages, transitions = _graph_rows(definition)
    form_filters = {"disabled": 0, "company": doc.company}
    existing_forms = set(frappe.get_all("ASOUD Form", filters=form_filters, pluck="name", limit_page_length=0))
    return success(check(stages, transitions, existing_forms=existing_forms))


@frappe.whitelist(methods=["POST"])
def simulate_workflow(definition: str, decisions: str | list | None = None) -> dict:
    business.require(business.workflow_office(definition), 'workflow.design', ("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    doc = frappe.get_doc("ASOUD Workflow Definition", definition)
    require_company(doc.company)
    from asoud_erp.services.workflow_simulation import simulate_workflow as walk

    if decisions is None:
        raw = []
    else:
        raw = json.loads(decisions) if isinstance(decisions, str) else decisions
        if not isinstance(raw, list):
            frappe.throw('فهرست تصمیم‌ها باید یک آرایه باشد.')
    stages, transitions = _graph_rows(definition)
    # The walk is read-only; the savepoint is a guard so no stray write survives.
    frappe.db.savepoint('asoud_workflow_simulation')
    try:
        return success(walk(stages, transitions, raw))
    finally:
        frappe.db.rollback(save_point='asoud_workflow_simulation')
