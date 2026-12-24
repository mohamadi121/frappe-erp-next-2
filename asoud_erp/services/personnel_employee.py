"""Employee owns shared HR fields; Party Profile owns Iranian extensions.

Profile columns are retained for backwards compatibility, never preferred over
an existing Employee. This module does not create payroll or employment masters.
"""
import hashlib
import json

import frappe

from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.personnel_contract import PRE_EMPLOYMENT_PERSONAL, employment_type_label
from asoud_erp.services.personnel_file import pair_contradicts

NO_POSITIONS = "برای این واحد سازمانی هنوز جایگاهی تعریف نشده است؛ ابتدا در ساختار سازمانی جایگاه تعریف کنید."

#: Party fields that are mirrored onto the Employee when it is first linked.
EMPLOYEE_SHARED_FIELDS = ("display_name", "mobile", "email", "province", "city", "address_line",
                          "postal_code", "birth_date", "employee_gender", "date_of_joining",
                          "job_title", "department", "employment_type")
#: What the general party form may change on an Employee that already exists. Unit,
#: position, employment type and dates belong to the personnel file.
GENERAL_FORM_FIELDS = ("display_name", "mobile", "email", "address_line", "birth_date", "employee_gender")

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

LINK_NAMES = {"job_title": "عنوان شغلی", "department": "واحد سازمانی", "employment_type": "نوع استخدام",
              "branch": "شعبه", "reports_to": "مدیر مستقیم"}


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


def assignable_departments(company):
    """Leaf units, and group units that the chart gives positions."""
    filters = {"company": company, "disabled": 0}
    names = set(frappe.get_all("Department", filters={**filters, "is_group": 0}, pluck="name",
                               limit_page_length=0))
    positioned = [row["department"] for row in chart_jobs(company) if row["department"]]
    if positioned:
        names.update(frappe.get_all("Department", filters={**filters, "name": ["in", positioned]},
                                    pluck="name", limit_page_length=0))
    return sorted(names)


def validate_job_pair(company, department, designation):
    """Refuse a unit and job title that the chart contradicts."""
    jobs = chart_jobs(company)
    if not pair_contradicts(jobs, designation, department):
        return
    if not any(row["department"] == department for row in jobs):
        frappe.throw(NO_POSITIONS)
    frappe.throw("سمت انتخاب‌شده در ساختار سازمانی برای این واحد تعریف نشده است.")


def _assignable_filters(key, company):
    if key == "department":
        return {"company": company, "disabled": 0, "name": ["in", assignable_departments(company)]}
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
        rest = {field: rule for field, rule in scope.items() if field != "name"}
        if not scope or (("name" not in scope or value in scope["name"][1])
                         and frappe.db.exists(doctype, {**rest, "name": value})):
            return value
        frappe.throw("این گزینه در دفتر جاری قابل تخصیص نیست.")
    filters = {**scope, title_field: value}
    matches = frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=2)
    if len(matches) != 1:
        frappe.throw(f"مقدار «{value}» در فهرست {LINK_NAMES[key]} پیدا نشد یا چند مورد هم‌نام دارد؛ "
                     "از فهرست انتخاب کنید.")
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
            {"name": row.name, "label": employment_type_label(row.name) if key == "employment_type"
             else row.get(label) or row.name}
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


def ignored_employment_fields(person, sent) -> list[str]:
    """Keys whose sent value differs from what a linked person's forms read back."""
    from frappe.utils import getdate

    stored = shared_values(person)
    assignment = chart_assignment(person.company, person.employee) or {}

    def known(key, *values):
        values = {str(value) for value in values if value}
        if key in LINK_FIELDS:
            doctype, title = LINK_FIELDS[key]
            values |= {str(frappe.db.get_value(doctype, value, title) or value) for value in set(values)}
        return values

    ignored = []
    for key, value in sent.items():
        value = str(value or "").strip()
        if not value:
            continue
        if key == "position_code":
            same = value == assignment.get("position_id")
        elif key == "date_of_joining":
            try:
                same = bool(stored.get(key)) and getdate(normalize_numeric_text(value)) == getdate(stored[key])
            except (TypeError, ValueError):
                same = False
        else:
            read_back = [stored.get(key), person.get(key)]
            if key == "department":
                read_back.append(assignment.get("department"))
            same = value in known(key, *read_back)
            if key == "employment_type":
                same = same or value == employment_type_label(stored.get(key))
        if not same:
            ignored.append(key)
    return ignored


def _revision(modified, employee, employee_modified):
    value = f"{modified}|{employee or ''}|{employee_modified or ''}"
    return hashlib.sha256(value.encode()).hexdigest()


def profile_revision(person, lock=False):
    employee = employee_for(person, lock=lock) if person.get("employee") else None
    modified = frappe.db.get_value("ASOUD Party Profile", person.name, "modified")
    return _revision(modified, employee and employee.name,
                     employee and frappe.db.get_value("Employee", employee.name, "modified"))


def profile_revisions(rows):
    """``profile_revision`` of listed profiles (they carry ``modified``) in one query."""
    linked = [row.employee for row in rows if row.employee]
    stamps = dict(frappe.get_all("Employee", filters={"name": ["in", linked]}, fields=["name", "modified"],
                                 as_list=True, limit_page_length=0)) if linked else {}
    return {row.name: _revision(row.modified, row.employee, stamps.get(row.employee)) for row in rows}


