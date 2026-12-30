import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.employment_periods import collaboration_status
from asoud_erp.services.geo import countries, country_label
from asoud_erp.services.person_identity import _structure, organization_for, profile_codes
from asoud_erp.services.personnel_contract import (
    FINANCIAL_FIELDS,
    OPERATIONAL_ROLES,
    PERSONAL_FIELDS,
    PRE_EMPLOYMENT_PERSONAL,
    canonical_mobile,
    clean_operational_roles,
    coordinates,
    employment_type_label,
    operational_roles,
    require_employee_values,
    validate_financial,
    validate_profile_update,
)

#: ``PERSONAL_FIELDS`` stored in identifier/number columns: Persian digits must
#: never reach the Party Profile or the linked Employee.
NUMERIC_PERSONAL_FIELDS = (
    "national_id", "mobile", "phone", "postal_code", "emergency_phone", "notice_number_of_days",
    "birth_certificate_number", "secondary_phone", "latitude", "longitude",
)
PERSON_IDENTITY_EXTENSIONS = ("nationality", "birth_place", "residence_country")


def _normalize_numeric(data: dict) -> dict:
    for field in NUMERIC_PERSONAL_FIELDS:
        if field in data:
            data[field] = normalize_numeric_text(data[field])
    return data


def _manager(company=None, operation="write"):
    if company:
        key = 'hr.personnel.view' if operation == 'read' else 'hr.personnel.edit'
        return business.allowed(company, key)
    if not {"System Manager", "HR Manager"}.intersection(frappe.get_roles()):
        return False
    return True


def _financial_manager(company):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    return _manager(company, "read") and (user == "Administrator" or not managed(user)
        or has_grant(user, company, "ASOUD Party Profile", "read", level=1))


def can_read_personnel_contract(company, employee_user=None):
    from asoud_erp.services.office_permission_scope import hr_subject_access, managed

    user = frappe.session.user
    if user == "Administrator" or not managed(user):
        return True
    employee = frappe.db.get_value('Employee', {'user_id': user, 'company': company, 'status': 'Active'}, 'name') \
        if employee_user == user else None
    return hr_subject_access(company, employee, 'Contract', user=user)


def _company(company):
    from asoud_erp.services.request_access import require_company

    if frappe.session.user == "Guest":
        frappe.throw("برای ادامه وارد حساب خود شوید.", frappe.PermissionError)
    if not isinstance(company, str) or not company.strip():
        frappe.throw("دفتر پرسنلی معتبر را انتخاب کنید.")
    require_company(company)


def _person(name, write=False):
    if frappe.session.user == "Guest":
        frappe.throw("برای ادامه وارد حساب خود شوید.", frappe.PermissionError)
    if not isinstance(name, str) or not name.strip() or len(name) > 140:
        frappe.throw("شناسهٔ پروندهٔ پرسنلی معتبر نیست.")
    if not frappe.db.exists("ASOUD Party Profile", name):
        return _employee_subject(name, write=write)
    doc = frappe.get_doc("ASOUD Party Profile", name)
    _company(doc.company)
    if not doc.employee and "Employee" not in json.loads(doc.roles_text or "[]"):
        from asoud_erp.services.onboarding import is_admin_person
        from asoud_erp.services.request_access import require_company

        if not is_admin_person(doc):
            frappe.throw("این پرونده متعلق به پرسنل نیست.")
        require_company(doc.company)
    if not _manager(doc.company, "write" if write else "read"):
        from asoud_erp.services.form_execution.exit import live_employee_links
        from asoud_erp.services.office_permission_scope import hr_subject_access

        if write or doc.employee not in {row.name for row in live_employee_links(frappe.session.user, doc.company)}:
            frappe.throw("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", frappe.PermissionError)
        if not hr_subject_access(doc.company, doc.employee, 'ASOUD Party Profile'):
            frappe.throw("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", frappe.PermissionError)
    if doc.employee and write:
        _employee_permission(doc.employee, doc.company, write=True)
    if doc.employee:
        from asoud_erp.services.personnel_directory import employee_profile
        from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

        if frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK):
            employee = frappe.db.get_value("Employee", {"name": doc.employee, "company": doc.company},
                                           ["name", "company", EMPLOYEE_PROFILE_LINK], as_dict=True)
            if employee and employee_profile(employee)[0] != doc.name:
                frappe.throw("پیوند هویت پرسنل نیازمند بازبینی است.", frappe.PermissionError)
    return doc


def _employee_permission(name, company, *, write=False, employee=None):
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.request_access import require_company

    require_company(company)
    employee = employee or frappe.get_doc("Employee", name)
    action = "write" if write else "read"
    if employee.company != company or not hr_subject_access(company, name, "Employee", action):
        frappe.throw("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", frappe.PermissionError)
    employee.check_permission(action)
    return employee


