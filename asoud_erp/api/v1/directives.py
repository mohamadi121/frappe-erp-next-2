"""Directive adapter over Internal Communication and the existing task/audit store.

No native ERP document is posted here. The protected inactive definition labels
adapter-owned tasks; it is deliberately not published as a generic workflow.
"""
import base64
import hashlib
import html
import json
import re
from pathlib import Path

import frappe
from frappe.utils import (
    get_datetime,
    get_fullname,
    get_system_timezone,
    getdate,
    now_datetime,
    nowdate,
    strip_html,
)

from asoud_erp.api.v1.responses import failure, success
from asoud_erp.services.directive_access import (
    ADAPTER_PREFIX,
    COMMUNICATION,
    action_task_allowed,
    active_user,
    can_read,
    has_execution_grant,
    selected_file_office,
    service_write,
)
from asoud_erp.services.directive_action_grants import allowed as action_grants
from asoud_erp.services.directive_action_grants import permits as permits_action
from asoud_erp.services.directive_action_grants import task_kinds
from asoud_erp.services.directive_paging import (
    HISTORY_SQL,
    history_limits,
    matching_revision,
    review_index,
    site_iso_datetime,
    site_naive_datetime,
)
from asoud_erp.services.request_access import require_company
from asoud_erp.services.system_admin import is_system_admin


def _data(value):
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except (ValueError, RecursionError):
        frappe.throw("اطلاعات ارسالی معتبر نیست.")
    if not isinstance(value, dict):
        frappe.throw("اطلاعات ارسالی معتبر نیست.")
    return value


def _employee(company, user=None):
    """The acting personnel row. A system administrator without a personnel file acts with a
    virtual row (no Employee is created): directives are issued by an account, not by a file."""
    from asoud_erp.services.request_access import company_access

    require_company(company)
    user = user or frappe.session.user
    if not company_access(company, user) or not active_user(user):
        frappe.throw("حساب فعال لازم است.", frappe.PermissionError)
    row = frappe.db.get_value("Employee", {"company": company, "user_id": user,
        "status": "Active"}, ["name", "employee_name", "department", "designation", "reports_to"], as_dict=True)
    from asoud_erp.services.form_execution.exit import ended_employees

    if row and ended_employees(company, [row.name]):
        row = None
    if not row and is_system_admin(user):
        return frappe._dict(name=None, employee_name=get_fullname(user), department=None,
                            designation=None, reports_to=None)
    if not row:
        frappe.throw("پرسنل فعال این سازمان به حساب متصل نیست.", frappe.PermissionError)
    return row


def _people(company, sender=None, candidate_ids=None):
    """Who the sender may direct: the whole company for a system administrator (global scope),
    otherwise the sender's active direct reports."""
    sender = sender or frappe.session.user
    from asoud_erp.services.form_execution.exit import ended_employees

    # A former/disabled issuer must not remain a source of new assignments.
    try:
        sender_employee = _employee(company, sender)
    except frappe.PermissionError:
        return []
    if not has_execution_grant(sender, company):
        return []
    if candidate_ids is not None and not candidate_ids:
        return []
    filters = {"company": company, "status": "Active", "user_id": ["is", "set"] if candidate_ids is None else ["in", list(candidate_ids)]}
    if not is_system_admin(sender):
        filters['reports_to'] = sender_employee.name
    rows = frappe.get_all("Employee", filters=filters,
        fields=["name", "user_id", "employee_name", "department", "designation"],
        order_by='employee_name asc, name asc', limit_page_length=0)
    ended = ended_employees(company, [row.name for row in rows])
    enabled = set(frappe.get_all('User', filters={
        'name': ['in', list({row.user_id for row in rows})], 'enabled': 1}, pluck='name')) if rows else set()
    return [dict(id=r.user_id, name=r.employee_name, department=r.department or "",
        position=r.designation or "") for r in rows if r.user_id in enabled
        and r.name not in ended and r.user_id not in {sender, frappe.session.user}
        and has_execution_grant(r.user_id, company) and permits_action(r.user_id, company, "report")]


def _person(user):
    return dict(id=user, name=get_fullname(user))


def _policy():
    from asoud_erp.api.v1.workflow_runtime import ALLOWED_ATTACHMENT_EXTENSIONS, MAX_ATTACHMENT_BYTES
    return dict(max_bytes=MAX_ATTACHMENT_BYTES,
        max_count=int(frappe.get_meta(COMMUNICATION).max_attachments or 20),
        extensions=sorted(ALLOWED_ATTACHMENT_EXTENSIONS))


def _get(name, company, lock=False):
    if not isinstance(name, str) or not frappe.db.exists(COMMUNICATION, name):
        frappe.throw("اجازه مشاهده این دستور را ندارید.", frappe.PermissionError)
    doc = frappe.get_doc(COMMUNICATION, name)
    company = company or doc.company
    _employee(company)
    if doc.communication_type != "Directive" or doc.company != company or not can_read(doc):
        frappe.throw("اجازه مشاهده این دستور را ندارید.", frappe.PermissionError)
    if lock:
        doc = frappe.get_doc(COMMUNICATION, name, for_update=True)
        if doc.company != company or doc.communication_type != 'Directive' or not can_read(doc):
            frappe.throw("اجازه مشاهده این دستور را ندارید.", frappe.PermissionError)
    return doc


def _active(doc):
    return [r for r in doc.recipients if r.recipient_type == "To" and r.directive_state != "Transferred"]


def _own(doc):
    return next((r for r in _active(doc) if r.user == frappe.session.user), None)


def _tasks(doc):
    if not doc.workflow_instance:
        return []
    return frappe.get_all("ASOUD Workflow Task", filters={"workflow_instance": doc.workflow_instance},
        fields=["name", "assigned_to", "status", "directive_kind", "directive_subject_task",
                "response_json", "action", "comment", "completed_on", "creation"],
        order_by="creation asc, name asc", limit_page_length=0)


def _actions(doc):
    grants = action_grants(frappe.session.user, doc.company)
    result = [action for action in _native_actions(doc)
              if permits_action(frappe.session.user, doc.company, action, grants=grants, resolved=True)]
    if 'issue' in result and ('save_draft' not in result or not {'Review', 'Close'}.issubset(task_kinds(frappe.session.user, doc.company))):
        result.remove('issue')
    if set(result).intersection({'save_draft', 'report'}):
        result.extend(action for action in ('upload', 'discard_attachment')
            if permits_action(frappe.session.user, doc.company, action, grants=grants, resolved=True))
    return result


def _native_actions(doc):
    from asoud_erp.services.office_permission_scope import has_grant

    read_action = ['mark_read'] if doc.status != 'Draft' and not doc.get('directive_discarded') and any(
        r.user == frappe.session.user and not r.read_at for r in doc.recipients) else []
    if not has_grant(frappe.session.user, doc.company, COMMUNICATION, 'write'):
        return read_action
    issuer = doc.sender == frappe.session.user
    from asoud_erp.services.directive_access import oversight
    observer = oversight(doc.company)
    if doc.get('directive_discarded'):
        return []
    if doc.status == "Draft":
        return ["save_draft", "issue", "discard_draft"] if issuer else []
    if doc.status == 'Closed':
        has_open_tasks = frappe.db.exists('ASOUD Workflow Task', {
            'workflow_instance': doc.workflow_instance or '', 'status': 'Open'})
        return [*read_action, 'archive'] if issuer and not has_open_tasks else read_action
    if doc.status != "Sent":
        return read_action
    result = [*read_action, 'cancel', 'extend'] if issuer else read_action
    own = _own(doc)
    if own and own.directive_state in ("Pending", "Returned", "In Progress"):
        result.extend(["report", "progress"])
        if own.directive_state == "Pending":
            result.append("start")
        if doc.allow_transfer:
            result.append("transfer")
    if issuer and _active(doc) and all(r.directive_state == "Approved" for r in _active(doc)):
        if not frappe.db.exists("ASOUD Workflow Task", {"workflow_instance": doc.workflow_instance,
            "status": "Open", "directive_kind": ["!=", "Close"]}):
            result.append("close")
    if issuer and any(r.directive_state in ("Pending", "Returned", "In Progress") for r in _active(doc)):
        result.append("transfer")
    if 'transfer' in result and not (can_read(doc, doc.sender) and has_execution_grant(doc.sender, doc.company)
            and permits_action(doc.sender, doc.company, 'transfer')):
        result.remove('transfer')
    return result


