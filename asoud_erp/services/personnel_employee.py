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
EMPLOYEE_PROFILE_LINK = "custom_asoud_party_profile"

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
    "first_name": "first_name", "middle_name": "middle_name", "last_name": "last_name",
    "marital_status": "marital_status", "blood_group": "blood_group",
    "emergency_contact_name": "person_to_be_contacted", "emergency_phone": "emergency_phone_number",
    "emergency_relation": "relation", "company_email": "company_email", "branch": "branch",
    "reports_to": "reports_to", "final_confirmation_date": "final_confirmation_date",
    "contract_end_date": "contract_end_date", "notice_number_of_days": "notice_number_of_days",
    "permanent_address": "permanent_address", "relieving_date": "relieving_date",
    "scheduled_confirmation_date": "scheduled_confirmation_date", "family_background": "family_background",
    "planned_end_date": "custom_asoud_planned_end_date",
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
    "scheduled_confirmation_date": "تاریخ برنامه‌ریزی‌شدهٔ تأیید", "family_background": "اطلاعات خانوادگی",
    "custom_asoud_planned_end_date": "پایان برنامه‌ریزی‌شدهٔ همکاری",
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
    rows = json.loads(raw or "[]")
    units = {row.get("department_id") for row in rows if row.get("department_id")}
    active_units = set(frappe.get_all(
        "Department", filters={"company": company, "disabled": 0, "name": ["in", sorted(units)]},
        pluck="name", limit_page_length=0,
    )) if units else set()
    return [{"code": row.get("code"), "title": row["title"], "department": row.get("department_id") or "",
             "designation": row.get("designation_id"),
             "available_capacity": max(0, row.get("capacity", 1) - len(
                 row.get("occupants", [row["employee"]] if row.get("employee") else []))),
             "department_disabled": row.get("department_id") not in active_units}
            for row in rows if row.get("title")]

