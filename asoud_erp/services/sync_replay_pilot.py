"""Non-whitelisted policies exercised only by a controlled test harness."""

from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

import frappe

from asoud_erp.api.v1.responses import failure, success

DEFINITION = "ASOUD Workflow Definition"
_WORKFLOW_FIELDS = frozenset((
    "name", "workflow_code", "workflow_title", "target_doctype", "status", "is_locked", "version_no",
    "steps_count", "modified", "company", "process_description", "module_key", "creation_mode",
    "frappe_workflow", "pending_reason", "missing_requirements", "icon_key", "color_hex", "short_title",
    "request_category", "show_in_request_list", "allow_user_submission", "is_system_template", "template_key",
))


@dataclass(frozen=True)
class Operation:
    target: Callable
    policy: str
    resolve: Callable | None = None
    before_write: Callable | None = None


def registry():
    from asoud_erp.api.v1 import workflow, workflow_runtime

    return MappingProxyType({
        "asoud_erp.api.v1.workflow.create_workflow_draft": Operation(
            workflow.create_workflow_draft, "C", _read_draft, _verify_draft_office,
        ),
        "asoud_erp.api.v1.workflow_runtime.mark_workflow_notification_read": Operation(
            workflow_runtime.mark_workflow_notification_read, "B", _ack_notification,
        ),
        "asoud_erp.api.v1.workflow_runtime.save_workflow_task_draft": Operation(
            workflow_runtime.save_workflow_task_draft, "D",
        ),
    })


def _denied():
    return failure("REPLAY_RESULT_UNAVAILABLE", "نتیجهٔ این ارسال قابل بازیابی نیست؛ عملیات دوباره اجرا نشد.")


def insert_receipt(doc, fingerprint):
    """Translate a lost insert race only for the private pilot."""
    messages = frappe.local.message_log
    before = len(messages)
    try:
        doc.insert(ignore_permissions=True)
    except frappe.DuplicateEntryError as error:
        if error.args[:2] != (doc.doctype, doc.request_key):
            raise
        # A locking read sees the winning row even when this connection's
        # earlier consistent read saw no receipt. Do not use the loser's
        # possibly older transaction snapshot to authorize a response.
        winner = frappe.db.get_value(doc.doctype, doc.request_key,
            ["owner", "method", "payload_hash"], as_dict=True, for_update=True)
        if not winner:
            raise
        del messages[before:]
        if winner.owner != frappe.session.user:
            return failure("INVALID_REQUEST_KEY", "شناسه یکتای درخواست معتبر نیست.")
        if winner.method != doc.method or winner.payload_hash != fingerprint:
            return failure("REQUEST_KEY_CONFLICT", "این شناسه قبلا برای عملیات دیگری ثبت شده است.")
        return failure("REQUEST_IN_PROGRESS", "این درخواست در حال پردازش است.")
    return None


def replay(operation, receipt, values, envelope):
    if not receipt.payload_hash or operation.policy not in {"B", "C"} or operation.resolve is None:
        return _denied()
    if not envelope["ok"]:
        # Business failure and corrupt history do not prove that a write
        # succeeded. Do not pass through any historical error content.
        return failure("INVALID_RESPONSE", "نتیجهٔ قبلی قابل تأیید نیست؛ عملیات دوباره اجرا نشد.")
    if not isinstance(envelope["data"], dict):
        return _denied()
    if not frappe.db.get_value("User", frappe.session.user, "enabled"):
        return _denied()
    messages = frappe.local.message_log
    before = len(messages)
    try:
        return operation.resolve(values, envelope["data"]) or _denied()
    except (frappe.DoesNotExistError, frappe.PermissionError):
        # Frappe automatically attaches msgprint entries to the HTTP response,
        # even when its exception was caught and replaced by our safe envelope.
        del messages[before:]
        return _denied()


def _verify_draft_office(values):
    from asoud_erp.services.request_access import require_company
    from asoud_erp.services.secretariat_routing import office_matches

    company = values.get("company")
    if (not isinstance(company, str) or not company
            or not frappe.db.exists("ASOUD Company Setup", {"company": company, "office_saved": 1})):
        frappe.throw("دفتر کار معتبر برای این عملیات لازم است.", frappe.PermissionError)
    require_company(company)
    if not office_matches(company, frappe.session.user):
        frappe.throw("دفتر کار تغییر کرده است؛ دفتر را دوباره انتخاب کنید.", frappe.PermissionError)


def _read_draft(values, historical):
    from asoud_erp.services.erp_documents import require_roles
    from asoud_erp.services.workflow_contract import serialize_workflow

    company = historical.get("company")
    name = historical.get("name")
    if (not isinstance(name, str) or not name or not isinstance(company, str)
            or not company or company != values.get("company") or historical.get("doctype") != DEFINITION):
        return None
    _verify_draft_office(values)
    require_roles(("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    doc = frappe.get_doc(DEFINITION, name)
    if (doc.company != company or doc.owner != frappe.session.user
            or doc.workflow_code != historical.get("workflow_code")):
        return None
    doc.check_permission("read")
    row = serialize_workflow(doc.as_dict())
    return success({key: value for key, value in row.items() if key in _WORKFLOW_FIELDS},
                   meta={"replay": "current"})


def _ack_notification(values, historical):
    name = values.get("notification")
    if not isinstance(name, str) or not name or historical.get("name") != name or historical.get("read") is not True:
        return None
    # Same visibility predicate as list_my_workflow_notifications. No title,
    # source office, linked workflow, identifier, or historical data is sent.
    if not frappe.db.exists("Notification Log", {
        "name": name, "for_user": frappe.session.user, "document_type": "ASOUD Workflow Instance",
    }):
        return None
    return success({"read": True}, meta={"replay": "acknowledgement"})