def _file_row(doc):
    return dict(id=doc.name, filename=doc.file_name, size=doc.file_size or 0,
                content_type=Path(doc.file_name or "").suffix, staged=doc.attached_to_field == "directive_pending")


def _file_docs(doctype, name, field=None):
    filters = {"attached_to_doctype": doctype, "attached_to_name": name, "is_private": 1}
    if field:
        filters["attached_to_field"] = field
    if field == "directive_pending":
        filters["owner"] = frappe.session.user
    return (frappe.get_doc("File", n) for n in frappe.get_all(
        "File", filters=filters, pluck="name", limit_page_length=0))


def _files(doctype, name, field=None):
    from asoud_erp.services.directive_access import file_permission

    return [_file_row(file) for file in _file_docs(doctype, name, field)
            if file_permission(file, permission_type="read") is True]


def _state(doc):
    states = [r.directive_state for r in _active(doc)]
    if doc.status != "Sent":
        return doc.status
    if states and all(s == "Approved" for s in states):
        return "Approved"
    if "Awaiting Review" in states:
        return "Awaiting Review"
    if "Returned" in states:
        return "Returned"
    return "Issued" if states and all(s == "Pending" for s in states) else "In Progress"


def _task_metrics(status, sender, members, tasks, user, can_execute, current, allowed_kinds=None):
    """One card per directive, with actual open task due dates (not device time)."""
    actionable = [task for task in tasks if can_execute and (allowed_kinds is None or task.directive_kind in allowed_kinds)
                  and action_task_allowed(status, sender, members, task, user)]
    # The issuer tracks overdue execution in addition to their own review/close.
    # Recipients only track their own actionable tasks, not another executor's data.
    overdue_tasks = [task for task in tasks if (task.assigned_to == user or sender == user)
                     and action_task_allowed(status, sender, members, task, task.assigned_to)
                     and task.due_on and get_datetime(task.due_on) < current]
    return bool(actionable), bool(overdue_tasks)


def _view(doc, *, summary=False, paged_choices=False):
    from asoud_erp.services.directive_details import progress

    percentages, overall, activity = ({}, None, {}) if summary else progress(doc, frappe.session.user)
    last_action = doc.modified
    if not summary and doc.workflow_instance:
        latest = frappe.db.get_value('ASOUD Workflow Activity',
            {'workflow_instance': doc.workflow_instance}, 'created_on', order_by='created_on desc')
        if latest and (not last_action or get_datetime(latest) > get_datetime(last_action)):
            last_action = latest
    issuer = doc.sender == frappe.session.user
    original = None if summary or not doc.workflow_instance else frappe.db.get_value(
        'ASOUD Workflow Instance', doc.workflow_instance, 'started_by')
    used = {r.user for r in doc.recipients} | {doc.sender}
    actions = _actions(doc)
    tasks = frappe.get_all('ASOUD Workflow Task', filters={
        'workflow_instance': doc.workflow_instance, 'status': 'Open'},
        fields=['assigned_to', 'status', 'directive_kind', 'due_on'], limit_page_length=0) if doc.workflow_instance else []
    needs_action, overdue = _task_metrics(doc.status, doc.sender, doc.recipients, tasks,
        frappe.session.user, has_execution_grant(frappe.session.user, doc.company), now_datetime(),
        task_kinds(frappe.session.user, doc.company))
    overdue_users = {task.assigned_to for task in tasks if task.directive_kind == 'Report'
        and task.due_on and get_datetime(task.due_on) < now_datetime()
        and action_task_allowed(doc.status, doc.sender, doc.recipients, task, task.assigned_to)}
    people = (_people(doc.company, doc.sender)
              if not summary and not paged_choices and "transfer" in actions else [])
    if not people and not paged_choices and "transfer" in actions:
        actions.remove("transfer")
    return dict(id=doc.name, number=doc.name, company=doc.company, subject=doc.subject or "",
        body="" if summary else doc.content or "", priority=doc.priority, status=_state(doc), version=doc.directive_version,
        confidential=bool(doc.confidential), discarded=bool(doc.get('directive_discarded')), progress=overall,
        issuer_available=None if summary else can_read(doc, doc.sender) and has_execution_grant(doc.sender, doc.company)
            and {'Review', 'Close'}.issubset(task_kinds(doc.sender, doc.company)),
        last_action_at=site_iso_datetime(last_action, get_system_timezone()),
        is_draft=doc.status == "Draft", issuer=_person(doc.sender),
        original_issuer=_person(original) if original and original != doc.sender else None, current_user_id=frappe.session.user,
        today=nowdate(), issue_date=str(doc.issued_on or "")[:10] or None,
        due_date=str(doc.due_date or "") or None, allow_transfer=bool(doc.allow_transfer),
        reminder_at=site_iso_datetime(doc.reminder_at, get_system_timezone()),
        allowed_actions=actions, all_reports_approved=bool(_active(doc)) and all(r.directive_state == "Approved" for r in _active(doc)),
        transfer_choices=[r for r in people if r['id'] not in used] if "transfer" in actions else [],
        executors=[dict(person=_person(r.user), status=r.directive_state or "Pending",
            progress=percentages.get(r.user), read_at=site_iso_datetime(r.read_at, get_system_timezone()),
            started_at=site_iso_datetime(activity.get(r.user, {}).get('started_at'), get_system_timezone()),
            last_report_at=site_iso_datetime(activity.get(r.user, {}).get('last_report_at'), get_system_timezone()),
            review_note=activity.get(r.user, {}).get('review_note', ''),
            is_primary=r.user == doc.primary_executor,
            overdue=r.user in overdue_users)
            for r in doc.recipients if issuer or observer or r.user == frappe.session.user],
        attachments=[] if summary else _files(COMMUNICATION, doc.name, "directive"),
        staged_attachments=[] if summary or not set(actions).intersection({'save_draft', 'report'}) else
            _files(COMMUNICATION, doc.name, 'directive_pending'), file_policy=None if summary else _policy(),
        workflow_instance=doc.workflow_instance or "", incoming=doc.status!='Draft' and any(r.user==frappe.session.user for r in doc.recipients),
        sent=issuer or any(r.user==frappe.session.user and r.directive_state=='Transferred' for r in doc.recipients), archived=doc.status in ("Archived", "Cancelled"), open=doc.status == "Sent",
        overdue=overdue, needs_action=needs_action,
        creation=str(doc.creation), sender=get_fullname(doc.sender))


