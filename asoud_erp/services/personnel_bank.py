"""One person's bank details: ``Employee`` when linked, else the Party Profile.

Party values are never copied to the Employee; a difference is only reported.
Callers have authorised the person with ``api.v1.personnel._person``.
"""

import json
import re

import frappe

from asoud_erp.services import bank_validation as rules
from asoud_erp.services.bank_reference import banks
from asoud_erp.services.personnel_documents import can_see_financial
from asoud_erp.services.security_audit import record

FIELDS = ("bank_name", "account_holder", "iban", "account_number", "card_number")
SECRET_FIELDS = ("iban", "account_number", "card_number")
#: contract field -> stored field
EMPLOYEE = {"bank_name": "bank_name", "account_holder": "asoud_account_holder", "iban": "iban",
            "account_number": "bank_ac_no", "card_number": "asoud_card_number"}
PARTY = {field: field for field in FIELDS}


def _target(person):
    if person.employee:
        if not frappe.db.exists("Employee", {"name": person.employee, "company": person.company}):
            frappe.throw("دفتر پرسنل با دفتر پروندهٔ بانکی یکسان نیست.", frappe.PermissionError)
        return "Employee", person.employee, EMPLOYEE
    return "ASOUD Party Profile", person.name, PARTY


def _values(doctype, name, mapping, *, lock=False) -> dict:
    row = frappe.db.get_value(doctype, name, list(mapping.values()), as_dict=True, for_update=lock) or {}
    return {field: str(row.get(column) or "") for field, column in mapping.items()}


def _comparable(field, value) -> str:
    normalize = rules.NORMALIZERS.get(field)
    return normalize(str(value)) if normalize and value else str(value or "").strip()


def _mismatch(person, values) -> list[str]:
    if not person.employee:
        return []
    return [field for field in FIELDS
            if person.get(field) and _comparable(field, person.get(field)) != _comparable(field, values[field])]


def _revision(doctype, name, values) -> str:
    from asoud_erp.services.personnel_native import fingerprint

    return fingerprint([doctype, name, values])


def _access(person) -> tuple[bool, bool]:
    """(holds the financial grant, is the person themself)"""
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.office_permission_scope import hr_subject_access

    grant = can_see_financial(person.company)
    if not person.employee:
        return grant, False
    permitted = hr_subject_access(person.company, person.employee, "Employee") and frappe.has_permission(
        "Employee", "read", doc=person.employee,
    )
    own = permitted and frappe.db.exists("Employee", {"name": person.employee, "company": person.company,
        "user_id": frappe.session.user, "status": "Active"}) and not ended_employees(person.company, [person.employee])
    return bool(grant and permitted), bool(own)


def _masked(values) -> dict:
    return {field: rules.mask(field, value) if field in SECRET_FIELDS else value
            for field, value in values.items()}


def _payment_account(doctype, name, verification):
    if doctype != "Employee":
        return {"salary_mode": None, "state": "not_applicable"}
    mode = frappe.db.get_value("Employee", name, "salary_mode") or None
    state = "not_designated"
    if mode == "Bank":
        state = "default" if verification == "valid_format" else "needs_review"
    return {"salary_mode": mode, "state": state}


def get_details(person) -> dict:
    doctype, name, mapping = _target(person)
    grant, own = _access(person)
    result = {"profile_id": person.name, "state": "not_permitted", "masked": True, "can_edit": False,
              "can_reveal": False}
    if not grant and not own:
        return result
    from asoud_erp.api.v1.personnel import _manager

    values = _values(doctype, name, mapping)
    mismatch = _mismatch(person, values)
    normalized = {field: _comparable(field, value) for field, value in values.items()}
    known = banks()
    verification, issues = rules.verification(normalized, values["bank_name"], known)
    can_write = _manager(person.company, "write") and frappe.has_permission(doctype, "write", doc=name)
    return {**result, "state": "ok" if any(values.values()) else "not_recorded",
            "source": "employee" if person.employee else "party", **_masked(values),
            "can_edit": bool(grant and can_write), "can_reveal": grant,
            "revision": _revision(doctype, name, values), "party_mismatch": bool(mismatch), "mismatch_fields": mismatch,
            "verification_state": verification, "validation_issues": issues,
            "payment_account": _payment_account(doctype, name, verification),
            "warnings": rules.warnings_for(normalized, values["bank_name"], known)}


def reveal(person) -> dict:
    target = {"target_type": "ASOUD Party Profile", "target": person.name, "company": person.company}
    doctype, name, mapping = _target(person)
    if not _access(person)[0]:
        record("personnel.bank_reveal", result="denied", commit=True, **target)
        frappe.throw("برای مشاهدهٔ کامل اطلاعات بانکی مجوز ندارید.", frappe.PermissionError)
    values = _values(doctype, name, mapping)
    record("personnel.bank_reveal", strict=True, **target)
    return {"profile_id": person.name, "masked": False, "source": "employee" if person.employee else "party",
            **values}


