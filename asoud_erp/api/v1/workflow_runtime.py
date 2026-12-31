import base64
import binascii
import hashlib
import json
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import add_to_date, get_fullname, getdate, now_datetime, nowdate

from asoud_erp.api.v1 import document_templates
from asoud_erp.api.v1.responses import success
from asoud_erp.services.directive_paging import lookahead_page
from asoud_erp.services.document_templates import render_placeholders
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.request_execution import activity_change
from asoud_erp.services.request_link_values import validate_link_values, workflow_company
from asoud_erp.services.request_templates.base import validate_form_stage_response
from asoud_erp.services.secretariat_letter_workflow import runtime as letter_runtime
from asoud_erp.services.stage_supplementary_form import (
    RESERVED_KEY,
    merge_supplementary,
    read_binding,
    strip_supplementary,
    supplementary_of,
    without_required,
)
from asoud_erp.services.workflow_assignment import assignment_values
from asoud_erp.services.workflow_condition import evaluate_condition
from asoud_erp.services.workflow_end import _end_outcomes
from asoud_erp.services.workflow_graph_snapshot import (
    capture as capture_graph,
)
from asoud_erp.services.workflow_graph_snapshot import (
    ready as graph_ready,
)
from asoud_erp.services.workflow_graph_snapshot import (
    require_stage,
    stage_for,
    transitions_for,
)
from asoud_erp.services.workflow_history import carried_draft, merge_completed_responses, select_return_stage
from asoud_erp.services.workflow_response import normalize_form_response
from asoud_erp.services.workflow_start_policy import (
    should_record_start_activity,
    start_change_data,
    validate_request_id,
)

ALLOWED_ATTACHMENT_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".docx"}
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


def _assert_generic_access(doc):
    from asoud_erp.services.request_access import require_company, workflow_read_allowed

    if doc.doctype == "ASOUD Workflow Instance":
        require_company(workflow_company(doc.name))
    elif doc.get("workflow_instance"):
        require_company(workflow_company(doc.workflow_instance))

    # The masked whitelisted endpoints allow a MASKED previous assignee to read their own
    # task and the instance's history; NONE is denied. (Raw REST uses the stricter
    # workflow_record_permission, which stays FULL-only.)
    if workflow_read_allowed(doc) is False:
        frappe.throw("شما به گردش‌کار این درخواست دسترسی ندارید.", frappe.PermissionError)


def _assert_cancelled_own_task(doc) -> None:
    # A cancelled own task is NONE for reads, but a write must say why it is closed, not "no access".
    if doc.assigned_to == frappe.session.user and doc.status == "Cancelled":
        if doc.action == "Claimed Elsewhere":
            frappe.throw(_("این وظیفه دیگر باز نیست؛ همکار دیگری آن را دریافت کرده است."))
        frappe.throw(_("این وظیفه دیگر باز نیست؛ گردش‌کار از این مرحله عبور کرده یا پایان یافته است."))


def _assert_task_owner(doc, *, check_cancelled=True) -> None:
    from asoud_erp.services.secretariat_letter_access import check_task_actor

    check_task_actor(doc)
    if check_cancelled:
        _assert_cancelled_own_task(doc)
    _assert_generic_access(doc)
    if doc.assigned_to != frappe.session.user:
        frappe.throw(_("این کار به کاربر دیگری واگذار شده است؛ اجازهٔ تصمیم‌گیری ندارید."), frappe.PermissionError)


def _assert_instance_access(instance) -> None:
    _assert_generic_access(instance)
    if instance.started_by == frappe.session.user:
        return
    if frappe.db.exists(
        "ASOUD Workflow Task",
        {"workflow_instance": instance.name, "assigned_to": frappe.session.user},
    ):
        return
    # A user who already acted on this instance (completed or was assigned a task
    # that later moved on) keeps read access to its history, even after a reassign.
    if frappe.db.exists(
        "ASOUD Workflow Activity",
        {"workflow_instance": instance.name, "actor": frappe.session.user},
    ):
        return
    if {"System Manager", "Accounts Manager"}.intersection(frappe.get_roles()):
        return
    frappe.throw(_("مشاهدهٔ این نمونهٔ گردش‌کار برای شما مجاز نیست."), frappe.PermissionError)


TASK_PAGE = INSTANCE_PAGE = 200


def _workflow_history(instance_name, fields, cursor=None):
    """Apply history visibility before the bounded chronological page."""
    from asoud_erp.services.request_access_policy import FULL, NONE
    from asoud_erp.services.workflow_history_limits import HISTORY_LIMIT
    from asoud_erp.services.workflow_secretariat_members import marked_instance

    instance = frappe.get_doc("ASOUD Workflow Instance", instance_name)
    _assert_instance_access(instance)
    level = _instance_level_of(instance)
    if level == NONE:
        return []
    filters = {"workflow_instance": instance_name}
    if marked_instance(instance) or (level is not None and level != FULL):
        filters["actor"] = frappe.session.user
    if cursor:
        if not isinstance(cursor, str) or len(cursor) > 140:
            frappe.throw("نشانگر تاریخچه معتبر نیست.")
        anchor = frappe.db.get_value("ASOUD Workflow Activity", {**filters, "name": cursor},
                                     ["name", "created_on"], as_dict=True)
        if not anchor:
            frappe.throw("نشانگر تاریخچه معتبر نیست؛ صفحه را تازه کنید.")
        # Fields are fixed internal projections, never supplied by the caller.
        where = "workflow_instance=%(instance)s"
        params = {"instance": instance_name, "created": anchor.created_on, "name": anchor.name,
                  "limit": HISTORY_LIMIT}
        if "actor" in filters:
            where += " AND actor=%(actor)s"
            params["actor"] = filters["actor"]
        rows = frappe.db.sql("SELECT " + ", ".join(fields) +
            " FROM `tabASOUD Workflow Activity` WHERE " + where +
            " AND (created_on < %(created)s OR (created_on = %(created)s AND name < %(name)s))"
            " ORDER BY created_on desc, name desc LIMIT %(limit)s", params, as_dict=True)
    else:
        rows = frappe.get_all("ASOUD Workflow Activity", filters=filters, fields=fields,
            order_by="created_on desc, name desc", limit_page_length=HISTORY_LIMIT)
    return list(reversed(rows))


def _history_next_cursor(rows):
    from asoud_erp.services.workflow_history_limits import HISTORY_LIMIT

    return rows[0]["name"] if len(rows) == HISTORY_LIMIT else None


def _visible_deadline(rows, started_by):
    """Minimum open deadline visible to the initiator or task assignee."""
    user = frappe.session.user
    return min((row.due_on for row in rows if row.due_on and
                (started_by == user or row.assigned_to == user)), default=None)


def _instance_summary(instance) -> dict:
    stage = stage_for(instance, instance.current_stage) if instance.current_stage else None
    open_rows = frappe.get_all(
        "ASOUD Workflow Task",
        filters={"workflow_instance": instance.name, "status": "Open"},
        fields=["assigned_to", "due_on"],
        order_by="assigned_on asc",
        limit_page_length=0,
    )
    assignees = [row.assigned_to for row in open_rows]
    deadline = _visible_deadline(open_rows, instance.started_by)
    if instance.reference_doctype == 'ASOUD Internal Communication':
        from asoud_erp.services.directive_access import directive_for

        directive = directive_for(instance)
        if directive and directive.sender != frappe.session.user:
            assignees = [user for user in assignees if user == frappe.session.user]
            deadline = _visible_deadline(open_rows, directive.sender)
    end_outcome = _end_outcomes([instance.name]).get(instance.name)
    users = list({*assignees, instance.started_by} - {None, ""})
    people = {row.name: row.full_name for row in frappe.get_all("User", filters={"name": ["in", users]},
        fields=["name", "full_name"], limit_page_length=0)} if users else {}
    return {
        **_instance_form_types([instance]).get(instance.name, {}),
        "started_by_name": people.get(instance.started_by) or "درخواست‌کننده",
        "current_assignee_names": [people.get(user) or "مسئول اقدام" for user in dict.fromkeys(assignees)],
        "name": instance.name,
        "subject": instance.subject,
        "status": instance.status,
        "workflow_definition": instance.workflow_definition,
        "company": workflow_company(instance.name),
        "document_type": instance.reference_doctype or "",
        "current_stage": instance.current_stage or "",
        "current_stage_title": (stage.stage_title or "") if stage else "",
        "current_assignees": list(dict.fromkeys(assignees)),
        "reference_doctype": instance.reference_doctype or "",
        "reference_name": instance.reference_name or "",
        "started_by": instance.started_by,
        "started_on": instance.started_on,
        "completed_on": instance.completed_on,
        "end_outcome": end_outcome,
        "cartable_due_on": deadline,
    }


def _record_activity(doc, action: str, comment: str = "", *, reference_doctype=None, reference_name=None,
                     change_json=None):
    return frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Activity",
            "workflow_instance": doc.workflow_instance,
            "workflow_task": doc.name,
            "workflow_stage": doc.workflow_stage,
            "actor": frappe.session.user,
            "action": action,
            "comment": comment,
            "created_on": now_datetime(),
            "reference_doctype": reference_doctype,
            "reference_name": reference_name,
            "change_json": change_json,
        }
    ).insert(ignore_permissions=True)


def _record_draft_saved(doc) -> None:
    """One `Draft Saved` row per task: later saves refresh it instead of growing the timeline."""
    existing = frappe.db.get_value(
        "ASOUD Workflow Activity",
        {"workflow_task": doc.name, "action": "Draft Saved"},
        "name",
        order_by="created_on asc, name asc",
    )
    if not existing:
        _record_activity(doc, "Draft Saved", "پیش‌نویس اقدام ذخیره شد.")
        return
    frappe.db.set_value(
        "ASOUD Workflow Activity",
        existing,
        {"created_on": now_datetime(), "actor": frappe.session.user},
        update_modified=False,
    )


def _notify_user(
    user: str,
    subject: str,
    instance,
    *,
    message: str = "",
) -> None:
    """Create an in-app Frappe notification without sending external push."""
    if not user or user in {"Guest", frappe.session.user}:
        return
    from asoud_erp.services.daily_work import insert_notification

    insert_notification(
        {
            "doctype": "Notification Log",
            "subject": subject,
            "for_user": user,
            "from_user": frappe.session.user,
            "type": "Alert",
            "document_type": "ASOUD Workflow Instance",
            "document_name": instance.name,
            "email_content": message,
            "read": 0,
        }
    )


def _users_for_stage(stage, instance) -> list[str]:
    config = json.loads(stage.config_json or "{}")
    if stage.stage_type == 'User Task' and config.get('action_contract_version') == 1:
        from asoud_erp.services.workflow_user_action import users_for

        return users_for(stage, instance)
    assignment_type, values = assignment_values(config, stage.stage_type)
    if assignment_type == "Initiator":
        users = [instance.started_by]
    elif assignment_type == "Initiator Department":
        department = _initiator_employee(instance, "department")
        users = (
            frappe.get_all(
                "Employee",
                filters={"department": department, "status": "Active", "user_id": ["is", "set"]},
                pluck="user_id",
                limit_page_length=0,
            )
            if department
            else []
        )
    elif assignment_type == "Direct Manager":
        from asoud_erp.services.workflow_user_action import filter_reference_users, reporting_user

        company = workflow_company(instance.name)
        manager = _initiator_employee(instance, "reports_to") if company else None
        user = reporting_user(company, manager)
        users = filter_reference_users(instance, config, [user]) if user else []
    elif assignment_type == "Employee":
        users = frappe.get_all(
            "Employee",
            filters={"name": ["in", values], "status": "Active", "user_id": ["is", "set"]},
            pluck="user_id",
            limit_page_length=0,
        )
    elif assignment_type == "Department":
        users = frappe.get_all(
            "Employee",
            filters={"department": ["in", values], "status": "Active", "user_id": ["is", "set"]},
            pluck="user_id",
            limit_page_length=0,
        )
    else:
        users = _scoped_role_users(values, instance)
    result = list(dict.fromkeys(user for user in users if user not in {"Guest", "Administrator"}))
    if not result:
        frappe.throw(_("برای مقصد ارجاع انتخاب‌شده کاربر فعالی در دسترس نیست."))
    return result


def _initiator_employee(instance, fieldname: str):
    """A field of the initiator's active Employee record in the workflow company."""
    filters = {"user_id": instance.started_by, "status": "Active"}
    company = workflow_company(instance.name)
    if company:
        filters["company"] = company
    return frappe.db.get_value("Employee", filters, fieldname)


def _users_for_roles(roles: list[str], company: str | None = None) -> list[str]:
    """Enabled holders of the roles; with `company`, only users that company accepts.

    The Has Role read only narrows the list; `company_access` stays the authority.
    """
    if not roles:
        return []
    users = frappe.get_all(
        "Has Role",
        filters={"role": ["in", roles], "parenttype": "User"},
        pluck="parent",
        limit_page_length=0,
    )
    disabled = set(
        frappe.get_all("User", filters={"name": ["in", users], "enabled": 0}, pluck="name")
    )
    # Sorted: callers take "the first" user, and get_all order is `modified desc`.
    result = sorted(
        dict.fromkeys(
            user
            for user in users
            if user not in disabled and user not in {"Guest", "Administrator"}
        )
    )
    if company is None:
        return result
    from asoud_erp.services.request_access import company_access

    return [user for user in result if company_access(company, user)]


def _scoped_role_users(roles: list[str], instance) -> list[str]:
    """Role holders of the workflow's own company; no company means nobody."""
    company = workflow_company(instance.name)
    return _users_for_roles(roles, company) if company else []


def _task_deadlines(config: dict) -> tuple[object | None, object | None]:
    value = int(config.get("deadline_value") or 0)
    if value <= 0:
        return None, None
    unit = config.get("deadline_unit") or "Hour"
    delta = {
        "Minute": {"minutes": value},
        "Hour": {"hours": value},
        "Day": {"days": value},
    }[unit]
    due_on = add_to_date(now_datetime(), **delta)
    reminder = int(config.get("reminder_before_minutes") or 0)
    reminder_on = add_to_date(due_on, minutes=-reminder) if reminder else None
    return due_on, reminder_on


def _next_stage(instance, current_stage: str, action: str | None = None):
    source = stage_for(instance, current_stage)
    source_type = source.stage_type if source else None
    transitions = transitions_for(instance, current_stage)
    if not transitions:
        return None
    from asoud_erp.services.workflow_routes import select_route, validate_destination

    target = select_route([dict(row) for row in transitions], action, source_type)
    if not target:
        return None
    destination = stage_for(instance, target)
    if source_type == 'Approval':
        completed = [target] if action == 'Return' and frappe.db.exists('ASOUD Workflow Task', {
            'workflow_instance': instance.name, 'workflow_stage': target, 'status': 'Completed'}) else []
        try:
            validate_destination(source, destination, action,
                completed_stages=completed)
        except ValueError as error:
            frappe.throw(str(error))
    elif destination is None:
        require_stage(instance, target)

    return destination