def replay_completed(action, payload, data, *, receipt_directive=None):
    """Re-authorize the result with current access, never rerun the write."""
    if action == "recover":
        from asoud_erp.services.directive_recovery import authority

        company, name = payload.get("company"), payload.get("directive")
        if not authority(company) or not name or receipt_directive != name or not isinstance(data, dict):
            return None
        scope = frappe.db.get_value(COMMUNICATION, name, ["company", "communication_type"], as_dict=True)
        return {"completed": True} if (scope and scope.company == company
            and scope.communication_type == "Directive") else None
    acknowledgements = {"issue", "start", "report", "review", "transfer", "close", "archive", "discard_draft", "mark_read", "discard_attachment", "cancel", "extend"}
    if action not in acknowledgements | {"save_draft", "upload", "upload_attachment"} or not isinstance(data, dict):
        return None
    company = payload.get("company")
    actor = frappe.session.user
    if not isinstance(company, str) or not company or not active_user(actor):
        return None
    if not selected_file_office(company, actor, lock=True):
        return None
    from asoud_erp.services.request_access import company_access

    if not company_access(company, actor) or not permits_action(actor, company, 'upload' if action == 'upload_attachment' else action):
        return None
    attachment = action in {"upload", "upload_attachment"}
    name = payload.get("directive") if attachment else data.get("id")
    if not isinstance(name, str) or not name or (receipt_directive is not None and receipt_directive != name):
        return None
    if action != "save_draft" and name != payload.get("directive"):
        return None
    if action == "save_draft":
        draft = payload.get("payload")
        if isinstance(draft, str):
            try:
                draft = json.loads(draft)
            except (ValueError, RecursionError):
                return None
        if not isinstance(draft, dict) or (draft.get("id") and draft["id"] != name):
            return None
    try:
        doc = frappe.get_doc(COMMUNICATION, name, for_update=True)
        if doc.company != company or doc.communication_type != "Directive" or not can_read(doc, actor):
            return None
        if attachment:
            from asoud_erp.services.directive_access import directive_for, file_permission

            if not isinstance(data.get("id"), str) or not data["id"]:
                return None
            file = frappe.get_doc("File", data["id"])
            parent = directive_for(file)
            if parent and parent.name == name and file_permission(file, actor, "read"):
                return _file_row(file)
            return None
    except (frappe.DoesNotExistError, frappe.PermissionError):
        return None
    if action == "save_draft":
        if doc.sender != actor or type(data.get("version")) is not int:
            return None
        return {"id": name, "version": data["version"]}
    return {"id": name}


@frappe.whitelist()
def receipt_status(company, request_key):
    """Read an actor's committed acknowledgement, never the saved payload or file."""
    _employee(company)
    actor = frappe.session.user
    from asoud_erp.services.office_permission_scope import has_grant

    if not selected_file_office(company, actor) or not has_grant(actor, company, COMMUNICATION, 'read'):
        frappe.throw('دفتر یا مجوز فعلی معتبر نیست.', frappe.PermissionError)
    if not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", request_key):
        frappe.throw('شناسه درخواست معتبر نیست.')
    key = hashlib.sha256(f"{actor}:{request_key}".encode()).hexdigest()
    receipt = frappe.db.get_value('ASOUD Directive Receipt', key, ['actor', 'directive'], as_dict=True)
    if not receipt or receipt.actor != actor:
        return success({'state': 'unknown'})
    # Do not distinguish deleted/inaccessible/other-office records.
    doc = frappe.db.get_value(COMMUNICATION, receipt.directive, ['company', 'communication_type'], as_dict=True)
    if not doc or doc.company != company or doc.communication_type != 'Directive':
        return success({'state': 'unknown'})
    try:
        directive = _get(receipt.directive, company)
    except (frappe.DoesNotExistError, frappe.PermissionError):
        from asoud_erp.services.directive_recovery import authority
        return success({'state': 'completed'} if authority(company) else {'state': 'unavailable'})
    return success({'state': 'completed', 'id': directive.name})


def _mutation(action, payload, request_key, fn):
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(request_key or "")):
        frappe.throw("شناسه درخواست معتبر نیست.")
    actor = frappe.session.user
    if actor == "Guest":
        frappe.throw("ورود به حساب لازم است.", frappe.PermissionError)
    from asoud_erp.services.office_permission_scope import has_grant

    company = payload.get('company')
    _employee(company)
    from asoud_erp.services.communication_access import office

    if office(actor) != company:
        frappe.throw('دفتر فعال تغییر کرده است؛ اطلاعات را دوباره دریافت کنید.', frappe.PermissionError)
    grant = ('read' if action == 'mark_read' else
        'create' if action == 'save_draft' and not payload.get('payload', {}).get('id') else 'write')
    if not all(has_grant(actor, company, COMMUNICATION, item) for item in ('read', grant)) or not permits_action(actor, company, action):
        frappe.throw('مجوز اقدام روی دستورات این دفتر را ندارید.', frappe.PermissionError)
    name = payload.get('directive') or (payload.get('payload', {}).get('id') if action == 'save_draft' else None)
    if action == 'recover':
        from asoud_erp.services.directive_recovery import _require
        _require(company)
    elif name:
        _get(name, company)
    # Serialize retries and actions by this actor; document locks serialize peers.
    frappe.db.sql("select name from `tabUser` where name=%s for update", actor)
    key = hashlib.sha256(f"{actor}:{request_key}".encode()).hexdigest()
    digest = hashlib.sha256(json.dumps([action, payload], sort_keys=True, default=str).encode()).hexdigest()
    if frappe.db.exists("ASOUD Directive Receipt", key):
        receipt = frappe.get_doc("ASOUD Directive Receipt", key)
        if receipt.actor != actor or receipt.payload_hash != digest:
            frappe.throw("شناسه تکراری با اطلاعات متفاوت ارسال شده است.")
        try:
            stored = json.loads(receipt.result_json)
        except (TypeError, ValueError, RecursionError):
            stored = None
        result = replay_completed(action, payload, stored, receipt_directive=receipt.directive)
        if result is None:
            return failure("REPLAY_RESULT_UNAVAILABLE", "نتیجهٔ ثبت قبلی قابل بازیابی نیست؛ عملیات دوباره اجرا نشد.")
        return success(result)
    with service_write():
        result, doc = fn()
        frappe.get_doc(dict(doctype="ASOUD Directive Receipt", request_key=key, actor=actor,
            directive=doc.name, payload_hash=digest, result_json=json.dumps(result, default=str))).insert(ignore_permissions=True)
    return success(result)


def _audit(doc, action, comment="", task=None):
    if doc.workflow_instance:
        frappe.get_doc(dict(doctype="ASOUD Workflow Activity", workflow_instance=doc.workflow_instance,
            workflow_task=task, actor=frappe.session.user, action=action, comment=comment,
            created_on=now_datetime())).insert(ignore_permissions=True)
    else:
        doc.add_comment("Info", text=html.escape(action + (": " + comment if comment else "")))


def _notify(doc, user, title):
    from asoud_erp.services.daily_work import insert_notification

    return insert_notification(dict(doctype="Notification Log", for_user=user, from_user=frappe.session.user,
        subject=title[:140], document_type="ASOUD Workflow Instance", document_name=doc.workflow_instance,
        type="Alert"))


def _stage(doc, kind):
    return frappe.db.get_value("ASOUD Workflow Stage", {"workflow_definition":
        frappe.db.get_value("ASOUD Workflow Instance", doc.workflow_instance, "workflow_definition"),
        "stage_subtype": kind}, "name")


def _task_recipient(doc, user, kind):
    try:
        _employee(doc.company, user)
    except frappe.PermissionError:
        return False
    return (can_read(doc, user) and has_execution_grant(user, doc.company)
            and kind in task_kinds(user, doc.company)
            and (user == doc.sender if kind in ('Review', 'Close') else
                 any(row.user == user and row.directive_state in ('Pending', 'In Progress', 'Returned')
                     for row in _active(doc))))


