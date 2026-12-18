"""Employee owns shared HR fields; Party Profile owns Iranian extensions.

Profile columns are retained for backwards compatibility, never preferred over
an existing Employee. This module does not create payroll or employment masters.
"""
import hashlib
import json

import frappe

from asoud_erp.services.digits import normalize_numeric_text

#: Employee columns that hold identifier/number values and must stay ASCII.
NUMERIC_EMPLOYEE_FIELDS = ("cell_number", "emergency_phone_number", "employee_number",
                           "attendance_device_id", "notice_number_of_days")

# Keys also kept as columns on ASOUD Party Profile (legacy search cache).
PROFILE_CACHE_FIELDS = {
    "display_name": "employee_name", "mobile": "cell_number", "email": "personal_email",
    "birth_date": "date_of_birth", "date_of_joining": "date_of_joining",
    "employee_gender": "gender", "job_title": "designation", "department": "department",
    "employment_type": "employment_type", "address_line": "current_address",
}

EMPLOYEE_FIELDS = {
    **PROFILE_CACHE_FIELDS,
    "first_name": "first_name", "last_name": "last_name",
    "marital_status": "marital_status", "blood_group": "blood_group",
    "emergency_contact_name": "person_to_be_contacted", "emergency_phone": "emergency_phone_number",
    "emergency_relation": "relation", "company_email": "company_email", "branch": "branch",
    "reports_to": "reports_to", "final_confirmation_date": "final_confirmation_date",
    "contract_end_date": "contract_end_date", "notice_number_of_days": "notice_number_of_days",
}

# Persian labels of Employee fields, for change history. Values are never exposed.
EMPLOYEE_FIELD_LABELS = {
    "employee_name": "نام", "first_name": "نام", "last_name": "نام خانوادگی",
    "cell_number": "موبایل", "personal_email": "ایمیل",
    "date_of_birth": "تولد", "date_of_joining": "شروع کار", "gender": "جنسیت",
    "designation": "سمت", "department": "واحد سازمانی", "employment_type": "نوع استخدام",
    "current_address": "آدرس", "marital_status": "وضعیت تأهل", "blood_group": "گروه خونی",
    "person_to_be_contacted": "تماس اضطراری", "emergency_phone_number": "تلفن اضطراری",
    "relation": "نسبت تماس اضطراری", "company_email": "ایمیل سازمانی", "branch": "شعبه",
    "reports_to": "مدیر مستقیم", "final_confirmation_date": "پایان دوره آزمایشی",
    "contract_end_date": "پایان قرارداد", "notice_number_of_days": "مهلت اعلام",
    "bank_name": "اطلاعات بانکی", "bank_ac_no": "اطلاعات بانکی", "iban": "اطلاعات بانکی",
    "status": "وضعیت همکاری", "relieving_date": "تاریخ پایان همکاری", "image": "تصویر",
}

LINK_FIELDS = {"job_title": ("Designation", "designation_name"),
               "department": ("Department", "department_name"),
               "employment_type": ("Employment Type", "employee_type_name"),
               "branch": ("Branch", "branch"),
               "reports_to": ("Employee", "employee_name")}


def chart_jobs(company):
    if not company:
        return []
    raw = frappe.db.get_value("ASOUD Organization Chart", {"company": company}, "structure_json")
    return [{"code": row.get("code"), "title": row["title"], "department": row.get("department_id") or "",
             "designation": row.get("designation_id")}
            for row in json.loads(raw or "[]") if row.get("title")]

