"""Bounded workbook rows using the same party save and idempotency contract."""

import json

import frappe

from asoud_erp.services.party_directory import actions
from asoud_erp.services.request_access import require_company

COLUMNS = ("party_type", "display_name", "role", "national_id", "mobile", "phone", "email",
           "nationality", "residence_country", "foreign_identifier", "address_line", "postal_code")


def import_rows(company, rows, preview=1):
    from asoud_erp.api.v1.party import ALLOWED_ROLES, _require_personnel_master, save_party
    from asoud_erp.services import party_validation
    from asoud_erp.services.person_identity import request_key
    from asoud_erp.services.personnel_contract import canonical_mobile, validate_profile_update

    require_company(company)
    allowed = actions(company)
    if not allowed["create"] or not allowed["import"]:
        frappe.throw("مجوز ورود اطلاعات اشخاص را ندارید.", frappe.PermissionError)
    if preview not in (0, 1, "0", "1"):
        frappe.throw("نوع عملیات ورود اطلاعات معتبر نیست.")
    preview = int(preview)
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except ValueError:
            frappe.throw("ردیف‌های فایل معتبر نیستند.")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        frappe.throw("هر بار بین ۱ تا ۱۰۰ ردیف ارسال کنید.")
    results = []
    for index, row in enumerate(rows):
        point = f"party_import_{index}"
        frappe.db.savepoint(point)
        try:
            if not isinstance(row, dict) or set(row) - set(COLUMNS) - {"identity_request_id"}:
                frappe.throw("ستون ناشناخته یا مالی در فایل وجود دارد.")
            if any(not isinstance(value, (str, type(None))) for value in row.values()):
                frappe.throw("مقادیر ردیف باید متنی باشند.")
            values = dict(row)
            role = values.pop("role", "")
            if role not in ALLOWED_ROLES:
                frappe.throw("نوع ارتباط معتبر نیست.")
            if role == "Employee":
                _require_personnel_master()
            request_key(frappe.session.user, values.get("identity_request_id"))
            if values.get("party_type") not in {"Individual", "Organization"} or len((values.get("display_name") or "").strip()) < 3:
                frappe.throw("نوع شخص و نام حداقل سه‌نویسه‌ای الزامی است.")
            national = party_validation.normalize_numeric(values.get("national_id"))
            if national:
                valid = (party_validation.is_valid_iranian_national_code(national)
                         if values["party_type"] == "Individual" else party_validation.is_valid_iranian_legal_id(national))
                if not national.isdecimal() or not valid:
                    frappe.throw("شناسه ملی معتبر نیست.")
            entered = {key: values.get(key) for key in ("mobile", "phone", "email", "postal_code", "residence_country")}
            if entered["mobile"] and entered["residence_country"] in (None, "", "Iran"):
                entered["mobile"] = canonical_mobile(entered["mobile"])
            validate_profile_update(entered, {})
            if preview:
                results.append({"row": index + 1, "status": "valid", "message": "بررسی اولیه معتبر است؛ هنوز ذخیره نشده است."})
            else:
                saved = save_party(company=company, roles=[role], **values)
                data = saved["data"]
                results.append({"row": index + 1, "status": "saved", "name": data.get("name")})
        except Exception as exc:
            frappe.db.rollback(save_point=point)
            # Native validation can include document or account names. Do not
            # forward raw exceptions or row contents into an import report.
            permission = isinstance(exc, frappe.PermissionError)
            results.append({"row": index + 1, "status": "error", "message":
                "مجوز یا محدوده این ردیف کافی نیست." if permission else "این ردیف ثبت نشد؛ هویت، فیلدهای الزامی و تنظیمات گروه تفصیلی را بررسی کنید."})
    return {"preview": bool(preview), "rows": results,
            "saved": sum(row["status"] == "saved" for row in results),
            "failed": sum(row["status"] == "error" for row in results)}


def export_page(company, **filters):
    from asoud_erp.api.v1.party import _party_page

    require_company(company)
    if not actions(company)["export"]:
        frappe.throw("مجوز خروجی اشخاص را ندارید.", frappe.PermissionError)
    page = _party_page(company, **filters)
    rows = []
    for item in page["items"]:
        if not item["allowed_actions"].get("export"):
            continue
        row = {key: item.get(key) for key in COLUMNS if key != "role"}
        row["role"] = ",".join(item.get("roles") or [])
        rows.append(row)
    return {"columns": list(COLUMNS), "rows": rows, "total": page["total"], "next_start": page["next_start"]}