def _latest_form_value(instance, fieldname: str, source_task=None):
    """Return the newest submitted form value available in this instance."""
    if source_task:
        response = json.loads(source_task.response_json or "{}")
        if fieldname in response:
            return response[fieldname]
    rows = frappe.get_all(
        "ASOUD Workflow Task",
        filters={"workflow_instance": instance.name, "status": "Completed"},
        fields=["response_json"],
        order_by="completed_on desc",
        limit_page_length=0,
    )
    for row in rows:
        response = json.loads(row.response_json or "{}")
        if fieldname in response:
            return response[fieldname]
    if instance.reference_doctype == "ASOUD Workflow Request" and instance.reference_name:
        data = frappe.db.get_value("ASOUD Workflow Request", instance.reference_name, "values_json")
        return json.loads(data or "{}").get(fieldname)
    if instance.reference_doctype == 'ASOUD Form Entry':
        from asoud_erp.services.workflow_step_validation import request_values_for_instance

        return request_values_for_instance(frappe, instance).get(fieldname)
    return None


def _completed_task_rows(instance, exclude_task: str | None = None) -> list[dict]:
    filters = {"workflow_instance": instance.name, "status": "Completed"}
    if exclude_task:
        filters["name"] = ["!=", exclude_task]
    rows = frappe.get_all(
        "ASOUD Workflow Task",
        filters=filters,
        fields=["name", "workflow_stage", "task_title", "response_json", "completed_on"],
        order_by="completed_on desc",
        limit_page_length=0,
    )
    result = []
    for row in rows:
        # The frozen graph first; a stage that no longer exists is skipped, not a raw error.
        stage = stage_for(instance, row.workflow_stage)
        if not stage:
            continue
        config = json.loads(stage.config_json or "{}")
        result.append(
            {
                **row,
                "stage_type": stage.stage_type,
                "has_form_fields": bool(config.get("form_fields") or config.get('result_schema')
                    or config.get('action_contract_version') == 1),
                "has_supplementary_form": bool(read_binding(config)),
                "form_fields": config.get("form_fields", []),
                "action_schema": config.get('result_schema') if config.get('action_contract_version') == 1 else None,
            }
        )
    return result


def _entry_request_values(sanitized, source_values, form_fields):
    """Complete an omitted projected source table of a Form Entry run with empty
    placeholder rows, so the client row-count check sees the row count."""
    result = dict(sanitized or {})
    for field in form_fields or []:
        source_key = field.get('rows_from_request')
        if (field.get('type') != 'Table' or not source_key or not isinstance(source_values, dict)
                or not isinstance(source_values.get(source_key), list)):
            continue
        shown = len(result.get(source_key) or [])
        missing = len(source_values[source_key]) - shown
        if missing > 0:
            result[source_key] = list(result.get(source_key) or []) + [{} for _ in range(missing)]
    return result


def _previous_task_data(instance, exclude_task: str | None = None, masked: bool = False,
                        protected: dict | None = None) -> list[dict]:
    """Completed task responses; ``masked`` hides each legacy stage's sensitive values and
    ``protected`` strips the source columns each row copied under its own table key."""
    sections = []
    for row in reversed(_completed_task_rows(instance, exclude_task)):
        response = strip_supplementary(json.loads(row.get("response_json") or "{}"))
        if not response:
            continue
        action_schema = row.get('action_schema')
        if action_schema:
            from asoud_erp.services.form_schema import fields as schema_fields
            from asoud_erp.services.workflow_submission_source import sanitized

            action_schema, response = sanitized(action_schema, response)
            fields = list(schema_fields(action_schema))
        else:
            fields = row.get('form_fields', [])
            if masked:
                from asoud_erp.services.request_serializer import masked_values

                response = masked_values(response, fields)
        if protected:
            from asoud_erp.services.workflow_submission_source import strip_protected

            response = strip_protected(response, fields, protected)
        labels = {
            field.get("key"): field.get("label") or field.get("key")
            for field in fields
            if isinstance(field, dict)
        }
        sections.append(
            {
                "task": row.get("name"),
                "title": row.get("task_title"),
                "values": [
                    {"key": key, "label": labels.get(key, key), "value": value}
                    for key, value in response.items()
                ],
            }
        )
    return sections


def _guard_auto_chain(instance) -> None:
    """Stops a cycle of automatic stages before it runs another round (see workflow_auto_chain)."""
    from asoud_erp.services.workflow_auto_chain import (
        AUTO_ACTIONS,
        AUTO_LOOP,
        AUTO_STAGE_TYPES,
        chain_limit,
        chain_too_long,
    )
    from asoud_erp.services.workflow_graph_snapshot import load

    snap = load(instance)
    if snap:
        auto_count = sum(1 for row in snap["stages"] if row["stage_type"] in AUTO_STAGE_TYPES)
    else:
        auto_count = frappe.db.count("ASOUD Workflow Stage", {
            "workflow_definition": instance.workflow_definition, "stage_type": ["in", list(AUTO_STAGE_TYPES)]})
    limit = chain_limit(auto_count)
    recent = frappe.get_all("ASOUD Workflow Activity", filters={"workflow_instance": instance.name},
        fields=["action"], order_by="creation desc, name desc", limit_page_length=limit)
    hops = 0
    for row in recent:
        if row.action not in AUTO_ACTIONS:
            break
        hops += 1
    if chain_too_long(hops, auto_count):
        frappe.log_error(title='حلقهٔ مراحل خودکار گردش کار', message=AUTO_LOOP,
                         reference_doctype='ASOUD Workflow Instance', reference_name=instance.name,
                         defer_insert=True)
        frappe.throw(AUTO_LOOP)


@letter_runtime
def _activate_stage(instance, stage, source_task=None, automatic_trigger=None) -> None:
    if getattr(instance, 'graph_snapshot_json', None) not in (None, ''):
        stage = require_stage(instance, stage.name)
    previous_stage = instance.current_stage
    if stage.stage_type == 'End':
        from asoud_erp.services.workflow_end import finish

        finish(instance, stage, previous_stage=previous_stage, source_task=source_task)
        return
    if instance.status != 'Running':
        frappe.throw('این اجرای گردش کار خاتمه یافته است و نمی‌تواند ادامه پیدا کند.')
    from asoud_erp.services.workflow_auto_chain import AUTO_STAGE_TYPES

    if stage.stage_type in AUTO_STAGE_TYPES:
        _guard_auto_chain(instance)
    instance.current_stage = stage.name
    config = json.loads(stage.config_json or "{}")
    if stage.stage_type == 'Wait' and config.get('wait_version') == 1:
        from asoud_erp.services.workflow_wait import schedule

        schedule(instance, stage, config)
        return
    if stage.stage_type == "Condition":
        if config.get('condition_version') == 2:
            from asoud_erp.services.workflow_condition import evaluate_group
            from asoud_erp.services.workflow_condition_binding import catalog, resolver, validate_bindings

            try:
                available = catalog(instance.workflow_definition, stage.name, instance=instance)
                validate_bindings(config, available)
                result = evaluate_group(config, resolver(instance, config, available))
            except ValueError as error:
                # defer_insert=True so the row survives the rollback that frappe.throw triggers.
                frappe.log_error(title='خطا در ارزیابی شرط گردش کار', message=str(error),
                                 reference_doctype='ASOUD Workflow Instance', reference_name=instance.name,
                                 defer_insert=True)
                frappe.throw(str(error))
            actual = None
        elif config.get("source_kind") == "Form":
            actual = _latest_form_value(
                instance, config.get("source_field"), source_task=source_task
            )
        else:
            actual = None
            if instance.reference_doctype and instance.reference_name:
                actual = frappe.db.get_value(
                    instance.reference_doctype, instance.reference_name, config.get("source_field")
                )
        try:
            if config.get('condition_version') != 2:
                result = evaluate_condition(
                    config.get("operator"), actual, config.get("compare_value")
                )
            rows = transitions_for(instance, stage.name)
            from asoud_erp.services.workflow_routes import select_route

            destination = select_route([dict(row) for row in rows], 'True' if result else 'False', 'Condition')
        except ValueError as error:
            frappe.throw(_(str(error)))
        instance.save(ignore_permissions=True)
        destination_title = require_stage(instance, destination).stage_title or destination
        comment = ('نتیجه: برقرار است؛ مسیر: ' if result else 'نتیجه: برقرار نیست؛ مسیر: ') + destination_title
        frappe.get_doc(
            {
                "doctype": "ASOUD Workflow Activity",
                "workflow_instance": instance.name,
                "workflow_task": source_task.name if source_task else None,
                "workflow_stage": stage.name,
                "actor": frappe.session.user,
                "action": "Condition True" if result else "Condition False",
                "comment": comment,
                "created_on": now_datetime(),
            }
        ).insert(ignore_permissions=True)
        _activate_stage(
            instance,
            stage_for(instance, destination),
            source_task=source_task,
            automatic_trigger=automatic_trigger,
        )
        return
    if stage.stage_type == "System Action":
        if config.get("schema_version") == 2:
            from asoud_erp.services.automatic_action_runtime import schedule

            schedule(instance, stage, config,
                     trigger=source_task.name if source_task else automatic_trigger or "start")
            return
        _run_system_action(instance, stage, config, source_task=source_task)
        return
    if stage.stage_type not in {"User Task", "Approval"}:
        frappe.throw(_("اجرای خودکار این مرحلهٔ گردش‌کار هنوز در دسترس نیست."))
    instance.save(ignore_permissions=True)
    previous_rows = list(reversed(_completed_task_rows(instance)))
    initial_values = {}
    if instance.reference_doctype == "ASOUD Workflow Request" and instance.reference_name:
        initial_values = json.loads(frappe.db.get_value("ASOUD Workflow Request", instance.reference_name, "values_json") or "{}")
    previous_values = {**initial_values, **merge_completed_responses(previous_rows)}
    form_keys = {
        field.get("key")
        for field in config.get("form_fields", [])
        if isinstance(field, dict)
    }
    draft_values = {key: value for key, value in previous_values.items() if key in form_keys}
    if config.get('action_contract_version') == 1:
        # A returned user action reopens with the previous answer of this stage as its draft.
        draft = carried_draft(list(reversed(previous_rows)), stage.name, config.get('result_schema'))
    else:
        draft = draft_values if config.get("form_fields") else {}
    draft_json = json.dumps(draft, ensure_ascii=False)
    due_on, reminder_on = _task_deadlines(config)
    users = _users_for_stage(stage, instance)
    from asoud_erp.services.secretariat_workflow_guard import KEY as secretariat_link_key

    secretariat_stage = secretariat_link_key in config
    if stage.stage_type == "Approval":
        from asoud_erp.services.workflow_task_assignment import approval_assignees

        try:
            users = approval_assignees(
                users, instance.started_by,
                lambda: _scoped_role_users(config.get("escalation_roles") or [], instance))
        except ValueError as error:
            frappe.throw(str(error))
    for user in users:
        task = frappe.get_doc(
            {
                "doctype": "ASOUD Workflow Task",
                "workflow_instance": instance.name,
                "workflow_stage": stage.name,
                "task_title": stage.stage_title,
                "assigned_to": user,
                "status": "Open",
                "action": 'Awaiting Claim' if config.get('action_contract_version') == 1 and
                    (secretariat_stage or config.get('assignment_rule', {}).get('delivery') == 'Shared') else None,
                "assigned_on": now_datetime(),
                "due_on": due_on,
                "reminder_on": reminder_on,
                "draft_json": draft_json,
            }
        ).insert(ignore_permissions=True)
        if config.get('action_contract_version') == 1:
            _record_activity(task, 'Assigned', 'ارجاع اقدام به مسئول مجاز ثبت شد.',
                reference_doctype='User', reference_name=user)
        if not secretariat_stage:
            _notify_user(
                user,
                _("New workflow task: {0}").format(stage.stage_title),
                instance,
                message=instance.subject,
            )


def _action_context(instance) -> dict:
    """Values a system action can read: request, people, company and system."""
    request = None
    values = {}
    if instance.reference_doctype == 'ASOUD Form Entry':
        from asoud_erp.services.workflow_submission_source import task_snapshot

        values = task_snapshot(instance)['values']
    if instance.reference_doctype == "ASOUD Workflow Request" and instance.reference_name:
        request = frappe.db.get_value(
            "ASOUD Workflow Request",
            instance.reference_name,
            ["name", "department", "values_json", "creation"],
            as_dict=True,
        )
        values = json.loads(request.values_json or "{}") if request else {}
    rows = _completed_task_rows(instance)
    values.update(merge_completed_responses(list(reversed(rows))))
    # Notifications and documents are read by people who may not see the request: confidential values are masked.
    from asoud_erp.api.v1.workflow_request import request_fields
    from asoud_erp.services.request_serializer import mask_sensitive_values, schema_fields

    fields = (request_fields(request.name) if request else []) + [
        field for row in rows for field in row["form_fields"] if isinstance(field, dict)]
    fields.extend(field for row in rows for field in schema_fields(row.get('action_schema') or {}))
    values = mask_sensitive_values(values, fields, False)
    employee = frappe.db.get_value(
        "Employee", {"user_id": instance.started_by}, ["employee_name", "department"], as_dict=True
    ) or {}
    company = workflow_company(instance.name) or ""
    number = request.name if request else instance.name
    initiator_name = employee.get("employee_name") or get_fullname(instance.started_by)
    return {
        "request": {
            **values,
            "request_number": number,
            "subject": instance.subject,
            "requested_on": str(getdate(request.creation if request else instance.started_on)),
            "requester": initiator_name,
            "requester_department": (request and request.department) or employee.get("department") or "",
            "description": values.get("description") or "",
        },
        "user": {
            "initiator": instance.started_by,
            "initiator_name": initiator_name,
            "initiator_department": employee.get("department") or "",
            "actor": frappe.session.user,
        },
        "organization": {
            "company": company,
            "default_currency": frappe.get_cached_value("Company", company, "default_currency") if company else "",
            "cost_center": frappe.get_cached_value("Company", company, "cost_center") if company else "",
        },
        "system": {
            "today": nowdate(),
            "now": str(now_datetime()),
            "request_number": number,
            "instance": instance.name,
        },
    }


def _execute_system_action(instance, stage, config: dict) -> tuple[str, str | None, str | None]:
    """Runs the configured action; returns (comment, created doctype, created name)."""
    action = config.get("action_type")
    context = _action_context(instance)
    if action == "Send Notification":
        users = _scoped_role_users(config.get("target_roles") or [], instance)
        if config.get("notify_initiator"):
            users.append(instance.started_by)
        message = render_placeholders(config.get("message") or "", context)
        for user in dict.fromkeys(users):
            _notify_user(user, stage.stage_title, instance, message=message)
        return message, None, None
    if action == "Change Status":
        if instance.reference_doctype != "ASOUD Workflow Request" or not instance.reference_name:
            raise ValueError("Only workflow requests have a display status")
        frappe.db.set_value(
            "ASOUD Workflow Request", instance.reference_name, "display_status", config["request_status"]
        )
        return config["request_status"], None, None
    if action == "Create Document":
        doc = document_templates.create_document(
            config["document_template"],
            context,
            context["organization"]["company"],
            transfer_values=config.get("transfer_values", True),
            remark=config.get("document_remark") or "",
        )
        return f"{doc.doctype} {doc.name}", doc.doctype, doc.name
    raise ValueError("This automatic action is not supported")


def _system_route(instance, stage_name: str, outcome: str):
    """The route for Success/Error; an unlabeled route counts as Success."""
    from asoud_erp.services.workflow_routes import select_route, validate_destination

    target = select_route([dict(row) for row in transitions_for(instance, stage_name)], outcome, 'System Action')
    if not target:
        return None
    destination = require_stage(instance, target)
    source = require_stage(instance, stage_name)
    try:
        validate_destination(source, destination, outcome)
    except ValueError as error:
        frappe.throw(str(error))
    return destination


