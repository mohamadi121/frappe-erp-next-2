"""One-row changes on the native Employee education and previous-work tables."""

import json

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.personnel_additional_background import SECTIONS as EXTRA_SECTIONS
from asoud_erp.services.personnel_additional_background import (
    clean_value,
    identifiers,
    settings,
    validate_row,
)
from asoud_erp.services.personnel_dossier_metadata import (
    EDUCATION_EXTENSIONS,
    EDUCATION_YEAR_BASIS,
    MARRIAGE_FIELD,
)

SECTIONS = {
    "education": ("education", "Employee Education", {
        "school": "school_univ", "qualification": "qualification", "level": "level",
        "year_of_passing": "year_of_passing", "major": "maj_opt_subj", "grade": "class_per",
        **EDUCATION_EXTENSIONS, "passing_year_basis": EDUCATION_YEAR_BASIS,
    }),
    "previous_work": ("external_work_history", "Employee External Work History", {
        "company": "company_name", "designation": "designation", "experience": "total_experience",
        "address": "address", "contact": "contact",
    }),
    **EXTRA_SECTIONS,
}
TEXT_LIMITS = {"school": 500, "address": 500, "major": 1000}


def _section(section):
    if not isinstance(section, str) or section not in SECTIONS:
        raise ValueError("بخش سابقه معتبر نیست.")
    return SECTIONS[section]


def _clean(key, value):
    if key in {*EDUCATION_EXTENSIONS, "passing_year_basis"}:
        return clean_value(key, value)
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
    if operation == "settings" and section == "family":
        family_fields = {"marital_status": "marital_status", "family_background": "family_background",
                         "marriage_date": MARRIAGE_FIELD}
        if row_id is not None or not isinstance(values, dict) or values.keys() - family_fields.keys():
            raise ValueError("فیلدهای اطلاعات خانوادگی معتبر نیستند.")
        return {"operation": operation, "id": None, "values": {
            family_fields[key]: clean_value("notes" if key == "family_background" else key, value)
            for key, value in values.items()}}
    if operation not in ("create", "update", "delete"):
        raise ValueError("عملیات سابقه معتبر نیست.")
    if (operation == "create" and row_id is not None) or (
        operation != "create" and (not isinstance(row_id, str) or not 1 <= len(row_id) <= 140)
    ):
        raise ValueError("شناسهٔ ردیف سابقه معتبر نیست.")
    accepted = set(fields) | ({"qualification_option"} if section == "education" else set())
    if not isinstance(values, dict) or values.keys() - accepted or (operation == "delete" and values):
        raise ValueError("فیلدهای سابقه معتبر نیستند.")
    cleaned = {fields[key]: (clean_value if section in EXTRA_SECTIONS else _clean)(key, value)
               for key, value in values.items() if key != "qualification_option"}
    if "qualification_option" in values:
        option = values["qualification_option"]
        if not isinstance(option, str) or not 1 <= len(option) <= 140:
            raise ValueError("مقطع را از فهرست معتبر انتخاب کنید.")
        cleaned["qualification_option"] = option
    if section == "education" and cleaned.get(EDUCATION_YEAR_BASIS) and cleaned.get("year_of_passing") is not None \
            and not 1200 <= cleaned["year_of_passing"] <= 1600:
        raise ValueError("سال شمسی فراغت از تحصیل معتبر نیست.")
    if operation == "create" and not any(cleaned.values()):
        raise ValueError("برای افزودن سابقه، دست‌کم یک فیلد را تکمیل کنید.")
    return {"operation": operation, "id": row_id, "values": cleaned}


def rows(employee, section):
    table, _, fields = _section(section)
    return [dict(id=row.name, **{key: identifiers(row.get(field)) if key == "family_ids" else row.get(field)
                               for key, field in fields.items()})
            for row in (employee.get(table) or [] if employee else []) if not row.get("archived")]


