import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.person_identity import profile_codes
from asoud_erp.services.personnel_contract import (
    FINANCIAL_FIELDS,
    PERSONAL_FIELDS,
    validate_financial,
    validate_profile_update,
    validate_record,
)

#: ``PERSONAL_FIELDS`` stored in identifier/number columns: Persian digits must
#: never reach the Party Profile or the linked Employee.
NUMERIC_PERSONAL_FIELDS = (
    "national_id", "mobile", "phone", "postal_code", "emergency_phone", "notice_number_of_days",
    "birth_certificate_number",
)
PERSON_IDENTITY_EXTENSIONS = ("nationality", "birth_place", "residence_country")
PRE_EMPLOYMENT_PERSONAL = {
    "marital_status", "blood_group", "emergency_contact_name", "emergency_phone", "emergency_relation",
}


def _normalize_numeric(data: dict) -> dict:
    for field in NUMERIC_PERSONAL_FIELDS:
        if field in data:
            data[field] = normalize_numeric_text(data[field])
    return data


def _manager(company=None, operation="write"):
    if not {"System Manager", "HR Manager"}.intersection(frappe.get_roles()):
        return False
    if company and frappe.session.user != "Administrator":
        from asoud_erp.services.office_permission_scope import has_grant, managed

        if managed(frappe.session.user):
            return has_grant(frappe.session.user, company, "ASOUD Party Profile", operation)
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
    if frappe.session.user == "Guest":
        frappe.throw("Sign in required", frappe.PermissionError)
    if not frappe.get_list("Company", filters={"name": company}, pluck="name"):
        frappe.throw("Company access denied", frappe.PermissionError)


def _person(name, write=False):
    doc = frappe.get_doc("ASOUD Party Profile", name, for_update=write)
    _company(doc.company)
    if "Employee" not in json.loads(doc.roles_text or "[]"):
        from asoud_erp.services.onboarding import is_admin_person
        from asoud_erp.services.request_access import require_company

        if not is_admin_person(doc):
            frappe.throw("Not a personnel profile")
        require_company(doc.company)
    if not _manager(doc.company, "write" if write else "read"):
        from asoud_erp.services.office_permission_scope import hr_subject_access

        if write or not doc.employee or frappe.db.get_value("Employee", doc.employee, "user_id") != frappe.session.user:
            frappe.throw("Personnel access denied", frappe.PermissionError)
        if not hr_subject_access(doc.company, doc.employee, 'ASOUD Party Profile'):
            frappe.throw("Personnel access denied", frappe.PermissionError)
    return doc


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


def _row(doc, include_financial=False, codes=None):
    if codes is None:
        codes = profile_codes(doc.company, [doc.as_dict()])
    row = {"id": doc.name, "employee_code": str(doc.get("employee") or doc.name), "company": doc.company, "disabled": bool(doc.disabled),
            "shared_person_code": codes.get(doc.name),
            "identity_review_required": bool(doc.get("identity_review_required")),
            "needs_employee_details": not bool(doc.get("employee")),
            "photo_record": photo_record(doc.name, doc.get("employee")),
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
    from asoud_erp.services.personnel_employee import LINK_FIELDS, chart_assignment, shared_values

    row.update(shared_values(doc))
    assignment = chart_assignment(doc.company, doc.employee) or {}
    if assignment.get("position_id"):
        row.update(position_id=assignment["position_id"], position_label=assignment["title"])
        if assignment.get("department"):
            row["department"] = assignment["department"]
        if assignment.get("designation"):
            row["job_title"] = assignment["designation"]
    row["completion_missing"] = [
        key for key, value in (("office", doc.company), ("gender", row.get("employee_gender")),
                               ("birth_date", row.get("birth_date")), ("joining_date", row.get("date_of_joining")),
                               ("employee_link", doc.employee)) if not value
    ]
    for key in PERSON_IDENTITY_EXTENSIONS:
        if not doc.meta.has_field(key):
            row.pop(key, None)
    if not doc.employee:
        for key in PRE_EMPLOYMENT_PERSONAL:
            if not doc.meta.has_field(key):
                row.pop(key, None)
    for key in ("department", "job_title", "employment_type", "reports_to"):
        label = f"{key}_label"
        row[label] = ""
        if not (value := row.get(key)):
            continue
        doctype, field = LINK_FIELDS[key]
        filters = {"name": value}
        if key in {"department", "reports_to"}:
            filters["company"] = doc.company
        row[label] = frappe.db.get_value(doctype, filters, field) or ""
    return row


@frappe.whitelist()
def list_personnel(company, limit_page_length=None, after=None):
    from asoud_erp.services.transaction_lines import paging

    _company(company)
    filters = {"company": company, "roles_text": ["like", '%"Employee"%']}
    if not _manager(company, "read"):
        from asoud_erp.services.office_permission_scope import hr_subject_access

        employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "company": company}, "name")
        if not employee or not hr_subject_access(company, employee, 'ASOUD Party Profile'):
            data = {"rows": [], "can_edit": False}
            if limit_page_length is not None:
                data["next_cursor"] = None
            return success(data)
        filters["employee"] = employee
    paged = limit_page_length is not None
    _, length = paging(0, limit_page_length, maximum=200) if paged else (0, 0)
    cursor = str(after or "")
    if paged and cursor:
        filters["name"] = [">", cursor]
    names = frappe.get_all(
        "ASOUD Party Profile", filters=filters, pluck="name",
        limit_page_length=length + 1 if paged else 0,
        **({"order_by": "name asc"} if paged else {}),
    )
    if "employee" not in filters:
        from asoud_erp.services.request_access import company_access

        if company_access(company):
            names = list(dict.fromkeys([*names, *(
                name for name in registered_admin_profiles(company) if not paged or name > cursor
            )]))
    next_cursor = None
    if paged:
        names = sorted(names)
        if len(names) > length:
            next_cursor = names[length - 1]
        names = names[:length]
    documents = [frappe.get_doc("ASOUD Party Profile", name) for name in names]
    codes = profile_codes(company, [doc.as_dict() for doc in documents])
    data = {"rows": [_row(doc, codes=codes) for doc in documents], "can_edit": _manager(company)}
    if paged:
        data["next_cursor"] = next_cursor
    return success(data)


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


