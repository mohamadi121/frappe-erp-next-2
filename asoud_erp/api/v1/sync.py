import json
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import frappe

from .registry import DOSSIER_ONLINE_ONLY, is_queued_mutation
from .responses import failure, success

_ALLOWED_PREFIX = "asoud_erp.api.v1."
_DIRECTIVES_PREFIX = _ALLOWED_PREFIX + "directives."
_PARTY_SAVE = _ALLOWED_PREFIX + "party.save_party"
_REGISTER_ONLINE_ONLY = {
    "asoud_erp.api.v1.secretariat_registers.create_secretariat_register",
    "asoud_erp.api.v1.secretariat_registers.update_secretariat_register",
    "asoud_erp.api.v1.secretariat_registers.save_secretariat_numbering_settings",
}
_PERSONNEL_ONLINE_ONLY = {
    "asoud_erp.api.v1.hr_onboarding.manage_personnel_account",
    "asoud_erp.api.v1.hr_onboarding.register_personnel",
    "asoud_erp.api.v1.party.review_person_identity",
    "asoud_erp.api.v1.personnel_bank.get_full_bank_details",
    "asoud_erp.api.v1.personnel_bank.save_bank_details",
    "asoud_erp.api.v1.payroll.save_employee_compensation_record",
    "asoud_erp.api.v1.personnel_file.save_insurance",
    "asoud_erp.api.v1.personnel_file.save_background",
    "asoud_erp.api.v1.personnel_file.save_insurance_workplace",
} | DOSSIER_ONLINE_ONLY


def _keyed_person_registration(method, values):
    return (method == _PARTY_SAVE and not values.get("name") and values.get("company")
            and values.get("party_type") == "Individual" and values.get("identity_request_id") is not None)


def _person_registration_values(method, values, key):
    if (method != _PARTY_SAVE or values.get("name") or not values.get("company")
            or values.get("party_type") != "Individual" or values.get("identity_request_id") is not None):
        return values
    roles = values.get("roles")
    if isinstance(roles, str):
        try:
            roles = json.loads(roles)
        except ValueError:
            return values
    if isinstance(roles, list) and any(isinstance(role, str) and role.strip() == "Employee" for role in roles):
        return {**values, "identity_request_id": str(uuid5(NAMESPACE_URL, "asoud:offline-party:" + key))}
    return values


def _completed_response(method, values, receipt):
    protected = method.startswith(_DIRECTIVES_PREFIX) or method == _ALLOWED_PREFIX + "hr.create_communication"
    denied = failure("REPLAY_RESULT_UNAVAILABLE", "نتیجهٔ ثبت قبلی قابل بازیابی نیست؛ عملیات دوباره اجرا نشد.")
    if protected and not getattr(receipt, "payload_hash", None):
        return denied
    envelope = _stored_response(receipt.response_json)
    if _keyed_person_registration(method, values):
        if not getattr(receipt, "payload_hash", None) or not envelope["ok"]:
            return denied
        from .party import replay_person_registration

        return replay_person_registration(values, envelope.get("data")) or denied
    if method in {_ALLOWED_PREFIX + "forms.upload_file", _ALLOWED_PREFIX + "workflow_runtime.upload_workflow_attachment"}:
        data = envelope.get("data")
        if not getattr(receipt, "payload_hash", None) or not isinstance(data, dict) or not data.get("name"):
            return denied
        file = frappe.get_doc("File", data["name"]) if frappe.db.exists("File", data["name"]) else None
        if not file or file.owner != frappe.session.user or not file.is_private or not file.is_downloadable():
            return denied
        if method.endswith("forms.upload_file"):
            from .forms import _register_allowed, _upload_scope, load, migrate_schema, revision
            from asoud_erp.services.attachment_retention import valid_temporary

            form = load(values.get("form"))
            if (form.disabled or not valid_temporary(file, form.company, form.name, revision(form).name,
                                                      frappe.session.user, _upload_scope(form))
                    or not _register_allowed(form, migrate_schema(json.loads(revision(form).schema_json)), action="submit")):
                return denied
            return success({"name": file.name, "label": file.file_name})
        if file.get("asoud_attachment_deleted") or file.attached_to_doctype != "ASOUD Workflow Task" or file.attached_to_name != values.get("task"):
            return denied
        from .workflow_runtime import _locked_editable_task

        _locked_editable_task(file.attached_to_name)
        return success({"name": file.name, "file_name": file.file_name, "file_url": file.file_url})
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
    return _execute_mutation(request_key, target_method, payload)