def _employee_subject(name, *, write=False):
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.personnel_directory import employee_profile, native_subject
    company = frappe.db.get_value("Employee", name, "company")
    if not company:
        frappe.throw("پروندهٔ پرسنلی یافت نشد.", frappe.DoesNotExistError)
    _company(company)
    employee = frappe.get_doc("Employee", name)
    profile, primary, conflict = employee_profile(employee, with_conflict=True)
    if primary:
        # A previous linked-profile record uses the existing profile grant.
        return _person(profile, write=write)
    if not _manager(company, "write" if write else "read"):
        if write or name not in {row.name for row in live_employee_links(frappe.session.user, company)}:
            frappe.throw("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", frappe.PermissionError)
    _employee_permission(name, company, write=write, employee=employee)
    return native_subject(employee, frappe.get_doc("ASOUD Party Profile", profile) if profile else None,
                          identity_conflict=conflict)


def native_photo(employee):
    """``native:File:<name>`` of the private file behind ``Employee.image``."""
    if not employee:
        return None
    image = frappe.db.get_value("Employee", employee, "image")
    if not image:
        return None
    file_name = frappe.db.get_value(
        "File",
        {"attached_to_doctype": "Employee", "attached_to_name": employee,
         "file_url": image, "is_private": 1},
        "name",
    )
    return f"native:File:{file_name}" if file_name else None


def photo_record(party_profile, employee=None):
    """The private photo reference of a personnel profile.

    The native private ``File`` of ``Employee.image`` wins; the personnel photo
    record is the fallback so a profile without a file still renders.
    """
    row = frappe.db.get_value("ASOUD Party Profile", party_profile, ["company", "employee"], as_dict=True)
    native = native_photo(employee or (row and row.employee))
    if native:
        return native
    fallback = frappe.db.get_value(
        "ASOUD Personnel Record",
        {"party": party_profile, "company": row and row.company, "kind": "photo"},
        ["name", "creation"],
        order_by="creation desc",
        as_dict=True,
    )
    if not fallback:
        return None
    # Detaching the portrait must not make an older photo current.
    removed_on = frappe.db.get_value("ASOUD Personnel Operation",
        {"party": party_profile, "action": "portrait_clear"}, "creation", order_by="creation desc")
    return None if removed_on and removed_on >= fallback.creation else fallback.name


def _exit_ended(company, employees) -> set:
    """Employees whose completed exit overrides a stale Active status."""
    from asoud_erp.services.form_execution.exit import ended_employees

    return ended_employees(company, [employee for employee in employees if employee])