def _new_task(doc, user, kind, subject_task=None, *, defer=False):
    # The directive lock serializes lifecycle changes; lock the account before eligibility.
    frappe.db.get_value('User', user, 'name', for_update=True)
    if not _task_recipient(doc, user, kind):
        if defer or kind in ('Review', 'Close'):
            _audit(doc, 'انتظار تعیین مسئول مجاز', kind)
            return None
        frappe.throw('گیرنده وظیفه فعال یا مجاز نیست.', frappe.PermissionError)
    existing = frappe.db.get_value('ASOUD Workflow Task', {
        'workflow_instance': doc.workflow_instance, 'assigned_to': user, 'directive_kind': kind,
        'directive_subject_task': subject_task or ['is', 'not set'], 'status': 'Open'}, 'name')
    if existing:
        return frappe.get_doc('ASOUD Workflow Task', existing)

    title = {'Report':'گزارش دستور','Review':'بررسی گزارش','Close':'تأیید نهایی دستور'}[kind]
    if kind == 'Report' and any(r.user==user and r.directive_state=='Returned' for r in doc.recipients):
        title = 'درخواست اصلاح گزارش دستور'
    task = frappe.get_doc(dict(doctype="ASOUD Workflow Task", workflow_instance=doc.workflow_instance,
        workflow_stage=_stage(doc, kind), task_title=f"{title}: {doc.subject}"[:140],
        assigned_to=user, status="Open", assigned_on=now_datetime(),
        due_on=f"{doc.due_date} 23:59:59" if kind == 'Report' and doc.due_date else None,
        reminder_on=doc.reminder_at if kind=='Report' and doc.reminder_at and get_datetime(doc.reminder_at)>now_datetime() else None,
        directive_kind=kind, directive_subject_task=subject_task)).insert(ignore_permissions=True)
    _notify(doc, user, task.task_title)
    _audit(doc, 'تخصیص وظیفه', task=task.name)
    return task


def _finish(task, action, response=None, comment=""):
    task.status = "Completed"
    task.action, task.comment = action, comment
    task.completed_on = now_datetime()
    if response is not None:
        task.response_json = json.dumps(response, ensure_ascii=False)
    task.save(ignore_permissions=True)


def _open_task(doc, user, kind):
    name = frappe.db.get_value("ASOUD Workflow Task", {"workflow_instance": doc.workflow_instance,
        "assigned_to": user, "directive_kind": kind, "status": "Open"}, "name")
    if not name and kind in ('Report', 'Close') and _task_recipient(doc, user, kind):
        return _new_task(doc, user, kind)
    if not name:
        frappe.throw("اقدام باز برای این کاربر وجود ندارد.")
    return frappe.get_doc("ASOUD Workflow Task", name, for_update=True)


def _bind(doc, ids, task=None):
    if ids is not None and (not isinstance(ids, list) or any(not isinstance(item, str) or not item for item in ids)):
        frappe.throw('شناسه پیوست‌ها معتبر نیست.')
    ids = list(dict.fromkeys(ids or []))
    policy = _policy()
    if policy['max_count'] and len(ids) > policy['max_count']:
        frappe.throw("تعداد پیوست‌ها بیش از حد مجاز است.")
    for name in ids:
        f = frappe.get_doc("File", name, for_update=True)
        if not f.is_private or f.attached_to_doctype != COMMUNICATION or f.attached_to_name != doc.name:
            frappe.throw("پیوست متعلق به این دستور نیست.", frappe.PermissionError)
        if f.attached_to_field not in ('directive', 'directive_pending'):
            frappe.throw('پیوست موقت کنار گذاشته شده است.')
        if f.attached_to_field != "directive" and f.owner != frappe.session.user:
            frappe.throw("پیوست متعلق به شما نیست.", frappe.PermissionError)
        if task and f.attached_to_field == "directive":
            frappe.throw("پیوست اصلی دستور قابل انتقال به گزارش نیست.")
        f.attached_to_doctype = "ASOUD Workflow Task" if task else COMMUNICATION
        f.attached_to_name = task.name if task else doc.name
        f.attached_to_field = "directive_report" if task else "directive"
        f.save(ignore_permissions=True)
    if not task:
        # Remove from the form, not from storage: pending files remain owner-only.
        for f in _file_docs(COMMUNICATION, doc.name, "directive"):
            if f.name not in ids:
                f.attached_to_field = "directive_pending"
                f.save(ignore_permissions=True)


@frappe.whitelist()
def options(company, include_people=True):
    _employee(company)
    from asoud_erp.services.office_permission_scope import has_grant

    if not has_grant(frappe.session.user, company, COMMUNICATION, 'read'):
        frappe.throw('مجوز مشاهده دستورات این دفتر را ندارید.', frappe.PermissionError)
    grants = action_grants(frappe.session.user, company)
    actions = [action for action in ('save_draft', 'issue') if permits_action(
        frappe.session.user, company, action, grants=grants, resolved=True)
        and has_grant(frappe.session.user, company, COMMUNICATION, 'create')
        and (action == 'save_draft' or has_grant(frappe.session.user, company, COMMUNICATION, 'write'))]
    if 'issue' in actions and ('save_draft' not in actions or not {'Review', 'Close'}.issubset(
            task_kinds(frappe.session.user, company))):
        actions.remove('issue')
    people = _people(company) if 'save_draft' in actions and str(include_people).lower() in {'true', '1'} else []
    return success(dict(people=people, priorities=[dict(value=value, label=label) for value,label in
        [("Medium","عادی"),("High","مهم"),("Urgent","فوری")]],
        allowed_actions=actions,
        today=nowdate(), file_policy=_policy()))


@frappe.whitelist()
def get_directive(company, directive, paged_choices=False):
    return success(_view(_get(directive, company), paged_choices=str(paged_choices).lower() in {'true', '1'}))


@frappe.whitelist()
def list_directive_people(company, query='', start=0, page_length=50, directive=None):
    actor = _employee(company)
    from asoud_erp.services.directive_people import page
    from asoud_erp.services.office_permission_scope import has_grant

    if not has_grant(frappe.session.user, company, COMMUNICATION, 'read'):
        frappe.throw('مجوز مشاهده دستورات این دفتر را ندارید.', frappe.PermissionError)
    if not has_execution_grant(frappe.session.user, company) or (not directive and not permits_action(frappe.session.user, company, 'save_draft')):
        frappe.throw('مجوز انتخاب مجری را ندارید.', frappe.PermissionError)
    sender, manager, excluded = frappe.session.user, actor.name, []
    if directive:
        doc = _get(directive, company)
        if 'transfer' not in _actions(doc):
            frappe.throw('انتقال مسئولیت مجاز نیست.', frappe.PermissionError)
        sender = doc.sender
        manager = _employee(company, sender).name
        if not has_execution_grant(sender, company):
            frappe.throw('صادرکننده دیگر مجوز تخصیص وظیفه ندارد.', frappe.PermissionError)
        excluded = [row.user for row in doc.recipients]
    if is_system_admin(sender):
        manager = None
    return success(page(company, sender=sender, manager=manager, excluded=excluded,
        query=query, start=start, page_length=page_length))


