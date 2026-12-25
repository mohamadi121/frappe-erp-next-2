"""Online, company-scoped editing of the standard Employee insurance fields."""

import json
from datetime import date

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.insurance_metadata import COVERAGE_FIELDS, COVERAGE_STATUSES, WORKPLACE_FIELDS

PROVIDER = "Employee Health Insurance"
FIELDS = {"provider_id": "health_insurance_provider", "insurance_number": "health_insurance_no"}
EDITABLE_FIELDS = {**FIELDS, **COVERAGE_FIELDS}


def parse_changes(values):
    try:
        values = json.loads(values) if isinstance(values, str) else values
    except ValueError as exc:
        raise ValueError("ساختار اطلاعات بیمه معتبر نیست.") from exc
    if not isinstance(values, dict) or values.keys() - EDITABLE_FIELDS.keys():
        raise ValueError("فیلدهای اطلاعات بیمه معتبر نیستند.")
    changes = {}
    for key, value in values.items():
        if value is not None and (not isinstance(value, str) or len(value) > 140
                                  or any(ord(char) < 32 or ord(char) == 127 for char in value)):
            raise ValueError("مقدار بیمه باید متن معتبر و حداکثر ۱۴۰ نویسه باشد.")
        clean = value.strip() if value else ""
        changes[key] = (to_ascii_digits(clean) if key == "insurance_number" else clean) or None
        if key == "coverage_status" and clean and clean not in COVERAGE_STATUSES:
            raise ValueError("وضعیت پوشش بیمه معتبر نیست.")
        if key in ("coverage_start", "coverage_end") and clean:
            try:
                if date.fromisoformat(clean).isoformat() != clean:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("تاریخ پوشش بیمه را از تقویم انتخاب کنید.") from exc
    return changes


def coverage_dates(changes, employee):
    start, end = (changes.get(key, employee.get(COVERAGE_FIELDS[key]))
                  for key in ("coverage_start", "coverage_end"))
    if start and end and str(start) > str(end):
        raise ValueError("تاریخ پایان پوشش نمی‌تواند قبل از تاریخ شروع باشد.")


def _version_status(changes):
    field = COVERAGE_FIELDS["coverage_status"]
    if not isinstance(changes, list):
        return None
    for row in changes:
        if not isinstance(row, list) or len(row) != 3 or row[0] != field:
            continue
        before, after = (value if value in COVERAGE_STATUSES else None for value in row[1:])
        if before != after:
            return {"from_status": before, "to_status": after}
    return None


def _coverage_history(employee):
    import frappe

    result = []
    for version in frappe.get_all("Version", filters={"ref_doctype": "Employee", "docname": employee.name,
            "data": ["like", f"%{COVERAGE_FIELDS['coverage_status']}%"]},
            fields=["creation", "data"], order_by="creation desc, name desc", limit_page_length=50):
        try:
            data = json.loads(version.data or "{}")
        except ValueError:
            continue
        if isinstance(data, dict) and (values := _version_status(data.get("changed"))):
            result.append({"date": str(version.creation), **values})
    return result


def _workplace_target(employee, scope):
    import frappe

    if scope == "company":
        return "Company", employee.company
    if scope == "branch" and employee.branch and frappe.get_meta("Branch").has_field("company"):
        if frappe.db.get_value("Branch", employee.branch, "company") == employee.company:
            return "Branch", employee.branch
    return None


def _workplace_values(doc):
    return {key: doc.get(field) or None for key, field in WORKPLACE_FIELDS.items()}


def _can_edit_workplace(doc):
    import frappe

    return "System Manager" in frappe.get_roles() and frappe.has_permission(doc.doctype, "write", doc=doc)


def _workplace_revision(doc):
    from asoud_erp.services.personnel_native import fingerprint

    return fingerprint([doc.doctype, doc.name, str(doc.modified)])