def _row(doc, include_financial=False, *, employee=None, page_context=None):
    from asoud_erp.services.personnel_directory import identifiers
    from asoud_erp.services.personnel_employee import (
        LINK_FIELDS,
        _revision,
        chart_assignment,
        employee_for,
        shared_values,
    )
    from asoud_erp.services.personnel_native import record_access

    profile_id = doc.get("profile_id") if doc.get("native_subject") else doc.name
    if page_context is None:
        employee = employee_for(doc) if doc.get("employee") else None
        codes = profile_codes(doc.company, [{"name": profile_id, "company": doc.company}])
        ended = _exit_ended(doc.company, [doc.get("employee")])
        assignment = chart_assignment(doc.company, doc.employee) or {}
        photo = (native_photo(doc.employee) if doc.get("native_subject") else photo_record(doc.name, doc.employee)
                 ) if record_access(doc, "File") else None
        labels = None
        profile_modified = (frappe.db.get_value("ASOUD Party Profile", profile_id, "modified")
                            if doc.get("native_subject") and profile_id else doc.get("modified"))
        employee_meta = None
        party_meta = doc.meta
    else:
        codes, ended, assignments, labels, photos, employee_meta, party_meta, contracts = page_context
        assignment = assignments.get(doc.employee, {})
        photo = photos.get(doc.name)
        profile_modified = doc.get("modified")
    revision = _revision(profile_modified, doc.employee, employee and employee.modified)
    row = {"id": doc.name, "employee_code": str(doc.get("employee") or doc.name), "company": doc.company,
            "disabled": bool(doc.get("disabled")),
            **identifiers(doc, employee, codes.get(profile_id), revision),
            "identity_review_required": bool(doc.get("identity_review_required")),
            "needs_employee_details": not bool(doc.get("employee")),
            "photo_record": photo,
            **{field: str(doc.get(field) or "") for field in PERSONAL_FIELDS}}
    if include_financial:
        row.update({field: str(value) if (value := doc.get(field)) is not None else ""
                    for field in FINANCIAL_FIELDS})
        try:
            row["employee_roles"] = json.loads(doc.get("employee_roles") or "[]")
        except (TypeError, ValueError):
            row["employee_roles"] = []
        try:
            row["access_permissions"] = json.loads(doc.get("access_permissions") or "{}")
        except (TypeError, ValueError):
            row["access_permissions"] = {}
    row.update(shared_values(doc, employee=employee, meta=employee_meta))
    if page_context is not None:
        for key in ("permanent_address", "relieving_date", "scheduled_confirmation_date", "family_background"):
            row.pop(key, None)
        if doc.employee not in contracts:
            row.pop("contract_end_date", None)
    row["collaboration_status"] = collaboration_status(
        row.get("employee_status"), linked=bool(doc.get("employee")), exit_ended=doc.get("employee") in ended)
    row["latitude"], row["longitude"] = coordinates(doc.get("latitude"), doc.get("longitude"))
    row["operational_roles"] = operational_roles(doc.get("operational_roles"), doc.get("employee_roles"))
    if assignment.get("position_id"):
        row.update(position_id=assignment["position_id"], position_label=assignment["title"])
    row["completion_missing"] = [
        key for key, value in (("office", doc.company), ("gender", row.get("employee_gender")),
                               ("birth_date", row.get("birth_date")), ("joining_date", row.get("date_of_joining")),
                               ("employee_link", doc.employee)) if not value
    ]
    for key in PERSON_IDENTITY_EXTENSIONS:
        if not party_meta.has_field(key):
            row.pop(key, None)
    if not doc.employee:
        for key in PRE_EMPLOYMENT_PERSONAL:
            if not party_meta.has_field(key):
                row.pop(key, None)
    for key in ("nationality", "residence_country"):
        if key in row:
            row[f"{key}_label"] = country_label(row[key])
    for key in ("department", "job_title", "employment_type", "reports_to"):
        label = f"{key}_label"
        row[label] = ""
        if not (value := row.get(key)):
            continue
        doctype, field = LINK_FIELDS[key]
        filters = {"name": value}
        if key in {"department", "reports_to"}:
            filters["company"] = doc.company
        row[label] = (employment_type_label(value) if key == "employment_type" else
                      (labels[key].get(value) if labels is not None else frappe.db.get_value(doctype, filters, field)) or "")
    return row


@frappe.whitelist()
def list_personnel(company, limit_page_length=None, after=None, search=None, branch=None, status=None, department=None):
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_directory import directory_page, page_lookups
    from asoud_erp.services.transaction_lines import paging

    _company(company)
    if any(value is not None and (not isinstance(value, str) or len(value) > 140)
           for value in (search, branch, status, department)):
        frappe.throw("فیلترهای فهرست پرسنل معتبر نیستند.")
    manager = _manager(company, "read")
    own = [] if manager else [
        row for row in live_employee_links(frappe.session.user, company)
        if hr_subject_access(company, row.name, "ASOUD Party Profile")
    ]
    _, length = paging(0, limit_page_length if limit_page_length is not None else 200, maximum=200)
    page, cursor = directory_page(
        company, length, after, search=(search or "").strip(), branch=branch, status=status,
        department=department, manager=manager, native_manager=manager and hr_subject_access(company, None, "Employee"),
        admin_profiles=registered_admin_profiles(company) if manager else [],
        own=own,
    )
    lookups = page_lookups(company, page)
    rows = [_row(person, employee=employee, page_context=lookups) for _, _, person, employee in page]
    return success({"rows": rows, "can_edit": manager and _manager(company), "next_cursor": cursor})


def registered_admin_profiles(company):
    """Same office-bound first-run Party profiles for HR and accounting."""
    from asoud_erp.services.onboarding import is_registered_admin, own_admin_person
    from asoud_erp.services.system_admin import active_named_admins

    names = []
    for user in ["Administrator", *active_named_admins()]:
        if not is_registered_admin(user):
            continue
        profile = own_admin_person(user)
        if profile and profile.company == company:
            names.append(profile.name)
    return names


def _organization_label(company, row):
    """The head office above this office, or the office itself when it stands alone."""
    root = organization_for(company, *_structure()) or row.parent_company
    if not root:
        legacy = str(frappe.db.get_value("ASOUD Company Setup", company, "parent_office") or "").strip()
        return legacy if legacy not in ("", "ندارد") else row.company_name
    if root == company:
        return row.company_name
    if frappe.has_permission("Company", "read", doc=root):
        return frappe.db.get_value("Company", root, "company_name")
    return None


@frappe.whitelist()
def get_personnel(name):
    """The authorized personnel file summary for a profile or Employee ID."""
    return success(personnel_detail(_person(name)))


