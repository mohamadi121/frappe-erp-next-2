"""Read, template, issuance, and payroll-application APIs for Salary Change Orders."""

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services import erp_documents
from asoud_erp.services.jalali import gregorian_to_jalali
from asoud_erp.services.person_identity import MISSING_CODE, employee_code, employee_codes
from asoud_erp.services.request_access import require_company
from asoud_erp.services.salary_change_orders import (
    MISSING_MESSAGE,
    calculate_comparison_table,
    default_template,
    format_salary_change_order_print,
    normalize_search,
    validate_template,
)
from asoud_erp.services.transaction_lines import paging

HR_ROLES = ("System Manager", "HR Manager")
PAYROLL_ROLES = ("System Manager", "Payroll Manager", "Accounts Manager")
VIEW_ROLES = ("System Manager", "HR Manager", "Payroll Manager", "Accounts Manager")
REASONS_MAP = {
    "annual": "افزایش سالانه",
    "promotion": "ارتقای شغلی",
    "adjustment": "اصلاح یا تعدیل حقوق",
    "benefits": "تغییر مزایا",
    "other": "سایر",
}


def _permissions(company, order=None):
    issue = business.allowed(company, 'salary.orders.issue')
    review = business.allowed(company, 'salary.orders.review')
    from asoud_erp.services.salary_setup_templates import permitted

    return {'view': erp_documents.has_roles(VIEW_ROLES, company) or permitted(company, 'Salary Structure Assignment', 'read'),
            'issue': issue, 'edit': issue, 'design': business.allowed(company, 'salary.orders.design'),
            'approve': review and not (order or {}).get('workflow_instance'),
            'reject': review, 'apply_financial': _can_apply(company)}


def office_salary_permission_keys(company):
    """Existing salary permissions, evaluated for the specified accessible office."""
    from asoud_erp.services.salary_setup_templates import permitted

    keys = []
    if any(permitted(company, dt, "read") for dt in ("Salary Structure", "Salary Component")):
        keys.append("salary.settings.read")
    permissions = _permissions(company)
    keys.extend("salary.orders." + action for action in ("view", "issue", "design", "apply_financial")
                if permissions[action])
    return keys


def _can_apply(company):
    from asoud_erp.services.salary_setup_templates import permitted

    return business.allowed(company, 'salary.orders.apply_financial') and all(
        permitted(company, 'Salary Structure Assignment', action) for action in ('read', 'create', 'submit'))


def _template_form_name(company: str) -> str | None:
    return frappe.db.get_value(
        "ASOUD Form",
        {"company": company, "module_key": "salary_change_order"},
        "name",
    )


def _format_jalali(d: Any) -> str:
    if not d:
        return ""
    try:
        dt = getdate(d)
        y, m, day = gregorian_to_jalali(dt)
        return f"{y:04d}/{m:02d}/{day:02d}"
    except Exception:
        return str(d)


def _letterhead(company: str) -> str | None:
    import base64

    name = frappe.db.get_value("Company", company, "default_letter_head")
    head = (
        frappe.db.get_value(
            "Letter Head",
            name,
            ["disabled", "source", "content", "image"],
            as_dict=True,
        )
        if name
        else None
    )
    if not head or head.disabled:
        return None
    if head.source == "Image" and head.image:
        file_name = frappe.db.get_value("File", {"file_url": head.image}, "name")
        if file_name:
            data = frappe.get_doc("File", file_name).get_content()
            data = data.encode() if isinstance(data, str) else data
            return (
                '<img style="max-height:80px" src="data:image/png;base64,'
                + base64.b64encode(data).decode()
                + '">'
            )
    return head.content or None


@frappe.whitelist()
def get_salary_change_order_template(company: str, draft: int = 0) -> dict:
    if draft or not business.allowed(company, 'salary.orders.issue'):
        business.require(company, 'salary.orders.design')
    require_company(company)
    name = _template_form_name(company)
    if not name or not frappe.db.exists("ASOUD Form", name):
        return success({"template": None, "permissions": _permissions(company)})
    doc = frappe.get_doc("ASOUD Form", name)
    if cint(draft):
        schema = json.loads(doc.draft_json) if doc.draft_json else None
        if schema is not None:
            schema["revision"] = doc.draft_version
        return success({"template": schema, "permissions": _permissions(company)})
    if not doc.active_revision:
        return success({"template": None, "permissions": _permissions(company)})
    rev = frappe.get_doc("ASOUD Form Revision", doc.active_revision)
    if rev.form != doc.name:
        frappe.throw(_("نسخهٔ منتشرشده متعلق به این قالب نیست."))
    schema = json.loads(rev.schema_json)
    schema["revision"] = rev.version
    return success({"template": schema, "permissions": _permissions(company)})