def chart_assignment(company, employee, *, chart=None):
    """Only explicit native links; never infer an assignment from names or dates."""
    if not employee:
        return None
    if chart is None:
        raw = frappe.db.get_value("ASOUD Organization Chart", {"company": company}, "structure_json")
        chart = json.loads(raw or "[]")
    key = f"employee:{employee}"
    matches = [row for row in chart
               if key in (row.get("occupants") or []) or row.get("employee") == key]
    if len(matches) != 1:
        return {"managed": True, "manager_missing_reason": "چند انتساب فعال در چارت ثبت شده است."} if matches else None
    row = matches[0]
    parent = next((p for p in chart if p.get('code') == row.get('parent')), None)
    managers = (parent.get('occupants') or ([parent['employee']] if parent.get('employee') else [])) if parent else []
    history = [item for item in row.get("assignment_history", [])
               if item.get("employee") == key and not item.get("ended_at")]
    return {
        "managed": True, "title": row.get("title"), "department": row.get("department_id"),
        "position_id": row["code"], "designation": row.get("designation_id"),
        "manager_missing_reason": ('جایگاه بالادستی تعریف نشده است.' if not parent else
            'جایگاه بالادستی متصدی ندارد.' if not managers else
            'مدیر مستقیم از انتساب معتبر چارت تعیین نشده است.'),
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
    if key == "job_title":
        from asoud_erp.services.organization_designations import options

        return {"name": ["in", [row.name for row in options(company)]]}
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
    from asoud_erp.services.organization_designations import options
    from asoud_erp.services.person_identity import employee_codes

    result = {}
    chart = chart_jobs(company)
    for key, (doctype, label) in LINK_FIELDS.items():
        if key == "reports_to":
            continue
        if key == "job_title":
            result[key] = [{"name": row.name, "label": row.designation_name} for row in options(company)]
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


def shared_values(person, *, combine_given_names=False, employee=None, meta=None):
    if not person.get("employee"):
        return {}
    if employee is None:
        employee = employee_for(person)
    meta = meta or employee.meta
    result = {key: str(value) if (meta.has_field(field) and (value := employee.get(field)) is not None) else ""
              for key, field in EMPLOYEE_FIELDS.items()}
    result["employee_status"] = employee.status
    if combine_given_names and employee.get("middle_name"):
        result["first_name"] = " ".join(filter(None, (employee.first_name, employee.middle_name)))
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
    profile = person.get("profile_id") if person.get("native_subject") else person.name
    modified = frappe.db.get_value("ASOUD Party Profile", profile, "modified", for_update=lock) if profile else None
    return _revision(modified, employee and employee.name, employee and employee.modified)


def profile_revisions(rows):
    """``profile_revision`` of listed profiles (they carry ``modified``) in one query."""
    linked = [row.employee for row in rows if row.employee]
    stamps = dict(frappe.get_all("Employee", filters={"name": ["in", linked]}, fields=["name", "modified"],
                                 as_list=True, limit_page_length=0)) if linked else {}
    return {row.name: _revision(row.modified, row.employee, stamps.get(row.employee)) for row in rows}


def ensure_employee(employee, title, company, gender, birth_date, date_of_joining, mobile, email,
                    name_parts=None) -> str:
    """Create an Employee from registration data or validate an existing link."""
    if not company or not frappe.db.exists("Company", company):
        frappe.throw("برای ثبت پرسنل، دفتر کار معتبر لازم است.")
    if employee:
        doc = frappe.get_doc("Employee", employee)
        if doc.company != company:
            frappe.throw("دفتر پرونده با دفتر پرسنل یکسان نیست.")
        return doc.name
    if not gender or not frappe.db.exists("Gender", gender):
        frappe.throw("جنسیت معتبر پرسنل را انتخاب کنید.")
    if not birth_date:
        frappe.throw("تاریخ تولد پرسنل الزامی است.")
    if not date_of_joining:
        frappe.throw("تاریخ شروع همکاری الزامی است.")

    doc = frappe.new_doc("Employee")
    naming_series = doc.meta.get_field("naming_series")
    doc.naming_series = next(
        (value for value in (naming_series.options or "").splitlines() if value),
        "HR-EMP-",
    )
    if name_parts is not None:
        doc.first_name, doc.last_name = name_parts
        doc.middle_name = None
    else:
        doc.first_name = title
        doc.middle_name = None
        doc.last_name = None
    doc.company = company
    doc.status = "Active"
    doc.gender = gender
    doc.date_of_birth = birth_date
    doc.date_of_joining = date_of_joining
    doc.cell_number = mobile
    doc.personal_email = email
    # HR master data is written through Frappe's own permission check; the caller
    # must hold the personnel role and the Employee write right.
    doc.insert()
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
    validate_primary_number(person)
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
    mirror_shared_fields(person, employee_for(person))


def validate_primary_number(profile, *, uses_shared=True):
    from asoud_erp.services.person_identity import _lock_series, profile_codes
    from asoud_erp.services.person_policy import NUMBER_LOCK, assert_shared_code_available

    if profile.is_new():
        return
    if frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK) and frappe.db.get_value(
        "Employee", {"company": profile.company, EMPLOYEE_PROFILE_LINK: profile.name}, "name", for_update=True,
    ):
        frappe.throw("این پرونده رابطهٔ استخدامی دارد و پیوند اصلی آن نیازمند بازبینی است.")
    if uses_shared:
        _lock_series(NUMBER_LOCK)
        code = profile_codes(profile.company, [profile.as_dict()], current=True).get(profile.name)
        assert_shared_code_available(profile, code)


def update_from_general_form(person, name_parts=None, *, values):
    """Write the shared identity of a linked person; HR data stays as the file left it."""
    employee = employee_for(person, lock=True)
    employee.check_permission("write")
    values = {key: values[key] for key in GENERAL_FORM_FIELDS if key in values}
    current = (" ".join(filter(None, (employee.first_name, employee.middle_name))), employee.last_name or "")
    if name_parts and name_parts != current:
        values.update(first_name=name_parts[0], last_name=name_parts[1], middle_name=None)
    mirror_shared_fields(person, write_shared(person, values, employee=employee))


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