def chart_assignment(company, employee):
    """Only explicit native links; never infer an assignment from names or dates."""
    if not employee:
        return None
    raw = frappe.db.get_value("ASOUD Organization Chart", {"company": company}, "structure_json")
    key = f"employee:{employee}"
    matches = [row for row in json.loads(raw or "[]")
               if key in (row.get("occupants") or []) or row.get("employee") == key]
    if len(matches) != 1:
        return {"managed": True} if matches else None
    row = matches[0]
    history = [item for item in row.get("assignment_history", [])
               if item.get("employee") == key and not item.get("ended_at")]
    return {
        "managed": True, "title": row.get("title"), "department": row.get("department_id"),
        "position_id": row["code"], "designation": row.get("designation_id"),
        "manager_mode": history[0].get("reporting_policy", {}).get("mode") if len(history) == 1 else None,
        "started_at": history[0].get("started_at") if len(history) == 1 else None,
    }


def validate_manager_chain(employee):
    seen = {employee.name}
    current = employee.reports_to
    while current:
        if current in seen:
            frappe.throw("این انتخاب باعث ایجاد چرخه در رابطهٔ مدیر مستقیم می‌شود.")
        seen.add(current)
        manager = frappe.db.get_value(
            "Employee", {"name": current, "company": employee.company}, ["reports_to"], as_dict=True,
        )
        current = manager.reports_to if manager else None


def _assignable_filters(key, company):
    if key == "department":
        return {"company": company, "is_group": 0, "disabled": 0}
    if key == "reports_to":
        return {"company": company, "status": "Active"}
    if key == "branch":
        field = frappe.get_meta("Branch").get_field("company")
        # Standard sites without an office link cannot safely offer a new branch.
        if not field or field.fieldtype != "Link" or field.options != "Company":
            return {"name": ["in", []]}
        filters = {"company": company}
        if frappe.get_meta("Branch").has_field("disabled"):
            filters["disabled"] = 0
        return filters
    return {}


def resolve_link(key, value, company):
    if not value or key not in LINK_FIELDS:
        return value
    doctype, title_field = LINK_FIELDS[key]
    scope = _assignable_filters(key, company)
    if key == "branch" and "company" not in scope:
        frappe.throw("ارتباط معتبر شعبه با دفتر در تنظیمات تعریف نشده است.")
    if frappe.db.exists(doctype, value):
        if not scope or frappe.db.exists(doctype, {**scope, "name": value}):
            return value
        frappe.throw("این گزینه در دفتر جاری قابل تخصیص نیست.")
    filters = {**scope, title_field: value}
    matches = frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=2)
    if len(matches) != 1:
        frappe.throw(f"Select an existing {doctype}; the supplied name is missing or ambiguous")
    return matches[0]


def profile_options(company):
    from asoud_erp.services.person_identity import employee_codes

    result = {}
    chart = chart_jobs(company)
    for key, (doctype, label) in LINK_FIELDS.items():
        if key == "reports_to":
            continue
        filters = _assignable_filters(key, company)
        result[key] = [
            {"name": row.name, "label": row.get(label) or row.name}
            for row in frappe.get_all(doctype, filters=filters, fields=["name", label],
                                      order_by="name", limit_page_length=0)
        ]
    result["reports_to"] = frappe.get_all("Employee", filters=_assignable_filters("reports_to", company),
                                          fields=["name", "employee_name", "designation", "department"],
                                          order_by="employee_name", limit_page_length=0)
    codes = employee_codes(company, [row["name"] for row in result["reports_to"]])
    units = {row["name"]: row["label"] for row in result["department"]}
    for row in result["reports_to"]:
        row["department_label"] = units.get(row["department"], "")
        row["shared_person_code"] = codes.get(row["name"])
    result["job_departments"] = {
        row["name"]: sorted({job["department"] for job in chart
                             if job["designation"] == row["name"] and job["department"]})
        for row in result["job_title"]
    }
    return result


def employee_for(person, lock=False):
    if not person.get("employee"):
        frappe.throw("Link this profile to an Employee before recording HR transactions")
    if lock:
        frappe.db.sql("select name from `tabEmployee` where name=%s for update", (person.employee,))
    employee = frappe.get_doc("Employee", person.employee, for_update=lock)
    if employee.company != person.company:
        frappe.throw("Employee company mismatch", frappe.PermissionError)
    return employee