def _run_system_action(instance, stage, config: dict, source_task=None) -> None:
    """Runs a System Action stage and follows its Success or Error route.

    A failed action is rolled back to a savepoint; without an Error route the
    instance stops as Failed and System Managers are notified.
    """
    instance.save(ignore_permissions=True)
    frappe.db.savepoint("asoud_system_action")
    try:
        conf = getattr(frappe, "conf", None) or {}
        if conf.get("asoud_workflow_service_user"):
            from asoud_erp.services.automatic_action_metadata import identity

            company = frappe.db.get_value("ASOUD Workflow Definition", instance.workflow_definition, "company")
            with identity(company):
                comment, doctype, name = _execute_system_action(instance, stage, config)
        else:
            comment, doctype, name = _execute_system_action(instance, stage, config)
        outcome = "Success"
    except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError, ValueError) as error:
        frappe.db.rollback(save_point="asoud_system_action")
        frappe.clear_messages()
        comment, doctype, name = str(error) or error.__class__.__name__, None, None
        outcome = "Error"
    frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Activity",
            "workflow_instance": instance.name,
            "workflow_task": source_task.name if source_task else None,
            "workflow_stage": stage.name,
            "actor": frappe.session.user,
            "action": "System Action Succeeded" if outcome == "Success" else "System Action Failed",
            "comment": comment[:1000],
            "created_on": now_datetime(),
            "reference_doctype": doctype,
            "reference_name": name,
        }
    ).insert(ignore_permissions=True)
    target = _system_route(instance, stage.name, outcome)
    if target:
        _activate_stage(instance, target, source_task=source_task)
        return
    if outcome == "Success":
        frappe.throw(_("گردش‌کار مرحلهٔ بعدی ندارد."))
    instance.status = "Failed"
    instance.completed_on = now_datetime()
    instance.save(ignore_permissions=True)
    for user in _scoped_role_users(["System Manager"], instance):
        _notify_user(
            user,
            _("Workflow automatic action failed: {0}").format(stage.stage_title),
            instance,
            message=comment,
        )


def _start_receipt_name(definition: str, request_id: str) -> str:
    return hashlib.sha256(f"{frappe.session.user}|{definition}|{request_id}".encode()).hexdigest()[:40]


def _assert_start_receipt(raw, fingerprint):
    try:
        data = json.loads(raw or '{}')
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict) or data.get('fingerprint') != fingerprint:
        frappe.throw('این شناسهٔ شروع قبلاً ثبت شده و محتوای آن با درخواست فعلی قابل تطبیق نیست؛ وضعیت اجرای قبلی را بررسی کنید.')
    return data


def _validate_request_id(request_id: str | None) -> None:
    try:
        validate_request_id(request_id)
    except ValueError as error:
        frappe.throw(str(error))