@frappe.whitelist()
def list_directives(company=None, start=0, page_length=100, all_offices=False, summary=False,
                    query="", view=None, filters=None, sort_order="newest", box=None, cursor=None, directive_state=None):
    from asoud_erp.services.directive_list import page as directive_page
    from asoud_erp.services.open_tasks import accessible_companies

    all_offices = str(all_offices).lower() in {"true", "1"}
    summary = str(summary).lower() in {"true", "1"}
    companies = []
    if all_offices:
        for office in accessible_companies(frappe.session.user):
            try:
                _employee(office)
            except frappe.PermissionError:
                continue
            companies.append(office)
    else:
        _employee(company)
        companies = [company]
    start = max(0, int(start))
    size = min(100, max(1, int(page_length)))
    page, counts, total, start = directive_page(companies, start=start, size=size, cursor=cursor,
        query=query, view=view, filters=filters, sort_order=sort_order, box=box, directive_state=directive_state)
    items = [_view(_get(row.name, row.company), summary=summary) for row in page]
    has_more = bool(page) and start + len(page) < total
    next_cursor = ("after:" + page[-1].name if summary else str(start + len(page))) if has_more else None
    return success(dict(items=items, next_cursor=next_cursor, total=total, cartable_counts=counts))


@frappe.whitelist(methods=["POST"])
def save_draft(company, payload, request_key):
    data = _data(payload)
    def run():
        _employee(company)
        doc = _get(data['id'], company, True) if data.get('id') else frappe.new_doc(COMMUNICATION)
        is_new = doc.is_new()
        old_primary = doc.primary_executor
        if not doc.is_new() and (doc.sender != frappe.session.user or doc.status != "Draft"):
            frappe.throw("ویرایش دستور صادرشده مجاز نیست.", frappe.PermissionError)
        if not doc.is_new() and not matching_revision(data.get('version'), doc.directive_version):
            frappe.throw("پیش‌نویس تغییر کرده است؛ دوباره دریافت کنید.")
        requested = data.get('executor_ids') or []
        if not isinstance(requested, list) or any(not isinstance(user, str) or not user for user in requested):
            frappe.throw('شناسه مجریان معتبر نیست.')
        users = list(dict.fromkeys(requested))
        available = {p['id'] for p in _people(company, candidate_ids=users)}
        if set(users)-available:
            frappe.throw("مجریان باید از زیرمجموعه فعال و مجاز باشند.", frappe.PermissionError)
        subject = str(data.get('subject') or '').strip()
        if len(subject)>200:
            frappe.throw("موضوع حداکثر ۲۰۰ نویسه است.")
        if data.get('priority','Medium') not in ('Medium','High','Urgent'):
            frappe.throw("اولویت معتبر نیست.")
        primary = data.get('primary_id') or None
        if primary and primary not in users:
            frappe.throw("مسئول اصلی باید از مجریان باشد.")
        doc.company, doc.sender, doc.communication_type = company, frappe.session.user, "Directive"
        doc.subject, doc.content = subject, str(data.get('body') or '').strip()
        doc.priority, doc.status = data.get('priority','Medium'), 'Draft'
        if 'confidential' in data:
            if type(data['confidential']) is not bool:
                frappe.throw('محرمانگی باید مقدار بله یا خیر داشته باشد.')
            doc.confidential = int(data['confidential'])
        doc.due_date = getdate(data['due_date']) if data.get('due_date') else None
        doc.reminder_at = _reminder_time(data.get('reminder_at'))
        if doc.reminder_at and doc.due_date and doc.reminder_at>get_datetime(f'{doc.due_date} 23:59:59'):
            frappe.throw('زمان یادآوری باید پیش از پایان مهلت باشد.')
        allow_transfer = data.get('allow_transfer', False)
        if type(allow_transfer) not in (bool, int) or allow_transfer not in (0, 1):
            frappe.throw('اجازه انتقال باید مقدار بله یا خیر داشته باشد.')
        doc.primary_executor, doc.allow_transfer = primary, bool(allow_transfer)
        doc.directive_version = (doc.directive_version or 0)+1
        doc.set('recipients', [dict(user=u,recipient_type='To',directive_state='Pending') for u in users])
        doc.flags.ignore_mandatory = True  # Only drafts may be incomplete.
        doc.save(ignore_permissions=True)
        _bind(doc, data.get('attachment_ids',[]))
        _audit(doc,'ایجاد پیش‌نویس' if is_new else 'ذخیره پیش‌نویس')
        if old_primary != primary:
            _audit(doc, 'تغییر مسئول اصلی', f'{get_fullname(old_primary) if old_primary else "—"} → {get_fullname(primary) if primary else "—"}')
        return dict(id=doc.name,version=doc.directive_version), doc
    return _mutation('save_draft',dict(company=company,payload=data),request_key,run)


@frappe.whitelist(methods=["POST"])
def issue(company, directive, request_key, version=None):
    def run():
        doc = _get(directive,company,True)
        if doc.sender != frappe.session.user or doc.status != 'Draft' or 'issue' not in _actions(doc):
            frappe.throw("فقط صادرکننده می‌تواند پیش‌نویس را ابلاغ کند.",frappe.PermissionError)
        if not matching_revision(version, doc.directive_version):
            frappe.throw("پیش‌نویس تغییر کرده است؛ دوباره دریافت کنید.")
        users = [r.user for r in doc.recipients]
        if not (doc.subject or '').strip() or not (doc.content or '').strip() or not users or doc.primary_executor not in users:
            frappe.throw("موضوع، شرح، مجریان و مسئول اصلی الزامی‌اند.")
        if set(users)-{p['id'] for p in _people(doc.company, candidate_ids=users)} or doc.sender in users:
            frappe.throw("مجریان دیگر در دامنه مجاز نیستند.",frappe.PermissionError)
        if not doc.due_date or getdate(doc.due_date)<getdate(nowdate()):
            frappe.throw("مهلت معتبر و غیرگذشته لازم است.")
        if doc.reminder_at and (get_datetime(doc.reminder_at)<=now_datetime() or
                get_datetime(doc.reminder_at)>get_datetime(f'{doc.due_date} 23:59:59')):
            frappe.throw('روز و ساعت یادآوری باید در آینده و پیش از پایان مهلت باشد.')
        # One immutable adapter definition per directive; no published-definition mutation.
        definition = frappe.get_doc(dict(doctype='ASOUD Workflow Definition',
            workflow_code=ADAPTER_PREFIX+doc.name, workflow_title='دستور سازمانی',
            company=doc.company,module_key='HR',creation_mode='Custom',target_doctype=COMMUNICATION,
            status='Inactive',readiness_status='Pending',pending_reason='Protected directive adapter',
            show_in_request_list=0,allow_user_submission=0)).insert(ignore_permissions=True)
        for i,kind in enumerate(['Report','Review','Close']):
            frappe.get_doc(dict(doctype='ASOUD Workflow Stage',workflow_definition=definition.name,
                stage_key=definition.name+'-'+kind,stage_type='Approval' if kind!='Report' else 'User Task',
                stage_subtype=kind,stage_title=kind,sequence_no=i+1,config_json='{}')).insert(ignore_permissions=True)
        instance = frappe.get_doc(dict(doctype='ASOUD Workflow Instance',workflow_definition=definition.name,
            subject=doc.subject[:140],reference_doctype=COMMUNICATION,reference_name=doc.name,
            status='Running',started_by=doc.sender,started_on=now_datetime())).insert(ignore_permissions=True)
        doc.workflow_instance,doc.issued_on,doc.status=instance.name,now_datetime(),'Sent'
        for row in doc.recipients:
            row.directive_state,row.assigned_on='Pending',now_datetime()
        doc.directive_version+=1
        doc.save(ignore_permissions=True)
        for user in users:
            _new_task(doc,user,'Report')
        _audit(doc,'ابلاغ دستور')
        return dict(id=doc.name),doc
    return _mutation('issue',dict(company=company,directive=directive,version=version),request_key,run)