def personnel_detail(doc, profile=None):
    from asoud_erp.services import personnel_documents
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_employee import EMPLOYEE_FIELDS, can_link_employee
    from asoud_erp.services.personnel_native import NATIVE_TYPES, external_records, read_record, record_access

    from asoud_erp.services.security_audit import admin_read

    admin_read(doc.doctype, doc.name, company=doc.company, category='personnel_file')
    records = []
    linked = set()
    visibility = {}
    record_names = [] if doc.get("native_subject") else frappe.get_all(
        "ASOUD Personnel Record", filters={"party": doc.name, "company": doc.company},
        pluck="name", order_by="record_date desc, creation desc",
    )
    for record_name in record_names:
        record = frappe.get_doc("ASOUD Personnel Record", record_name)
        if record.native_name:
            linked.add((record.native_doctype, record.native_name))
            if record.native_secondary:
                linked.add(("Employee Checkin", record.native_secondary))
        resource = record.native_doctype or NATIVE_TYPES.get(record.kind)
        if resource not in visibility:
            visibility[resource] = record_access(doc, resource)
        if not visibility[resource]:
            continue
        data = read_record(record, doc, include_file=False)
        records.append({"name": record.name, "kind": record.kind, "title": data["title"],
                        "record_date": data["date"], "legacy": data.get("_legacy", False)})
    records.extend(external_records(doc, linked))
    records = personnel_documents.visible_records(doc, records)
    records.sort(key=lambda row: str(row["record_date"]), reverse=True)
    profile = dict(profile) if profile is not None else _row(doc, include_financial=_financial_manager(doc.company))
    employee_user = frappe.db.get_value("Employee", doc.employee, "user_id") if doc.employee else None
    if not can_read_personnel_contract(doc.company, employee_user):
        profile.pop("contract_end_date", None)
    from frappe.utils import getdate

    from asoud_erp.services.personnel_file import service_length

    relieving = frappe.db.get_value("Employee", {"name": doc.employee, "company": doc.company}, "relieving_date") if doc.employee else None
    profile["service_length"] = service_length(
        profile.get("date_of_joining"), getdate(), relieving, status=profile.get("employee_status"),
        exit_ended=doc.employee in _exit_ended(doc.company, [doc.employee]),
    ) if doc.employee else None
    company = frappe.db.get_value("Company", doc.company, ["company_name", "parent_company"], as_dict=True)
    if company:
        profile["office_label"] = company.company_name
        if label := _organization_label(doc.company, company):
            profile["organization_label"] = label
    if branch := profile.get("branch"):
        from asoud_erp.services.secretariat_scope import branch_has_company

        if branch_has_company():
            profile["branch_label"] = frappe.db.get_value(
                "Branch", {"name": branch, "company": doc.company}, "branch")
    from asoud_erp.services.personnel_employee import chart_assignment

    assignment = chart_assignment(doc.company, doc.employee)
    # The chart owns the manager of the people it places.
    profile["manager_source"] = "chart" if assignment else "manual" if profile.get("reports_to") else None
    profile["manager_editable"] = bool(doc.employee and not assignment)
    if assignment:
        profile["chart_managed"] = True
        profile["assignment_date"] = str(assignment.get("started_at") or "")[:10]
        profile["position_id"] = assignment.get("position_id")
        profile["position_label"] = assignment.get("title") or ""
        profile["manager_mode"] = assignment.get("manager_mode")
        if not assignment.get("designation") and assignment.get("title"):
            profile["legacy_position_title"] = assignment["title"]
    writable = _manager(doc.company)
    compatibility_records = not doc.get("native_subject")
    if not compatibility_records:
        writable = (writable and hr_subject_access(doc.company, doc.employee, "Employee", "write")
                    and frappe.has_permission("Employee", "write", doc=doc.employee))
    revision = profile["revision"]
    from asoud_erp.services.hr_operations import exit_access

    return {**{key: profile[key] for key in ("profile_id", "employee_id", "person_id", "shared_person_code",
                                          "personnel_number", "effective_personnel_number", "identity_link_conflict",
                                          "company_id", "branch_id", "user_id", "record_state")},
            "profile": profile, "records": records, "can_edit": writable,
            **({"editable_fields": sorted(PERSONAL_FIELDS & EMPLOYEE_FIELDS.keys())}
               if not compatibility_records else {}),
            "can_add_records": writable and compatibility_records,
            "can_complete_employment": bool(writable and can_link_employee(doc)),
            "can_manage_exit": bool(doc.employee and employee_user != frappe.session.user
                                    and exit_access(doc.company, doc.employee)),
            "can_add_portrait": writable and compatibility_records and record_access(doc, "File", "create"),
            "can_remove_portrait": writable and compatibility_records and record_access(doc, "File", "write"),
            "revision": revision}


