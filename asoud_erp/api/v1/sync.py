import json
from hashlib import sha256
from typing import Any

import frappe

from .registry import is_queued_mutation
from .responses import failure, success

_ALLOWED_PREFIX = "asoud_erp.api.v1."
_DIRECTIVES_PREFIX = _ALLOWED_PREFIX + "directives."


def _completed_response(method, values, receipt):
    protected = method.startswith(_DIRECTIVES_PREFIX) or method == _ALLOWED_PREFIX + "hr.create_communication"
    denied = failure("REPLAY_RESULT_UNAVAILABLE", "نتیجهٔ ثبت قبلی قابل بازیابی نیست؛ عملیات دوباره اجرا نشد.")
    if protected and not getattr(receipt, "payload_hash", None):
        return denied
    try:
        envelope = json.loads(receipt.response_json)
    except (TypeError, ValueError, RecursionError):
        return failure("INVALID_RESPONSE", "پاسخ عملیات قابل پردازش نیست.")
    if not isinstance(envelope, dict) or type(envelope.get("ok")) is not bool:
        return failure("INVALID_RESPONSE", "پاسخ عملیات قابل پردازش نیست.")
    if not protected:
        return envelope
    # Ordinary correspondence has no approved historical response projection.
    if not method.startswith(_DIRECTIVES_PREFIX) or not envelope["ok"]:
        return denied
    from .directives import replay_completed

    data = replay_completed(method.removeprefix(_DIRECTIVES_PREFIX), values, envelope.get("data"))
    return success(data) if data is not None else denied


def _is_mutation(method: str) -> bool:
    # The allow-list lives in the single classification registry (api/v1/registry.py);
    # this keeps the offline outbox and the read/write classification in one place.
    return is_queued_mutation(method)


@frappe.whitelist(methods=["POST"])
def execute_mutation(
    request_key: str,
    target_method: str,
    payload: str | dict[str, Any] | None = None,
) -> dict:
    """Execute a v1 mutation once and return the original API envelope."""
    key = (request_key or "").strip()
    method = (target_method or "").strip()
    if not key or len(key) > 140:
        return failure("INVALID_REQUEST_KEY", "شناسه یکتای درخواست معتبر نیست.")
    if not method.startswith(_ALLOWED_PREFIX) or not _is_mutation(method):
        return failure("METHOD_NOT_ALLOWED", "این متد برای همگام‌سازی مجاز نیست.")
    if method == "asoud_erp.api.v1.sync.execute_mutation":
        return failure("METHOD_NOT_ALLOWED", "فراخوانی بازگشتی مجاز نیست.")
    if getattr(getattr(frappe, "local", None), "asoud_personnel_representation", None):
        from asoud_erp.services import personnel_representation

        if not personnel_representation.allowed_request(f"/api/method/{method}"):
            frappe.throw("این عملیات امنیتی در حالت نمایندگی مجاز نیست.", frappe.PermissionError)

    values = _payload(payload)
    fingerprint = _fingerprint(method, values)

    existing = frappe.db.get_value(
        "ASOUD API Request",
        key,
        ["status", "response_json", "owner", "method", "payload_hash"],
        as_dict=True,
    )
    if existing and existing.owner != frappe.session.user:
        # Keys are client UUIDs; a key owned by someone else must never replay their response.
        return failure("INVALID_REQUEST_KEY", "شناسه یکتای درخواست معتبر نیست.")
    if existing and (
        existing.method != method or (getattr(existing, "payload_hash", None) and existing.payload_hash != fingerprint)
    ):
        return failure("REQUEST_KEY_CONFLICT", "این شناسه قبلا برای عملیات دیگری ثبت شده است.")
    if existing and existing.status == "Completed":
        return _completed_response(method, values, existing)
    if existing:
        return failure("REQUEST_IN_PROGRESS", "این درخواست در حال پردازش است.")

    request_doc = frappe.get_doc(
        {
            "doctype": "ASOUD API Request",
            "request_key": key,
            "method": method,
            "payload_hash": fingerprint,
            "status": "Processing",
        }
    )
    request_doc.insert(ignore_permissions=True)

    result = frappe.get_attr(method)(**values)
    if not isinstance(result, dict) or "ok" not in result:
        result = failure("INVALID_RESPONSE", "پاسخ عملیات قابل پردازش نیست.")
    request_doc.status = "Completed"
    request_doc.response_json = json.dumps(result, ensure_ascii=False, default=str)
    request_doc.save(ignore_permissions=True)
    return result


def _payload(value: str | dict[str, Any] | None) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        frappe.throw("Mutation payload must be an object")
    return parsed


def _fingerprint(method: str, payload: dict[str, Any]) -> str:
    raw = json.dumps({"method": method, "payload": payload}, ensure_ascii=False, sort_keys=True, default=str)
    return sha256(raw.encode()).hexdigest()