@frappe.whitelist(methods=["POST"])
def start(company,directive,request_key):
    def run():
        doc=_get(directive,company,True)
        if 'start' not in _actions(doc):
            frappe.throw('شروع کار در این وضعیت مجاز نیست.',frappe.PermissionError)
        task=_open_task(doc,frappe.session.user,'Report')
        _own(doc).directive_state='In Progress'
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        _audit(doc,'شروع کار',task=task.name)
        return dict(id=doc.name),doc
    return _mutation('start',dict(company=company,directive=directive),request_key,run)


@frappe.whitelist(methods=["POST"])
def report(company,directive,payload,request_key):
    data=_data(payload)
    from asoud_erp.services.directive_progress import report_fields

    try:
        structured = report_fields(data)
    except ValueError as error:
        frappe.throw(str(error))
    report_type=data.get('report_type','final')
    if report_type not in ('final','progress'):
        frappe.throw('نوع گزارش معتبر نیست.')
    def run():
        doc=_get(directive,company,True)
        if 'report' not in _actions(doc):
            frappe.throw('ثبت گزارش در این وضعیت مجاز نیست.',frappe.PermissionError)
        done=getdate(data.get('done_date')) if data.get('done_date') else None
        body=str(data.get('body') or '').strip()
        if not body or not done or done<getdate(doc.issued_on) or done>getdate(nowdate()):
            frappe.throw('شرح و تاریخ انجام بین تاریخ صدور و امروز لازم است.')
        task=_open_task(doc,frappe.session.user,'Report')
        if report_type=='progress':
            # Keep the blocking execution task open; progress is an immutable
            # completed report record, never a request for final approval.
            progress=frappe.get_doc(dict(doctype='ASOUD Workflow Task',
                workflow_instance=doc.workflow_instance,workflow_stage=task.workflow_stage,
                task_title=f'گزارش پیشرفت: {doc.subject}'[:140],
                assigned_to=frappe.session.user,assigned_on=now_datetime(),
                status='Completed',directive_kind='Report',action='Progress',
                completed_on=now_datetime(),response_json=json.dumps(dict(
                    body=body,done_date=str(done),report_type='progress',**structured),ensure_ascii=False)
                )).insert(ignore_permissions=True)
            _bind(doc,data.get('attachment_ids',[]),progress)
            if _own(doc).directive_state=='Pending':
                _own(doc).directive_state='In Progress'
            doc.directive_version += 1
            doc.save(ignore_permissions=True)
            _audit(doc,'ارسال گزارش پیشرفت',task=progress.name)
            _notify(doc,doc.sender,'گزارش پیشرفت دستور: '+doc.subject)
            return dict(id=doc.name),doc
        version=1+sum(t.directive_kind=='Report' and t.assigned_to==frappe.session.user and t.action=='Report' for t in _tasks(doc))
        _bind(doc,data.get('attachment_ids',[]),task)
        _finish(task,'Report',dict(body=body,done_date=str(done),version=version,
            report_type='correction' if version > 1 else 'final',**structured))
        _own(doc).directive_state='Awaiting Review'
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        _new_task(doc,doc.sender,'Review',task.name)
        _audit(doc,'ارسال گزارش اصلاحی' if version > 1 else 'ارسال گزارش',task=task.name)
        return dict(id=doc.name),doc
    return _mutation('report',dict(company=company,directive=directive,payload=data),request_key,run)


@frappe.whitelist(methods=["POST"])
def review(company,directive,report_id,approve,reason,request_key):
    # Reject ambiguous decisions instead of silently turning them into a return.
    if type(approve) not in (bool, int, str) or str(approve).lower() not in ('1', 'true', '0', 'false'):
        frappe.throw('نوع تصمیم بررسی گزارش معتبر نیست.')
    approved = str(approve).lower() in ('1', 'true')
    if reason is not None and (not isinstance(reason, str) or len(reason) > 4000):
        frappe.throw('دلیل بررسی باید متن حداکثر ۴۰۰۰ نویسه باشد.')
    def run():
        doc=_get(directive,company,True)
        if not isinstance(report_id, str) or not frappe.db.exists('ASOUD Workflow Task', report_id):
            frappe.throw('اجازه بررسی این گزارش را ندارید.', frappe.PermissionError)
        report_doc=frappe.get_doc('ASOUD Workflow Task',report_id)
        if doc.sender!=frappe.session.user or doc.status!='Sent' or report_doc.workflow_instance!=doc.workflow_instance or report_doc.action!='Report' or report_doc.assigned_to==doc.sender:
            frappe.throw('اجازه بررسی این گزارش را ندارید.',frappe.PermissionError)
        from asoud_erp.services.directive_recovery import restore_tasks
        restore_tasks(doc)
        name=frappe.db.get_value('ASOUD Workflow Task',dict(workflow_instance=doc.workflow_instance,
            directive_kind='Review',directive_subject_task=report_id,status='Open',assigned_to=doc.sender),'name')
        if not name or (not approved and not str(reason or '').strip()):
            frappe.throw('گزارش بررسی شده یا دلیل اصلاح وارد نشده است.')
        task=frappe.get_doc('ASOUD Workflow Task',name,for_update=True)
        _finish(task,'Approve' if approved else 'Return',comment=str(reason or '').strip())
        row=next((r for r in _active(doc) if r.user==report_doc.assigned_to),None)
        if not row or row.directive_state!='Awaiting Review':
            frappe.throw('مسئول گزارش یا وضعیت تغییر کرده است.')
        row.directive_state='Approved' if approved else 'Returned'
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        if not approved:
            _new_task(doc,row.user,'Report', defer=True)
        elif all(r.directive_state=='Approved' for r in _active(doc)):
            _new_task(doc,doc.sender,'Close')
        if approved:
            _notify(doc,row.user,'تأیید گزارش')
        _audit(doc,'تأیید گزارش' if approved else 'درخواست اصلاح',str(reason or ''),report_id)
        return dict(id=doc.name),doc
    return _mutation('review',dict(company=company,directive=directive,report_id=report_id,approve=approved,reason=reason),request_key,run)


@frappe.whitelist(methods=["POST"])
def transfer(company,directive,recipient_id,reason,request_key,executor_id=None):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 4000:
        frappe.throw('دلیل انتقال باید متن غیرخالی حداکثر ۴۰۰۰ نویسه باشد.')
    def run():
        doc=_get(directive,company,True)
        source=executor_id if doc.sender==frappe.session.user else frappe.session.user
        row=next((r for r in _active(doc) if r.user==source),None)
        available={p['id'] for p in _people(doc.company, doc.sender, candidate_ids=[recipient_id])} if isinstance(recipient_id, str) else set()
        if 'transfer' not in _actions(doc) or not row or row.directive_state not in ('Pending','Returned','In Progress') or not str(reason or '').strip():
            frappe.throw('ارجاع در این وضعیت مجاز نیست یا دلیل وارد نشده است.',frappe.PermissionError)
        if recipient_id not in available or recipient_id in {r.user for r in doc.recipients}|{doc.sender,frappe.session.user}:
            frappe.throw('گیرنده غیرمجاز یا تکراری است؛ چرخه ارجاع مجاز نیست.')
        task_id = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': doc.workflow_instance,
            'assigned_to': source, 'directive_kind': 'Report', 'status': 'Open'}, 'name')
        task = frappe.get_doc('ASOUD Workflow Task', task_id, for_update=True) if task_id else None
        if task:
            _finish(task,'Transferred',comment=str(reason).strip())
        row.directive_state,row.transferred_to='Transferred',recipient_id
        doc.append('recipients',dict(user=recipient_id,recipient_type='To',directive_state='Pending',assigned_on=now_datetime()))
        if doc.primary_executor==source:
            doc.primary_executor=recipient_id
            _audit(doc,'تغییر مسئول اصلی',f'{get_fullname(source)} → {get_fullname(recipient_id)}',task.name if task else None)
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        _new_task(doc,recipient_id,'Report')
        if source != frappe.session.user:
            _notify(doc,source,'مسئولیت دستور شما منتقل شد: '+doc.subject)
        _audit(doc,'انتقال مسئولیت',f'{source} → {recipient_id}: {reason}',task.name if task else None)
        return dict(id=doc.name),doc
    return _mutation('transfer',dict(company=company,directive=directive,recipient_id=recipient_id,reason=reason,executor_id=executor_id),request_key,run)


