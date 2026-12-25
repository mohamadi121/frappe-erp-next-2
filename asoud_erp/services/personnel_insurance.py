"""Online, company-scoped editing of the standard Employee insurance fields."""

import json

from asoud_erp.services.digits import to_ascii_digits

PROVIDER = "Employee Health Insurance"
FIELDS = {"provider_id": "health_insurance_provider", "insurance_number": "health_insurance_no"}


def parse_changes(values):
    try:
        values = json.loads(values) if isinstance(values, str) else values
    except ValueError as exc:
        raise ValueError("ساختار اطلاعات بیمه معتبر نیست.") from exc
    if not isinstance(values, dict) or values.keys() - FIELDS.keys():
        raise ValueError("فقط بیمه‌گر و شمارهٔ بیمه قابل ویرایش است.")
    changes = {}
    for key, value in values.items():
        if value is not None and (not isinstance(value, str) or len(value) > 140
                                  or any(ord(char) < 32 or ord(char) == 127 for char in value)):
            raise ValueError("مقدار بیمه باید متن معتبر و حداکثر ۱۴۰ نویسه باشد.")
        clean = value.strip() if value else ""
        changes[key] = (to_ascii_digits(clean) if key == "insurance_number" else clean) or None
    return changes


def _employee(person, *, write=False, lock=False):
    import frappe

    from asoud_erp.api.v1.personnel import _employee_permission
    from asoud_erp.services.personnel_employee import employee_for

    if not person.employee:
        frappe.throw("برای مشاهدهٔ بیمه، پرونده باید به رابطهٔ استخدامی متصل باشد.")
    employee = employee_for(person, lock=lock)
    if not all(employee.meta.has_field(field) for field in FIELDS.values()):
        frappe.throw("فیلدهای استاندارد بیمه در این سایت پیکربندی نشده‌اند.")
    return _employee_permission(employee.name, employee.company, write=write, employee=employee)


def get_insurance(person, *, employee=None):
    import frappe

    from asoud_erp.api.v1.personnel import _manager
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_employee import profile_revision

    employee = employee or _employee(person)
    editable = bool(_manager(employee.company) and hr_subject_access(employee.company, employee.name, "Employee", "write")
                    and frappe.has_permission("Employee", "write", doc=employee))
    provider = employee.get(FIELDS["provider_id"]) or None
    providers = frappe.get_list(PROVIDER, fields=["name as id", "health_insurance_name as label"],
                                order_by="name", limit_page_length=0) if editable and frappe.has_permission(
                                    PROVIDER, "read",
                                ) else []
    return {
        "employee_id": employee.name,
        "company_id": employee.company,
        "provider_id": provider,
        "provider_label": (frappe.db.get_value(PROVIDER, provider, "health_insurance_name") or provider)
                          if provider else None,
        "insurance_number": employee.get(FIELDS["insurance_number"]) or None,
        "revision": profile_revision(person),
        "can_edit": editable,
        "providers": providers,
    }


def save_insurance(name, values, revision, request_id):
    import frappe

    from asoud_erp.api.v1 import personnel
    from asoud_erp.services.personnel_employee import profile_revision
    from asoud_erp.services.personnel_native import fingerprint

    person = personnel._person(name, write=True)
    personnel._request(request_id)
    try:
        changes = parse_changes(values)
    except ValueError as exc:
        frappe.throw(str(exc))
    if not isinstance(revision, str) or len(revision) != 64:
        frappe.throw("شناسهٔ نسخهٔ پروندهٔ بیمه معتبر نیست.")
    _employee(person, write=True)
    person = personnel._lock_person(name, person)
    employee = _employee(person, write=True, lock=True)
    digest = fingerprint({"changes": changes, "revision": revision})
    if personnel._receipt(person, request_id, "insurance", digest):
        return get_insurance(person, employee=employee)
    if frappe.db.exists("ASOUD Personnel Record", {"request_id": request_id}):
        frappe.throw("این شناسهٔ درخواست قبلاً برای عملیات دیگری ثبت شده است.")
    if profile_revision(person, lock=True) != revision:
        frappe.throw("پروندهٔ بیمه تغییر کرده است؛ پیش از ذخیره دوباره بارگیری کنید.",
                     frappe.TimestampMismatchError)
    if "provider_id" in changes and (provider := changes["provider_id"]) and provider != employee.health_insurance_provider:
        if not frappe.has_permission(PROVIDER, "read") or not frappe.get_list(
            PROVIDER, filters={"name": provider}, pluck="name", limit_page_length=1,
        ):
            frappe.throw("بیمه‌گر را از فهرست معتبر انتخاب کنید.")
    fields = {FIELDS[key]: value for key, value in changes.items() if employee.get(FIELDS[key]) != value}
    if fields:
        employee.update(fields)
        employee.save()
    personnel._save_receipt(person, request_id, "insurance", digest)
    return get_insurance(person, employee=employee)