@frappe.whitelist()
def get_profile_options(name):
    from frappe.utils import nowdate

    from asoud_erp.services.personnel_employee import chart_jobs, profile_options

    person = _person(name, write=True)
    options = profile_options(person.company)
    if person.employee:
        from asoud_erp.services.organization_reporting import suggested_manager

        raw = frappe.db.get_value("ASOUD Organization Chart", {"company": person.company}, "structure_json")
        positions = {row["code"]: row for row in json.loads(raw or "[]")}
        active = {row["name"] for row in options["reports_to"]}
        departments = {row["name"]: row["label"] for row in options["department"]}
        options["organization_positions"] = [
            {"name": code, "label": " · ".join(filter(None, (
                row["title"], departments.get(row.get("department_id")), code,
            ))), "manager": suggested_manager(row, positions, active)}
            for code, row in positions.items()
        ]
    options["office_today"] = nowdate()
    options["chart_jobs"] = chart_jobs(person.company)
    options["operational_roles"] = list(OPERATIONAL_ROLES)
    options["employee_gender"] = frappe.get_all("Gender", fields=["name", "gender"], order_by="name")
    employee_meta = frappe.get_meta("Employee")
    for key in ("marital_status", "blood_group"):
        options[key] = (employee_meta.get_field(key).options or "").splitlines()
    if person.meta.has_field("nationality"):
        options["countries"] = countries()
    return success(options)


@frappe.whitelist()
def get_record_options(name):
    from asoud_erp.services.personnel_native import options

    return success(options(_person(name, write=True)))


def _lock_person(name, person=None):
    from asoud_erp.services.personnel_employee import employee_for

    person = person or _person(name, write=True)
    if person.employee:
        employee_for(person, lock=True)
    if getattr(person, "native_subject", None):
        return _person(name, write=True)
    frappe.db.sql("select name from `tabASOUD Party Profile` where name=%s for update", (person.name,))
    locked = frappe.get_doc("ASOUD Party Profile", person.name, for_update=True)
    if locked.employee != person.employee or locked.company != person.company:
        frappe.throw("ارتباط پرونده تغییر کرده است؛ پیش از ادامه دوباره بارگیری کنید.", frappe.TimestampMismatchError)
    return locked


def _require_compatibility_profile(person):
    if getattr(person, "native_subject", None):
        frappe.throw("برای ثبت این نوع سابقه در آسود، پروندهٔ مستقل متصل به پرسنل لازم است.")


def _request(request_id):
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
        frappe.throw("شناسهٔ درخواست معتبر نیست.")


def _receipt(person, request_id, action, digest):
    subject = "employee" if getattr(person, "native_subject", None) else "party"
    existing = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": request_id},
                                   [subject, "action", "fingerprint"], as_dict=True, for_update=True)
    if existing:
        if existing.get(subject) != person.name or existing.action != action or existing.fingerprint != digest:
            frappe.throw("این شناسهٔ درخواست قبلاً برای درخواست دیگری استفاده شده است.")
        return True
    return False