@frappe.whitelist()
def get_personnel(name):
    return success(personnel_detail(_person(name)))


def personnel_detail(doc, profile=None):
    from asoud_erp.services.personnel_employee import profile_revision
    from asoud_erp.services.personnel_native import NATIVE_TYPES, external_records, read_record, record_access

    records = []
    linked = set()
    visibility = {}
    for record_name in frappe.get_all("ASOUD Personnel Record", filters={"party": doc.name, "company": doc.company},
                                      pluck="name", order_by="record_date desc, creation desc"):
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
    records.sort(key=lambda row: str(row["record_date"]), reverse=True)
    profile = dict(profile) if profile is not None else _row(doc, include_financial=_financial_manager(doc.company))
    employee_user = frappe.db.get_value("Employee", doc.employee, "user_id") if doc.employee else None
    if not can_read_personnel_contract(doc.company, employee_user):
        profile.pop("contract_end_date", None)
    from frappe.utils import getdate

    from asoud_erp.services.personnel_file import service_length

    relieving = frappe.db.get_value("Employee", {"name": doc.employee, "company": doc.company}, "relieving_date") if doc.employee else None
    profile["service_length"] = service_length(profile.get("date_of_joining"), getdate(), relieving,
                                              status=profile.get("employee_status"))
    company = frappe.db.get_value("Company", doc.company, ["company_name", "parent_company"], as_dict=True)
    if company:
        profile["office_label"] = company.company_name
        if company.parent_company and frappe.has_permission("Company", "read", doc=company.parent_company):
            profile["organization_label"] = frappe.db.get_value("Company", company.parent_company, "company_name")
    from asoud_erp.services.personnel_employee import chart_assignment

    assignment = chart_assignment(doc.company, doc.employee)
    if assignment:
        profile["chart_managed"] = True
        profile["assignment_date"] = str(assignment.get("started_at") or "")[:10]
        profile["position_id"] = assignment.get("position_id")
        profile["position_label"] = assignment.get("title") or ""
        profile["manager_mode"] = assignment.get("manager_mode")
        if assignment.get("designation"):
            profile["job_title"] = assignment["designation"]
            profile["job_title_label"] = frappe.db.get_value(
                "Designation", assignment["designation"], "designation_name",
            ) or ""
        elif assignment.get("title"):
            profile["legacy_position_title"] = assignment["title"]
    if doc.get("latitude") or doc.get("longitude"):
        profile.update(latitude=doc.latitude, longitude=doc.longitude)
    writable = _manager(doc.company)
    return {"profile": profile, "records": records, "can_edit": writable,
            "can_complete_employment": bool(writable and not doc.employee and not doc.disabled
                and frappe.has_permission("Employee", "create", ignore_share_permissions=True)),
            "can_add_portrait": writable and record_access(doc, "File", "create"),
            "can_remove_portrait": writable and record_access(doc, "File", "write"),
            "revision": profile_revision(doc)}