@frappe.whitelist(methods=["POST"])
@letter_runtime
def start_workflow_instance(
    definition: str,
    subject: str,
    reference_doctype: str | None = None,
    reference_name: str | None = None,
    reason: str = '',
    restart: int | str = 0,
    request_id: str | None = None,
) -> dict:
    _validate_request_id(request_id)
    if not isinstance(reason, str):
        frappe.throw('توضیح شروع گردش کار معتبر نیست.')
    if (not isinstance(definition, str) or not definition or len(definition) > 140
            or not isinstance(subject, str) or len(subject.strip()) < 3 or len(subject) > 140):
        frappe.throw('گردش‌کار و عنوان اجرا معتبر نیست؛ عنوان باید بین ۳ تا ۱۴۰ نویسه باشد.')
    if any(value is not None and (not isinstance(value, str) or not value or len(value) > 140)
           for value in (reference_doctype, reference_name)):
        frappe.throw('نوع یا شناسهٔ رکورد شروع معتبر نیست.')
    workflow = frappe.get_doc("ASOUD Workflow Definition", definition)
    if workflow.get('source_form') and reference_doctype != 'ASOUD Form Entry':
        frappe.throw('این گردش‌کار فقط با ارسال فرم اصلی متصل به آن شروع می‌شود.')
    from asoud_erp.services.request_access import require_company

    selected_company = workflow.company
    require_company(selected_company)
    start_row = frappe.db.get_value('ASOUD Workflow Stage',
        {'workflow_definition': definition, 'stage_type': 'Start'}, ['name', 'config_json'], as_dict=True)
    start_config = json.loads(start_row.config_json or '{}') if start_row else {}
    configured_start = start_config.get('start_settings_version') == 1
    roles = set(frappe.get_roles())
    manager_restart = bool(roles.intersection({'System Manager', 'Accounts Manager'}) and workflow.has_permission('write'))
    if str(restart) not in {'0', '1', 'False', 'True'}:
        frappe.throw('درخواست شروع مجدد معتبر نیست.')
    restarting = str(restart) in {'1', 'True'}
    if restarting and not configured_start:
        frappe.throw('برای شروع مجدد، مدیر باید ابتدا تنظیمات شروع این گردش‌کار را تکمیل کند.')
    manual_start = configured_start and start_config.get('trigger_type') == 'Manual'
    if not manual_start and reference_doctype != 'ASOUD Form Entry':
        require_roles(("System Manager", "HR Manager", "HR User", "Accounts Manager",
            "Accounts User", "Purchase Manager", "Purchase User", "Employee"))
    if configured_start:
        if manual_start and reference_doctype == 'ASOUD Form Entry':
            frappe.throw('این گردش‌کار با اقدام دستی شروع می‌شود، نه با ارسال فرم.')
        if not manual_start and reference_doctype != 'ASOUD Form Entry':
            frappe.throw('این گردش‌کار فقط با ارسال درخواست یا سند متصل شروع می‌شود.')
        if manual_start and not roles.intersection(start_config.get('initiator_roles', [])) and not (
                restarting and manager_restart and start_config.get('allow_manager_restart')):
            frappe.throw('نقش شما اجازهٔ شروع دستی این گردش‌کار را ندارد.', frappe.PermissionError)
        if bool(reference_name) != bool(reference_doctype):
            frappe.throw('نوع و شناسهٔ رکورد شروع باید با هم مشخص شوند.')
    requester_only = bool({"Employee", "HR User"}.intersection(frappe.get_roles())) and not {
        "System Manager", "HR Manager", "Accounts Manager", "Accounts User", "Purchase Manager", "Purchase User",
    }.intersection(frappe.get_roles())
    submitted_entry = None
    if reference_doctype == 'ASOUD Form Entry':
        from asoud_erp.services.workflow_submission_source import assert_reference

        submitted_entry = assert_reference(workflow, reference_name, restarting=restarting)
        subject = submitted_entry.subject
    if requester_only and not submitted_entry and not manual_start:
        if reference_doctype != "ASOUD Workflow Request" or not reference_name:
            frappe.throw(_("کارمندان باید گردش‌کار را از طریق درخواست خودشان شروع کنند."), frappe.PermissionError)
    if workflow.status != "Active" or workflow.readiness_status != "Ready":
        frappe.throw(_("فقط گردش‌کار فعال قابل شروع است."))
    if len((subject or "").strip()) < 3:
        frappe.throw(_("عنوان باید ۳ تا ۱۴۰ نویسه باشد."))
    if reference_name:
        if not submitted_entry and reference_doctype != workflow.target_doctype:
            frappe.throw(_("نوع سند مرجع با گردش‌کار هم‌خوانی ندارد."))
        if not frappe.db.exists(reference_doctype, reference_name):
            frappe.throw(_("سند مرجع وجود ندارد."))
        if reference_doctype == "ASOUD Workflow Request":
            from asoud_erp.services.request_access import request_permission

            reference = frappe.get_doc(reference_doctype, reference_name)
            readable = request_permission(reference)
            if readable is None:
                # A hook returning None delegates to native DocType permissions;
                # it is not a denial and must never become a privileged fallback.
                readable = reference.has_permission('read')
        elif submitted_entry:
            readable = True  # Explicit owner/form/company/route checks above.
        else:
            readable = frappe.has_permission(reference_doctype, "read", reference_name)
        if not readable:
            frappe.throw(_("استفاده از سند مرجع برای شما مجاز نیست."), frappe.PermissionError)
        if frappe.get_meta(reference_doctype).has_field("company"):
            reference_company = frappe.db.get_value(reference_doctype, reference_name, "company")
            if reference_company and reference_company != workflow.company:
                frappe.throw(_("سند مرجع باید به دفتر همین گردش‌کار تعلق داشته باشد."), frappe.PermissionError)

    workflow = frappe.get_doc("ASOUD Workflow Definition", definition, for_update=True)
    require_company(workflow.company)
    if workflow.company != selected_company:
        frappe.throw("دفتر گردش‌کار تغییر کرده است؛ فهرست را تازه‌سازی کنید.", frappe.TimestampMismatchError)
    if workflow.status != "Active" or workflow.readiness_status != "Ready":
        frappe.throw(_("فقط گردش‌کار فعال قابل شروع است."))
    # An Active design can be corrupted after activation; never start an invalid
    # graph (PA-015). Checked under the definition lock so a concurrent design
    # change cannot slip between the check and the instance insert.
    from asoud_erp.api.v1.workflow import assert_design_valid

    assert_design_valid(definition)

    from asoud_erp.services.workflow_task_completion import payload_fingerprint

    fingerprint = payload_fingerprint([definition, subject.strip(), reference_doctype,
        reference_name, reason.strip(), restarting])
    receipt_name = _start_receipt_name(definition, request_id) if request_id else None
    if request_id:
        # Locking reads: this transaction's snapshot predates a start committed while it waited for the lock.
        receipt = frappe.db.get_value('ASOUD Workflow Activity', receipt_name, ['workflow_instance', 'change_json'], as_dict=True, for_update=True)
        started = receipt.workflow_instance if receipt else None
        if started:
            data = _assert_start_receipt(receipt.change_json, fingerprint)
            if isinstance(data.get("result"), dict):
                return success(data["result"])
            status = frappe.db.get_value('ASOUD Workflow Instance', started, 'status', for_update=True)
            return success({"name": started, "status": status})
        # Receipts written before they had a derived name.
        activity_rows = frappe.db.sql("""
            SELECT a.workflow_instance, i.status, a.change_json
            FROM `tabASOUD Workflow Activity` a
            JOIN `tabASOUD Workflow Instance` i ON i.name = a.workflow_instance
            WHERE a.action = 'Workflow Started'
              AND a.actor = %(actor)s
              AND i.workflow_definition = %(definition)s
        """, {
            "actor": frappe.session.user,
            "definition": definition,
        }, as_dict=True)
        for row in activity_rows:
            try:
                cjson = json.loads(row.change_json or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(cjson, dict) and cjson.get("request_id") == request_id:
                _assert_start_receipt(row.change_json, fingerprint)
                return success({"name": row.workflow_instance, "status": row.status})

    if configured_start:
        if reference_doctype == 'ASOUD Workflow Request' and reference_name:
            request = frappe.get_doc(reference_doctype, reference_name, for_update=True)
            if request.workflow_definition != definition or (requester_only and request.owner != frappe.session.user):
                frappe.throw('درخواست اصلی با این گردش‌کار یا حساب شما سازگار نیست.', frappe.PermissionError)
    if not configured_start and reference_doctype == "ASOUD Workflow Request" and reference_name:
        request = frappe.get_doc(reference_doctype, reference_name, for_update=True)
        if requester_only and request.owner != frappe.session.user:
            frappe.throw(_("شروع گردش کار فقط برای درخواست خودتان مجاز است."), frappe.PermissionError)
        if request.workflow_definition != definition:
            frappe.throw(_("گردش‌کار درخواست هم‌خوانی ندارد."))

    if configured_start:
        lookup = {
            'workflow_definition': definition, 'reference_doctype': reference_doctype,
            'reference_name': reference_name}
        existing = (frappe.db.get_value('ASOUD Workflow Instance', {**lookup, 'status': 'Running'},
            ['name', 'status'], as_dict=True, order_by='creation desc') or
            frappe.db.get_value('ASOUD Workflow Instance', lookup, ['name', 'status'], as_dict=True,
                order_by='creation desc')) if reference_name else None
        from asoud_erp.services.workflow_start_policy import start_decision

        try:
            decision = start_decision(start_config, existing.status if existing else None,
                restarting, manager_restart, reason)
        except ValueError as error:
            frappe.throw(str(error))
        if decision == 'reuse':
            return success(dict(existing))
    elif submitted_entry:
        existing = frappe.db.get_value('ASOUD Workflow Instance', {
            'reference_doctype': 'ASOUD Form Entry', 'reference_name': reference_name},
            ['name', 'status'], as_dict=True)
        if existing:
            return success(dict(existing))
    if not configured_start and reference_doctype == "ASOUD Workflow Request" and reference_name:
        existing = frappe.db.get_value("ASOUD Workflow Instance", {
            "reference_doctype": reference_doctype, "reference_name": reference_name},
            ["name", "status"], as_dict=True)
        if existing:
            return success(dict(existing))
    start = frappe.db.get_value(
        "ASOUD Workflow Stage",
        {"workflow_definition": definition, "stage_type": "Start"},
        "name",
    )
    if not start:
        frappe.throw(_("مرحلهٔ شروع گردش‌کار وجود ندارد."))
    instance = frappe.get_doc(
        {
            "doctype": "ASOUD Workflow Instance",
            "workflow_definition": definition,
            "subject": (subject or "").strip(),
            "reference_doctype": reference_doctype,
            "reference_name": reference_name,
            "status": "Running",
            "started_by": frappe.session.user,
            "started_on": now_datetime(),
        }
    ).insert(ignore_permissions=True)
    # Freeze the stage graph now so later designer edits cannot change this run.
    # Guarded on the column so a pre-migrate site still starts (and reads live rows).
    if graph_ready():
        instance.graph_snapshot_json = capture_graph(definition)
        instance.save(ignore_permissions=True)
    # The 'Workflow Started' activity is the idempotency receipt for `request_id`: configured
    # starts always write it (start auditing), non-configured starts write it only when a
    # `request_id` is supplied so the duplicate-start lookup above can find it.
    if should_record_start_activity(configured_start, request_id):
        reference_modified = (frappe.db.get_value(reference_doctype, reference_name, 'modified')
                              if reference_name else None)
        change_data = start_change_data(start_config.get('trigger_type', 'Manual'),
            existing.name if restarting and existing else None, request_id, reference_modified)
        change_data['fingerprint'] = fingerprint
        frappe.get_doc({'doctype': 'ASOUD Workflow Activity', 'workflow_instance': instance.name,
            'workflow_stage': start, 'actor': frappe.session.user, 'action': 'Workflow Started',
            'comment': reason.strip(), 'created_on': instance.started_on,
            'change_json': json.dumps(change_data, ensure_ascii=False),
            'reference_doctype': reference_doctype, 'reference_name': reference_name}).insert(
                ignore_permissions=True, set_name=receipt_name)
    stage = _next_stage(instance, start)
    if not stage:
        frappe.throw(_("گردش‌کار مرحلهٔ قابل‌اجرا ندارد."))
    instance.current_stage = start
    _activate_stage(instance, stage)
    result = {"name": instance.name, "status": instance.status}
    if receipt_name:
        change_data["result"] = result
        frappe.db.set_value("ASOUD Workflow Activity", receipt_name, "change_json",
                            json.dumps(change_data, ensure_ascii=False), update_modified=False)
    return success(result)


def _is_paged(paged) -> bool:
    return str(paged).lower() in ('1', 'true')


def _require_signed_in() -> None:
    """The cartable lists are per-user; a guest (no signed-in account) gets nothing.

    The SQL already scopes rows to the session user, but the guard makes the
    requirement explicit at the controller entry, per the layering rules.
    """
    if frappe.session.user in ("Guest", None, ""):
        frappe.throw(_("برای مشاهدهٔ کارتابل باید وارد حساب شوید."), frappe.PermissionError)


def _instance_form_types(instances):
    """Batch published form metadata for already-authorized workflow references."""
    direct = {row.reference_name: row.name for row in instances
              if row.reference_doctype == "ASOUD Form Entry" and row.reference_name}
    requests = {row.reference_name: row.name for row in instances
                if row.reference_doctype == "ASOUD Workflow Request" and row.reference_name}
    fields = ["name", "form", "revision", "reference_name"]
    entries = frappe.get_all("ASOUD Form Entry", filters={"name": ["in", list(direct)]},
                             fields=fields, limit_page_length=0) if direct else []
    if requests:
        entries += frappe.get_all("ASOUD Form Entry", filters={
            "reference_doctype": "ASOUD Workflow Request", "reference_name": ["in", list(requests)]},
            fields=fields, order_by="creation asc, name asc", limit_page_length=0)
    revisions = {row.name: json.loads(row.schema_json or "{}") for row in frappe.get_all(
        "ASOUD Form Revision", filters={"name": ["in", list({row.revision for row in entries if row.revision})]},
        fields=["name", "schema_json"], limit_page_length=0)} if entries else {}
    result = {}
    for entry in entries:
        instance = direct.get(entry.name) or requests.get(entry.reference_name)
        schema = revisions.get(entry.revision, {})
        if instance and entry.form and schema.get("title"):
            result[instance] = {"document_type_key": "form:" + entry.form,
                                "document_type_label": schema["title"], "module": schema.get("module", "")}
    return result


def _document_catalog(names):
    if not names:
        return []
    instances = frappe.get_all("ASOUD Workflow Instance", filters={"name": ["in", names]},
        fields=["name", "reference_doctype", "reference_name"], limit_page_length=0)
    forms = _instance_form_types(instances)
    catalog = {row["document_type_key"]: {"key": row["document_type_key"],
        "label": row["document_type_label"], "module": row["module"]} for row in forms.values()}
    return sorted(catalog.values(), key=lambda row: (row["label"], row["key"]))


def _form_instance_filter():
    return "((reference_doctype='ASOUD Form Entry' AND reference_name IN (SELECT name FROM `tabASOUD Form Entry` WHERE form=%(form)s)) OR (reference_doctype='ASOUD Workflow Request' AND reference_name IN (SELECT reference_name FROM `tabASOUD Form Entry` WHERE reference_doctype='ASOUD Workflow Request' AND form=%(form)s)))"


def _instance_summaries(names) -> list[dict]:
    """`_instance_summary` for many instances with four queries instead of three per row."""
    if not names:
        return []
    instances = {row.name: row for row in frappe.get_all(
        "ASOUD Workflow Instance", filters={"name": ["in", names]},
        fields=["name", "subject", "status", "workflow_definition", "current_stage",
                "reference_doctype", "reference_name", "started_by", "started_on", "completed_on",
                "graph_snapshot_json"],
        limit_page_length=0)}
    stages = {row.name: row.stage_title for row in frappe.get_all(
        "ASOUD Workflow Stage",
        filters={"name": ["in", [row.current_stage for row in instances.values()
                                  if row.current_stage and not row.graph_snapshot_json] or [""]]},
        fields=["name", "stage_title"], limit_page_length=0)}
    assignees: dict[str, list] = {}
    deadlines: dict[str, list] = {}
    request_names = {row.reference_name for row in instances.values()
                     if row.reference_doctype == "ASOUD Workflow Request" and row.reference_name}
    priorities = {row.name: row.priority for row in frappe.get_all(
        "ASOUD Workflow Request", filters={"name": ["in", list(request_names)]},
        fields=["name", "priority"], limit_page_length=0)} if request_names else {}
    definitions = {row.workflow_definition for row in instances.values()}
    offices = {row.name: row.company for row in frappe.get_all(
        "ASOUD Workflow Definition", filters={"name": ["in", list(definitions)]},
        fields=["name", "company"], limit_page_length=0)}
    for row in frappe.get_all(
        "ASOUD Workflow Task", filters={"workflow_instance": ["in", names], "status": "Open"},
        fields=["workflow_instance", "assigned_to", "due_on"], order_by="assigned_on asc", limit_page_length=0,
    ):
        assignees.setdefault(row.workflow_instance, []).append(row.assigned_to)
        deadlines.setdefault(row.workflow_instance, []).append(row)
    directive_refs = {row.reference_name: row.name for row in instances.values()
                      if row.reference_doctype == 'ASOUD Internal Communication' and row.reference_name}
    if directive_refs:
        for row in frappe.get_all('ASOUD Internal Communication', filters={
                'name': ['in', list(directive_refs)], 'communication_type': 'Directive'},
                fields=['name', 'sender'], limit_page_length=0):
            if row.sender != frappe.session.user:
                instance_id = directive_refs[row.name]
                assignees[instance_id] = [user for user in assignees.get(instance_id, []) if user == frappe.session.user]
                deadlines[instance_id] = [task for task in deadlines.get(instance_id, [])
                                          if task.assigned_to == frappe.session.user]
    end_outcomes = _end_outcomes(names)
    form_types = _instance_form_types(list(instances.values()))
    users = set().union(*[set(values) for values in assignees.values()]) if assignees else set()
    users.update(row.started_by for row in instances.values() if row.started_by)
    people = {row.name: row.full_name for row in frappe.get_all("User", filters={"name": ["in", list(users)]},
        fields=["name", "full_name"], limit_page_length=0)} if users else {}
    summaries = []
    for name in names:
        row = instances[name]
        stage_title = stages.get(row.current_stage)
        if row.current_stage and row.graph_snapshot_json:
            stage = stage_for(row, row.current_stage)
            stage_title = stage.stage_title if stage else None
        summaries.append({
            **form_types.get(name, {}),
            "started_by_name": people.get(row.started_by) or "درخواست‌کننده",
            "current_assignee_names": [people.get(user) or "مسئول اقدام" for user in dict.fromkeys(assignees.get(name, []))],
            "name": row.name,
            "subject": row.subject,
            "status": row.status,
            "workflow_definition": row.workflow_definition,
            "company": offices.get(row.workflow_definition),
            "document_type": row.reference_doctype or "",
            "priority": (priorities.get(row.reference_name) or "Normal"
                         if row.reference_doctype == "ASOUD Workflow Request" else "Normal"),
            "current_stage": row.current_stage or "",
            "current_stage_title": stage_title or "",
            "current_assignees": list(dict.fromkeys(assignees.get(name, []))),
            "reference_doctype": row.reference_doctype or "",
            "reference_name": row.reference_name or "",
            "started_by": row.started_by,
            "started_on": row.started_on,
            "completed_on": row.completed_on,
            "end_outcome": end_outcomes.get(name),
            "cartable_due_on": _visible_deadline(deadlines.get(name, []), row.started_by),
        })
    return summaries


def _mark_followups(items: list) -> None:
    """Adds ``followup`` (the kind, or None) to each task row; only candidate drafts are read."""
    from asoud_erp.services.hr_review_task import hr_review_of
    from asoud_erp.services.request_followup import followup_of

    candidates = [row["name"] for row in items if row.pop("is_followup", 0)]
    kinds = {}
    if candidates:
        for row in frappe.get_all("ASOUD Workflow Task", filters={"name": ["in", candidates]},
                                  fields=["name", "draft_json"], limit_page_length=0):
            marker = followup_of(row.draft_json) or hr_review_of(row.draft_json)
            kinds[row.name] = marker["kind"] if marker else None
    for row in items:
        row["followup"] = kinds.get(row["name"])


def _workflow_query(query):
    if query is None:
        return ''
    if not isinstance(query, str) or len(query) > 200:
        frappe.throw('عبارت جست‌وجو باید متن و حداکثر ۲۰۰ نویسه باشد.')
    from asoud_erp.api.v1.workflow_request import _workspace_search

    return _workspace_search(query).strip()


def _normalized_search_sql(expression):
    pairs = [("ي", "ی"), ("ى", "ی"), ("ك", "ک"), ("\u200c", " "), ("ـ", "")]
    pairs += list(zip("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    for old, new in pairs:
        expression = f"REPLACE({expression}, '{old}', '{new}')"
    return f"LOWER({expression})"


def _cartable_filters(filters, params, *, task=False):
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except ValueError:
            frappe.throw("فیلترهای کارتابل معتبر نیست.")
    filters = filters or {}
    if not isinstance(filters, dict) or set(filters) - {"priority", "date_from", "date_to", "due_from", "due_to", "status", "module"}:
        frappe.throw("فیلترهای کارتابل معتبر نیست.")
    if filters.get("module") and (not isinstance(filters["module"], str) or len(filters["module"]) > 140):
        frappe.throw("ماژول فیلتر معتبر نیست.")
    clauses = []
    for lower, upper in (("date_from", "date_to"), ("due_from", "due_to")):
        for key in (lower, upper):
            value = filters.get(key)
            if value:
                if not isinstance(value, str) or len(value) != 10:
                    frappe.throw("تاریخ فیلتر معتبر نیست.")
                try:
                    params[key] = getdate(value)
                except (ValueError, TypeError):
                    frappe.throw("تاریخ فیلتر معتبر نیست.")
                column = (_CARTABLE_TASK_DATE if task else "started_on") if key.startswith("date") else (
                    _CARTABLE_TASK_DUE if task else _CARTABLE_INSTANCE_DUE)
                clauses.append(f"DATE({column}) {'>=' if key == lower else '<='} %({key})s")
        if lower in params and upper in params and params[lower] > params[upper]:
            frappe.throw("شروع بازه نمی‌تواند پس از پایان آن باشد.")
    if filters.get("priority"):
        priorities = {"Low": 1, "Normal": 2, "High": 3, "Urgent": 4}
        if filters["priority"] not in priorities:
            frappe.throw("اولویت فیلتر معتبر نیست.")
        params["priority_filter"] = priorities[filters["priority"]]
        if task:
            clauses.append("workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE " + _request_priority("`tabASOUD Workflow Instance`") + "=%(priority_filter)s)")
        else:
            clauses.append(_request_priority("`tabASOUD Workflow Instance`") + "=%(priority_filter)s")
    if filters.get("status"):
        if filters["status"] not in {"Running", "Completed", "Rejected", "Cancelled", "Failed"}:
            frappe.throw("وضعیت فیلتر معتبر نیست.")
        params["instance_status"] = filters["status"]
        clauses.append("workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE status=%(instance_status)s)"
                       if task else "status=%(instance_status)s")
    return " AND " + " AND ".join(clauses) if clauses else ""


def _cartable_module_rows(rows, filters):
    filters = json.loads(filters) if isinstance(filters, str) else filters or {}
    if not filters.get("module"):
        return rows
    instances = frappe.get_all("ASOUD Workflow Instance",
        filters={"name": ["in", list({r.workflow_instance for r in rows if r.workflow_instance}) or [""]]},
        fields=["name", "reference_doctype", "reference_name"], limit_page_length=0)
    metadata = _instance_form_types(instances)
    return [row for row in rows if metadata.get(row.workflow_instance, {}).get("module") == filters["module"]]


def _cartable_start(rows, start, cursor):
    if cursor is None:
        return start
    anchor = _cartable_anchor(cursor)
    for index, row in enumerate(rows):
        if row.name == anchor:
            return index + 1
    frappe.throw("مرجع صفحه تغییر کرده یا دسترسی آن لغو شده است؛ فهرست را تازه کنید.")


def _cartable_anchor(cursor):
    if not isinstance(cursor, str) or not cursor.startswith("after:") or not 6 < len(cursor) <= 146:
        frappe.throw("نشانگر صفحه معتبر نیست.")
    return cursor[6:]


def _cartable_window(select, order, params, cursor, size, authorize):
    """Bound Python authorization work to candidate chunks, not the full catalog.

    Rank the anchor in the filtered SQL ordering; recheck current authorization
    on the anchor and every returned candidate. A short page is only the end
    after all remaining SQL candidates have been checked.
    """
    offset = 0
    if cursor is not None:
        anchor = _cartable_anchor(cursor)
        # The internal select has a single leading SELECT and FROM; its fields
        # are simple names, not user-provided SQL.
        ranked = select.replace(" FROM ", f", ROW_NUMBER() OVER (ORDER BY {order}) AS cartable_row FROM ", 1)
        rows = frappe.db.sql("SELECT * FROM (" + ranked + ") ranked WHERE name=%(anchor)s",
            {**params, "anchor": anchor}, as_dict=True)
        if not rows or not authorize(rows):
            frappe.throw("مرجع صفحه تغییر کرده یا دسترسی آن لغو شده است؛ فهرست را تازه کنید.")
        offset = int(rows[0].cartable_row)
    chunk = max(size * 2, 100)
    visible = []
    while len(visible) <= size:
        rows = frappe.db.sql(select + " ORDER BY " + order + " LIMIT %(window_size)s OFFSET %(window_start)s",
            {**params, "window_size": chunk, "window_start": offset}, as_dict=True)
        visible.extend(authorize(rows))
        offset += len(rows)
        if len(rows) < chunk:
            break
    page = visible[:size]
    return page, "after:" + page[-1].name if len(visible) > size else None


def _cartable_view(view):
    value = view or "all"
    if value not in {"all", "active", "archive", "mine", "others", "done", "drafts", "referrals", "overdue"}:
        frappe.throw("فیلتر کارتابل معتبر نیست.")
    return value


def _instance_view_clause(view, params):
    """Existing lifecycle/activities define cartable views; no extra status store."""
    view = _cartable_view(view)
    own_open = ("SELECT workflow_instance FROM `tabASOUD Workflow Task` "
                "WHERE assigned_to=%(user)s AND status='Open' AND COALESCE(workflow_instance,'')!=''")
    active = "(status='Running' OR (status='Completed' AND name IN (" + own_open + " AND draft_json LIKE '{\"followup\":%%')))"
    if view == "archive":
        return "status IN ('Completed','Rejected','Cancelled','Failed')"
    if view == "active":
        return active
    if view == "others":
        return "status='Running' AND name NOT IN (" + own_open + ")"
    if view in {"mine", "overdue", "drafts"}:
        extra = ""
        if view == "overdue":
            params['now'] = now_datetime()
            extra = " AND due_on < %(now)s"
        if view == "drafts":
            extra = " AND name IN (SELECT workflow_task FROM `tabASOUD Workflow Activity` WHERE action='Draft Saved' AND actor=%(user)s)"
        return active + " AND name IN (" + own_open + extra + ")"
    if view == "referrals":
        return "name IN (SELECT workflow_instance FROM `tabASOUD Workflow Activity` WHERE actor=%(user)s AND action='Reassigned')"
    if view == "done":
        return "name IN (SELECT workflow_instance FROM `tabASOUD Workflow Task` WHERE assigned_to=%(user)s AND status IN ('Completed','Rejected'))"
    return "1=1"


def _request_priority(instance_table):
    return ("COALESCE((SELECT FIELD(r.priority, 'Low', 'Normal', 'High', 'Urgent') "
            "FROM `tabASOUD Workflow Request` r WHERE r.name=" + instance_table
            + ".reference_name AND " + instance_table
            + ".reference_doctype='ASOUD Workflow Request'), 2)")


_CARTABLE_NOT_DIRECTIVE_TASK = (
    " AND NOT EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` di "
    "JOIN `tabASOUD Internal Communication` dc ON dc.name=di.reference_name "
    "WHERE di.name=`tabASOUD Workflow Task`.workflow_instance "
    "AND di.reference_doctype='ASOUD Internal Communication' AND dc.communication_type='Directive')"
)
_CARTABLE_NOT_DIRECTIVE_INSTANCE = (
    " AND NOT EXISTS (SELECT 1 FROM `tabASOUD Internal Communication` dc "
    "WHERE dc.name=`tabASOUD Workflow Instance`.reference_name "
    "AND `tabASOUD Workflow Instance`.reference_doctype='ASOUD Internal Communication' "
    "AND dc.communication_type='Directive')"
)
_CARTABLE_TASK_DATE = ("COALESCE((SELECT i.started_on FROM `tabASOUD Workflow Instance` i "
                       "WHERE i.name=`tabASOUD Workflow Task`.workflow_instance), assigned_on)")


_CARTABLE_INSTANCE_DUE = ("(SELECT MIN(t.due_on) FROM `tabASOUD Workflow Task` t "
    "WHERE t.workflow_instance=`tabASOUD Workflow Instance`.name AND t.status='Open' "
    "AND (t.assigned_to=%(user)s OR `tabASOUD Workflow Instance`.started_by=%(user)s))")
_CARTABLE_TASK_DUE = ("CASE WHEN COALESCE(workflow_instance,'')='' THEN "
    "CASE WHEN status='Open' THEN due_on ELSE NULL END ELSE "
    "(SELECT MIN(t.due_on) FROM `tabASOUD Workflow Task` t "
    "JOIN `tabASOUD Workflow Instance` i ON i.name=t.workflow_instance "
    "WHERE t.workflow_instance=`tabASOUD Workflow Task`.workflow_instance AND t.status='Open' "
    "AND (t.assigned_to=%(user)s OR i.started_by=%(user)s)) END")


def _cartable_task_where(where, params, query, document_type, filters):
    if document_type == "__no_document__":
        where += (" AND (COALESCE(workflow_instance,'')='' OR workflow_instance IN "
                  "(SELECT name FROM `tabASOUD Workflow Instance` WHERE COALESCE(reference_doctype,'')=''))")
    elif document_type and document_type.startswith("form:"):
        params["form"] = document_type[5:]
        where += " AND workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE " + _form_instance_filter() + ")"
    elif document_type:
        params["document_type"] = document_type
        where += (" AND workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` "
                  "WHERE reference_doctype=%(document_type)s)")
    query = _workflow_query(query)
    if query:
        params['query'] = '%' + query + '%'
        where += (f" AND ({_normalized_search_sql('task_title')} LIKE %(query)s OR {_normalized_search_sql('name')} LIKE %(query)s OR workflow_instance IN "
                  f"(SELECT name FROM `tabASOUD Workflow Instance` WHERE {_normalized_search_sql('subject')} LIKE %(query)s "
                  f"OR {_normalized_search_sql('name')} LIKE %(query)s OR {_normalized_search_sql('reference_name')} LIKE %(query)s OR {_normalized_search_sql('reference_doctype')} LIKE %(query)s OR started_by IN (SELECT name FROM `tabUser` WHERE {_normalized_search_sql('full_name')} LIKE %(query)s) OR name IN "
                  f"(SELECT workflow_instance FROM `tabASOUD Workflow Task` WHERE {_normalized_search_sql('assigned_to')} LIKE %(query)s OR assigned_to IN (SELECT name FROM `tabUser` WHERE {_normalized_search_sql('full_name')} LIKE %(query)s))))")
    where += _cartable_filters(filters, params, task=True)
    return where


def _cartable_instance_where(where, params, query, document_type, filters):
    if document_type == "__no_document__":
        where += " AND COALESCE(reference_doctype,'')=''"
    elif document_type and document_type.startswith("form:"):
        params["form"] = document_type[5:]
        where += " AND " + _form_instance_filter()
    elif document_type:
        params["document_type"] = document_type
        where += " AND reference_doctype=%(document_type)s"
    query = _workflow_query(query)
    if query:
        params['query'] = '%' + query + '%'
        where += (f" AND ({_normalized_search_sql('subject')} LIKE %(query)s OR {_normalized_search_sql('name')} LIKE %(query)s OR {_normalized_search_sql('reference_name')} LIKE %(query)s OR {_normalized_search_sql('reference_doctype')} LIKE %(query)s OR started_by IN (SELECT name FROM `tabUser` WHERE {_normalized_search_sql('full_name')} LIKE %(query)s) "
                  "OR name IN (SELECT workflow_instance FROM `tabASOUD Workflow Task` "
                  f"WHERE {_normalized_search_sql('assigned_to')} LIKE %(query)s OR {_normalized_search_sql('task_title')} LIKE %(query)s OR assigned_to IN (SELECT name FROM `tabUser` WHERE {_normalized_search_sql('full_name')} LIKE %(query)s)))")
    where += _cartable_filters(filters, params)
    return where


@frappe.whitelist()
def list_my_workflow_tasks(status: str = "Open", start=0, paged=False, company=None, all_offices=False,
                           cartable_counts=False, query="", document_type=None, sort_order="newest", view=None, filters=None, keyset=False, cursor=None, windowed=False) -> dict:
    """Open/closed workflow tasks assigned to the current user.

    `paged=1` returns `{items, next_cursor}` with `meta.total`; without it the legacy list
    (first 200 rows) with `meta.total`. The shared open-task rule (office scope,
    directive access, status) is applied in SQL before the LIMIT, so every page is full
    except the last and `next_cursor` is null exactly when no visible row follows.
    `company` scopes to one office; `all_offices=1` covers every permitted office;
    without either every permitted office is covered (backward compatible; the app
    passes the active office explicitly).
    """
    _require_signed_in()
    if status not in {"Open", "Completed", "Rejected", "Cancelled", "Any"}:
        frappe.throw(_("وضعیت وظیفه نامعتبر است."))
    from asoud_erp.services import open_tasks
    user = frappe.session.user
    office = open_tasks.resolve_office(company, all_offices=_is_paged(all_offices))
    where, params = open_tasks.where_clause(user, company=office, status=status)
    if view is not None:
        where += _CARTABLE_NOT_DIRECTIVE_TASK
    view = _cartable_view(view)
    if status == "Any":
        where = where.replace("status=%(status)s", "status IN ('Open','Completed','Rejected','Cancelled')")
    if view != "all":
        scoped = "workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE " + _instance_view_clause(view, params) + ")"
        if view in {"active", "mine", "overdue", "drafts", "done"}:
            # The base office and native permission checks remain authoritative.
            orphan_status = "status IN ('Completed','Rejected')" if view == "done" else "status='Open'"
            scoped = "(" + scoped + " OR (COALESCE(workflow_instance,'')='' AND " + orphan_status + "))"
        where += " AND " + scoped
    if view == "drafts":
        where += " AND status='Open' AND name IN (SELECT workflow_task FROM `tabASOUD Workflow Activity` WHERE action='Draft Saved' AND actor=%(user)s)"
    if view == "done":
        where += " AND status IN ('Completed','Rejected')"
    if view in {"mine", "overdue"}:
        where += " AND status='Open'"
    if view == "overdue":
        where += " AND due_on < %(now)s"
    where = _cartable_task_where(where, params, query, document_type, filters)
    priority = ("(SELECT " + _request_priority("`tabASOUD Workflow Instance`")
                + " FROM `tabASOUD Workflow Instance` WHERE name=workflow_instance)")
    order = {
        "due": f"{_CARTABLE_TASK_DUE} IS NULL, {_CARTABLE_TASK_DUE} ASC, {_CARTABLE_TASK_DATE} DESC, workflow_instance ASC, name ASC",
        "oldest": f"{_CARTABLE_TASK_DATE} ASC, workflow_instance ASC, name ASC",
        "newest": f"{_CARTABLE_TASK_DATE} DESC, workflow_instance ASC, name ASC",
        "priority": f"COALESCE({priority}, 2) DESC, {_CARTABLE_TASK_DUE} IS NULL, {_CARTABLE_TASK_DUE} ASC, {_CARTABLE_TASK_DATE} DESC, workflow_instance ASC, name ASC",
    }.get(sort_order, f"{_CARTABLE_TASK_DATE} DESC, workflow_instance ASC, name ASC")
    start = max(0, int(start))
    select = (
        "SELECT name, workflow_instance, workflow_stage, task_title, status, action, assigned_on, completed_on, "
        "(SELECT i.reference_doctype FROM `tabASOUD Workflow Instance` i WHERE i.name=workflow_instance) AS document_type, "
        "(SELECT d.company FROM `tabASOUD Workflow Instance` i JOIN `tabASOUD Workflow Definition` d "
        "ON d.name=i.workflow_definition WHERE i.name=workflow_instance) AS company, "
        f"ELT(COALESCE({priority}, 2), 'Low', 'Normal', 'High', 'Urgent') AS priority, "
        "due_on, reminder_sent_on, escalated_on, draft_json LIKE '{\"followup\":%%' AS is_followup "
        "FROM `tabASOUD Workflow Task` WHERE " + where)
    candidate_select = ("SELECT name, workflow_instance, workflow_stage, status FROM `tabASOUD Workflow Task` WHERE " + where)
    def authorize(candidates):
        visible = (open_tasks.actionable_rows(candidates, user) if status == "Open" or view in {"mine", "overdue", "drafts"}
                   else open_tasks.visible_rows(candidates, user))
        return _cartable_module_rows(visible, filters)

    first_page = cursor is None and start == 0
    bounded = (_is_paged(paged) and _is_paged(keyset) and _is_paged(windowed)
               and (cursor is not None or (first_page and document_type)))
    if bounded:
        page, cursor = _cartable_window(candidate_select, order, params, cursor, TASK_PAGE, authorize)
        total = None
    else:
        visible = authorize(frappe.db.sql(candidate_select + " ORDER BY " + order, params, as_dict=True))
        total = len(visible)
        start = _cartable_start(visible, start, cursor)
        page, cursor = lookahead_page(start, visible[start:start + TASK_PAGE + 1], TASK_PAGE)
        if _is_paged(keyset) and cursor:
            cursor = "after:" + page[-1].name
    items = frappe.db.sql(select + " AND name IN %(page)s ORDER BY " + order,
        {**params, "page": tuple(row.name for row in page)}, as_dict=True) if page else []
    open_rows = [row for row in page if row.get("status") == "Open"]
    actionable_names = {row.name for row in (open_rows if status == "Open" or view in {"mine", "overdue", "drafts"}
                                            else open_tasks.actionable_rows(open_rows, user))}
    for item in items:
        item["can_act"] = item.name in actionable_names
    _mark_followups(items)
    if _is_paged(paged):
        data = dict(items=items, next_cursor=cursor, total=total)
        if first_page and not document_type:
            data["document_catalog"] = _document_catalog(list({row.workflow_instance for row in visible if row.workflow_instance}))
        if first_page and _is_paged(cartable_counts):
            data['cartable_counts'] = open_tasks.cartable_counts(user, company=office, query=query, document_type=document_type, filters=filters)
        return success(data, meta={"total": total})
    return success(items, meta={"total": len(items)})


@frappe.whitelist()
def list_my_workflow_instances(status: str | None = None, start=0, paged=False, company=None,
                               all_offices=False, query="", document_type=None, sort_order="newest", view=None, filters=None, keyset=False, cursor=None, windowed=False) -> dict:
    """Workflow instances started by the current user, with the same paging contract as
    `list_my_workflow_tasks`: access is filtered in SQL, `next_cursor` is null on the last
    visible page and `meta.total` counts all visible rows in paged mode.
    """
    _require_signed_in()
    allowed = {"Running", "Completed", "Rejected", "Cancelled", "Failed"}
    if status and status not in allowed:
        frappe.throw(_("وضعیت نمونهٔ گردش‌کار نامعتبر است."))
    from asoud_erp.services.directive_access import instance_clause
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause
    where = ("started_by=%(user)s AND " + ("status=%(status)s AND " if status else "") + instance_clause()
             + " AND (" + guarded_instance_clause() + ")")
    params = {"user": frappe.session.user, "status": status}
    if view is not None:
        where += _CARTABLE_NOT_DIRECTIVE_INSTANCE
    cartable = view is not None
    view = _cartable_view(view)
    if view in {"others", "referrals", "done"}:
        related = "(started_by=%(user)s OR name IN (SELECT workflow_instance FROM `tabASOUD Workflow Activity` WHERE actor=%(user)s) OR name IN (SELECT workflow_instance FROM `tabASOUD Workflow Task` WHERE assigned_to=%(user)s))"
        where = where.replace("started_by=%(user)s", related, 1)
    where += " AND " + _instance_view_clause(view, params)
    from asoud_erp.services import open_tasks

    office = open_tasks.resolve_office(company, all_offices=_is_paged(all_offices))
    where += " AND " + open_tasks.instance_office_clause(frappe.session.user, params, office)
    where = _cartable_instance_where(where, params, query, document_type, filters)
    start = max(0, int(start))
    deadline = _CARTABLE_INSTANCE_DUE
    priority = _request_priority("`tabASOUD Workflow Instance`")
    order = {"due": f"{deadline} IS NULL, {deadline} ASC, started_on DESC, name ASC",
             "oldest": "started_on ASC, name ASC",
             "priority": f"{priority} DESC, {deadline} IS NULL, {deadline} ASC, started_on DESC, name ASC",
             }.get(sort_order, "started_on DESC, name ASC")
    candidate_select = "SELECT name, name AS workflow_instance FROM `tabASOUD Workflow Instance` WHERE " + where
    def authorize(candidates):
        return _cartable_module_rows(open_tasks.visible_rows(candidates, frappe.session.user), filters)

    first_page = cursor is None and start == 0
    bounded = (_is_paged(paged) and _is_paged(keyset) and _is_paged(windowed)
               and (cursor is not None or (first_page and document_type)))
    if bounded:
        page, cursor = _cartable_window(candidate_select, order, params, cursor, INSTANCE_PAGE, authorize)
        names = [row.name for row in page]
        total = None
    else:
        visible = authorize(frappe.db.sql(candidate_select + " ORDER BY " + order, params, as_dict=True))
        start = _cartable_start(visible, start, cursor)
        names = [row.name for row in visible]
        total = len(names)
        names, cursor = lookahead_page(start, names[start:start + INSTANCE_PAGE + 1], INSTANCE_PAGE)
        if _is_paged(keyset) and cursor:
            cursor = "after:" + names[-1]
    rows = _instance_summaries(names)
    if _is_paged(paged):
        data = dict(items=rows, next_cursor=cursor, total=total)
        if first_page and not document_type:
            data["document_catalog"] = _document_catalog([row.name for row in visible])
        if first_page and cartable:
            data["cartable_counts"] = open_tasks.cartable_counts(
                frappe.session.user, company=office, query=query, document_type=document_type, filters=filters)
        return success(data, meta={"total": total})
    return success(rows, meta={"total": len(rows)})


@frappe.whitelist()
def get_workflow_instance(instance: str, history_cursor=None) -> dict:
    from asoud_erp.services.workflow_secretariat_members import marked_instance

    doc = frappe.get_doc("ASOUD Workflow Instance", instance)
    _assert_instance_access(doc)
    from asoud_erp.services.directive_access import directive_for
    if directive_for(doc):
        return success({**_instance_summary(doc), "activities": []})
    activities = _workflow_history(
        doc.name,
        [
            "name",
            "workflow_task",
            "workflow_stage",
            "actor",
            "action",
            "comment",
            "created_on",
            "reference_doctype",
            "reference_name",
            *(["change_json"] if frappe.db.has_column("ASOUD Workflow Activity", "change_json") else []),
        ], cursor=history_cursor,
    )
    # Approved policy (PA-055 close-out): a MASKED previous assignee sees only their own
    # activity rows; another actor's comment or change_json is not part of their authorized
    # history. FULL viewers are unchanged.
    from asoud_erp.services import request_access_policy

    scoped = marked_instance(doc)
    if scoped:
        activities = [row for row in activities if row.actor == frappe.session.user]
    from asoud_erp.services.workflow_graph_snapshot import load

    graph = load(doc)
    if graph is None:
        stage_ids = {row.workflow_stage for row in activities if row.workflow_stage}
        stage_labels = {row.name: row.stage_title for row in frappe.get_all(
            "ASOUD Workflow Stage", filters={"name": ["in", list(stage_ids)]},
            fields=["name", "stage_title"], limit_page_length=0)} if stage_ids else {}
    else:
        stage_labels = {row['name']: row.get('stage_title') for row in graph['stages']}
    level = _instance_level_of(doc)
    if level is not None:
        activities = request_access_policy.visible_activities(level, frappe.session.user, activities)
    for activity in activities:
        activity.update(activity_change(activity.pop("change_json", None)))
        activity["stage_title"] = stage_labels.get(activity.workflow_stage) or ""
    actors = list({activity.actor for activity in activities if activity.actor})
    names = {row.name: row.full_name for row in frappe.get_all(
        "User", filters={"name": ["in", actors]}, fields=["name", "full_name"])} if actors else {}
    for activity in activities:
        activity["actor_name"] = names.get(activity.actor) or activity.actor or ""
    from asoud_erp.services.workflow_start_settings import restart_allowed

    return success({**_instance_summary(doc), "activities": activities, "history_next_cursor": _history_next_cursor(activities), "can_restart": restart_allowed(doc)})


@frappe.whitelist()
def get_workflow_instance_summaries(names) -> dict:
    """Batch summaries for the cartable (PA-032).

    ``names`` is a list (or a JSON string of a list) of at most 100 instance names.
    Each name is checked with the same per-instance access rule as
    ``get_workflow_instance``; instances the caller cannot read (or that do not
    exist) are omitted, so the response holds only the accessible summaries. This
    replaces the client's per-instance ``get_workflow_instance`` loop.
    """
    from asoud_erp.services.workflow_instance_summaries import parse_instance_names

    try:
        wanted = parse_instance_names(names)
    except ValueError as error:
        frappe.throw(str(error))
    if not wanted:
        return success([])
    accessible = []
    for name in wanted:
        try:
            doc = frappe.get_doc("ASOUD Workflow Instance", name)
        except frappe.DoesNotExistError:
            continue
        try:
            _assert_instance_access(doc)
        except frappe.PermissionError:
            continue
        accessible.append(name)
    return success(_instance_summaries(accessible))


@frappe.whitelist()
def list_my_workflow_notifications(unread_only: int | str = 0, company: str | None = None,
                                   paged=False, cursor=None) -> dict:
    _require_signed_in()
    from asoud_erp.services.daily_work import notification_target, notifications
    from asoud_erp.services.request_access import require_company

    if company is not None:
        require_company(company)
    before = None
    if cursor:
        if not isinstance(cursor, str) or len(cursor) > 140 or not frappe.db.exists("Notification Log", cursor):
            frappe.throw("نشانگر اعلان معتبر نیست.", frappe.PermissionError)
        anchor = frappe.get_doc("Notification Log", cursor)
        if not notification_target(anchor, frappe.session.user, company):
            frappe.throw("اعلان در دسترس نیست.", frappe.PermissionError)
        before = (str(anchor.creation), anchor.name)
    result = notifications(company, frappe.session.user, limit=200, before=before,
                           unread_only=str(unread_only).lower() in {"1", "true"})
    rows = [{"name": row["id"], "subject": row["title"], "email_content": row["message"],
             "document_name": row["instance"], "document_type": row["document_type"],
             "target": row["target"], "read": int(row["read"]), "creation": row["creation"]}
            for row in result["items"]]
    if _is_paged(paged):
        return success({"items": rows, "unread": result["unread"],
                        "next_cursor": rows[-1]["name"] if len(rows) == 200 else None})
    return success(rows, meta={"total": len(rows), "unread": result["unread"]})


@frappe.whitelist(methods=["POST"])
def mark_workflow_notification_read(notification: str, company: str | None = None) -> dict:
    from asoud_erp.services.daily_work import notification_target

    _require_signed_in()
    if company:
        from asoud_erp.services.request_access import require_company

        require_company(company)
    if not isinstance(notification, str) or len(notification) > 140 or not frappe.db.exists("Notification Log", notification):
        frappe.throw(_("اعلان در دسترس نیست."), frappe.PermissionError)
    doc = frappe.get_doc("Notification Log", notification, for_update=True)
    if not notification_target(doc, frappe.session.user, company):
        frappe.throw(_("اعلان در دسترس نیست."), frappe.PermissionError)
    doc.read = 1
    doc.save(ignore_permissions=True)
    return success({"name": doc.name, "read": True})



@frappe.whitelist(methods=["POST"])
def mark_all_workflow_notifications_read(company: str | None = None, cutoff=None, cursor=None) -> dict:
    _require_signed_in()
    from asoud_erp.services.daily_work import mark_notifications_read

    return success(mark_notifications_read(company, cutoff=cutoff, cursor=cursor))


def _followup_task(doc, followup: dict, activity_type: str) -> dict:
    """``get_workflow_task`` body of a follow-up task (docs/api/form-execution.md, N6)."""
    from asoud_erp.services.request_followup_runtime import detail_document

    request_row = frappe.db.get_value("ASOUD Workflow Request", {"workflow_instance": doc.workflow_instance},
                                      ["name", "company"], as_dict=True) or {}
    history = _workflow_history(doc.workflow_instance,
        ["name", "workflow_task", "workflow_stage", "actor", "action", "comment", "created_on"])
    return {
        "name": doc.name, "workflow_instance": doc.workflow_instance, "workflow_stage": doc.workflow_stage,
        "company": workflow_company(doc.workflow_instance),
        "request_name": request_row.get("name", ""), "request_company": request_row.get("company", ""),
        "task_title": doc.task_title, "status": doc.status, "assigned_on": doc.assigned_on, "due_on": doc.due_on,
        "reminder_sent_on": doc.reminder_sent_on, "escalated_on": doc.escalated_on, "stage_type": "User Task",
        "config": {"activity_type": activity_type, "allow_reject": True, "allow_return": False,
                   "comment_required": False, "form_fields": []},
        "draft": {}, "response": json.loads(doc.response_json or "{}"), "history": history, "previous_data": [],
        "document": detail_document(followup), "request_values": {},
    }


def _request_of(instance):
    """The request doc of a request instance, else None (PA-055)."""
    if instance.reference_doctype == "ASOUD Workflow Request" and instance.reference_name:
        return frappe.get_doc("ASOUD Workflow Request", instance.reference_name)
    return None


def _instance_level_of(instance, request=None):
    """The signed-in user's PA-055 level for a request, a submitted Form Entry run or a
    manual instance, else None."""
    from asoud_erp.services import request_access

    if instance.reference_doctype == 'ASOUD Form Entry':
        from asoud_erp.services.workflow_submission_source import submission_level

        return submission_level(instance, frappe.session.user)
    request = request if request is not None else _request_of(instance)
    if request is not None:
        return request_access.request_level(request)
    if request_access.unlinked(instance):
        return request_access.instance_level(instance)
    return None


@frappe.whitelist(methods=["POST"])
def list_task_recovery(company: str, query: str = '', start=0) -> dict:
    from asoud_erp.services import workflow_task_recovery

    _require_signed_in()
    return success(workflow_task_recovery.list_recovery(company, query=query, start=start))


@frappe.whitelist(methods=["POST"])
def get_task_recovery(company: str, task: str) -> dict:
    from asoud_erp.services import workflow_task_recovery

    _require_signed_in()
    return success(workflow_task_recovery.detail(company, task))


@frappe.whitelist(methods=["POST"])
def recover_secretariat_task(company: str, task: str, assignee: str, reason: str,
                             revision: str, request_key: str) -> dict:
    from asoud_erp.services import workflow_task_recovery

    _require_signed_in()
    if not company:
        workflow_task_recovery._deny()
    return success(workflow_task_recovery.recover(
        task, assignee, reason, revision, request_key, company=company))


@frappe.whitelist()
def get_workflow_task(task: str, candidate_query=None, candidate_start=0) -> dict:
    doc = frappe.get_doc("ASOUD Workflow Task", task)
    instance = frappe.get_doc("ASOUD Workflow Instance", doc.workflow_instance)
    # Approved policy (PA-055): a user whose task was Cancelled without acting (NONE) must
    # not read the task's request values. The task's assigned_to is still them, so the
    # owner check alone would not stop them; the level is decided by the request.
    from asoud_erp.api.v1 import workflow_request
    from asoud_erp.services import request_access, request_access_policy

    request = _request_of(instance)
    level = _instance_level_of(instance, request)
    # A user whose task was Cancelled without acting (NONE) is the task's holder but must not
    # read the request values; the owner check alone would not stop them. (A stranger probing
    # a task name is denied by the owner check below, without an audit row.) A manual instance
    # follows the same rule.
    if doc.assigned_to == frappe.session.user and level == request_access_policy.NONE:
        from asoud_erp.services import security_audit

        security_audit.record("task.read_denied", result="denied", target_type="ASOUD Workflow Task",
                              target=task, company=request.company if request is not None
                              else request_access.instance_company(instance),
                              details={"endpoint": "get_workflow_task",
                                       **({"request": request.name} if request is not None
                                          else {"instance": instance.name})},
                              commit=True)
        frappe.throw(_("مشاهدهٔ این وظیفه برای شما مجاز نیست."), frappe.PermissionError)
    _assert_task_owner(doc, check_cancelled=False)
    from asoud_erp.services.directive_access import directive_for
    directive = directive_for(doc)
    if directive:
        return success(dict(name=doc.name,workflow_instance=doc.workflow_instance,
            company=workflow_company(doc.workflow_instance),
            workflow_stage=doc.workflow_stage,task_title=doc.task_title,status=doc.status,
            config={"activity_type":"Directive"},document={"doctype":directive.doctype,
                "name":directive.name,"values":[]},history=[],draft={},response={}))
    from asoud_erp.services.request_followup import ACTIVITY_TYPE, followup_of

    followup = followup_of(doc.draft_json)
    if followup:
        return success(_followup_task(doc, followup, ACTIVITY_TYPE[followup["kind"]]))
    stage = require_stage(instance, doc.workflow_stage)
    config = json.loads(stage.config_json or "{}")
    if candidate_query is not None:
        from asoud_erp.services.workflow_user_action import reassignment_candidates

        if config.get('action_contract_version') != 1:
            frappe.throw('واگذاری مجدد برای این اقدام فعال نیست.', frappe.PermissionError)
        return success(reassignment_candidates(doc, config, candidate_query, candidate_start))
    from asoud_erp.services.secretariat_workflow_guard import KEY

    secretariat = KEY in config
    # A record-level read is not an independent authorisation for all fields.
    original_access = not secretariat and (
        config.get('action_contract_version') != 1 or config.get('allow_original_access', True))
    history = _workflow_history(
        doc.workflow_instance,
        ["name", "workflow_task", "workflow_stage", "actor", "action", "comment", "created_on",
         *(["change_json"] if frappe.db.has_column("ASOUD Workflow Activity", "change_json") else [])],
    )
    # Approved policy (PA-055 close-out): a MASKED previous assignee sees only their own
    # activity rows in the task history; another actor's comment or change lines are not
    # their history. The instance endpoint applies the same policy to the same rows.
    if level is not None:
        history = request_access_policy.visible_activities(level, frappe.session.user, history)
    elif secretariat:
        history = [row for row in history if row.actor == frappe.session.user]
    for activity in history:
        activity.update(activity_change(activity.pop("change_json", None)))
    actors = list({activity.actor for activity in history if activity.actor})
    names = {row.name: row.full_name for row in frappe.get_all(
        "User", filters={"name": ["in", actors]}, fields=["name", "full_name"])} if actors else {}
    for activity in history:
        activity["actor_name"] = names.get(activity.actor) or activity.actor or ""
    document_context = {}
    from asoud_erp.services.workflow_submission_source import task_snapshot

    # Approved policy (PA-055): a previous assignee (MASKED) reads their own task with
    # confidential values masked and confidential file urls removed; the level is decided
    # by the request, not the task (whose assigned_to is the user whatever its status).
    def _mask_request_values(values):
        return workflow_request.mask_request_values(request.name, values) if request else values

    submitted_form = task_snapshot(instance) if original_access else {}
    source_form_values = bool(submitted_form)
    if (original_access and not submitted_form and request
            and request_access.request_level(request) == request_access_policy.FULL):
        from asoud_erp.services.workflow_submission_source import linked_hr_form_snapshot

        submitted_form = linked_hr_form_snapshot(
            request, ('shift_change', 'settlement', 'training', 'equipment', 'mission', 'overtime'),
        ) or {}
    if submitted_form and request:
        submitted_form = {**submitted_form, "values": _mask_request_values(submitted_form.get("values"))}
    if submitted_form and submitted_form.get('builtin_key') == 'shift_change':
        from asoud_erp.services.shift_request_view import comparison

        submitted_form['shift_comparison'] = comparison(
            submitted_form['company'], submitted_form['values'], task_assignee=doc.assigned_to,
        )
        if submitted_form['shift_comparison']['viewer'] == 'colleague':
            # A colleague acts on the exchange, not on the applicant's reason.
            submitted_form['values'] = {
                key: value for key, value in submitted_form['values'].items()
                if key not in {'reason', 'reason_description', 'additional_notes'}
            }
    if submitted_form and submitted_form.get('builtin_key') == 'settlement':
        from asoud_erp.services.settlement_request_view import reviewer_view

        submitted_form.update(reviewer_view(instance, submitted_form['company'], stage, config, submitted_form['values']))
    if submitted_form and submitted_form.get('builtin_key') == 'training':
        from asoud_erp.services.training_request_view import reviewer_view

        submitted_form.update(reviewer_view(stage, config, submitted_form, request))
    if submitted_form and submitted_form.get('builtin_key') == 'equipment':
        from asoud_erp.services.equipment_request_view import reviewer_view

        submitted_form.update(reviewer_view(stage, config, submitted_form, request))
    if submitted_form and submitted_form.get('builtin_key') in {'mission', 'overtime'}:
        from asoud_erp.services.period_request_view import reviewer_view

        submitted_form.update(reviewer_view(config, submitted_form, request))
    # A request instance's values are already carried (masked) in `request_values`; dumping
    # the request's raw fields here would leak values_json/attachments_json to a MASKED viewer.
    if (original_access and not submitted_form and request is None
            and instance.reference_doctype and instance.reference_name):
        if not frappe.has_permission(
            instance.reference_doctype,
            "read",
            doc=instance.reference_name,
            user=frappe.session.user,
        ):
            frappe.throw(
                _("خواندن سند مرجع برای شما مجاز نیست."),
                frappe.PermissionError,
            )
        reference = frappe.get_doc(instance.reference_doctype, instance.reference_name)
        meta = frappe.get_meta(instance.reference_doctype)
        visible_fields = [
            field
            for field in meta.fields
            if field.fieldname
            and not field.hidden
            and field.fieldtype
            not in {"Section Break", "Column Break", "Tab Break", "HTML", "Button"}
        ]
        document_context = {
            "doctype": instance.reference_doctype,
            "name": instance.reference_name,
            "values": [
                {
                    "key": field.fieldname,
                    "label": field.label or field.fieldname,
                    "value": reference.get(field.fieldname),
                    "read_only": bool(field.read_only),
                    # Additive (F3): the field's type lets the app render file/image
                    # values instead of raw paths. Omitted when the type is unknown.
                    **({"fieldtype": field.fieldtype} if field.fieldtype else {}),
                }
                for field in visible_fields
                if reference.get(field.fieldname) not in (None, "", [])
            ],
        }
    draft = json.loads(doc.draft_json or "{}")
    from asoud_erp.services.workflow_step_validation import project_request_rows, request_values_for_instance
    entry_source = instance.reference_doctype == 'ASOUD Form Entry'
    # The legacy draft projection seeds request-derived (read-only) rows from the original
    # values. Only this path reads the source values; the projection itself always runs on
    # the canonical raw values (server-side), so a redaction can never block a valid
    # submission or persist a redaction marker.
    source_values = request_values_for_instance(frappe, instance) if config.get('action_contract_version') != 1 else None
    if source_values is not None:
        try:
            draft = project_request_rows(config.get("form_fields", []), source_values, draft)
        except ValueError as error:
            frappe.throw(_(str(error)))
    # Outbound only: the draft, the viewer's own response and previous_data strip the
    # protected source columns; the stored response stays canonical for conditions/actions.
    protected = {}
    if entry_source:
        from asoud_erp.services.workflow_submission_source import (
            entry_schema,
            protected_columns,
            strip_protected,
        )

        protected = protected_columns(entry_schema(instance.reference_name))
        draft = strip_protected(draft, config.get('form_fields') or [], protected)
    # Only empty placeholder rows complete an omitted projected source table.
    if entry_source and source_form_values:
        submitted_form = {**submitted_form, 'values': _entry_request_values(
            submitted_form.get('values') or {}, source_values or {}, config.get('form_fields') or [])}
    if request is not None and draft:
        draft = workflow_request.mask_request_values(request.name, draft)
    request_row = frappe.db.get_value(
        "ASOUD Workflow Request", {"workflow_instance": doc.workflow_instance}, ["name", "company"], as_dict=True
    ) or {}
    action_data = {}
    if stage.stage_type == 'User Task' and config.get('action_contract_version') == 1:
        from asoud_erp.services.workflow_user_action import prepare

        action_data = prepare(doc, config)
    previous_data = _previous_task_data(instance, exclude_task=doc.name,
                                        masked=level == request_access_policy.MASKED,
                                        protected=protected)
    supplementary_form = None
    binding = read_binding(config)
    if binding:
        response_data = json.loads(doc.response_json or "{}")
        stored = supplementary_of(response_data) or supplementary_of(json.loads(doc.draft_json or "{}"))
        supplementary_form = _supplementary_payload(binding, stored["values"] if stored else {})
    return success(
        {
            **action_data,
            **({"supplementary_form": supplementary_form} if supplementary_form else {}),
            "name": doc.name,
            "workflow_instance": doc.workflow_instance,
            "company": workflow_company(doc.workflow_instance),
            "workflow_stage": doc.workflow_stage,
            "request_name": request_row.get("name", "") if original_access else "",
            "request_company": request_row.get("company", ""),
            "task_title": doc.task_title,
            "status": doc.status,
            "can_act": bool(doc.status == "Open" and instance.status == "Running"
                            and instance.current_stage == doc.workflow_stage),
            'action': doc.action,
            "assigned_on": doc.assigned_on,
            "draft_saved_on": frappe.db.get_value("ASOUD Workflow Activity",
                {"workflow_task": doc.name, "actor": frappe.session.user, "action": "Draft Saved"}, "created_on"),
            "due_on": doc.due_on,
            "reminder_sent_on": doc.reminder_sent_on,
            "escalated_on": doc.escalated_on,
            "stage_type": stage.stage_type,
            "config": config,
            "draft": draft,
            # The viewer's own stored response can carry the copied source columns; the
            # stored row itself stays canonical for the runtime.
            "response": (strip_protected(strip_supplementary(json.loads(doc.response_json or "{}")),
                                         config.get("form_fields") or [], protected) if protected
                         else strip_supplementary(json.loads(doc.response_json or "{}"))),
            "history": history,
            # Each legacy stage masks its own sensitive fields; a request also masks its
            # form fields. A Form Entry run strips its protected source columns.
            "previous_data": workflow_request.mask_previous_data(request.name, previous_data) if request
                else previous_data,
            "document": document_context,
            "submitted_form": submitted_form,
            # An entry run has no raw fallback: only the sanitized snapshot is returned.
            "request_values": _mask_request_values(
                (submitted_form or {}).get("values", {}) if entry_source or source_form_values
                else request_values_for_instance(frappe, instance))
                if original_access else {},
        }
    )


def _locked_editable_task(task):
    """Authorize before locking, then recheck the fresh parent and task together."""
    from asoud_erp.services.directive_access import reject_generic

    original = frappe.get_doc("ASOUD Workflow Task", task)
    reject_generic(original)
    _assert_task_owner(original)
    instance = frappe.get_doc("ASOUD Workflow Instance", original.workflow_instance, for_update=True)
    doc = frappe.get_doc("ASOUD Workflow Task", task, for_update=True)
    reject_generic(doc)
    _assert_task_owner(doc)
    if (doc.workflow_instance != instance.name or doc.status != "Open"
            or instance.status != "Running" or instance.current_stage != doc.workflow_stage):
        frappe.throw("این وظیفه دیگر در مرحلهٔ جاری یک فرایند فعال نیست؛ وضعیت صفحه را تازه کنید.")
    return doc, instance


@frappe.whitelist(methods=["POST"])
@letter_runtime
def save_workflow_task_draft(task: str, response: str | dict, supplementary_values: str | dict | None = None) -> dict:
    doc, instance = _locked_editable_task(task)
    values = json.loads(response) if isinstance(response, str) else response
    if not isinstance(values, dict):
        frappe.throw(_("پیش‌نویس گردش‌کار باید یک شیء باشد."))
    stage = require_stage(instance, doc.workflow_stage)
    stage_config = json.loads(stage.config_json or "{}")
    binding = read_binding(stage_config)
    if binding:
        if supplementary_values is not None:
            checked = json.loads(supplementary_values) if isinstance(supplementary_values, str) else supplementary_values
            if not isinstance(checked, dict):
                frappe.throw(_("اطلاعات فرم تکمیلی باید یک شیء باشد."))
            values = merge_supplementary(values, binding, checked)
        else:
            # Keep the previously saved supplementary values when not re-sent.
            stored = supplementary_of(json.loads(doc.draft_json or "{}"))
            values = merge_supplementary(values, binding, stored["values"] if stored else {})
    if stage_config.get('action_contract_version') == 1:
        from asoud_erp.services.workflow_user_action import assert_writable, prepare

        _assert_task_owner(doc)
        assert_writable(doc, stage_config, operation='Draft')
        if not stage_config.get('allow_draft', True):
            frappe.throw('ذخیرهٔ پیش‌نویس برای این اقدام مجاز نیست.')
        values = prepare(doc, stage_config, draft=True, values=values)
        doc.draft_json = json.dumps(values, ensure_ascii=False)
        doc.save(ignore_permissions=True)
        _record_draft_saved(doc)
        return success({'task': doc.name, 'saved': True})
    if not stage_config.get("allow_draft", True):
        frappe.throw(_("پیش‌نویس برای این مرحلهٔ گردش‌کار غیرفعال است."))
    fields = stage_config.get("form_fields", [])
    allowed_keys = {field.get("key") for field in fields if isinstance(field, dict)}
    if set(values) - allowed_keys - {RESERVED_KEY}:
        frappe.throw(_("پیش‌نویس گردش‌کار فیلدهای ناشناخته دارد."))
    _validate_response_attachments(fields, values)
    doc.draft_json = json.dumps(values, ensure_ascii=False)
    doc.save(ignore_permissions=True)
    _record_draft_saved(doc)
    return success({"task": doc.name, "saved": True})


@frappe.whitelist(methods=["POST"])
def upload_workflow_attachment(task: str, filename: str, content_base64: str) -> dict:
    doc, instance = _locked_editable_task(task)
    stage_config = json.loads(require_stage(instance, doc.workflow_stage).config_json or '{}')
    if stage_config.get('action_contract_version') == 1:
        from asoud_erp.services.workflow_user_action import assert_writable

        assert_writable(doc, stage_config, operation='Attachment')
        _assert_task_owner(doc)
        if not stage_config.get('allow_add_attachments'):
            frappe.throw('افزودن پیوست جدید برای این اقدام مجاز نیست.')
    if doc.status != "Open":
        frappe.throw(_("فقط وظیفهٔ گردش‌کاری که باز است می‌تواند پیوست دریافت کند."))
    if not isinstance(filename, str) or not isinstance(content_base64, str) or len(content_base64) > 14 * 1024 * 1024:
        frappe.throw('فایل معتبر نیست یا حجم آن بیش از حد مجاز است.')
    safe_name = Path(filename or "").name
    extensions = ALLOWED_ATTACHMENT_EXTENSIONS
    if Path(safe_name).suffix.lower() not in extensions:
        frappe.throw(_("نوع پیوست گردش‌کار پشتیبانی نمی‌شود."))
    try:
        content = base64.b64decode(content_base64, validate=True)
    except (ValueError, binascii.Error):
        frappe.throw(_("دادهٔ پیوست نامعتبر است."))
    if not content or len(content) > MAX_ATTACHMENT_BYTES:
        frappe.throw(_("حجم پیوست باید بین ۱ بایت و ۱۰ مگابایت باشد."))
    from asoud_erp.services.workflow_attachment_content import content_matches_extension

    if not content_matches_extension(content, Path(safe_name).suffix):
        frappe.throw("نوع واقعی فایل با پسوند آن یکسان نیست؛ فایل معتبر نیست.")
    try:
        file_doc = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": safe_name,
                "content": content,
                "attached_to_doctype": "ASOUD Workflow Task",
                "attached_to_name": doc.name,
                "is_private": 1,
            }
        ).insert(ignore_permissions=True)
    except Exception as error:
        # Frappe parses a PDF on save; a damaged one raises a raw pypdf error.
        if type(error).__module__.startswith("pypdf"):
            frappe.throw("فایل پی‌دی‌اف آسیب‌دیده است و خوانده نمی‌شود؛ فایل سالم را دوباره بارگذاری کنید.")
        raise
    return success({"file_url": file_doc.file_url, "file_name": file_doc.file_name, 'name': file_doc.name})


def _validate_response_attachments(fields, values):
    for field in fields:
        value = values.get(field.get("key"))
        if field.get("type") == "Table" and isinstance(value, list):
            for row in value:
                _validate_response_attachments(field.get("columns") or [], row)
        if field.get("type") != "Attachment" or not value:
            continue
        files = frappe.get_all("File", filters={"file_url": value}, pluck="name")
        if not any(frappe.has_permission("File", "read", name) for name in files):
            frappe.throw(_("استفاده از این پیوست برای شما مجاز نیست."), frappe.PermissionError)


def _supplementary_schema(binding):
    """Load the pinned revision's migrated schema and title for a binding."""
    from asoud_erp.services.form_schema import migrate_schema

    revision = frappe.db.get_value(
        "ASOUD Form Revision", binding["revision"], ["name", "form", "schema_json"], as_dict=True)
    if not revision or revision.form != binding["form"]:
        frappe.throw(_("نسخهٔ فرم تکمیلی مرحله در دسترس نیست."))
    schema = migrate_schema(json.loads(revision.schema_json))
    return schema, schema.get("title", "")


def _supplementary_payload(binding, values):
    schema, title = _supplementary_schema(binding)
    return {"form": binding["form"], "revision": binding["revision"], "title": title,
            "schema": schema, "values": values or {}}


def _validate_supplementary_values(binding, company, values, enforce_required):
    from asoud_erp.services.form_schema import validate_values

    schema, _ = _supplementary_schema(binding)
    if not enforce_required:
        schema = without_required(schema)
    return validate_values(schema, values, company)


@frappe.whitelist(methods=["POST"])
@letter_runtime
def complete_workflow_task(
    task: str,
    action: str,
    comment: str | None = None,
    response: str | dict | None = None,
    assignee: str | None = None,
    supplementary_values: str | dict | None = None,
    request_id: str | None = None,
) -> dict:
    from asoud_erp.services.directive_access import reject_generic
    from asoud_erp.services.workflow_secretariat_members import check_actor, marked_instance
    from asoud_erp.services.workflow_task_completion import (
        completion_change_json,
        completion_fingerprint,
        previous_completion,
    )
    _validate_request_id(request_id)
    original = frappe.get_doc("ASOUD Workflow Task", task)
    reject_generic(original)
    scope_instance = frappe.get_doc('ASOUD Workflow Instance', original.workflow_instance)
    replay_only = bool(request_id and action == 'Reassign' and original.assigned_to != frappe.session.user)
    if replay_only:
        _assert_instance_access(scope_instance)
    else:
        _assert_task_owner(original)
    scoped = marked_instance(scope_instance)
    fingerprint = completion_fingerprint(action, comment, response, assignee, supplementary_values)
    instance = frappe.get_doc('ASOUD Workflow Instance', original.workflow_instance, for_update=True)
    current = frappe.get_doc('ASOUD Workflow Task', task, for_update=True)
    if not replay_only:
        _assert_task_owner(current, check_cancelled=False)
    if scoped and current.status != 'Open' and action == 'Complete':
        check_actor(instance, current.workflow_stage, 'Complete', lock=True)
    replay = previous_completion(task, request_id, fingerprint=fingerprint)
    if replay:
        return success(replay)
    if instance.status != 'Running' or instance.current_stage != original.workflow_stage:
        frappe.throw('این وظیفه دیگر در مرحلهٔ جاری یک فرایند فعال نیست؛ وضعیت صفحه را تازه کنید.')
    _assert_task_owner(current)
    original_config = json.loads(stage_for(instance, original.workflow_stage).config_json or '{}')
    versioned_action = original_config.get('action_contract_version') == 1
    if versioned_action:
        from asoud_erp.services.workflow_user_action import assert_writable, handle, prepare

        if action in ('Claim', 'Follow Up', 'Blocked', 'Reassign'):
            return success(handle(task, action, response, comment, assignee, request_id=request_id, fingerprint=fingerprint))
        if action != 'Complete':
            frappe.throw('برای این اقدام فقط ثبت نتیجه و تکمیل مجاز است؛ رد درخواست اصلی از این بخش انجام نمی‌شود.')
    if action not in {"Complete", "Approve", "Reject", "Return"}:
        frappe.throw(_("عمل وظیفهٔ گردش‌کار نامعتبر است."))
    frappe.db.sql("select name from `tabASOUD Workflow Task` where name = %s for update", task)
    doc = current
    _assert_task_owner(doc)
    if doc.status != "Open":
        frappe.throw(_("این وظیفه از پیش انجام شده است."))
    stage = require_stage(instance, doc.workflow_stage)
    config = json.loads(stage.config_json or "{}")
    if versioned_action:
        assert_writable(doc, config)
    from asoud_erp.services.workflow_routes import allowed_actions

    if action not in allowed_actions(stage.stage_type, config):
        frappe.throw(_("این عمل برای این مرحلهٔ گردش‌کار مجاز نیست."))
    if stage.stage_type == "Approval" and instance.started_by == frappe.session.user:
        frappe.throw(_("تأیید درخواست خودتان مجاز نیست."), frappe.PermissionError)
    if not versioned_action and config.get("comment_required") and not (comment or "").strip():
        frappe.throw(_("ثبت نظر برای تصمیم‌گیری الزامی است."))
    if action in {"Reject", "Return"} and not (comment or "").strip():
        frappe.throw(_("ثبت دلیل رد یا بازگشت الزامی است."))
    if action == "Reject" and not config.get("allow_reject", False):
        frappe.throw(_("رد برای این مرحله مجاز نیست."))
    if action == "Return" and not config.get("allow_return", False):
        frappe.throw(_("بازگشت برای این مرحله مجاز نیست."))
    normalized_response = {}
    if action in {"Complete", "Approve"}:
        raw_response = response if response is not None else json.loads(doc.draft_json or "{}")
        if isinstance(raw_response, str):
            raw_response = json.loads(raw_response)
        # The reserved supplementary key is handled separately, not as a form field.
        raw_response = strip_supplementary(raw_response)
        try:
            fields = config.get("form_fields", [])
            if config.get("require_all_fields"):
                fields = [{**field, "required": True} for field in fields if isinstance(field, dict)]
            # A draft carries Auto values the server computed earlier; they are ignored here
            # and recomputed by the template validation below.
            normalized_response = (prepare(doc, config, values=raw_response) if versioned_action
                else normalize_form_response(fields, raw_response, allow_auto=True,
                    projected_tables=instance.reference_doctype == "ASOUD Form Entry"))
            if versioned_action and config['result_mode'] == 'Simple' and config.get('simple_result_style') != 'Report' and normalized_response.get('action_result') != 'done':
                frappe.throw('برای پیگیری یا ثبت مانع، از دکمهٔ ثبت وضعیت اقدام استفاده کنید.')
        except ValueError as error:
            frappe.throw(_(str(error)))
        if not versioned_action:
            validate_link_values(
                config.get("form_fields", []), normalized_response, workflow_company(doc.workflow_instance)
            )
        from asoud_erp.services.workflow_step_validation import (
            request_values_for_instance,
            validate_request_bounds,
        )
        try:
            normalized_response = normalized_response if versioned_action else validate_request_bounds(
                config.get("form_fields", []), request_values_for_instance(frappe, instance), normalized_response)
        except ValueError as error:
            frappe.throw(_(str(error)))
        if stage.stage_type == "User Task" and not versioned_action:
            normalized_response = validate_form_stage_response(instance, stage, normalized_response)
    if not versioned_action:
        _validate_response_attachments(config.get("form_fields", []), normalized_response)
    binding = read_binding(config)
    if binding:
        if supplementary_values is None:
            # The app sends the plain decision path when the user typed nothing;
            # fall back to the saved draft so required fields are still enforced.
            stored = supplementary_of(json.loads(doc.draft_json or "{}"))
            checked = stored["values"] if stored else {}
        else:
            checked = json.loads(supplementary_values) if isinstance(supplementary_values, str) else supplementary_values
            if not isinstance(checked, dict):
                frappe.throw(_("اطلاعات فرم تکمیلی باید یک شیء باشد."))
        checked = _validate_supplementary_values(
            binding, workflow_company(doc.workflow_instance), checked, action == "Approve")
        normalized_response = merge_supplementary(normalized_response, binding, checked)
    # Serialize the final assignee's output with other completions in this instance.
    # Native inserts and task completion share this POST transaction.
    has_open_peer = False
    if action == "Complete" and stage.stage_type == "User Task":
        # The parent and acting task are already locked. Read the other tasks
        # at the current committed revision after a concurrent completion.
        has_open_peer = bool(frappe.db.sql_list(
            "SELECT name FROM `tabASOUD Workflow Task` "
            "WHERE workflow_instance=%s AND workflow_stage=%s AND status='Open' AND name!=%s FOR UPDATE",
            (instance.name, stage.name, doc.name)))
    if (action == "Complete" and stage.stage_type == "User Task" and not has_open_peer
            and config.get("task_purpose", "Existing") != "Existing"):
        from asoud_erp.services.user_task_output import create_output

        output = create_output(doc, instance, config, normalized_response)
        if output:
            _record_activity(doc, "Created Output", f"{output['doctype']}: {output['name']}",
                reference_doctype=output["doctype"], reference_name=output["name"])
    doc.status = "Rejected" if action == "Reject" else "Completed"
    doc.action = action
    doc.comment = (comment or "").strip()
    doc.response_json = json.dumps(normalized_response, ensure_ascii=False)
    doc.completed_on = now_datetime()
    doc.save(ignore_permissions=True)
    completion_activity = _record_activity(doc, action, doc.comment,
        change_json=completion_change_json(request_id, fingerprint=fingerprint))
    def completed_result():
        result = {"task": doc.name, "instance_status": instance.status}
        if request_id:
            frappe.db.set_value('ASOUD Workflow Activity', completion_activity.name, 'change_json',
                completion_change_json(request_id, fingerprint=fingerprint, result=result), update_modified=False)
        return success(result)

    action_labels = {
        "Complete": _("Workflow stage completed"),
        "Approve": _("Workflow request approved"),
        "Reject": _("Workflow request rejected"),
        "Return": _("Workflow request returned for correction"),
    }
    # A multi-approver approval tells the requester only once the stage is decided;
    # a partial approval gets its own notice below.
    waits_for_quorum = stage.stage_type == "Approval" and action == "Approve"
    if not waits_for_quorum:
        _notify_user(
            instance.started_by,
            action_labels[action],
            instance,
            message=doc.comment or stage.stage_title,
        )
    if action == "Reject":
        frappe.db.set_value(
            "ASOUD Workflow Task",
            {
                "workflow_instance": instance.name,
                "workflow_stage": stage.name,
                "status": "Open",
            },
            "status",
            "Cancelled",
            update_modified=False,
        )
        reject_target = _next_stage(instance, stage.name, action)
        if reject_target:
            _activate_stage(instance, reject_target, source_task=doc)
        else:
            instance.status = "Rejected"
            instance.completed_on = now_datetime()
            instance.save(ignore_permissions=True)
        return completed_result()
    if action == "Return":
        frappe.db.set_value(
            "ASOUD Workflow Task",
            {
                "workflow_instance": instance.name,
                "workflow_stage": stage.name,
                "status": "Open",
            },
            "status",
            "Cancelled",
            update_modified=False,
        )
        return_target = _next_stage(instance, stage.name, action)
        if return_target:
            _activate_stage(instance, return_target, source_task=doc)
        else:
            try:
                previous_stage = select_return_stage(
                    _completed_task_rows(instance, exclude_task=doc.name)
                )
            except ValueError as error:
                frappe.throw(_(str(error)))
            _activate_stage(instance, stage_for(instance, previous_stage))
        return completed_result()
    if stage.stage_type == "Approval":
        from asoud_erp.services.workflow_approval_quorum import (
            decision_counts,
            normalize_mode,
            required_approvals,
            stage_reached_quorum,
        )

        mode = normalize_mode(config)
        # The instance row is locked for update above, so no other completion of
        # this stage can interleave between the count and the stage activation.
        # Only the current round (the most recent activation) counts: a Return
        # route can re-activate this stage with a fresh set of tasks. The
        # deciding task's assigned_on is the current activation time.
        # A locking read sees the other approver's committed decision. A plain
        # read uses the transaction's start snapshot, so two simultaneous
        # approvers would each see the other's task still Open and the stage
        # would never advance. Bounded by the assignee cap per round.
        round_tasks = frappe.db.sql(
            "select status, action, assigned_on, completed_on from `tabASOUD Workflow Task` "
            "where workflow_instance=%s and workflow_stage=%s and status in ('Open', 'Completed') "
            "for update",
            (instance.name, stage.name),
            as_dict=True,
        )
        total, approved = decision_counts([dict(t) for t in round_tasks], doc.assigned_on)
        try:
            if not stage_reached_quorum(mode, total, approved):
                # The other approvers keep their Open tasks: the stage advances
                # only when the decision mode is satisfied.
                from asoud_erp.services.digits import to_persian_digits

                needed = required_approvals(mode, total)
                partial = f"تأیید ثبت شد؛ برای ادامهٔ مرحله {to_persian_digits(needed - approved)} تأیید دیگر لازم است."
                _record_activity(doc, "Approve", partial)
                _notify_user(instance.started_by, "یک تأیید ثبت شد؛ درخواست هنوز در مرحلهٔ تأیید است", instance,
                             message=partial)
                return completed_result()
        except ValueError as error:
            frappe.throw(_(str(error)))
        _notify_user(
            instance.started_by,
            action_labels[action],
            instance,
            message=doc.comment or stage.stage_title,
        )
        frappe.db.set_value(
            "ASOUD Workflow Task",
            {"workflow_instance": instance.name, "workflow_stage": stage.name, "status": "Open"},
            "status",
            "Cancelled",
            update_modified=False,
        )
    elif has_open_peer:
        # A User Task stage with several assignees advances only when every
        # assignee has completed their task.
        return completed_result()
    next_stage = _next_stage(instance, stage.name, action)
    if not next_stage:
        frappe.throw(_("گردش‌کار مرحلهٔ بعدی ندارد."))
    _activate_stage(instance, next_stage, source_task=doc)
    return completed_result()


def next_keyset_cursor(names, page_size: int):
    """Return the keyset cursor for the next page of due tasks, or None to stop.

    `names` is one page of task names ordered by name. A full page means more
    rows may exist, so the cursor is the last name read; a short page (or an
    empty one) ends the run. The cursor advances by name, so a task whose
    status changes while it is processed is neither re-read nor skipped.
    """
    names = list(names)
    if len(names) < page_size:
        return None
    return names[-1]


def _deadline_task_names(filters):
    """Yield due task names in bounded keyset pages, ordered by name.

    One scheduler run must never load every open task into memory. Each page
    reads at most ``DEADLINE_BATCH`` names; the keyset cursor (last name read)
    advances forward, so the set of tasks processed is identical to an
    unbounded read while no single query pulls more than one page.
    """
    from asoud_erp.services.workflow_history_limits import DEADLINE_BATCH

    cursor = None
    while True:
        page_filters = dict(filters)
        if cursor is not None:
            page_filters["name"] = [">", cursor]
        page = frappe.get_all(
            "ASOUD Workflow Task",
            filters=page_filters,
            pluck="name",
            order_by="name asc",
            limit_page_length=DEADLINE_BATCH,
        )
        for name in page:
            yield name
        cursor = next_keyset_cursor(page, DEADLINE_BATCH)
        if cursor is None:
            return


@letter_runtime
def process_workflow_deadlines() -> None:
    """Send one reminder/escalation per open task; invoked by the minute scheduler."""
    from frappe.utils import get_datetime

    from asoud_erp.services.workflow_secretariat_members import marked_instance

    current = now_datetime()
    for name in _deadline_task_names({
        "status": "Open",
        "reminder_on": ["<=", current],
        "due_on": [">", current],
        "reminder_sent_on": ["is", "not set"],
    }):
        frappe.db.savepoint("asoud_deadline_reminder")
        try:
            instance_name = frappe.db.get_value('ASOUD Workflow Task', name, 'workflow_instance')
            instance = frappe.get_doc('ASOUD Workflow Instance', instance_name, for_update=True)
            task = frappe.get_doc('ASOUD Workflow Task', name, for_update=True)
            current = now_datetime()
            if task.status != 'Open' or task.reminder_sent_on or not task.reminder_on or not task.due_on:
                continue
            if get_datetime(task.reminder_on) > current or get_datetime(task.due_on) <= current:
                continue
            if marked_instance(instance):
                continue
            if task.get('directive_kind'):
                from asoud_erp.api.v1.directives import notify_reminder
                notify_reminder(task)
                continue
            if instance.status != 'Running' or instance.current_stage != task.workflow_stage:
                continue
            _notify_user(
                task.assigned_to,
                _("Workflow task is nearing its deadline"),
                instance,
                message=task.task_title,
            )
            task.reminder_sent_on = current
            task.save(ignore_permissions=True)
        except Exception:
            frappe.db.rollback(save_point="asoud_deadline_reminder")
            frappe.log_error(title=f"Workflow deadline reminder failed for task {name}")

    for name in _deadline_task_names({
        "status": "Open",
        "due_on": ["<=", current],
        "escalated_on": ["is", "not set"],
    }):
        frappe.db.savepoint("asoud_deadline_overdue")
        try:
            instance_name = frappe.db.get_value('ASOUD Workflow Task', name, 'workflow_instance')
            instance = frappe.get_doc('ASOUD Workflow Instance', instance_name, for_update=True)
            task = frappe.get_doc('ASOUD Workflow Task', name, for_update=True)
            current = now_datetime()
            if task.status != 'Open' or task.escalated_on or not task.due_on or get_datetime(task.due_on) > current:
                continue
            if marked_instance(instance):
                continue
            if task.get("directive_kind"):
                from asoud_erp.api.v1.directives import notify_overdue
                notify_overdue(task)
                continue
            if instance.status != 'Running' or instance.current_stage != task.workflow_stage:
                continue
            stage = require_stage(instance, task.workflow_stage)
            config = json.loads(stage.config_json or "{}")
            if config.get('action_contract_version') == 1:
                from asoud_erp.services.workflow_user_action import escalate

                escalate(name, current)
                continue
            _notify_user(
                task.assigned_to,
                _("Workflow task is overdue"),
                instance,
                message=task.task_title,
            )
            escalation_users = _scoped_role_users(config.get("escalation_roles") or [], instance)
            for user in escalation_users:
                _notify_user(
                    user,
                    _("Workflow task requires escalation"),
                    instance,
                    message=f"{task.task_title}: {task.assigned_to}",
                )
            if config.get("reassign_on_overdue") and escalation_users:
                previous = task.assigned_to
                task.assigned_to = escalation_users[0]
                _record_activity(
                    task,
                    "Escalated",
                    _("Reassigned from {0} to {1}").format(previous, task.assigned_to),
                )
            task.escalated_on = current
            task.save(ignore_permissions=True)
        except Exception:
            frappe.db.rollback(save_point="asoud_deadline_overdue")
            frappe.log_error(title=f"Workflow deadline overdue failed for task {name}")
