"""Online workflow receipt recovery using the receipts written by each operation."""

import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services.request_access import require_company
from asoud_erp.services.workflow_start_policy import validate_request_id
from asoud_erp.services.workflow_task_completion import payload_fingerprint

REQUEST = "ASOUD API Request"
DESIGN_ROLES = ("System Manager", "Accounts Manager")
DESIGN_OPERATIONS = {"draft", "template", "version-draft"}


def _validate(request_id):
    if not request_id:
        frappe.throw("شناسهٔ عملیات را وارد کنید.")
    try:
        validate_request_id(request_id)
    except ValueError as exc:
        frappe.throw(str(exc))


def _key(company, operation, request_id):
    return payload_fingerprint(["workflow", frappe.session.user, company, operation, request_id])


def _design_receipt(company, operation, request_id, *, locked=False):
    return frappe.db.get_value(REQUEST, _key(company, operation, request_id),
        ["name", "owner", "method", "status", "payload_hash", "response_json"], as_dict=True, for_update=locked)


def _decode(raw):
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _design_result(receipt, operation, company):
    if receipt.owner != frappe.session.user or receipt.method != "workflow:" + operation:
        frappe.throw("مجوز خواندن رسید عملیات وجود ندارد.", frappe.PermissionError)
    result = _decode(receipt.response_json)
    if receipt.status != "Completed" or not result.get("ok") or not isinstance(result.get("data"), dict):
        frappe.throw("نتیجهٔ ثبت‌شدهٔ عملیات قابل بازیابی نیست.")
    name = result["data"].get("name")
    if (not name or frappe.db.get_value("ASOUD Workflow Definition", name, "company") != company
            or not frappe.has_permission("ASOUD Workflow Definition", "read", doc=name)):
        frappe.throw("مجوز خواندن نتیجهٔ عملیات وجود ندارد.", frappe.PermissionError)
    return result


def run_design(company, operation, request_id, payload, mutate):
    if request_id is None or request_id == "":
        return mutate()
    _validate(request_id)
    business.require(company, 'workflow.design', DESIGN_ROLES)
    require_company(company)
    # Serialize retries for draft creation and template copies before their first write.
    if not frappe.db.get_value("Company", company, "name", for_update=True):
        frappe.throw("دفتر این عملیات معتبر نیست.")
    fingerprint = payload_fingerprint(payload)
    receipt = _design_receipt(company, operation, request_id, locked=True)
    if receipt:
        if receipt.payload_hash != fingerprint:
            frappe.throw("این شناسه قبلاً برای محتوای دیگری ثبت شده است.")
        return _design_result(receipt, operation, company)
    result = mutate()
    frappe.get_doc({"doctype": REQUEST, "request_key": _key(company, operation, request_id),
                    "method": "workflow:" + operation, "payload_hash": fingerprint, "status": "Completed",
                    "response_json": json.dumps(result, ensure_ascii=False, default=str)}).insert(ignore_permissions=True)
    return result


def _runtime_result(company, operation, target, request_id):
    from asoud_erp.api.v1.workflow_runtime import _assert_instance_access
    from asoud_erp.services.request_link_values import workflow_company

    if not target:
        frappe.throw("مرجع عملیات را وارد کنید.")
    if operation == "start":
        from asoud_erp.api.v1.workflow_runtime import _start_receipt_name

        if frappe.db.get_value("ASOUD Workflow Definition", target, "company") != company:
            frappe.throw("مجوز خواندن رسید عملیات وجود ندارد.", frappe.PermissionError)
        receipt = frappe.db.get_value("ASOUD Workflow Activity", {
            "name": _start_receipt_name(target, request_id), "actor": frappe.session.user,
            "action": "Workflow Started",
        }, ["workflow_instance", "change_json"], as_dict=True)
        if not receipt:
            rows = frappe.db.sql(
                "SELECT a.workflow_instance, a.change_json FROM `tabASOUD Workflow Activity` a "
                "JOIN `tabASOUD Workflow Instance` i ON i.name=a.workflow_instance "
                "WHERE i.workflow_definition=%s AND a.actor=%s AND a.action='Workflow Started'",
                (target, frappe.session.user), as_dict=True)
            receipt = next((row for row in rows if _decode(row.change_json).get("request_id") == request_id), None)
        if not receipt:
            return None
        name = receipt.workflow_instance
    else:
        name = frappe.db.get_value("ASOUD Workflow Task", target, "workflow_instance")
    if not name or workflow_company(name) != company:
        frappe.throw("مجوز خواندن رسید عملیات وجود ندارد.", frappe.PermissionError)
    instance = frappe.get_doc("ASOUD Workflow Instance", name)
    _assert_instance_access(instance)
    if operation == "start":
        result = _decode(receipt.change_json).get("result")
        return result if isinstance(result, dict) else {"name": name, "status": instance.status}
    activities = frappe.get_all("ASOUD Workflow Activity",
        filters={"workflow_task": target, "workflow_instance": name, "actor": frappe.session.user},
        fields=["change_json"], limit_page_length=0, order_by="created_on desc")
    for row in activities:
        receipt = _decode(row.change_json)
        if receipt.get("request_id") == request_id:
            result = receipt.get("result")
            return result if isinstance(result, dict) else {"task": target, "instance_status": instance.status}
    return None


@frappe.whitelist(methods=["GET", "POST"])
def get_receipt(company: str, operation: str, request_id: str, target: str | None = None):
    _validate(request_id)
    require_company(company)
    if operation in DESIGN_OPERATIONS:
        business.require(company, 'workflow.design', DESIGN_ROLES)
        receipt = _design_receipt(company, operation, request_id)
        result = _design_result(receipt, operation, company)["data"] if receipt else None
    elif operation in ("start", "task"):
        result = _runtime_result(company, operation, target, request_id)
    else:
        frappe.throw("نوع عملیات گردش‌کار معتبر نیست.")
    return success({"state": "unknown"} if result is None else {"state": "completed", "result": result})