@frappe.whitelist()
def get_profile_options(name):
    from frappe.utils import nowdate

    from asoud_erp.services.personnel_employee import profile_options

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
    options["employee_gender"] = frappe.get_all("Gender", fields=["name", "gender"], order_by="name")
    employee_meta = frappe.get_meta("Employee")
    for key in ("marital_status", "blood_group"):
        options[key] = (employee_meta.get_field(key).options or "").splitlines()
    if person.meta.has_field("nationality"):
        options["countries"] = frappe.get_all(
            "Country", fields=["name", "country_name"], order_by="country_name", limit_page_length=0
        )
    return success(options)


@frappe.whitelist()
def get_record_options(name):
    from asoud_erp.services.personnel_native import options

    return success(options(_person(name, write=True)))


def _lock_person(name):
    frappe.db.sql("select name from `tabASOUD Party Profile` where name=%s for update", (name,))
    return _person(name, write=True)


def _request(request_id):
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
        frappe.throw("Invalid request ID")


def _receipt(person, request_id, action, digest):
    existing = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": request_id},
                                   ["party", "action", "fingerprint"], as_dict=True, for_update=True)
    if existing:
        if existing.party != person.name or existing.action != action or existing.fingerprint != digest:
            frappe.throw("Request ID conflict")
        return True
    return False


def _save_receipt(person, request_id, action, digest):
    frappe.get_doc({"doctype": "ASOUD Personnel Operation", "party": person.name,
                    "request_id": request_id, "action": action, "fingerprint": digest}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def remove_personnel_portrait(name, expected_photo, request_id):
    """Detach the visible portrait, without deleting File or personnel history."""
    from asoud_erp.services.personnel_employee import employee_for
    from asoud_erp.services.personnel_native import fingerprint, require_record_access

    _person(name, write=True)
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
    data = json.loads(values) if isinstance(values, str) else values
    if isinstance(data, dict):
        _normalize_numeric(data)
    allowed = PERSONAL_FIELDS | (FINANCIAL_FIELDS if _manager(person.company) else set())
    if not isinstance(data, dict) or set(data) - allowed:
        frappe.throw("Only authorized HR profile fields can be edited")
    validate_financial(data)
    _request(request_id)
    # Existing queued requests may have a receipt from the old implementation.
    legacy = frappe.db.get_value("ASOUD Personnel Record", {"request_id": request_id},
                                 ["party", "payload"], as_dict=True)
    old_fingerprint = json.dumps({"values": data, "revision": revision}, sort_keys=True, ensure_ascii=False)
    if legacy:
        if legacy.party != name or json.loads(legacy.payload).get("_update") != old_fingerprint:
            frappe.throw("Request ID conflict")
        return get_personnel(name)
    from asoud_erp.services.personnel_employee import (
        employee_for,
        profile_revision,
        resolve_link,
        shared_values,
        write_shared,
    )
    from asoud_erp.services.personnel_native import fingerprint

    if person.employee and {"reports_to", "department", "job_title"}.intersection(data):
        # Match the organization chart writer's lock order; prevent concurrent
        # manager edits from independently accepting a cycle.
        frappe.db.sql("select name from tabCompany where name=%s for update", person.company)
        frappe.db.sql("select name from tabEmployee where company=%s order by name for update", person.company)
    person = _lock_person(name)
    digest = fingerprint({"values": data, "revision": revision})
    if _receipt(person, request_id, "profile", digest):
        return get_personnel(name)
    if person.employee:
        employee_for(person, lock=True)
    if profile_revision(person, lock=True) != revision:
        frappe.throw("Profile changed; reload before saving", frappe.TimestampMismatchError)
    if FINANCIAL_FIELDS.intersection(data):
        frappe.throw("مبالغ جدید را در حکم تغییر حقوق یا ساختار حقوق HRMS ثبت کنید؛ اطلاعات قبلی پرونده فقط خواندنی است.")
    if not person.employee and any(data.get(key) not in (None, "") for key in (
        "reports_to", "final_confirmation_date", "contract_end_date", "notice_number_of_days",
        "company_email",
    )):
        frappe.throw("برای ذخیرهٔ این فیلد، ابتدا تکمیل اطلاعات استخدامی و اتصال پرونده به پرسنل لازم است.")
    try:
        context_fields = {"residence_country", "postal_code", "emergency_contact_name",
                          "emergency_phone", "emergency_relation"}
        stored = {key: person.get(key) for key in set(data) | context_fields}
        if person.employee:
            stored.update(shared_values(person))
        validate_profile_update(data, stored)
    except ValueError as exc:
        frappe.throw(str(exc))
    if "display_name" in data and not str(data["display_name"] or "").strip():
        frappe.throw("Name is required")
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
    if person.employee:
        write_shared(person, data)
    else:
        for key in ("department", "job_title", "employment_type"):
            if data.get(key) and data[key] != person.get(key):
                data[key] = resolve_link(key, data[key], person.company)
        if {"first_name", "last_name"} <= data.keys():
            data["display_name"] = f"{data['first_name'].strip()} {data['last_name'].strip()}"
    for key, value in data.items():
        if key in {"first_name", "last_name"}:
            continue
        person.set(key, value if value not in (None, "") else None)
    for key, value in shared_values(person).items():
        if key in {"first_name", "last_name"}:
            continue
        person.set(key, value or None)
    person.save(ignore_permissions=True)
    # Native Version handles document changes; the receipt contains no HR data.
    _save_receipt(person, request_id, "profile", digest)
    return get_personnel(name)


@frappe.whitelist(methods=["POST"])
def add_record(name, payload, request_id):
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        create_native,
        fingerprint,
        link_record,
        require_record_access,
    )

    _person(name, write=True)
    data = validate_record(json.loads(payload) if isinstance(payload, str) else payload)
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
        if existing.party != name or previous != digest:
            frappe.throw("Request ID conflict")
        return success({"id": existing.name})
    if frappe.db.exists("ASOUD Personnel Operation", {"request_id": request_id}):
        frappe.throw("Request ID conflict")
    native, secondary = create_native(person, data)
    doc = frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": person.company, "party": name,
                          "kind": data["kind"], "payload": "{}", "request_id": request_id,
                          "request_fingerprint": digest})
    link_record(doc, native, secondary, data)
    doc.insert(ignore_permissions=True)
    return success({"id": doc.name})