def _save_receipt(person, request_id, action, digest):
    subject = "employee" if getattr(person, "native_subject", None) else "party"
    frappe.get_doc({"doctype": "ASOUD Personnel Operation", subject: person.name,
                    "request_id": request_id, "action": action, "fingerprint": digest}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def remove_personnel_portrait(name, expected_photo, request_id):
    """Detach the visible portrait, without deleting File or personnel history."""
    from asoud_erp.services.personnel_employee import employee_for
    from asoud_erp.services.personnel_native import fingerprint, require_record_access

    _require_compatibility_profile(_person(name, write=True))
    _request(request_id)
    if not isinstance(expected_photo, str) or not expected_photo or len(expected_photo) > 160:
        frappe.throw("شناسه عکس پرسنل معتبر نیست.")
    person = _lock_person(name)
    require_record_access(person, "File", "write")
    employee = employee_for(person, lock=True) if person.employee else None
    digest = fingerprint({"expected_photo": expected_photo})
    if _receipt(person, request_id, "portrait_clear", digest):
        return success({"removed": True, "profile_id": person.name})
    if frappe.db.exists("ASOUD Personnel Record", {"request_id": request_id}):
        frappe.throw("این شناسه برای عملیات دیگری ثبت شده است.")
    current = photo_record(person.name, employee.name if employee else None)
    if current and current != expected_photo:
        frappe.throw("عکس پرسنل تغییر کرده است. پرونده را تازه کنید.")
    if current:
        if employee and native_photo(employee.name) == current:
            employee.image = None
            employee.save(ignore_permissions=True)
        _save_receipt(person, request_id, "portrait_clear", digest)
    return success({"removed": True, "profile_id": person.name})


@frappe.whitelist(methods=["POST"])
def update_personnel(name, values, revision, request_id=None):
    # Reject unauthorized fields before acquiring locks or consulting receipts.
    person = _person(name, write=True)
    try:
        data = json.loads(values) if isinstance(values, str) else values
    except ValueError:
        frappe.throw("اطلاعات ویرایش پرونده معتبر نیست.")
    if isinstance(data, dict):
        _normalize_numeric(data)
    allowed = PERSONAL_FIELDS | {"operational_roles"}
    if _manager(person.company) and _financial_manager(person.company):
        allowed |= FINANCIAL_FIELDS
    if not isinstance(data, dict) or set(data) - allowed:
        frappe.throw("فقط فیلدهای مجاز پروندهٔ پرسنلی قابل ویرایش است.")
    validate_financial(data)
    _request(request_id)
    # Existing queued requests may have a receipt from the old implementation.
    legacy = frappe.db.get_value("ASOUD Personnel Record", {"request_id": request_id},
                                 ["party", "payload"], as_dict=True)
    old_fingerprint = json.dumps({"values": data, "revision": revision}, sort_keys=True, ensure_ascii=False)
    if legacy:
        if legacy.party != getattr(person, "name", name) or json.loads(legacy.payload).get("_update") != old_fingerprint:
            frappe.throw("این شناسهٔ درخواست قبلاً برای درخواست دیگری استفاده شده است.")
        return get_personnel(name)
    from asoud_erp.services.personnel_employee import (
        EMPLOYEE_FIELDS,
        can_link_employee,
        employee_for,
        link_employee,
        mirror_shared_fields,
        profile_revision,
        ready_for_employee,
        resolve_link,
        shared_values,
        sync_person_title,
        validate_job_pair,
        write_shared,
    )
    from asoud_erp.services.personnel_native import fingerprint

    if person.get("native_subject") and set(data) - EMPLOYEE_FIELDS.keys():
        frappe.throw("فقط اطلاعات استاندارد پرسنل از این پرونده قابل ویرایش است.")
    if person.employee and {"reports_to", "department", "job_title"}.intersection(data):
        # Match the organization chart writer's lock order; prevent concurrent
        # manager edits from independently accepting a cycle.
        frappe.db.sql("select name from tabCompany where name=%s for update", person.company)
        frappe.db.sql("select name from tabEmployee where company=%s order by name for update", person.company)
    person = _lock_person(name, person)
    digest = fingerprint({"values": data, "revision": revision})
    if _receipt(person, request_id, "profile", digest):
        return get_personnel(name)
    if person.employee:
        employee_for(person, lock=True)
    if profile_revision(person, lock=True) != revision:
        frappe.throw("پرونده پس از باز شدن فرم تغییر کرده است؛ پیش از ذخیره آن را دوباره بارگیری کنید.", frappe.TimestampMismatchError)
    if FINANCIAL_FIELDS.intersection(data):
        frappe.throw("مبالغ جدید را در حکم تغییر حقوق یا ساختار حقوق HRMS ثبت کنید؛ اطلاعات قبلی پرونده فقط خواندنی است.")
    previous_title = person.get("display_name")
    merged = {key: data.get(key, person.get(key))
              for key in ("employee_gender", "birth_date", "date_of_joining")}
    # Only an edit of the employment basics completes a person; an unrelated edit of a
    # profile that happens to hold all three does not create an Employee.
    will_link = bool(merged.keys() & data.keys()) and ready_for_employee(merged) and can_link_employee(person)
    if not (person.employee or will_link) and any(data.get(key) not in (None, "") for key in (
        "reports_to", "final_confirmation_date", "contract_end_date", "notice_number_of_days",
        "company_email", "permanent_address", "relieving_date", "scheduled_confirmation_date", "planned_end_date",
        "family_background",
    )):
        frappe.throw("برای ذخیرهٔ این فیلد، ابتدا تکمیل اطلاعات استخدامی و اتصال پرونده به پرسنل لازم است.")
    try:
        context_fields = {"residence_country", "postal_code", "emergency_contact_name",
                          "emergency_phone", "emergency_relation"}
        stored = {key: person.get(key) for key in set(data) | context_fields}
        if person.employee:
            stored.update(shared_values(person))
            require_employee_values(data)
            if ("employment_type" in data and stored.get("employment_type")
                    and (data["employment_type"] or "") != stored["employment_type"]):
                raise ValueError("تغییر نوع همکاری را از مسیر ثبت تغییر استخدامی انجام دهید.")
        if data.get("mobile") and data["mobile"] != stored.get("mobile"):
            data["mobile"] = canonical_mobile(data["mobile"])
        validate_profile_update(data, stored)
        if "operational_roles" in data:
            data["operational_roles"] = json.dumps(
                clean_operational_roles(data["operational_roles"]), ensure_ascii=False)
    except ValueError as exc:
        frappe.throw(str(exc))
    if "display_name" in data and not str(data["display_name"] or "").strip():
        frappe.throw("نام و نام خانوادگی الزامی است.")
    if data.get("website") and data["website"] != stored.get("website"):
        from asoud_erp.services.office_validation import website

        try:
            data["website"] = website(data["website"])
        except ValueError:
            frappe.throw("نشانی وب‌سایت معتبر نیست.")
    unit = data.get("department", stored.get("department"))
    title = data.get("job_title", stored.get("job_title"))
    if unit:
        unit = resolve_link("department", unit, person.company) if unit != stored.get("department") else unit
    # A linked person's pair is checked where the Employee is written.
    if not (person.employee or will_link) and (unit, title) != (stored.get("department"),
                                                              stored.get("job_title")):
        validate_job_pair(person.company, unit, title)
    if not person.employee:
        for key in PRE_EMPLOYMENT_PERSONAL.intersection(data):
            if not person.meta.has_field(key):
                frappe.throw("برای ثبت این فیلد، ساختار پرونده باید روی سرور به‌روز شود.")
        for key in ("marital_status", "blood_group"):
            if data.get(key) and data[key] != stored.get(key):
                options = frappe.get_meta("Employee").get_field(key).options or ""
                if data[key] not in options.splitlines():
                    frappe.throw("مقدار را از گزینه‌های معتبر پرونده انتخاب کنید.")
    for key in PERSON_IDENTITY_EXTENSIONS:
        if key in data and not person.meta.has_field(key):
            frappe.throw("برای ثبت این فیلد، ساختار پرونده باید روی سرور به‌روز شود.")
        if key != "birth_place" and data.get(key) and data[key] != stored.get(key):
            if not frappe.db.exists("Country", data[key]):
                frappe.throw("کشور را از فهرست معتبر انتخاب کنید.")
    if data.get("birth_place") and len(str(data["birth_place"])) > 140:
        frappe.throw("محل تولد بیش از حد طولانی است.")
    if data.get("employee_gender") and data["employee_gender"] != stored.get("employee_gender"):
        if not frappe.db.exists("Gender", data["employee_gender"]):
            frappe.throw("جنسیت را از فهرست معتبر انتخاب کنید.")
    if data.get("national_id") and data["national_id"] != stored.get("national_id") and frappe.db.exists(
        "ASOUD Party Profile", {"national_id": data["national_id"], "company": person.company,
                                "name": ["!=", person.name]}
    ):
        frappe.throw("این کد ملی قبلاً در همین دفتر ثبت شده است.")
    if not person.employee:
        for key in ("department", "job_title", "employment_type"):
            if data.get(key) and data[key] != person.get(key):
                data[key] = resolve_link(key, data[key], person.company)
        if "first_name" in data:
            data["display_name"] = " ".join(
                str(data[key]).strip() for key in ("first_name", "middle_name", "last_name") if data.get(key)
            )
    if will_link:
        for key, value in data.items():
            if key in EMPLOYEE_FIELDS and person.meta.has_field(key):
                person.set(key, value if value not in (None, "") else None)
        names = tuple(str(data.get(key) or "").strip() or None for key in ("first_name", "last_name"))
        link_employee(person, names if names[0] else None)
    if person.employee:
        employee = write_shared(person, data)
        if person.get("native_subject"):
            _save_receipt(person, request_id, "profile", digest)
            return get_personnel(name)
        mirror_shared_fields(person, employee)
    for key, value in data.items():
        if (person.employee and key in EMPLOYEE_FIELDS) or key in {"first_name", "last_name", "middle_name"}:
            continue
        person.set(key, value if value not in (None, "") else None)
    person.save(ignore_permissions=True)
    sync_person_title(person.name, previous_title)
    # Native Version handles document changes; the receipt contains no HR data.
    _save_receipt(person, request_id, "profile", digest)
    return get_personnel(name)


@frappe.whitelist(methods=["POST"])
def add_record(name, payload, request_id):
    from asoud_erp.services import personnel_documents
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        create_native,
        fingerprint,
        link_record,
        require_record_access,
    )

    _require_compatibility_profile(_person(name, write=True))
    data = personnel_documents.validate_payload(payload)
    if data.get("document_number"):
        data["document_number"] = normalize_numeric_text(data["document_number"])
    _request(request_id)
    person = _lock_person(name)
    require_record_access(person, NATIVE_TYPES[data['kind']], 'create')
    digest = fingerprint(data)
    existing = frappe.db.get_value("ASOUD Personnel Record", {"request_id": request_id},
                                   ["name", "party", "payload", "request_fingerprint"], as_dict=True, for_update=True)
    if existing:
        previous = existing.request_fingerprint or fingerprint(json.loads(existing.payload))
        if existing.party != person.name or previous != digest:
            frappe.throw("این شناسهٔ درخواست قبلاً برای درخواست دیگری استفاده شده است.")
        return success({"id": existing.name})
    if frappe.db.exists("ASOUD Personnel Operation", {"request_id": request_id}):
        frappe.throw("این شناسهٔ درخواست قبلاً برای درخواست دیگری استفاده شده است.")
    native, secondary = create_native(person, data)
    doc = frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": person.company, "party": person.name,
                          "kind": data["kind"], "payload": "{}", "request_id": request_id,
                          "request_fingerprint": digest})
    link_record(doc, native, secondary, data)
    personnel_documents.apply_fields(doc, data)
    doc.insert(ignore_permissions=True)
    return success({"id": doc.name})