def _execute_mutation(request_key, target_method, payload=None, *, pilot=None) -> dict:
    # Only a server-side test harness may supply the pilot registry. No RPC
    # argument, site setting, or request header selects this execution path.
    key = (request_key or "").strip()
    method = (target_method or "").strip()
    if method.startswith(tuple(_ALLOWED_PREFIX + module + '.' for module in
                               ('access_profiles', 'role_management', 'role_access', 'user_access'))):
        return failure('METHOD_NOT_ALLOWED', 'تغییر دسترسی نیازمند بازبینی برخط در مدیریت کاربران یا کارتابل دسترسی است.')
    policy = None
    if pilot is not None:
        policy = pilot.get(method)
        if policy is None or method != target_method:
            return failure("METHOD_NOT_ALLOWED", "این متد در محدودهٔ آزمایش نیست.")
    if not key or len(key) > 140:
        return failure("INVALID_REQUEST_KEY", "شناسه یکتای درخواست معتبر نیست.")
    if key.lower().startswith("secretariat-register-") or method in _REGISTER_ONLINE_ONLY:
        return failure("METHOD_NOT_ALLOWED", "ایجاد و ویرایش دفتر ثبت فقط در حالت برخط مجاز است.")
    if method in _PERSONNEL_ONLINE_ONLY:
        return failure("METHOD_NOT_ALLOWED", "این عملیات پرسنلی فقط در حالت برخط مجاز است.")
    if method == _ALLOWED_PREFIX + "hr_self_service.create_checkin":
        return failure("CHECKIN_REVIEW_REQUIRED",
                       "زمان معتبر ثبت حضور از صف قدیمی قابل دریافت نیست؛ ثبت را با منابع انسانی بررسی کنید.")
    if (key.lower().startswith('secretariat-recovery-')
            or method == 'asoud_erp.api.v1.workflow_runtime.recover_secretariat_task'):
        return failure('METHOD_NOT_ALLOWED', 'تعیین تکلیف دبیرخانه در صف آفلاین مجاز نیست.')
    if (key.lower().startswith('secretariat-wf-')
            or method == 'asoud_erp.api.v1.secretariat_workflows.save_link'):
        return failure('METHOD_NOT_ALLOWED', 'تنظیم ارتباط گردش کار فقط در حالت برخط مجاز است.')
    if method == 'asoud_erp.api.v1.hr.create_communication':
        return failure('METHOD_NOT_ALLOWED', 'ارسال مکاتبه فقط در حالت برخط و در دفتر جاری مجاز است.')
    if not method.startswith(_ALLOWED_PREFIX) or not _is_mutation(method):
        return failure("METHOD_NOT_ALLOWED", "این متد برای همگام‌سازی مجاز نیست.")
    if method == "asoud_erp.api.v1.sync.execute_mutation":
        return failure("METHOD_NOT_ALLOWED", "فراخوانی بازگشتی مجاز نیست.")
    if policy is not None:
        target = policy.target
        frappe.is_whitelisted(target)
        if "POST" not in frappe.allowed_http_methods_for_whitelisted_func.get(target, ()):
            return failure("METHOD_NOT_ALLOWED", "این متد برای ارسال آزمایشی مجاز نیست.")
    if getattr(getattr(frappe, "local", None), "asoud_personnel_representation", None):
        from asoud_erp.services import personnel_representation

        if not personnel_representation.allowed_request(f"/api/method/{method}"):
            frappe.throw("این عملیات امنیتی در حالت نمایندگی مجاز نیست.", frappe.PermissionError)

    values = _payload(payload)
    if method in {_ALLOWED_PREFIX + "workflow_runtime.upload_workflow_attachment",
                  _ALLOWED_PREFIX + "directives.upload_attachment"} and (values.get("pending") or values.get("discard_file")):
        return failure("METHOD_NOT_ALLOWED", "تعیین تکلیف پیوست فقط برخط مجاز است.")
    if method == _ALLOWED_PREFIX + "workflow_request.update_request" and (
            values.get("restore_attachments") or values.get("remove_attachments")):
        return failure("METHOD_NOT_ALLOWED", "حذف و بازیابی پیوست فقط برخط مجاز است.")
    if method == _PARTY_SAVE and values.get("manual_person_code") is not None:
        return failure("METHOD_NOT_ALLOWED", "تخصیص دستی کد جامع فقط در حالت برخط مجاز است.")
    if method == _PARTY_SAVE and any(values.get(field) is not None for field in ("iban", "account_number", "card_number")):
        return failure("METHOD_NOT_ALLOWED", "ویرایش شماره‌های بانکی فقط در حالت برخط مجاز است.")
    if method == _ALLOWED_PREFIX + "personnel_file.add_promotion" and (
        values.get("position_code") or values.get("manager_mode") or values.get("employment_type")
    ):
        return failure("METHOD_NOT_ALLOWED", "تغییر نوع همکاری، انتساب یا مدیر مستقیم فقط برخط ثبت می‌شود.")
    if method == _ALLOWED_PREFIX + "organization.save_chart":
        chart = _payload(values.get("payload"))
        rows = chart.get("rows")
        if isinstance(rows, list) and any(
            isinstance(row, dict) and (row.get("reporting_changes") or row.get("assignment_changes"))
            for row in rows
        ):
            return failure("METHOD_NOT_ALLOWED", "تغییر صریح انتساب یا مدیر مستقیم فقط برخط ثبت می‌شود.")
    if (key.lower().startswith('action-permissions-')
            or (method in {'asoud_erp.api.v1.access_profiles.save_profile',
                           'asoud_erp.api.v1.access_profiles.save_account_access'}
                and {'action_permissions', 'action_request_key', 'action_profile_revision'} & values.keys())):
        return failure('METHOD_NOT_ALLOWED', 'تغییر مجوزهای تخصصی فقط در حالت برخط مجاز است.')
    if method.rsplit('.', 1)[-1] in (
        'complete_workflow_task', 'save_workflow_task_draft', 'upload_workflow_attachment',
    ) and isinstance(values.get('task'), str):
        from asoud_erp.services.workflow_secretariat_members import INSTANCE, marked_instance

        instance = frappe.db.get_value('ASOUD Workflow Task', values['task'], 'workflow_instance')
        if instance and marked_instance(frappe.get_doc(INSTANCE, instance)):
            return failure('METHOD_NOT_ALLOWED', 'اقدام دبیرخانه فقط در حالت برخط قابل بررسی است.')
    fingerprint = _fingerprint(method, values)
    if policy is None:
        # Retain the original client fingerprint for existing receipts.
        values = _person_registration_values(method, values, key)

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
        if policy is not None:
            from asoud_erp.services.sync_replay_pilot import replay

            return replay(policy, existing, values, _stored_response(existing.response_json))
        return _completed_response(method, values, existing)
    if existing:
        return failure("REQUEST_IN_PROGRESS", "این درخواست در حال پردازش است.")

    if policy is not None and policy.before_write is not None:
        policy.before_write(values)

    request_doc = frappe.get_doc(
        {
            "doctype": "ASOUD API Request",
            "request_key": key,
            "method": method,
            "payload_hash": fingerprint,
            "status": "Processing",
        }
    )
    if policy is None:
        request_doc.insert(ignore_permissions=True)
    else:
        from asoud_erp.services.sync_replay_pilot import insert_receipt

        rejected = insert_receipt(request_doc, fingerprint)
        if rejected is not None:
            return rejected

    result = (policy.target if policy is not None else frappe.get_attr(method))(**values)
    if not isinstance(result, dict) or "ok" not in result:
        result = failure("INVALID_RESPONSE", "پاسخ عملیات قابل پردازش نیست.")
    request_doc.status = "Completed"
    stored = result
    if (_keyed_person_registration(method, values) and result["ok"] and isinstance(result.get("data"), dict)):
        stored = success({"name": result["data"].get("name")})
    request_doc.response_json = json.dumps(stored, ensure_ascii=False, default=str)
    request_doc.save(ignore_permissions=True)
    return result


def _stored_response(raw: str | None) -> dict:
    # A completed receipt is evidence of a historical attempt, independently
    # of whether its stored envelope can still be decoded. Never retry the
    # operation or rewrite the receipt just because its response is unusable.
    try:
        result = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        result = None
    if (not isinstance(result, dict) or not isinstance(result.get("ok"), bool)
            or (result["ok"] and "data" not in result)
            or (not result["ok"] and not isinstance(result.get("error"), dict))):
        return failure("INVALID_RESPONSE", "پاسخ عملیات قابل پردازش نیست.")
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