@frappe.whitelist()
def get_record(name):
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        external_owner,
        read_external,
        read_record,
        record_access,
        require_record_access,
    )

    if name.startswith("native:"):
        native, employee = external_owner(name)
        company = frappe.db.get_value("Employee", employee, "company")
        profile = frappe.db.get_value("ASOUD Party Profile", {"employee": employee, "company": company}, "name")
        if not profile:
            frappe.throw("Employee has no linked personnel profile", frappe.PermissionError)
        person = _person(profile)
        if native.doctype in {"Appraisal", "Attendance"} and native.company != person.company:
            frappe.throw("Company mismatch", frappe.PermissionError)
        require_record_access(person, native.doctype, linked=False)
        return success(read_external(native))
    doc = frappe.get_doc("ASOUD Personnel Record", name)
    person = _person(doc.party)
    if person.company != doc.company:
        frappe.throw("Company mismatch", frappe.PermissionError)
    native_type = doc.get('native_doctype') or NATIVE_TYPES.get(doc.kind)
    require_record_access(person, native_type)
    return success(read_record(doc, person, manager=_manager(person.company, "write")
                               and record_access(person, native_type, 'write')))


@frappe.whitelist(methods=["POST"])
def update_record(name, record_name, payload, revision, request_id):
    from asoud_erp.services.personnel_native import (
        NATIVE_TYPES,
        fingerprint,
        require_record_access,
        update_native,
    )

    _person(name, write=True)
    person = _lock_person(name)
    frappe.db.sql("select name from `tabASOUD Personnel Record` where name=%s for update", (record_name,))
    doc = frappe.get_doc("ASOUD Personnel Record", record_name, for_update=True)
    if doc.party != name or doc.company != person.company:
        frappe.throw("Record does not belong to this person", frappe.PermissionError)
    require_record_access(person, doc.get('native_doctype') or NATIVE_TYPES.get(doc.kind), 'write')
    data = validate_record(json.loads(payload) if isinstance(payload, str) else payload)
    if data.get("document_number"):
        data["document_number"] = normalize_numeric_text(data["document_number"])
    if data["kind"] != doc.kind:
        frappe.throw("Record kind cannot be changed")
    _request(request_id)
    digest = fingerprint({"record": record_name, "revision": revision, "payload": data})
    legacy = frappe.db.get_value("ASOUD Personnel Record", {"request_id": request_id},
                                 ["party", "payload"], as_dict=True, for_update=True)
    if legacy:
        old_fingerprint = json.dumps({"record": record_name, "revision": revision, "payload": data},
                                     sort_keys=True, ensure_ascii=False)
        if legacy.party != name or json.loads(legacy.payload).get("_record_update") != old_fingerprint:
            frappe.throw("Request ID conflict")
        return get_record(record_name)
    if _receipt(person, request_id, "record", digest):
        return get_record(record_name)
    if not doc.get("native_name"):
        frappe.throw("Legacy records are read-only until migration to HRMS is complete")
    update_native(doc, person, data, revision)
    _save_receipt(person, request_id, "record", digest)
    return get_record(record_name)