def save(person, changes: dict, revision: str | None) -> dict:
    """``changes``: only the fields to change; "" clears one. ``person`` is locked by the caller."""
    from asoud_erp.api.v1.personnel import _manager

    if not _access(person)[0] or not _manager(person.company, "write"):
        frappe.throw("برای تغییر اطلاعات بانکی مجوز ندارید.", frappe.PermissionError)
    doctype, name, mapping = _target(person)
    stored = _values(doctype, name, mapping, lock=True)
    known = banks()
    updates = {}
    for field, value in changes.items():
        if not isinstance(value, str):
            frappe.throw(rules.TYPE_ERROR)
        if "*" in value or "•" in value:
            frappe.throw("مقدار پوشانده‌شده قابل ذخیره نیست؛ شمارهٔ کامل را وارد کنید.")
        clean = _comparable(field, value)
        if clean != _comparable(field, stored[field]):
            updates[field] = clean
    if not updates:
        return get_details(person)
    if not revision or revision != _revision(doctype, name, stored):
        frappe.throw("اطلاعات بانکی تغییر کرده است؛ پیش از ذخیره دوباره بارگذاری کنید.",
                     frappe.TimestampMismatchError)
    if updates.get("bank_name") and updates["bank_name"] not in known:
        frappe.throw("بانک را از فهرست بانک‌ها انتخاب کنید.")
    if len(updates.get("account_holder") or "") > 140:
        frappe.throw("نام صاحب حساب حداکثر ۱۴۰ نویسه است.")
    selected = known.get(updates.get("bank_name", stored["bank_name"]))
    # Only changed numbers are checked, so a legacy value does not block unrelated edits.
    for field in SECRET_FIELDS:
        if updates.get(field):
            error = rules.error_for(field, updates[field], selected)
            if error:
                frappe.throw(error)
    _write_bank_fields(doctype, name, mapping, stored, updates, person)
    return get_details(person)


def store_party_bank_fields(person, values):
    """Store already authorized and validated general-party edits after the ordinary save."""
    stored = _values("ASOUD Party Profile", person.name, PARTY, lock=True)
    updates = {field: value for field, value in values.items() if (value or "") != stored[field]}
    if updates:
        _write_bank_fields("ASOUD Party Profile", person.name, PARTY, stored, updates, person)
        person.update(updates)


def _write_bank_fields(doctype, name, mapping, stored, updates, person):
    # Column writes: an unrelated legacy value on the record must not block this, and
    # the automatic Version would keep full numbers. A masked Version is written instead.
    frappe.db.set_value(doctype, name, {mapping[field]: value or None for field, value in updates.items()})
    before, after = _masked(stored), _masked({**stored, **updates})
    if doctype == "ASOUD Party Profile":
        # A party's bank and holder names are sensitive too, not only numbers.
        before = {field: "••••" for field in before}
        after = {field: "••••" for field in after}
    before["account_holder"] = after["account_holder"] = "••••"
    # History readers drop a change whose two sides are equal, which two masks can be.
    changed = [[mapping[field], before[field], after[field] if after[field] != before[field] else
                f"{after[field]} (جدید)"] for field in updates]
    frappe.get_doc({"doctype": "Version", "ref_doctype": doctype, "docname": name,
                    "data": json.dumps({"changed": changed}, ensure_ascii=False)}).insert(ignore_permissions=True)
    record("personnel.bank_change", strict=True, target_type=doctype, target=name, company=person.company,
           details={"profile": person.name, "changed_fields": [mapping[field] for field in updates]})


def with_contract_iban(employee_row):
    """Adds ``iban`` to the Employee row of a contract preview or draft, for grant holders only."""
    if employee_row and can_see_financial(employee_row.get("company")):
        employee_row["iban"] = frappe.db.get_value("Employee", {
            "name": employee_row.get("name"), "company": employee_row.get("company"),
        }, "iban") or ""
    return employee_row


# IR and 24 digits of any script, however the text groups them.
IBAN_IN_TEXT = re.compile(r"[Ii][Rr](?:(?:&nbsp;|[\s\u200c\u200e\u200f-])*\d){24}")


def hide_contract_iban(company, employee, data):
    """Masks every IBAN in contract text read by someone other than the person without the grant.

    Stored text keeps the number it was issued with, so the current IBAN is not what to look for.
    """
    if can_see_financial(company) or frappe.db.get_value(
        "Employee", {"name": employee, "company": company}, "user_id",
    ) == frappe.session.user:
        return data

    def masked(match):
        return rules.mask("iban", rules.normalize_iban(match.group().replace("&nbsp;", "")))

    def walk(value):
        if isinstance(value, str):
            return IBAN_IN_TEXT.sub(masked, value)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    return walk(data)