@frappe.whitelist(methods=["POST"])
def close(company,directive,request_key):
    def run():
        doc=_get(directive,company,True)
        if 'close' not in _actions(doc):
            frappe.throw('همه گزارش‌ها باید تأیید شوند و اختتام فقط با صادرکننده است.',frappe.PermissionError)
        task=_open_task(doc,doc.sender,'Close')
        _finish(task,'Close')
        doc.status,doc.closed_on='Closed',now_datetime()
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        instance=frappe.get_doc('ASOUD Workflow Instance',doc.workflow_instance,for_update=True)
        instance.status,instance.completed_on='Completed',now_datetime()
        instance.save(ignore_permissions=True)
        _audit(doc,'مختومه کردن دستور',task=task.name)
        for row in _active(doc):
            _notify(doc,row.user,'دستور مختومه شد')
        return dict(id=doc.name),doc
    return _mutation('close',dict(company=company,directive=directive),request_key,run)


@frappe.whitelist()
def reports(company,directive,start=0,author=None):
    doc=_get(directive,company)
    from asoud_erp.services.office_permission_scope import has_grant

    can_review = has_grant(frappe.session.user, doc.company, COMMUNICATION, 'write') and permits_action(frappe.session.user, doc.company, 'review')
    filters={'workflow_instance':doc.workflow_instance or '', 'directive_kind':'Report', 'action':['in',['Report','Progress']]}
    from asoud_erp.services.directive_access import oversight
    if doc.sender != frappe.session.user and not oversight(doc.company):
        if author and author != frappe.session.user:
            frappe.throw('اجازه مشاهده گزارش این مجری را ندارید.', frappe.PermissionError)
        filters['assigned_to']=frappe.session.user
    elif author:
        filters['assigned_to']=author
    offset=max(0,int(start))
    tasks=frappe.get_all('ASOUD Workflow Task',filters=filters,
        fields=['name','assigned_to','response_json','completed_on','action'],
        order_by='creation desc, name desc',limit_start=offset,limit_page_length=51)
    page=tasks[:50]
    # One batch read for the page's review tasks instead of one get_value per report.
    reviews={}
    if page:
        reviews=review_index(frappe.get_all('ASOUD Workflow Task',
            filters={'workflow_instance':doc.workflow_instance,'directive_kind':'Review',
                'directive_subject_task':['in',[task.name for task in page]]},
            fields=['directive_subject_task','status','action','comment','completed_on','assigned_to'],
            order_by='creation asc, name asc',limit_page_length=0))
    from asoud_erp.services.directive_recovery import missing_tasks
    pending_subjects = {subject for kind, subject in missing_tasks(doc) if kind == 'Review'} if (
        can_review and doc.status == 'Sent' and doc.sender == frappe.session.user) else set()
    rows=[]
    for task in page:
        review_task=reviews.get(task.name)
        data=json.loads(task.response_json or '{}')
        rows.append(dict(id=task.name,author=_person(task.assigned_to),body=data.get('body',''),
            percentage=data.get('percentage'), obstacles=data.get('obstacles', ''),
            next_steps=data.get('next_steps', ''), report_type=data.get('report_type') or (
                'progress' if task.action == 'Progress' else 'correction' if data.get('version', 1) > 1 else 'final'),
            done_date=data.get('done_date'),created_at=str(task.completed_on),version=data.get('version',1),
            status='Cancelled' if doc.status == 'Cancelled' else 'Progress' if task.action=='Progress' else ('Awaiting Review' if not review_task or review_task.status=='Open' else ('Cancelled' if review_task.status=='Cancelled' else 'Approved' if review_task.action=='Approve' else 'Returned')),
            review_note=review_task.comment if review_task else '',
            reviewed_at=str(review_task.completed_on) if review_task and review_task.completed_on else None,
            reviewer=_person(review_task.assigned_to) if review_task and review_task.completed_on else None,
            allowed_actions=['approve','request_changes'] if can_review and ((review_task and review_task.status=='Open') or task.name in pending_subjects) and doc.status=='Sent' and doc.sender==frappe.session.user and task.assigned_to!=doc.sender else [],
            attachments=_files('ASOUD Workflow Task',task.name)))
    return success(dict(items=rows,next_cursor=str(offset+50) if len(tasks)>50 else None))


@frappe.whitelist()
def history(company,directive,start=0):
    doc=_get(directive,company)
    from asoud_erp.services.directive_access import oversight
    offset=max(0,int(start))
    # Access scope is applied inside each UNION branch, before its LIMIT. Every value
    # is a bound parameter; see HISTORY_SQL for the index-friendly ORDER BY.
    rows=frappe.db.sql(HISTORY_SQL,dict(instance=doc.workflow_instance or '',issuer=int(doc.sender==frappe.session.user or oversight(doc.company)),
        user=frappe.session.user,doctype=COMMUNICATION,name=doc.name,**history_limits(offset)),as_dict=True)
    entries=[dict(action=r.action,actor=get_fullname(r.actor),created_at=str(r.created_at),
        description=html.unescape(strip_html(r.description or '')),reference=r.reference or '') for r in rows[:50]]
    return success(dict(items=entries,next_cursor=str(offset+50) if len(rows)>50 else None))


@frappe.whitelist()
def list_recovery_directives(company, start=0):
    from asoud_erp.services.directive_recovery import list_page
    return success(list_page(company, start))


@frappe.whitelist()
def list_recovery_managers(company, directive, query='', start=0, page_length=50):
    from asoud_erp.services.directive_recovery import managers
    return success(managers(company, directive, query, start, page_length))


@frappe.whitelist(methods=['POST'])
def recover_directive(company, directive, substitute, version, reason, request_key):
    from asoud_erp.services.directive_recovery import recover
    return recover(company, directive, substitute, version, reason, request_key)


@frappe.whitelist(methods=['POST'])
def cancel_directive(company, directive, version, reason, request_key):
    from asoud_erp.services.directive_management import change
    return change(company, directive, version, reason, request_key, cancel=True)


@frappe.whitelist(methods=['POST'])
def extend_directive(company, directive, version, due_date, reason, request_key):
    from asoud_erp.services.directive_management import change
    return change(company, directive, version, reason, request_key, due_date=due_date)


@frappe.whitelist(methods=['POST'])
def mark_directive_read(company, directive, request_key):
    from asoud_erp.services.directive_lifecycle import mark_read

    return mark_read(company, directive, request_key)


@frappe.whitelist(methods=['POST'])
def archive_directive(company, directive, version, request_key):
    from asoud_erp.services.directive_lifecycle import terminal

    return terminal(company, directive, version, request_key)