def shared_values(person, *, combine_given_names=False):
    if not person.get("employee"):
        return {}
    employee = employee_for(person)
    result = {key: str(value) if (value := employee.get(field)) is not None else ""
              for key, field in EMPLOYEE_FIELDS.items()
              if employee.meta.has_field(field)}
    result["employee_status"] = employee.status
    if combine_given_names and employee.get("middle_name"):
        result["first_name"] = " ".join(filter(None, (employee.first_name, employee.middle_name)))
    if not result.get("job_title") and person.get("job_title"):
        result["job_title"] = str(person.job_title)
    result["disabled"] = employee.status != "Active"
    return result


def profile_revision(person, lock=False):
    employee = employee_for(person, lock=lock) if person.get("employee") else None
    value = f"{person.modified}|{employee.name if employee else ''}|{employee.modified if employee else ''}"
    return hashlib.sha256(value.encode()).hexdigest()


def write_shared(person, values):
    employee = employee_for(person, lock=True)
    assignment = chart_assignment(employee.company, employee.name)
    if any(key in values and str(values[key] or "") != str(employee.get(EMPLOYEE_FIELDS[key]) or "")
           for key in ("department", "job_title", "reports_to")) and assignment:
        frappe.throw("برای تغییر واحد یا جایگاه این پرسنل از مدیریت انتساب در ساختار سازمانی استفاده کنید.")
    reports_to_before = employee.reports_to
    for key, target in EMPLOYEE_FIELDS.items():
        if key not in values:
            continue
        if not employee.meta.has_field(target):
            if values[key]:
                frappe.throw(f"Employee field {target} is unavailable; install the matching HRMS version")
            continue
        value = values[key] or None
        if key in LINK_FIELDS and str(value or "") == str(employee.get(target) or ""):
            # A historical assignment may no longer be selectable. An unrelated
            # edit must not detach it or make the whole profile impossible to edit.
            continue
        value = resolve_link(key, value, employee.company)
        if key == "display_name":
            if not str(value or "").strip():
                frappe.throw("Name is required")
            if not ({"first_name", "last_name"} & values.keys()) and str(value).strip() != employee.employee_name:
                employee.first_name = str(value).strip()
                employee.middle_name = None
                employee.last_name = None
            continue
        if target in NUMERIC_EMPLOYEE_FIELDS:
            value = normalize_numeric_text(value)
        if key == "notice_number_of_days" and value is not None:
            value = int(value)
        # Link validation is intentionally left to the standard controller.
        employee.set(target, value)
    if "department" in values and employee.department:
        company = frappe.db.get_value("Department", employee.department, "company")
        if company and company != employee.company:
            frappe.throw("Department company mismatch")
    if "reports_to" in values and employee.reports_to:
        if employee.reports_to == employee.name:
            frappe.throw("An employee cannot report to themselves")
        if frappe.db.get_value("Employee", employee.reports_to, "company") != employee.company:
            frappe.throw("The manager must belong to the same company")
        if employee.reports_to != reports_to_before:
            validate_manager_chain(employee)
    employee.save(ignore_permissions=True)
    return employee


def refresh_profile_cache(employee, method=None):
    """Keep legacy search columns usable after a change made in ERPNext itself."""
    values = {}
    for key, field in PROFILE_CACHE_FIELDS.items():
        if not employee.meta.has_field(field):
            continue
        value = employee.get(field)
        if key == "job_title" and not value:
            before = employee.get_doc_before_save()
            if not before or not before.get(field):
                continue  # keep a chart title with no native Designation mapping
        values[key] = normalize_numeric_text(value) if field in NUMERIC_EMPLOYEE_FIELDS else value
    for name in frappe.get_all("ASOUD Party Profile", filters={"employee": employee.name,
                              "company": employee.company}, pluck="name"):
        # The Employee controller has already validated and authorized the write.
        frappe.db.set_value("ASOUD Party Profile", name, values, update_modified=False)
