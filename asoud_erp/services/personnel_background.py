"""One-row changes on the native Employee education and previous-work tables."""

import json

from asoud_erp.services.digits import to_ascii_digits

SECTIONS = {
    "education": ("education", "Employee Education", {
        "school": "school_univ", "qualification": "qualification", "level": "level",
        "year_of_passing": "year_of_passing", "major": "maj_opt_subj", "grade": "class_per",
    }),
    "previous_work": ("external_work_history", "Employee External Work History", {
        "company": "company_name", "designation": "designation", "experience": "total_experience",
        "address": "address", "contact": "contact",
    }),
}
TEXT_LIMITS = {"school": 500, "address": 500, "major": 1000}


def _section(section):
    if not isinstance(section, str) or section not in SECTIONS:
        raise ValueError("بخش سابقه معتبر نیست.")
    return SECTIONS[section]


def _clean(key, value):
    if value is None or value == "":
        return None
    if key == "year_of_passing":
        if type(value) is int and 1 <= value <= 9999:
            return value
        if isinstance(value, str):
            year = to_ascii_digits(value.strip())
            if year.isascii() and year.isdigit() and 1 <= len(year) <= 4 and int(year):
                return int(year)
        raise ValueError("سال فراغت از تحصیل باید عدد معتبر باشد.")
    if not isinstance(value, str) or len(value) > TEXT_LIMITS.get(key, 140) or "\0" in value:
        raise ValueError("متن یکی از فیلدهای سابقه معتبر نیست.")
    value = value.strip()
    if key == "contact":
        value = to_ascii_digits(value)
    return value or None


def parse_change(section, change):
    _, _, fields = _section(section)
    try:
        change = json.loads(change) if isinstance(change, str) else change
    except ValueError as exc:
        raise ValueError("ساختار سابقه معتبر نیست.") from exc
    if not isinstance(change, dict) or set(change) - {"operation", "id", "values"}:
        raise ValueError("ساختار سابقه معتبر نیست.")
    operation = change.get("operation")
    row_id = change.get("id")
    values = change.get("values", {})
    if operation not in ("create", "update", "delete"):
        raise ValueError("عملیات سابقه معتبر نیست.")
    if (operation == "create" and row_id is not None) or (
        operation != "create" and (not isinstance(row_id, str) or not 1 <= len(row_id) <= 140)
    ):
        raise ValueError("شناسهٔ ردیف سابقه معتبر نیست.")
    if not isinstance(values, dict) or values.keys() - fields.keys() or (operation == "delete" and values):
        raise ValueError("فیلدهای سابقه معتبر نیستند.")
    cleaned = {fields[key]: _clean(key, value) for key, value in values.items()}
    if operation == "create" and not any(cleaned.values()):
        raise ValueError("برای افزودن سابقه، دست‌کم یک فیلد را تکمیل کنید.")
    return {"operation": operation, "id": row_id, "values": cleaned}


def rows(employee, section):
    table, _, fields = _section(section)
    return [dict(id=row.name, **{key: row.get(field) for key, field in fields.items()})
            for row in (employee.get(table) or [] if employee else [])]


def apply_change(employee, section, change):
    table, _, _ = _section(section)
    operation, values = change["operation"], change["values"]
    if operation == "create":
        employee.append(table, values)
        return True
    row = next((item for item in employee.get(table) or [] if item.name == change["id"]), None)
    if row is None:
        raise ValueError("این ردیف سابقه به این پرونده تعلق ندارد.")
    if operation == "delete":
        employee.remove(row)
        return True
    changed = {key: value for key, value in values.items() if row.get(key) != value}
    if changed:
        row.update(changed)
    return bool(changed)


def read_background(person, section, *, employee=None):
    import frappe

    from asoud_erp.api.v1.personnel import _employee_permission, _manager
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_employee import profile_revision

    try:
        table, doctype, _ = _section(section)
    except ValueError as exc:
        frappe.throw(str(exc))
    if person.employee and employee is None:
        employee = _employee_permission(person.employee, person.company)
    field = employee.meta.get_field(table) if employee else None
    available = bool(field and field.fieldtype == "Table" and field.options == doctype)
    can_edit = bool(available and _manager(person.company)
                    and hr_subject_access(person.company, employee.name, "Employee", "write")
                    and frappe.has_permission("Employee", "write", doc=employee))
    level = frappe.get_meta(doctype).get_field("level") if available and section == "education" else None
    return {"section": section, "employee_id": employee.name if employee else None, "company_id": person.company,
            "available": available, "can_edit": can_edit, "revision": profile_revision(person),
            "rows": rows(employee, section) if available else [],
            "levels": (level.options or "").splitlines() if level else []}


def save_background(name, section, change, revision, request_id):
    import frappe

    from asoud_erp.api.v1 import personnel
    from asoud_erp.services.personnel_employee import employee_for, profile_revision
    from asoud_erp.services.personnel_native import fingerprint

    person = personnel._person(name, write=True)
    personnel._request(request_id)
    try:
        change = parse_change(section, change)
    except ValueError as exc:
        frappe.throw(str(exc))
    if not person.employee:
        frappe.throw("برای ثبت سابقه، ابتدا رابطهٔ استخدامی را تکمیل کنید.")
    if not isinstance(revision, str) or len(revision) != 64:
        frappe.throw("شناسهٔ نسخهٔ پرونده معتبر نیست.")
    person = personnel._lock_person(name, person)
    employee = employee_for(person, lock=True)
    state = read_background(person, section, employee=employee)
    if not state["available"] or not state["can_edit"]:
        frappe.throw("امکان ویرایش این سابقه وجود ندارد.", frappe.PermissionError)
    digest = fingerprint({"section": section, "change": change, "revision": revision})
    if personnel._receipt(person, request_id, "background", digest):
        return state
    if frappe.db.exists("ASOUD Personnel Record", {"request_id": request_id}):
        frappe.throw("این شناسهٔ درخواست قبلاً برای عملیات دیگری ثبت شده است.")
    if profile_revision(person, lock=True) != revision:
        frappe.throw("سوابق پرونده تغییر کرده است؛ پیش از ذخیره دوباره بارگیری کنید.",
                     frappe.TimestampMismatchError)
    try:
        changed = apply_change(employee, section, change)
    except ValueError as exc:
        frappe.throw(str(exc))
    if changed:
        employee.save()
    personnel._save_receipt(person, request_id, "background", digest)
    return read_background(person, section, employee=employee)