@frappe.whitelist()
def get_record(name):
    from asoud_erp.services import personnel_documents
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        external_owner,
        read_external,
        read_record,
        record_access,
        require_record_access,
    )

    if not isinstance(name, str) or not name.strip() or len(name) > 160:
        frappe.throw("شناسهٔ سابقهٔ پرسنلی معتبر نیست.")
    if name.startswith("native:"):
        if name.count(":") < 2:
            frappe.throw("شناسهٔ سابقهٔ پرسنلی معتبر نیست.")
        native, employee = external_owner(name)
        person = _employee_subject(employee)
        if native.doctype in {"Appraisal", "Attendance"} and native.company != person.company:
            frappe.throw("دفتر رکورد با دفتر پرونده یکسان نیست.", frappe.PermissionError)
        require_record_access(person, native.doctype, linked=False)
        personnel_documents.require_file_read(native, person)
        return success(read_external(native))
    doc = frappe.get_doc("ASOUD Personnel Record", name)
    person = _person(doc.party)
    if person.company != doc.company:
        frappe.throw("دفتر رکورد با دفتر پرونده یکسان نیست.", frappe.PermissionError)
    native_type = doc.get('native_doctype') or NATIVE_TYPES.get(doc.kind)
    require_record_access(person, native_type)
    personnel_documents.require_document_read(doc, person)
    data = read_record(doc, person, manager=_manager(person.company, "write")
                       and record_access(person, native_type, 'write'))
    return success(personnel_documents.record_details(doc, data))