@frappe.whitelist()
def save_salary_change_order_template(
    company: str, revision: int = 0, template: Any = None
) -> dict:
    business.require(company, 'salary.orders.design')
    require_company(company)
    if isinstance(template, str):
        try:
            template = json.loads(template)
        except Exception:
            frappe.throw(_("فرمت اطلاعات قالب حکم افزایش حقوق نامعتبر است."))
    template = template or default_template()
    try:
        validated = validate_template(template)
    except ValueError as err:
        frappe.throw(str(err))
    from asoud_erp.services.salary_change_order_workflow import validate_workflow

    validate_workflow(validated.get("workflow"), company)
    name = _template_form_name(company)
    encoded = json.dumps(validated, ensure_ascii=False)

    if name and frappe.db.exists("ASOUD Form", name):
        doc = frappe.get_doc("ASOUD Form", name)
        if int(revision) != 0 and int(revision) != doc.draft_version:
            frappe.throw(
                _("این قالب توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
            )
        doc.draft_json = encoded
        doc.draft_version = (doc.draft_version or 1) + 1
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.save()
    else:
        doc = frappe.get_doc({
            "doctype": "ASOUD Form",
            "title": "قالب حکم افزایش یا تغییر حقوق و مزایا",
            "company": company,
            "kind": "Document",
            "module_key": "salary_change_order",
            "draft_json": encoded,
            "draft_version": 1,
        })
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.insert()
    return success({"revision": doc.draft_version, "template": validated})


@frappe.whitelist()
def publish_salary_change_order_template(company: str, revision: int = 0) -> dict:
    business.require(company, 'salary.orders.design')
    require_company(company)
    name = _template_form_name(company)
    if not name or not frappe.db.exists("ASOUD Form", name):
        frappe.throw(_("ابتدا قالب حکم را در فرم‌ساز مرکزی طراحی و ذخیره کنید."))
    doc = frappe.get_doc("ASOUD Form", name)
    if int(revision) != 0 and int(revision) != doc.draft_version:
        frappe.throw(
            _("این قالب توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if not doc.draft_json:
        frappe.throw(_("پیش‌نویس قالب حکم ثبت نشده است."))
    schema_json = doc.draft_json
    version = int(frappe.db.count("ASOUD Form Revision", {"form": doc.name})) + 1
    rev = frappe.get_doc({
        "doctype": "ASOUD Form Revision",
        "form": doc.name,
        "version": version,
        "schema_json": schema_json,
        "published_by": frappe.session.user,
        "published_on": now_datetime(),
    })
    rev.flags.form_service = True
    rev.flags.ignore_permissions = True
    rev.insert()
    doc.active_revision = rev.name
    doc.flags.form_service = True
    doc.flags.ignore_permissions = True
    doc.save()
    published = json.loads(rev.schema_json)
    published["revision"] = rev.version
    return success({"revision": rev.version, "template": published})


@frappe.whitelist()
def list_salary_change_order_people(
    company: str,
    search: str = "",
    limit_start: int = 0,
    limit_page_length: int = 20,
) -> dict:
    business.require(company, 'salary.orders.issue')
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=100)
    rows = frappe.get_list(
        "Employee",
        filters={"company": company, "status": "Active"},
        fields=["name", "employee_name", "employee_number", "department", "designation"],
        order_by="employee_name asc", limit_page_length=0,
    )
    codes = employee_codes(company, [row.name for row in rows])
    needle = normalize_search(search)
    if needle:
        rows = [
            row
            for row in rows
            if needle
            in normalize_search(f"{row.employee_name or ''} {codes.get(row.name, '')}")
        ]
    page = rows[start : start + length]
    return success(
        [
            {
                "name": row.name,
                "display_name": row.employee_name or "پرسنل منتسب",
                "employee_number": codes.get(row.name) or MISSING_CODE,
                "department": row.department or "",
                "designation": row.designation or "",
            }
            for row in page
        ],
        meta={
            "limit_start": start,
            "limit_page_length": length,
            "count": len(page),
            "total": len(rows),
        },
    )


@frappe.whitelist()
def get_salary_change_order_payroll(
    company: str, employee: str, effective_date: str
) -> dict:
    from asoud_erp.services.personnel_compensation import _assignment, _definition, _source_revision, _subject
    from asoud_erp.services.salary_setup_templates import require

    require(company, 'Salary Structure Assignment', 'read')
    subject = _subject(company, employee)
    assignment = _assignment(subject, getdate(effective_date))
    definition, details = _definition(subject, assignment)
    currency = assignment.currency if assignment else frappe.db.get_value('Company', company, 'default_currency')
    rows = []
    for key, title, field in [('base_salary', 'حقوق پایه', 'base'), ('variable_pay', 'مزایای متغیر', 'variable')]:
        value = definition.get(field) if definition else None
        rows.append({'id': key, 'title': title, 'period': 'monthly', 'old_ref': 'payroll.' + ('variable' if field == 'variable' else key),
            'new_ref': 'document.new.' + ('variable' if field == 'variable' else key),
            'previous_amount': float(value) if value is not None else None, 'state': 'available' if value is not None else 'missing'})
    aliases = {'ASOUD_HOUSING': ('housing', 'حق مسکن'), 'ASOUD_FOOD': ('food', 'بن کارگری')}
    names = [row['salary_component'] for row in details]
    components = frappe.get_list('Salary Component', filters={'name': ['in', names]},
        fields=['name', 'salary_component_abbr'], limit_page_length=0) if names and frappe.has_permission('Salary Component', 'read') else []
    ids = {row.name: aliases.get(row.salary_component_abbr,
        {'حق مسکن': ('housing', 'حق مسکن'), 'بن کارگری': ('food', 'بن کارگری')}.get(row.name, (row.name, row.name)))
        for row in components}
    for detail in details:
        name = detail['salary_component']
        if name not in ids:
            continue
        key, title = ids[name]
        rows.append({'id': key, 'title': title, 'salary_component': name, 'type': detail['type'],
            'period': 'monthly', 'old_ref': 'component.' + name, 'new_ref': 'document.new.' + key,
            'previous_amount': float(detail['amount']) if detail['amount'] is not None else None, 'state': 'available' if detail['amount'] is not None else 'missing'})
    for key, title in aliases.values():
        if not any(row['id'] == key for row in rows):
            rows.append({'id': key, 'title': title, 'period': 'monthly', 'old_ref': 'payroll.' + key,
                'new_ref': 'document.new.' + key, 'previous_amount': None, 'state': 'missing', 'message': MISSING_MESSAGE})
    return success({'currency': currency, 'rows': rows, 'source_revision': _source_revision(assignment)})


@frappe.whitelist()
def list_salary_change_orders(
    company: str,
    search: str = "",
    status: str = "",
    application_status: str = "",
    limit_start: int = 0,
    limit_page_length: int = 20,
    employee: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict:
    if not _permissions(company)["view"]:
        frappe.throw("مجوز مشاهدهٔ احکام حقوق را ندارید.", frappe.PermissionError)
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=100)
    if employee:
        _require_order_employee(company, employee)
    from asoud_erp.services.personnel_contract import dossier_date_range

    start_date, end_date = dossier_date_range(from_date, to_date)

    filters = {"company": company, "reference_doctype": "ASOUD Salary Change Order"}
    if employee:
        filters["values_json"] = ["like", f"%{employee}%"]
    entries = frappe.get_all(
        "ASOUD Form Entry",
        filters=filters,
        fields=["name", "values_json", "modified", "subject"],
        order_by="modified desc, name asc",
    )

    items = []
    needle = normalize_search(search)
    for entry in entries:
        try:
            data = json.loads(entry.values_json or "{}")
        except Exception:
            continue
        if not isinstance(data, dict) or (employee and data.get("employee") != employee):
            continue
        from asoud_erp.services.office_permission_scope import hr_subject_access

        person = data.get('employee')
        if not person or not hr_subject_access(company, person, 'Employee') or not frappe.has_permission('Employee', 'read', doc=person):
            continue
        effective = str(data.get("effective_date") or "")
        if ((start_date or end_date) and not effective
                or start_date and effective < start_date or end_date and effective > end_date):
            continue

        order_status = data.get("status") or "draft"
        if status and status != "all" and order_status != status:
            continue

        order_app_status = data.get("application_status") or "not_applied"
        if application_status and application_status != "all" and order_app_status != application_status:
            continue

        emp_name = data.get("employee_name") or ""
        emp_num = data.get("employee_number") or ""
        order_num = data.get("number") or ""
        name = entry.name

        if needle:
            haystack = normalize_search(f"{emp_name} {emp_num} {order_num} {entry.subject or ''} "
                                        f"{data.get('description') or ''} {name}")
            if needle not in haystack:
                continue

        status_labels = {
            "draft": "پیش‌نویس",
            "pending": "در جریان",
            "final": "نهایی",
            "rejected": "رد شده",
        }
        app_status_labels = {
            "not_applied": "اعمال‌نشده",
            "applied": "اعمال‌شده",
            "failed": "ناموفق",
        }

        items.append({
            "name": name,
            "number": order_num,
            "employee": data.get("employee") or "",
            "employee_name": emp_name,
            "status": order_status,
            "status_label": status_labels.get(order_status, order_status),
            "application_status": order_app_status,
            "application_status_label": app_status_labels.get(order_app_status, order_app_status),
            "effective_date": data.get("effective_date") or "",
            "issue_date": data.get("issue_date") or "",
            "drafted_on": data.get("drafted_on") or "",
            "reason": data.get("reason") or "annual",
            "reason_label": REASONS_MAP.get(data.get("reason"), data.get("reason")),
            "revision": data.get("revision", 1),
        })

    page = items[start : start + length]
    return success(
        {"items": page, "permissions": _permissions(company)},
        meta={
            "limit_start": start,
            "limit_page_length": length,
            "count": len(page),
            "total": len(items),
        },
    )


@frappe.whitelist()
def get_salary_change_order(name: str, employee: str | None = None) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    if entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("نوع سند برای این عملیات معتبر نیست."))
    from asoud_erp.services.salary_setup_templates import permitted

    if not erp_documents.has_roles(VIEW_ROLES, entry.company) and not permitted(entry.company, 'Salary Structure Assignment', 'read'):
        frappe.throw('مجوز مشاهدهٔ حکم حقوق را ندارید.', frappe.PermissionError)
    data = json.loads(entry.values_json or "{}")
    _require_order_employee(entry.company, data.get('employee'))
    if employee:
        _require_order_employee(entry.company, employee)
        if data.get("employee") != employee:
            frappe.throw(_("این حکم به پرسنل انتخاب‌شده تعلق ندارد."), frappe.PermissionError)
    try:
        from asoud_erp.services.salary_setup_templates import require

        require(entry.company, "Salary Structure Assignment", "read")
    except frappe.PermissionError:
        data["comparison_table"] = {}
        data["values"] = {}
        if data.get("template_snapshot"):
            data["template_snapshot"]["comparison_rows"] = []
    data["name"] = entry.name
    data["company"] = entry.company
    data["permissions"] = _permissions(entry.company, data)
    return success(data)


def _require_order_employee(company, employee):
    from asoud_erp.services.office_permission_scope import hr_subject_access

    if (not frappe.db.exists("Employee", {"company": company, "name": employee})
            or not hr_subject_access(company, employee, "Employee")
            or not frappe.has_permission("Employee", "read", doc=employee)):
        frappe.throw(_("پرسنل انتخاب‌شده در این شرکت در دسترس نیست."), frappe.PermissionError)


@frappe.whitelist()
def save_salary_change_order(
    company: str,
    request_id: str,
    revision: int = 0,
    order: str | None = None,
    employee: str = "",
    effective_date: str = "",
    reason: str = "annual",
    description: str = "",
    issue_date: str | None = None,
    drafted_on: str | None = None,
    values: Any = None,
    comparison_rows: Any = None,
    scope_employee: str | None = None,
    amends: str | None = None,
) -> dict:
    business.require(company, 'salary.orders.issue')
    require_company(company)
    if scope_employee:
        _require_order_employee(company, scope_employee)
        if employee != scope_employee:
            frappe.throw(_("پرسنل انتخاب‌شده در مسیر پرونده قابل تغییر نیست."), frappe.PermissionError)
    _require_order_employee(company, employee)
    if not frappe.db.get_value("Employee", {"company": company, "name": employee}, "name", for_update=True):
        frappe.throw(_("پرسنل انتخاب‌شده در این شرکت در دسترس نیست."), frappe.PermissionError)

    # Idempotency check with request_id
    if request_id and not order:
        existing = frappe.db.get_value(
            "ASOUD Form Entry",
            {
                "fingerprint": request_id,
                "company": company,
                "reference_doctype": "ASOUD Salary Change Order",
            },
            "name", for_update=True,
        )
        if existing:
            return get_salary_change_order(existing, employee=employee)

    emp = frappe.db.get_value(
        "Employee",
        {"name": employee, "company": company},
        ["name", "employee_name", "employee_number", "department", "designation"],
        as_dict=True,
    )
    if not emp:
        frappe.throw(
            _("پرسنل انتخاب‌شده در این شرکت یافت نشد."), frappe.DoesNotExistError
        )

    entry = frappe.get_doc("ASOUD Form Entry", order, for_update=True) if order else None
    prev_data = {}
    if entry:
        if entry.company != company or entry.reference_doctype != "ASOUD Salary Change Order":
            frappe.throw(_("این حکم متعلق به شرکت انتخاب‌شده نیست."), frappe.PermissionError)
        prev_data = json.loads(entry.values_json or "{}")
        if prev_data.get("employee") != employee:
            frappe.throw(_("پرسنل حکم موجود قابل تغییر نیست."), frappe.PermissionError)
        if not revision or int(revision) <= 0 or prev_data.get("revision") != int(revision):
            frappe.throw(_("این حکم تغییر کرده است. اطلاعات را تازه‌سازی کنید."))
        if prev_data.get("status") != "draft":
            frappe.throw(_("فقط پیش‌نویس حکم قابل ویرایش است."))
        if amends and amends != prev_data.get("amends"):
            frappe.throw(_("مرجع اصلاحیهٔ ثبت‌شده قابل تغییر نیست."))
        amends = prev_data.get("amends")
    amendment_base = {}
    if amends:
        source = frappe.db.get_value("ASOUD Form Entry",
            {"name": amends, "company": company, "reference_doctype": "ASOUD Salary Change Order"},
            "values_json", for_update=True)
        amendment_base = json.loads(source or "{}")
        if amendment_base.get("employee") != employee or amendment_base.get("status") != "final":
            frappe.throw(_("مرجع اصلاحیه باید حکم نهایی همین پرسنل باشد."), frappe.PermissionError)

    t_name = _template_form_name(company)
    retained = (prev_data or amendment_base).get("template_snapshot")
    if isinstance(retained, dict) and retained:
        template_snapshot = retained
    elif t_name and frappe.db.exists("ASOUD Form", t_name):
        form_doc = frappe.get_doc("ASOUD Form", t_name)
        if form_doc.active_revision:
            rev_doc = frappe.get_doc("ASOUD Form Revision", form_doc.active_revision)
            if rev_doc.form != form_doc.name:
                frappe.throw(_("نسخهٔ منتشرشده متعلق به این قالب نیست."))
            template_snapshot = json.loads(rev_doc.schema_json)
            template_snapshot["revision"] = rev_doc.version
        else:
            frappe.throw(_("برای صدور حکم جدید، قالب حکم را در فرم‌ساز مرکزی منتشر کنید."))
    else:
        frappe.throw(_("برای صدور حکم جدید، قالب حکم را در فرم‌ساز مرکزی منتشر کنید."))

    if isinstance(values, str):
        try:
            values = json.loads(values)
        except Exception:
            frappe.throw(_("فرمت اطلاعات مقادیر حکم نامعتبر است."))
    values = values or {}
    if isinstance(comparison_rows, str):
        try:
            comparison_rows = json.loads(comparison_rows)
        except Exception:
            frappe.throw(_("فرمت اطلاعات ردیف‌های مقایسه نامعتبر است."))
    if len(str(description or "")) > 10000:
        frappe.throw(_("طول شرح حکم بیش از حد مجاز است."))

    effective = getdate(effective_date) if effective_date else getdate(nowdate())
    from asoud_erp.services.salary_setup_templates import permitted

    payroll = (get_salary_change_order_payroll(company, employee, str(effective))['data']
               if permitted(company, 'Salary Structure Assignment', 'read') else {'rows': []})
    payroll_prev_map = {}
    for row in payroll['rows']:
        for key in (row['id'], row['old_ref'], row.get('salary_component')):
            if key:
                payroll_prev_map[key] = row['previous_amount']
    payroll_prev_map['variable'] = payroll_prev_map.get('variable_pay')

    client_proposed = {}
    if comparison_rows:
        if isinstance(comparison_rows, str):
            comparison_rows = json.loads(comparison_rows)
        for cr in comparison_rows:
            if isinstance(cr, dict):
                rid = cr.get("id") or cr.get("new_ref") or cr.get("old_ref") or ""
                val = cr.get("new_amount") if "new_amount" in cr else cr.get("new")
                if rid and val is not None:
                    client_proposed[rid] = val

    canonical_rows = template_snapshot.get("comparison_rows") or []
    if not canonical_rows and comparison_rows:
        canonical_rows = comparison_rows

    resolved_rows = []
    for r in canonical_rows:
        rid = r.get("id") or ""
        old_ref = r.get("old_ref") or ""
        new_ref = r.get("new_ref") or ""

        server_prev = payroll_prev_map.get(rid)
        if server_prev is None and old_ref:
            server_prev = payroll_prev_map.get(old_ref)
        if server_prev is None and (old_ref == "payroll.base_salary" or rid == "base_salary"):
            server_prev = payroll_prev_map.get("base_salary")
        if server_prev is None and (old_ref == "payroll.variable" or rid in ("variable", "variable_pay")):
            server_prev = payroll_prev_map.get("variable")

        proposed = client_proposed.get(rid)
        if proposed is None and new_ref:
            proposed = client_proposed.get(new_ref)
        if proposed is None and old_ref:
            proposed = client_proposed.get(old_ref)
        if proposed is None and "new_amount" in r:
            proposed = r.get("new_amount")
        elif proposed is None and "new" in r:
            proposed = r.get("new")

        resolved_rows.append({
            "id": rid,
            "title": r.get("title") or rid,
            "period": r.get("period", "monthly"),
            "old_ref": old_ref,
            "new_ref": new_ref,
            "previous_amount": server_prev,
            "salary_component": r.get("salary_component"),
            "type": r.get("type"),
            "new_amount": proposed,
        })

    comparison_table = calculate_comparison_table(resolved_rows)

    today_jalali = _format_jalali(nowdate())

    if order:
        current_rev = prev_data.get("revision", 1) + 1
        status = prev_data.get("status", "draft")
        app_status = prev_data.get("application_status", "not_applied")
        number = prev_data.get("number", "")
    else:
        current_rev = 1
        status = "draft"
        app_status = "not_applied"
        number = ""

    status_labels = {
        "draft": "پیش‌نویس",
        "pending": "در جریان",
        "final": "نهایی",
        "rejected": "رد شده",
    }
    app_status_labels = {
        "not_applied": "اعمال‌نشده",
        "applied": "اعمال‌شده",
        "failed": "ناموفق",
    }

    order_data = {
        **({"amends": amends} if amends else {}),
        "company": company,
        "company_name": frappe.db.get_value("Company", company, "company_name")
        or company,
        "employee": emp.name,
        "employee_name": emp.employee_name or "پرسنل منتسب",
        "employee_number": employee_code(company, emp.name) or MISSING_CODE,
        "status": status,
        "status_label": status_labels.get(status, status),
        "application_status": app_status,
        "application_status_label": app_status_labels.get(app_status, app_status),
        "number": number,
        "effective_date": effective_date,
        "issue_date": issue_date or "",
        "drafted_on": drafted_on or today_jalali,
        "reason": reason,
        "reason_label": REASONS_MAP.get(reason, reason),
        "description": description,
        "department": values.get("unit") or emp.department or "",
        "designation": values.get("position") or emp.designation or "",
        "values": values,
        "template_snapshot": template_snapshot,
        "comparison_table": comparison_table,
        "payroll_source_revision": payroll.get("source_revision"),
        "currency": payroll.get("currency"),
        "revision": current_rev,
    }

    encoded = json.dumps(order_data, ensure_ascii=False)
    if order:
        frappe.db.set_value("ASOUD Form Entry", order, "values_json", encoded)
        entry_name = order
    else:
        form_name = t_name or ""
        active_rev = ""
        if t_name and frappe.db.exists("ASOUD Form", t_name):
            f_doc = frappe.get_doc("ASOUD Form", t_name)
            form_name = f_doc.name
            active_rev = f_doc.active_revision or ""

        entry = frappe.get_doc({
            "doctype": "ASOUD Form Entry",
            "form": form_name,
            "revision": active_rev,
            "company": company,
            "subject": f"حکم افزایش/تغییر حقوق — {emp.employee_name or emp.name}",
            "reference_doctype": "ASOUD Salary Change Order",
            "request_key": request_id,
            "fingerprint": request_id,
            "values_json": encoded,
        })
        entry.flags.form_service = True
        entry.flags.ignore_permissions = True
        entry.insert()
        entry_name = entry.name
        order_data["name"] = entry_name
        frappe.db.set_value(
            "ASOUD Form Entry",
            entry_name,
            "values_json",
            json.dumps(order_data, ensure_ascii=False),
        )

    return get_salary_change_order(entry_name)


@frappe.whitelist()
def send_salary_change_order_for_review(
    name: str, revision: int, request_id: str
) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    business.require(entry.company, 'salary.orders.issue')

    from asoud_erp.services.salary_change_order_workflow import submit

    submit(entry.name, revision, request_id)
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def approve_salary_change_order(name: str, revision: int, request_id: str) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    business.require(entry.company, 'salary.orders.review')
    data = json.loads(entry.values_json or "{}")

    if not revision or int(revision) <= 0 or data.get("revision") != int(revision):
        frappe.throw(
            _("این حکم توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if data.get("status") != "pending":
        frappe.throw(_("تنها احکام در جریان بررسی قابل تأیید نهایی هستند."))

    if data.get("workflow_instance"):
        frappe.throw(_("تأیید نهایی حکم دارای گردش‌کار تنها از طریق تکمیل رویداد گردش‌کار امکان‌پذیر است."))

    from asoud_erp.services.salary_change_order_workflow import _finalize

    _finalize(data, entry)
    data["revision"] = data.get("revision", 1) + 1
    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def reject_salary_change_order(name: str, revision: int, reason: str = "") -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    business.require(entry.company, 'salary.orders.review')
    data = json.loads(entry.values_json or "{}")

    if not revision or int(revision) <= 0 or data.get("revision") != int(revision):
        frappe.throw(
            _("این حکم توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if data.get("status") not in ("draft", "pending"):
        frappe.throw(_("وضعیت حکم برای رد شدن معتبر نیست."))

    data["status"] = "rejected"
    data["status_label"] = "رد شده"
    data["rejection_reason"] = reason
    data["rejected_by"] = frappe.session.user
    data["rejected_on"] = str(now_datetime())
    data["revision"] = data.get("revision", 1) + 1
    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def apply_salary_change_order_to_payroll(name: str, operation_id: str) -> dict:
    from asoud_erp.services.action_permissions import atomic

    with atomic('apply_salary_order'):
        return _apply_salary_change_order(name, operation_id)


def _apply_salary_change_order(name, operation_id):
    """Applies the approved salary change to the payroll subsystem idempotently with audit trail."""
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    business.require(entry.company, 'salary.orders.apply_financial')

    from asoud_erp.services.personnel_compensation import _subject
    from asoud_erp.services.salary_setup_templates import require

    require(entry.company, 'Salary Structure Assignment', 'create')
    require(entry.company, 'Salary Structure Assignment', 'submit')
    company = entry.company
    entry = frappe.get_doc("ASOUD Form Entry", name, for_update=True)
    if entry.company != company or entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("سند در این دفتر حکم معتبر تغییر حقوق نیست."), frappe.PermissionError)

    data = json.loads(entry.values_json or "{}")

    # CRITICAL: order MUST be approved (final)
    if data.get("status") != "final":
        frappe.throw(
            _("اعمال بر سیستم حقوق و دستمزد تنها پس از تأیید نهایی حکم مجاز است.")
        )

    # One posted assignment per order, even when a client retries with a new operation ID.
    if data.get("application_status") == "applied":
        return get_salary_change_order(entry.name)

    emp_id = data.get("employee")
    if not emp_id or not frappe.db.get_value("Employee", {"name": emp_id, "company": company}, "name", for_update=True):
        frappe.throw(_("پرسنل حکم متعلق به این دفتر نیست."), frappe.PermissionError)
    if not data.get("effective_date"):
        frappe.throw(_("تاریخ اثر حکم حقوق ثبت نشده است."))
    effective_dt = getdate(data["effective_date"])

    from asoud_erp.services.personnel_compensation import _assignment, _save_fixed, _source_revision
    from asoud_erp.services.salary_setup_templates import order_values

    subject = _subject(company, emp_id)
    previous = _assignment(subject, effective_dt)
    if not previous:
        frappe.throw(_('در تاریخ اثر حکم، ساختار حقوق معتبر و تخصیص بدون تعارض یافت نشد.'))
    if data.get('payroll_source_revision') and data['payroll_source_revision'] != _source_revision(previous):
        frappe.throw('تخصیص یا ساختار مبنای حکم تغییر کرده است؛ حکم اصلاحی لازم است.', frappe.TimestampMismatchError)
    values = order_values(company, (data.get('comparison_table') or {}).get('rows', []))
    values.update(record_type='fixed', from_date=str(effective_dt), source_revision=_source_revision(previous))
    result = _save_fixed(subject, values, 'salary-order:' + entry.name, None, None,
                         'اعمال حکم تأییدشده ' + entry.name)
    new_assign = frappe.get_doc('Salary Structure Assignment', result['name'])
    structure = frappe.get_doc('Salary Structure', new_assign.salary_structure)
    if structure.docstatus == 0:
        require(company, 'Salary Structure', 'submit', structure.name)
        structure.is_active = 'Yes'
        structure.submit()
    new_assign.submit()
    new_assign.add_comment('Comment', text='مرجع حکم: ' + entry.name)

    frappe.get_doc({'doctype': 'Version', 'ref_doctype': 'Salary Structure Assignment', 'docname': new_assign.name,
        'data': json.dumps({'changed': [['docstatus', 0, 1]], 'asoud_change_reason': 'اعمال حکم تأییدشده',
            'reference': {'doctype': 'ASOUD Form Entry', 'name': entry.name},
            'approved_by': data.get('approved_by'), 'effective_date': str(effective_dt)}, ensure_ascii=False)
    }).insert(ignore_permissions=True)
    data["application_status"] = "applied"
    data["application_status_label"] = "اعمال‌شده بر حقوق"
    data["applied_operation_id"] = operation_id
    data["applied_salary_assignment"] = new_assign.name
    data["applied_by"] = frappe.session.user
    data["applied_on"] = str(now_datetime())
    data["revision"] = data.get("revision", 1) + 1

    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def print_salary_change_order(name: str) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    if entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("نوع سند برای این عملیات معتبر نیست."))
    from asoud_erp.services.salary_setup_templates import permitted

    if not erp_documents.has_roles(VIEW_ROLES, entry.company) and not permitted(entry.company, 'Salary Structure Assignment', 'read'):
        frappe.throw('مجوز مشاهدهٔ حکم حقوق را ندارید.', frappe.PermissionError)
    data = json.loads(entry.values_json or "{}")
    _require_order_employee(entry.company, data.get('employee'))
    try:
        from asoud_erp.services.salary_setup_templates import require

        require(entry.company, "Salary Structure Assignment", "read")
    except frappe.PermissionError:
        data["comparison_table"] = {}
        data["values"] = {}
        if data.get("template_snapshot"):
            data["template_snapshot"]["comparison_rows"] = []
    data["name"] = entry.name
    data["company"] = entry.company
    data["company_name"] = (
        frappe.db.get_value("Company", entry.company, "company_name") or entry.company
    )

    from asoud_erp.services.hr_document_print import final_letterhead

    is_final = data.get("status") == "final"
    head, missing = final_letterhead(data, "letterhead_snapshot") if is_final else (_letterhead(entry.company), False)
    html = format_salary_change_order_print(data, letterhead_html=head)
    return success({
        "html": html,
        "status": data.get("status"),
        "number": data.get("number") or "—",
        "draft_banner": data.get("status") != "final",
        "letterhead_missing": missing,
    })