def write_shared(person, values, *, employee=None):
    employee = employee or employee_for(person, lock=True)
    employee.check_permission("write")
    values = {key: value for key, value in values.items() if key in EMPLOYEE_FIELDS}
    if not values:
        return employee
    assignment = chart_assignment(employee.company, employee.name)
    if assignment and "reports_to" in values and str(values["reports_to"] or "") != str(employee.reports_to or ""):
        frappe.throw("مدیر مستقیم این پرسنل از ساختار سازمانی تعیین می‌شود؛ "
                     "تغییر آن را از مدیریت انتساب در ساختار سازمانی انجام دهید.")
    if any(key in values and str(values[key] or "") != str(employee.get(EMPLOYEE_FIELDS[key]) or "")
           for key in ("department", "job_title")) and assignment:
        frappe.throw("برای تغییر واحد یا جایگاه این پرسنل از مدیریت انتساب در ساختار سازمانی استفاده کنید.")
    reports_to_before = employee.reports_to
    pair_before = (employee.department, employee.designation)
    before = {field: employee.get(field) for field in EMPLOYEE_FIELDS.values()}
    for key, target in EMPLOYEE_FIELDS.items():
        if key not in values:
            continue
        if not employee.meta.has_field(target):
            if values[key]:
                frappe.throw(f"Employee field {target} is unavailable; install the matching HRMS version")
            continue
        value = None if values[key] in (None, "") else values[key]
        if key in LINK_FIELDS and str(value or "") == str(employee.get(target) or ""):
            # A historical assignment may no longer be selectable. An unrelated
            # edit must not detach it or make the whole profile impossible to edit.
            continue
        value = resolve_link(key, value, employee.company)
        if key == "display_name":
            if not str(value or "").strip():
                frappe.throw("Name is required")
            if not ({"first_name", "middle_name", "last_name"} & values.keys()) and str(value).strip() != employee.employee_name:
                employee.first_name = str(value).strip()
                employee.middle_name = None
                employee.last_name = None
            continue
        if target in NUMERIC_EMPLOYEE_FIELDS and value is not None:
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
    if any(employee.get(field) != previous for field, previous in before.items()):
        employee.save()
    return employee


def _cache_values(employee):
    return {
        key: normalize_numeric_text(value) if field in NUMERIC_EMPLOYEE_FIELDS else value
        for key, field in PROFILE_CACHE_FIELDS.items()
        if employee.meta.has_field(field)
        for value in (employee.get(field),)
    }


def mirror_shared_fields(person, employee):
    """Refresh only compatibility columns that actually exist on the profile."""
    for key, value in _cache_values(employee).items():
        if key == "job_title" and not value and person.get(key):
            before = employee.get_doc_before_save()
            if not before or not before.designation:
                # Preserve the old label for the later migration audit. Native
                # reads always use Employee.designation.
                continue
        if person.meta.has_field(key):
            person.set(key, value)


IDENTITY_FIELDS = ("first_name", "last_name", "gender", "date_of_birth")


def _identity_text(value):
    return " ".join(str(value or "").split()).casefold()