@frappe.whitelist(methods=["POST"])
def update_record(name, record_name, payload, revision, request_id):
    from asoud_erp.services import personnel_documents
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        fingerprint,
        require_record_access,
    )

    _require_compatibility_profile(_person(name, write=True))
    person = _lock_person(name)
    frappe.db.sql("select name from `tabASOUD Personnel Record` where name=%s for update", (record_name,))
    doc = frappe.get_doc("ASOUD Personnel Record", record_name, for_update=True)
    if doc.party != person.name or doc.company != person.company:
        frappe.throw("این رکورد در پروندهٔ این فرد ثبت نشده است.", frappe.PermissionError)
    require_record_access(person, doc.get('native_doctype') or NATIVE_TYPES.get(doc.kind), 'write')
    data = personnel_documents.validate_payload(payload, record_name)
    if data.get("document_number"):
        data["document_number"] = normalize_numeric_text(data["document_number"])
    if data["kind"] != doc.kind:
        frappe.throw("نوع رکورد قابل تغییر نیست.")
    _request(request_id)
    digest = fingerprint({"record": record_name, "revision": revision, "payload": data})
    legacy = frappe.db.get_value("ASOUD Personnel Record", {"request_id": request_id},
                                 ["party", "payload"], as_dict=True, for_update=True)
    if legacy:
        old_fingerprint = json.dumps({"record": record_name, "revision": revision, "payload": data},
                                     sort_keys=True, ensure_ascii=False)
        if legacy.party != person.name or json.loads(legacy.payload).get("_record_update") != old_fingerprint:
            frappe.throw("این شناسهٔ درخواست قبلاً برای درخواست دیگری استفاده شده است.")
        return get_record(record_name)
    if _receipt(person, request_id, "record", digest):
        return get_record(record_name)
    if not doc.get("native_name"):
        frappe.throw("رکوردهای قدیمی تا پایان انتقال به سامانهٔ منابع انسانی فقط خواندنی هستند.")
    personnel_documents.save_update(doc, person, data, revision)
    _save_receipt(person, request_id, "record", digest)
    return get_record(record_name)