def _workplaces(employee, *, can_edit):
    import frappe

    settings, effective = [], None
    for scope in ("company", "branch"):
        target = _workplace_target(employee, scope)
        if target is None or not all(frappe.get_meta(target[0]).has_field(field) for field in WORKPLACE_FIELDS.values()):
            continue
        doc = frappe.get_doc(*target)
        values = {"scope": scope, "label": doc.get("company_name" if scope == "company" else "branch") or doc.name,
                  **_workplace_values(doc)}
        if any(values[key] for key in WORKPLACE_FIELDS):
            effective = values
        if can_edit and _can_edit_workplace(doc):
            settings.append({**values, "target_id": doc.name, "revision": _workplace_revision(doc)})
    return {"effective": effective, "settings": settings}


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
    from asoud_erp.services.personnel_catalog import provider_rows
    from asoud_erp.services.personnel_dossier_metadata import SUPPLEMENTARY_FIELD
    from asoud_erp.services.personnel_employee import profile_revision

    employee = employee or _employee(person)
    editable = bool(_manager(employee.company) and hr_subject_access(employee.company, employee.name, "Employee", "write")
                    and frappe.has_permission("Employee", "write", doc=employee))
    provider = employee.get(FIELDS["provider_id"]) or None
    provider_readable = editable and frappe.has_permission(PROVIDER, "read")
    providers = provider_rows(limit=200) if provider_readable else []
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
        "provider_access": ("ok" if providers else "empty") if provider_readable else "forbidden",
        "supplementary_available": employee.meta.has_field(SUPPLEMENTARY_FIELD),
        "coverage": ({key: str(value) if (value := employee.get(field)) else None
                      for key, field in COVERAGE_FIELDS.items() if employee.meta.has_field(field)}
                     if all(employee.meta.has_field(field) for key, field in COVERAGE_FIELDS.items()
                            if key != "coverage_reason") else None),
        "coverage_history": _coverage_history(employee),
        "workplace": _workplaces(employee, can_edit=editable),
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
    if any(not employee.meta.has_field(EDITABLE_FIELDS[key]) for key in changes):
        frappe.throw("فیلدهای تکمیلی بیمه در این سایت هنوز نصب نشده‌اند.")
    try:
        if changes.keys() & {"coverage_start", "coverage_end"}:
            coverage_dates(changes, employee)
    except ValueError as exc:
        frappe.throw(str(exc))
    fields = {EDITABLE_FIELDS[key]: value for key, value in changes.items()
              if (str(employee.get(EDITABLE_FIELDS[key])) if employee.get(EDITABLE_FIELDS[key]) else None) != value}
    if fields:
        employee.update(fields)
        employee.save(ignore_version=False)
    personnel._save_receipt(person, request_id, "insurance", digest)
    return get_insurance(person, employee=employee)


def parse_workplace_changes(values):
    try:
        values = json.loads(values) if isinstance(values, str) else values
    except ValueError as exc:
        raise ValueError("ساختار تنظیمات کارگاه بیمه معتبر نیست.") from exc
    if not isinstance(values, dict) or values.keys() - WORKPLACE_FIELDS.keys():
        raise ValueError("فیلدهای تنظیمات کارگاه بیمه معتبر نیستند.")
    if any(value is not None and (not isinstance(value, str) or len(value) > 40 or
           any(ord(char) < 32 or ord(char) == 127 for char in value)) for value in values.values()):
        raise ValueError("کد کارگاه یا شعبه باید متن معتبر و حداکثر ۴۰ نویسه باشد.")
    return {WORKPLACE_FIELDS[key]: to_ascii_digits((value or "").strip()) or None for key, value in values.items()}


def save_workplace(name, scope, values, revision, request_id):
    import frappe

    from asoud_erp.api.v1 import personnel
    from asoud_erp.services.personnel_native import fingerprint
    from asoud_erp.services.security_audit import record

    person = personnel._person(name, write=True)
    personnel._request(request_id)
    try:
        changes = parse_workplace_changes(values)
    except ValueError as exc:
        frappe.throw(str(exc))
    employee = _employee(person, write=True)
    target = _workplace_target(employee, scope)
    if target is None:
        frappe.throw("شرکت یا شعبهٔ بیمه در این پرونده معتبر نیست.")
    doc = frappe.get_doc(*target)
    if not _can_edit_workplace(doc):
        frappe.throw("ویرایش اطلاعات کارگاه بیمه نیازمند مجوز شرکت یا شعبه است.", frappe.PermissionError)
    if not all(doc.meta.has_field(field) for field in WORKPLACE_FIELDS.values()):
        frappe.throw("فیلدهای کارگاه بیمه در این سایت هنوز نصب نشده‌اند.")
    doc = frappe.get_doc(*target, for_update=True)
    doc.check_permission("write")
    person = personnel._lock_person(name, person)
    employee = _employee(person, write=True, lock=True)
    if _workplace_target(employee, scope) != target:
        frappe.throw("دفتر یا شعبهٔ کارمند تغییر کرده است؛ پیش از ادامه دوباره بارگیری کنید.",
                     frappe.TimestampMismatchError)
    digest = fingerprint({"scope": scope, "target": target, "changes": changes, "revision": revision})
    if personnel._receipt(person, request_id, "insurance_workplace", digest):
        return get_insurance(person, employee=employee)
    if frappe.db.exists("ASOUD Personnel Record", {"request_id": request_id}):
        frappe.throw("این شناسهٔ درخواست قبلاً برای عملیات دیگری ثبت شده است.")
    if not isinstance(revision, str) or revision != _workplace_revision(doc):
        frappe.throw("تنظیمات کارگاه تغییر کرده است؛ پیش از ذخیره دوباره بارگیری کنید.",
                     frappe.TimestampMismatchError)
    changes = {field: value for field, value in changes.items() if doc.get(field) != value}
    if changes:
        doc.update(changes)
        doc.save()
        record("hr.insurance_workplace", actor=frappe.session.user, company=employee.company,
               target_type=doc.doctype, target=doc.name, details={"fields": sorted(changes)})
    personnel._save_receipt(person, request_id, "insurance_workplace", digest)
    return get_insurance(person, employee=employee)