def apply_change(employee, section, change, *, person=None):
    table, doctype, fields = _section(section)
    operation, values = change["operation"], dict(change["values"])
    if operation == "settings":
        meta = employee.meta
        if any(not meta.has_field(field) for field in values):
            raise ValueError("فیلدهای تکمیلی خانواده هنوز نصب نشده‌اند.")
        marital = meta.get_field("marital_status")
        if values.get("marital_status") and values["marital_status"] not in (marital.options or "").splitlines():
            raise ValueError("وضعیت تأهل معتبر نیست.")
        if values.get(MARRIAGE_FIELD) and values.get("marital_status", employee.marital_status) != "Married":
            raise ValueError("تاریخ ازدواج برای وضعیت متأهل ثبت می‌شود.")
        employee.update(values)
        return bool(values)
    if "qualification_option" in values:
        from asoud_erp.services.personnel_catalog import CATALOG, QUALIFICATIONS

        option = values.pop("qualification_option")
        if option.startswith("preset:"):
            key = option.removeprefix("preset:")
            if not key.isascii() or not key.isdigit() or len(key) > 2 or int(key) >= len(QUALIFICATIONS):
                raise ValueError("مقطع تحصیلی معتبر نیست.")
            qualification, level = QUALIFICATIONS[int(key)]
        else:
            import frappe

            entry = frappe.db.get_value(CATALOG, {"name": option, "company": employee.company, "kind": "qualification"},
                                        ["label", "native_level"], as_dict=True)
            if not entry:
                raise ValueError("مقطع به این شرکت تعلق ندارد.")
            qualification, level = entry.label, entry.native_level
        values.update(qualification=qualification, level=level)
    if person is not None:
        import frappe

        if any(not frappe.get_meta(doctype).has_field(key) for key in values):
            raise ValueError("فیلدهای تکمیلی این سابقه هنوز نصب نشده‌اند.")
    if operation == "create":
        if person is not None:
            validate_row(person, employee, section, None, values, fields)
        employee.append(table, values)
        return True
    row = next((item for item in employee.get(table) or [] if item.name == change["id"] and not item.get("archived")), None)
    if row is None:
        raise ValueError("این ردیف سابقه به این پرونده تعلق ندارد.")
    if operation == "delete":
        if section == "family" and any(row.name in identifiers(item.family_ids)
                                       for item in employee.get(EXTRA_SECTIONS["supplementary_insurance"][0]) or []):
            raise ValueError("عضو خانواده در سابقهٔ پوشش بیمه استفاده شده است و بایگانی نمی‌شود.")
        if section in EXTRA_SECTIONS:
            row.archived = 1
            return True
        employee.remove(row)
        return True
    changed = {key: value for key, value in values.items() if row.get(key) != value}
    if changed:
        if person is not None:
            validate_row(person, employee, section, row, changed, fields)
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
    if employee and section in EXTRA_SECTIONS and not _manager(person.company, "read") \
            and employee.user_id != frappe.session.user:
        frappe.throw("اطلاعات این بخش فقط برای خود پرسنل و مدیر مجاز قابل مشاهده است.", frappe.PermissionError)
    field = employee.meta.get_field(table) if employee else None
    available = bool(field and field.fieldtype == "Table" and field.options == doctype)
    can_edit = bool(available and _manager(person.company)
                    and hr_subject_access(person.company, employee.name, "Employee", "write")
                    and frappe.has_permission("Employee", "write", doc=employee))
    level = frappe.get_meta(doctype).get_field("level") if available and section == "education" else None
    result = {"section": section, "employee_id": employee.name if employee else None, "company_id": person.company,
              "available": available, "can_edit": can_edit, "revision": profile_revision(person),
              "rows": rows(employee, section) if available else [],
              "levels": (level.options or "").splitlines() if level else []}
    if available and section == "family":
        result["settings"] = settings(employee)
    if available and section == "education":
        from asoud_erp.services.personnel_catalog import CATALOG, QUALIFICATIONS

        ranks = {label: rank for rank, (label, _) in enumerate(QUALIFICATIONS)}
        labels = {row["qualification"] for row in result["rows"] if row["qualification"]}
        if labels and frappe.db.exists("DocType", CATALOG):
            ranks.update(frappe.db.get_all(CATALOG,
                filters={"company": employee.company, "kind": "qualification", "label": ["in", list(labels)]},
                fields=["label", "rank"], as_list=True))
        native_ranks = {"Under Graduate": 0, "Graduate": 6, "Post Graduate": 7}
        completed = [row for row in result["rows"] if row["qualification"] and (
            row["study_status"] == "Completed" or not row["study_status"] and row["year_of_passing"])]
        result["highest"] = max(completed, key=lambda row: (
            ranks.get(row["qualification"], native_ranks.get(row["level"], -1)),
            row["year_of_passing"] or 0 if row["passing_year_basis"] == "Solar Hijri" else 0,
        ), default=None)
        education_meta = frappe.get_meta(doctype)
        result["extended"] = all(education_meta.has_field(field)
                                 for field in (*EDUCATION_EXTENSIONS.values(), EDUCATION_YEAR_BASIS))
        if can_edit and result["extended"]:
            from datetime import date

            from asoud_erp.services.personnel_documents import list_documents

            result["documents"] = [{"id": row["id"], "label": row["title"]}
                                   for row in list_documents(person, employee, date.today())]
    if available and section == "supplementary_insurance":
        result["members"] = [{"id": row["id"], "label": f"{row['first_name']} {row['last_name']}"}
                             for row in rows(employee, "family")]
        provider_ids = {row["provider_id"] for row in result["rows"] if row["provider_id"]}
        if provider_ids:
            providers = dict(frappe.get_all("Employee Health Insurance", as_list=True,
                filters={"name": ["in", list(provider_ids)]}, fields=["name", "health_insurance_name"],
                limit_page_length=len(provider_ids)))
            for row in result["rows"]:
                row["provider_label"] = providers.get(row["provider_id"])
    return result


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
        changed = apply_change(employee, section, change, person=person)
    except ValueError as exc:
        frappe.throw(str(exc))
    if changed:
        employee.save()
    personnel._save_receipt(person, request_id, "background", digest)
    return read_background(person, section, employee=employee)