def employment_identity(profile, supplied, *, exclude=None):
    """Keep known facts consistent across jobs linked to the same person."""
    from asoud_erp.services.person_identity import _structure, organization_for
    from asoud_erp.services.personnel_directory import profile_choice

    profiles = [profile]
    if profile.person_identity:
        structure = _structure()
        organization = organization_for(profile.company, *structure)
        if organization:
            peers = frappe.get_all("ASOUD Party Profile", filters={"person_identity": profile.person_identity,
                "party_type": "Individual", "name": ["!=", profile.name]}, fields=["name", "company", "employee",
                "national_id", "birth_date", "employee_gender"])
            profiles.extend(row for row in peers if organization_for(row.company, *structure) == organization)
    by_name = {row.name: row for row in profiles}
    primary = {row.employee: row.name for row in profiles if row.employee}
    fields = ["name", "company", *IDENTITY_FIELDS]
    or_filters = []
    if primary:
        or_filters.append(["name", "in", sorted(primary)])
    if frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK):
        fields.append(EMPLOYEE_PROFILE_LINK)
        or_filters.append([EMPLOYEE_PROFILE_LINK, "in", sorted(by_name)])
    rows = frappe.get_all("Employee", or_filters=or_filters, fields=fields,
        filters={"company": ["in", sorted({row.company for row in profiles})]}) if or_filters else []
    claims = {}
    if rows:
        links = frappe.get_all("ASOUD Party Profile", filters={"party_type": "Individual",
            "employee": ["in", [row.name for row in rows]]}, fields=["name", "company", "employee"])
        for link in links:
            claims.setdefault((link.company, link.employee), []).append(link.name)
    known = {key: {} for key in (*IDENTITY_FIELDS, "national_id")}

    def remember(key, value):
        normalized = _identity_text(value)
        if normalized:
            known[key][normalized] = value

    employed = set()
    for row in rows:
        if row.name == exclude:
            continue
        direct = row.get(EMPLOYEE_PROFILE_LINK)
        resolved = by_name.get(direct)
        selected, _, conflict = profile_choice(claims.get((row.company, row.name), []), direct,
            direct if resolved and resolved.company == row.company else None)
        owner = by_name.get(selected)
        if conflict or not owner or row.company != owner.company:
            continue
        employed.add(owner.name)
        for key in IDENTITY_FIELDS:
            remember(key, row.get(key))
    for row in profiles:
        remember("national_id", row.get("national_id"))
        if row.name not in employed and (not exclude or row.employee != exclude):
            remember("date_of_birth", row.get("birth_date"))
            remember("gender", row.get("employee_gender"))

    for key, values in known.items():
        if len(values) > 1 or (key in supplied and values and _identity_text(supplied[key]) not in values):
            frappe.throw("اطلاعات هویتی با سوابق همکاری سازگار نیست. ابتدا هویت را بازبینی کنید.")
    return {key: next(iter(values.values())) for key, values in known.items() if values}


def validate_employee_profile(employee, method=None):
    """Keep the explicit identity link scoped to the Employee's company."""
    before = employee.get_doc_before_save()
    link = employee.get(EMPLOYEE_PROFILE_LINK) or None
    before_link = (before.get(EMPLOYEE_PROFILE_LINK) or None) if before else None
    if link != before_link:
        frappe.throw("اتصال هویت پرسنل فقط از عملیات ثبت استخدام در آسود انجام می‌شود.")
    if before and before.company != employee.company:
        primary = frappe.db.exists("ASOUD Party Profile", {"employee": employee.name,
                                  "company": before.company})
        if primary or link:
            frappe.throw("برای تغییر دفتر، رابطهٔ استخدامی جدیدی برای همین هویت ثبت کنید.")
    if before and (changed := {key: employee.get(key) for key in IDENTITY_FIELDS if employee.get(key) != before.get(key)}):
        from asoud_erp.services.personnel_directory import employee_profile

        profile_id, _ = employee_profile(employee)
        if profile_id:
            employment_identity(frappe.get_doc("ASOUD Party Profile", profile_id), changed, exclude=employee.name)


def refresh_profile_cache(employee, method=None):
    """Keep legacy search columns usable after a change made in ERPNext itself."""
    before = employee.get_doc_before_save()
    values = {key: value for key, value in _cache_values(employee).items()
              if not before or employee.get(PROFILE_CACHE_FIELDS[key]) != before.get(PROFILE_CACHE_FIELDS[key])}
    if not values:
        return
    for profile in frappe.get_all("ASOUD Party Profile", filters={"employee": employee.name,
                                 "company": employee.company}, fields=["name", "display_name"]):
        # The Employee controller has already validated and authorized the write.
        frappe.db.set_value("ASOUD Party Profile", profile.name, values, update_modified=False)
        if "display_name" in values:
            sync_person_title(profile.name, profile.display_name)