def ensure_employee(employee, title, company, gender, birth_date, date_of_joining, mobile, email,
                    name_parts=None) -> str:
    """Create (or refresh the identity of) the Employee of a person."""
    if not company or not frappe.db.exists("Company", company):
        frappe.throw("برای ثبت پرسنل، دفتر کار معتبر لازم است.")
    if not gender or not frappe.db.exists("Gender", gender):
        frappe.throw("جنسیت معتبر پرسنل را انتخاب کنید.")
    if not birth_date:
        frappe.throw("تاریخ تولد پرسنل الزامی است.")
    if not date_of_joining:
        frappe.throw("تاریخ شروع همکاری الزامی است.")

    doc = frappe.get_doc("Employee", employee) if employee else frappe.new_doc("Employee")
    if not employee:
        naming_series = frappe.get_meta("Employee").get_field("naming_series")
        doc.naming_series = next(
            (value for value in (naming_series.options or "").splitlines() if value),
            "HR-EMP-",
        )
    if employee and doc.company != company:
        frappe.throw("دفتر پرونده با دفتر پرسنل یکسان نیست.")
    if name_parts is not None:
        doc.first_name, doc.last_name = name_parts
        doc.middle_name = None
    elif not employee or doc.employee_name != title:
        doc.first_name = title
        doc.middle_name = None
        doc.last_name = None
    doc.company = company
    if not employee:
        doc.status = "Active"
    doc.gender = gender
    doc.date_of_birth = birth_date
    doc.date_of_joining = date_of_joining
    doc.cell_number = mobile
    doc.personal_email = email
    # HR master data is written through Frappe's own permission check; the caller
    # must hold the personnel role and the Employee write right.
    doc.save() if employee else doc.insert()
    return doc.name


def can_link_employee(person):
    """A possible duplicate waiting for review never becomes an Employee."""
    return bool(not person.get("employee") and not person.get("identity_review_required")
                and not person.get("disabled")
                and frappe.has_permission("Employee", "create", ignore_share_permissions=True))


def ready_for_employee(person):
    return all(person.get(field) for field in ("employee_gender", "birth_date", "date_of_joining"))


def link_employee(person, name_parts=None):
    """Create the Employee from a profile that has the mandatory values and link it."""
    person.employee = ensure_employee(
        None, person.display_name, person.company, person.employee_gender, person.birth_date,
        person.date_of_joining, person.mobile, person.email, name_parts,
    )
    roles = json.loads(person.get("roles_text") or "[]")
    if "Employee" not in roles:
        person.roles_text = json.dumps([*roles, "Employee"])
    values = {key: person.get(key) for key in EMPLOYEE_SHARED_FIELDS}
    values.update({key: person.get(key) for key in PRE_EMPLOYMENT_PERSONAL if person.get(key)})
    if person.job_title and not frappe.db.exists("Designation", person.job_title) and not frappe.db.exists(
        "Designation", {"designation_name": person.job_title}
    ) and any(row["title"] == person.job_title
              and (not person.department or row["department"] == person.department)
              for row in chart_jobs(person.company)):
        # A chart position is not a native Designation or an appointment.
        # Keep its display title on the profile; do not invent a global master.
        values["job_title"] = None
    write_shared(person, values)
    for key, value in shared_values(person).items():
        person.set(key, value or None)


def update_from_general_form(person, name_parts=None):
    """Write the shared identity of a linked person; HR data stays as the file left it."""
    employee = employee_for(person, lock=True)
    employee.check_permission("write")
    values = {key: person.get(key) for key in GENERAL_FORM_FIELDS}
    current = (" ".join(filter(None, (employee.first_name, employee.middle_name))), employee.last_name or "")
    if name_parts and name_parts != current:
        values.update(first_name=name_parts[0], last_name=name_parts[1], middle_name=None)
    write_shared(person, values)
    for key, value in shared_values(person).items():
        person.set(key, value or None)


def sync_person_title(profile, previous):
    """Let the accounting detail follow a rename of its own person."""
    row = frappe.db.get_value("ASOUD Party Profile", profile,
                              ["display_name", "party_type", "company", "identity_review_required"],
                              as_dict=True)
    if (not row or row.display_name == previous or row.party_type != "Individual" or not row.company
            or row.identity_review_required):
        return
    from asoud_erp.services.person_identity import _accounting_details

    details = _accounting_details(row.company, [profile], current=True)
    # A detail owned by another office keeps its name.
    if len(details) == 1 and details[0].detail_owner == profile:
        # Title only: the person has no accounting write right in the personnel file.
        frappe.db.set_value("ASOUD Floating Detail", details[0].name, "title", row.display_name)


def write_shared(person, values):
    employee = employee_for(person, lock=True)
    assignment = chart_assignment(employee.company, employee.name)
    if assignment and "reports_to" in values and str(values["reports_to"] or "") != str(employee.reports_to or ""):
        frappe.throw("مدیر مستقیم این پرسنل از ساختار سازمانی تعیین می‌شود؛ "
                     "تغییر آن را از مدیریت انتساب در ساختار سازمانی انجام دهید.")
    if any(key in values and str(values[key] or "") != str(employee.get(EMPLOYEE_FIELDS[key]) or "")
           for key in ("department", "job_title")) and assignment:
        frappe.throw("برای تغییر واحد یا جایگاه این پرسنل از مدیریت انتساب در ساختار سازمانی استفاده کنید.")
    reports_to_before = employee.reports_to
    pair_before = (employee.department, employee.designation)
    if "middle_name" in values:
        employee.middle_name = values["middle_name"]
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
    if (employee.department, employee.designation) != pair_before:
        validate_job_pair(employee.company, employee.department, employee.designation)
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
        previous = frappe.db.get_value("ASOUD Party Profile", name, "display_name")
        before = employee.get_doc_before_save()
        # The Employee controller has already validated and authorized the write.
        frappe.db.set_value("ASOUD Party Profile", name, values, update_modified=False)
        if before and before.employee_name != employee.employee_name:
            sync_person_title(name, previous)