@frappe.whitelist(methods=['POST'])
def discard_directive_draft(company, directive, version, request_key):
    from asoud_erp.services.directive_lifecycle import terminal

    return terminal(company, directive, version, request_key, discard=True)


@frappe.whitelist(methods=["POST"])
def upload_attachment(company,directive,filename,content_base64,request_key):
    if not isinstance(filename, str) or not filename.strip() or not isinstance(content_base64, str):
        frappe.throw('نام یا محتوای فایل معتبر نیست.')
    def run():
        doc=_get(directive,company,True)
        if not set(_actions(doc)).intersection({'save_draft','report'}):
            frappe.throw('بارگذاری در این وضعیت مجاز نیست.',frappe.PermissionError)
        safe=Path(str(filename).replace('\\','/')).name
        policy=_policy()
        if len(safe) > 200 or any(ord(char) < 32 or ord(char) == 127 for char in safe):
            frappe.throw('نام فایل معتبر نیست.')
        pending_count = frappe.db.count('File', {'attached_to_doctype': COMMUNICATION,
            'attached_to_name': doc.name, 'attached_to_field': 'directive_pending',
            'owner': frappe.session.user})
        if pending_count >= policy['max_count']:
            frappe.throw('سقف پیوست‌های موقت تکمیل شده است؛ ابتدا فایل‌های موقت اضافی را کنار بگذارید.')
        if Path(safe).suffix.lower() not in policy['extensions']:
            frappe.throw('نوع فایل مجاز نیست.')
        if len(content_base64)>policy['max_bytes']*4//3+4:
            frappe.throw('حجم فایل بیش از حد مجاز است.')
        try:
            content=base64.b64decode(content_base64,validate=True)
        except (ValueError,TypeError):
            frappe.throw('محتوای فایل معتبر نیست.')
        if not content or len(content)>policy['max_bytes']:
            frappe.throw('حجم فایل معتبر نیست.')
        from asoud_erp.services.workflow_attachment_content import content_matches_extension

        if not content_matches_extension(content, Path(safe).suffix):
            frappe.throw('محتوای فایل با نوع انتخاب‌شده مطابقت ندارد.')
        f=frappe.get_doc(dict(doctype='File',file_name=safe,content=content,is_private=1,
            attached_to_doctype=COMMUNICATION,attached_to_name=doc.name,attached_to_field='directive_pending')).insert(ignore_permissions=True)
        return _file_row(f),doc
    return _mutation('upload',dict(company=company,directive=directive,filename=filename,
        content_hash=hashlib.sha256(content_base64.encode()).hexdigest()),request_key,run)


@frappe.whitelist(methods=['POST'])
def discard_staged_attachment(company, directive, attachment, request_key):
    """Retire only the actor's unused staging record; never delete a stored blob."""
    def run():
        doc = _get(directive, company, True)
        if not set(_actions(doc)).intersection({'save_draft', 'report'}):
            frappe.throw('کنارگذاری پیوست در این وضعیت مجاز نیست.', frappe.PermissionError)
        if not isinstance(attachment, str) or not frappe.db.exists('File', attachment):
            frappe.throw('پیوست موقت معتبر نیست.', frappe.PermissionError)
        file = frappe.get_doc('File', attachment, for_update=True)
        if (file.attached_to_doctype != COMMUNICATION or file.attached_to_name != doc.name
                or file.owner != frappe.session.user or not file.is_private
                or file.attached_to_field not in ('directive_pending', 'directive_retired')):
            frappe.throw('فقط پیوست موقت متعلق به خودتان قابل کنارگذاری است.', frappe.PermissionError)
        if file.attached_to_field == 'directive_pending':
            file.attached_to_field = 'directive_retired'
            file.save(ignore_permissions=True)
        return {'id': doc.name}, doc
    return _mutation('discard_attachment', dict(company=company, directive=directive, attachment=attachment), request_key, run)


@frappe.whitelist()
def download_attachment(company,attachment):
    from asoud_erp.services.directive_access import directive_for, file_permission

    # Missing and out-of-scope attachments have the same response.
    f = frappe.get_doc('File', attachment) if frappe.db.exists('File', attachment) else None
    doc = directive_for(f) if f else None
    if (not doc or f.attached_to_field == 'directive_retired' or (company and doc.company != company)
            or not file_permission(f, permission_type='read')):
        frappe.throw('اجازه دریافت فایل را ندارید.', frappe.PermissionError)
    content=f.get_content()
    if isinstance(content,str):
        content=content.encode('utf-8')
    return success(dict(filename=f.file_name,content_base64=base64.b64encode(content).decode()))


def notify_overdue(task):
    """Scheduler-only; the document lock also serializes report/transfer/close."""
    instance=frappe.get_doc('ASOUD Workflow Instance',task.workflow_instance)
    doc=frappe.get_doc(COMMUNICATION,instance.reference_name,for_update=True)
    task=frappe.get_doc('ASOUD Workflow Task',task.name,for_update=True)
    if (task.escalated_on or not task.due_on or get_datetime(task.due_on) >= now_datetime()
            or not action_task_allowed(doc.status, doc.sender, doc.recipients, task, task.assigned_to)):
        return
    if not can_read(doc,task.assigned_to):
        return
    with service_write():
        if not _notify(doc,task.assigned_to,'مهلت اقدام دستور گذشته است'):
            return
        task.escalated_on=now_datetime()
        task.save(ignore_permissions=True)


def _reminder_time(value):
    """Site-local naive datetime. A value with an offset or `Z` is converted from that
    instant to the site timezone; a value without one is already site time."""
    if not value:
        return None
    from frappe.utils import get_system_timezone
    try:
        return site_naive_datetime(value, get_system_timezone())
    except (ValueError, TypeError):
        frappe.throw('زمان یادآوری معتبر نیست.')


def notify_reminder(task):
    """Use the issuer-selected site-local datetime; serialize against actions."""
    from asoud_erp.services import workflow_reminder_delivery as retry
    instance=frappe.get_doc('ASOUD Workflow Instance',task.workflow_instance)
    doc=frappe.get_doc(COMMUNICATION,instance.reference_name,for_update=True)
    task=frappe.get_doc('ASOUD Workflow Task',task.name,for_update=True)
    current=now_datetime()
    if not retry.ready(task, current) or not action_task_allowed(doc.status, doc.sender, doc.recipients, task, task.assigned_to):
        return
    if not can_read(doc,task.assigned_to):
        retry.failure(task, current)
        return
    with service_write():
        if not _notify(doc,task.assigned_to,'یادآوری انجام دستور: '+doc.subject):
            retry.failure(task, current)
            return
        task.reminder_sent_on=current
        task.reminder_attempts=0
        task.reminder_retry_after=None
        task.save(ignore_permissions=True)


def dispatch_reminders():
    """Minute scheduler; no dependency on the general hourly workflow tick."""
    from asoud_erp.services import workflow_reminder_delivery as retry
    from asoud_erp.api.v1.workflow_runtime import _deadline_task_names

    current=now_datetime()
    attempt_filter, retry_filter = retry.filters(current)
    names=_deadline_task_names({
        'directive_kind':'Report','status':'Open','reminder_on':['<=',current],
        'due_on':['>',current],'reminder_sent_on':['is','not set'], **attempt_filter}, or_filters=retry_filter)
    for name in names:
        frappe.db.savepoint('directive_reminder')
        try:
            notify_reminder(frappe.get_doc('ASOUD Workflow Task',name))
        except Exception:
            frappe.db.rollback(save_point='directive_reminder')
            retry.failure_after_rollback(name)
            frappe.log_error(title='خطا در ارسال یادآوری دستور: '+str(name))
