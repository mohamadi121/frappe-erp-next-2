"""Permission-scoped Employee directory and its legacy profile extension."""

import json

import frappe

from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.person_identity import employee_codes, profile_codes
from asoud_erp.services.personnel_contract import PERSONAL_FIELDS
from asoud_erp.services.personnel_employee import EMPLOYEE_FIELDS, EMPLOYEE_PROFILE_LINK, LINK_FIELDS

PARTY = "ASOUD Party Profile"
PROFILE_FIELDS = PERSONAL_FIELDS | {
    "name", "company", "modified", "employee", "person_identity", "identity_review_required",
    "disabled", "operational_roles", "employee_roles",
}


def employee_profile(employee, *, with_conflict=False, current=False):
    """Resolve the primary compatibility record and the explicit identity extension."""
    filters = {"company": employee.company, "employee": employee.name, "party_type": "Individual"}
    if current:
        names = [name for (name,) in frappe.db.get_values(PARTY, filters, "name", for_update=True, limit=2)]
    else:
        names = frappe.get_all(PARTY, filters=filters, pluck="name", limit_page_length=2)
    explicit = employee.get(EMPLOYEE_PROFILE_LINK)
    found = frappe.db.get_value(PARTY, {"name": explicit, "company": employee.company, "party_type": "Individual"},
                                "name", for_update=current) if explicit else None
    result = profile_choice(names, explicit, found)
    return result if with_conflict else result[:2]


def profile_choice(primary, explicit, found):
    if len(primary) > 1 or (explicit and (not found or primary and explicit != primary[0])):
        return None, False, True
    if primary:
        return primary[0], True, False
    return found, False, False


def native_subject(employee, profile=None, *, identity_conflict=False):
    """Read model for an Employee without its own compatibility record."""
    party_meta = frappe.get_meta(PARTY)
    values = {key: profile.get(key) for key in PERSONAL_FIELDS if profile and key not in EMPLOYEE_FIELDS}
    return frappe._dict(values, name=employee.name, employee=employee.name, company=employee.company,
                        meta=party_meta, native_subject=True, profile_id=profile and profile.name,
                        modified=profile and profile.modified,
                        person_identity=profile and profile.get("person_identity"),
                        identity_link_conflict=identity_conflict,
                        identity_review_required=profile and profile.get("identity_review_required"))


def identifiers(person, employee, shared_code, revision):
    dedicated = employee.get("employee_number") or None if employee else None
    return {
        "employee_id": person.get("employee") or None,
        "person_id": person.get("person_identity") or None,
        "shared_person_code": shared_code,
        "personnel_number": dedicated,
        "effective_personnel_number": (dedicated or shared_code) if employee else None,
        "identity_link_conflict": bool(person.get("identity_link_conflict")),
        "profile_id": person.get("profile_id") if person.get("native_subject") else person.name,
        "company_id": person.company,
        "branch_id": (employee.get("branch") or None) if employee else None,
        "user_id": (employee.get("user_id") or None) if employee else None,
        "revision": revision,
        "record_state": "employee" if employee else "legacy_incomplete",
    }


def _column_fields(meta, choices):
    return sorted({"name", "modified"} | {field for field in choices if meta.has_field(field)})


def _options(doctype, fields, **kwargs):
    return frappe.get_list(doctype, fields=fields, order_by="name asc", **kwargs)


def _filter_list(filters):
    return [(field, *value) if isinstance(value, list) else (field, "=", value)
            for field, value in filters.items()]


def _partition_cursor(after):
    if not after:
        return "employee", ""
    if not isinstance(after, str) or len(after) > 160:
        frappe.throw("نشانگر صفحهٔ پرسنل معتبر نیست.")
    source, separator, value = after.partition(":")
    if separator and source in {"employee", "legacy"}:
        return source, value
    # Older cursors carried a literal profile ID. Resume the legacy segment.
    return "legacy", after


def _code_matches(company, search, manager, own, profile_fields):
    if not search:
        return []
    profiles = _options(PARTY, profile_fields, filters={"company": company},
                        limit_page_length=0) if manager else _profiles_for(company, own, profile_fields)
    return [name for name, code in profile_codes(company, profiles).items()
            if normalize_numeric_text(search).casefold() in str(code).casefold()]


def _profiles_for(company, employees, fields):
    if not employees:
        return []
    primary = frappe.get_all(PARTY, filters={"company": company,
        "employee": ["in", [employee.name for employee in employees]]}, fields=fields, limit_page_length=0)
    direct = {employee.get(EMPLOYEE_PROFILE_LINK) for employee in employees} - {None, ""}
    direct.difference_update(profile.name for profile in primary)
    if direct:
        primary.extend(frappe.get_all(PARTY, filters={"company": company, "name": ["in", sorted(direct)]},
                                      fields=fields, limit_page_length=0))
    return primary


def directory_page(company, length, after, *, search, branch, status, department,
                   manager, native_manager, admin_profiles, own):
    """Page the permission-filtered Employee segment, then the incomplete segment."""
    source, cursor = _partition_cursor(after)
    employee_meta = frappe.get_meta("Employee")
    party_meta = frappe.get_meta(PARTY)
    profile_fields = _column_fields(party_meta, PROFILE_FIELDS)
    employee_fields = _column_fields(employee_meta, set(EMPLOYEE_FIELDS.values()) | {
        "company", "status", "user_id", "employee_number", "image",
    })
    employee_fields = [field for field in employee_fields if field not in {"permanent_address", "relieving_date"}]
    code_profiles = _code_matches(company, search, manager, own, profile_fields)
    items = []
    if source == "employee":
        filters = {"company": company}
        if cursor:
            filters["name"] = [">", cursor]
        if not manager:
            filters.update(user_id=frappe.session.user, status="Active")
        for field in ("department", "branch", "status"):
            value = {"department": department, "branch": branch, "status": status}[field]
            if value:
                if not employee_meta.has_field(field) or (field in filters and filters[field] != value):
                    filters["name"] = ["in", []]
                else:
                    filters[field] = value
        or_filters = []
        if search:
            pattern = f"%{normalize_numeric_text(search)}%"
            or_filters = [["employee_name", "like", f"%{search}%"], ["name", "like", pattern]]
            if employee_meta.has_field("employee_number"):
                or_filters.append(["employee_number", "like", pattern])
            if code_profiles:
                employees = frappe.get_all(PARTY, filters={"company": company, "name": ["in", code_profiles]},
                                           pluck="employee", limit_page_length=0)
                if employee_meta.has_field(EMPLOYEE_PROFILE_LINK):
                    employees.extend(frappe.get_all("Employee", filters={
                        "company": company, EMPLOYEE_PROFILE_LINK: ["in", code_profiles],
                    }, pluck="name", limit_page_length=0))
                employees = list(employee_codes(company, list(filter(None, employees))))
                if employees:
                    or_filters.append(["name", "in", employees])
        if native_manager:
            employees = _options("Employee", employee_fields, filters=filters, or_filters=or_filters,
                                 limit_page_length=length + 1)
        elif manager:
            # Existing profile-only office grants continue to see the Employees
            # explicitly attached to a readable profile.
            eligible = frappe.get_list(PARTY, filters={"company": company, "employee": ["is", "set"]},
                                       pluck="employee", limit_page_length=0)
            employees = frappe.get_all("Employee", fields=employee_fields,
                filters=[*_filter_list(filters), ("name", "in", eligible)], or_filters=or_filters,
                order_by="name asc", limit_page_length=length + 1) if eligible else []
        else:
            # The self gate already resolved the current, company-scoped Employee.
            eligible = [row.name for row in own]
            employees = _options("Employee", employee_fields, filters=[*_filter_list(filters), ("name", "in", eligible)],
                                 or_filters=or_filters, limit_page_length=length + 1) if eligible else []
        if employees and employee_meta.has_field(EMPLOYEE_PROFILE_LINK):
            links = dict(frappe.get_all("Employee", filters={"company": company,
                "name": ["in", [row.name for row in employees]]}, fields=["name", EMPLOYEE_PROFILE_LINK],
                as_list=True, limit_page_length=0))
            for row in employees:
                row[EMPLOYEE_PROFILE_LINK] = links.get(row.name)
        profiles = _profiles_for(company, employees, profile_fields)
        by_explicit = {p.name: p for p in profiles}
        primary = {}
        for profile in profiles:
            if profile.employee:
                primary.setdefault(profile.employee, []).append(profile)
        for employee in employees:
            matches = primary.get(employee.name, [])
            explicit = employee.get(EMPLOYEE_PROFILE_LINK)
            profile_id, is_primary, conflict = profile_choice([p.name for p in matches], explicit,
                                                              explicit if explicit in by_explicit else None)
            if is_primary:
                subject = by_explicit[profile_id]
            else:
                subject = native_subject(employee, by_explicit.get(profile_id), identity_conflict=conflict)
            items.append(("employee", employee.name, subject, employee))
    if manager and len(items) <= length and not (branch or status):
        filters = {"company": company, "employee": ["is", "not set"]}
        if department:
            filters["department"] = department
        if source == "legacy" and cursor:
            filters["name"] = [">", cursor]
        filters = _filter_list(filters)
        if employee_meta.has_field(EMPLOYEE_PROFILE_LINK):
            assigned = frappe.get_all("Employee", filters={"company": company, EMPLOYEE_PROFILE_LINK: ["is", "set"]},
                                      pluck=EMPLOYEE_PROFILE_LINK, limit_page_length=0)
            if assigned:
                filters.append(("name", "not in", assigned))
        # Role and administrator are independent qualification paths. Both query
        # before capping, and their sorted union is capped once again.
        search_filters = [["display_name", "like", f"%{search}%"]] if search else []
        if search and code_profiles:
            search_filters.append(["name", "in", code_profiles])
        remaining = length + 1 - len(items)
        legacy = _options(PARTY, profile_fields, filters=[*filters, ("roles_text", "like", '%"Employee"%')],
                          or_filters=search_filters, limit_page_length=remaining)
        if admin_profiles:
            by_name = {row.name: row for row in legacy}
            by_name.update({row.name: row for row in _options(
                PARTY, profile_fields, filters=[*filters, ("name", "in", admin_profiles)],
                or_filters=search_filters, limit_page_length=remaining,
            )})
            legacy = sorted(by_name.values(), key=lambda row: row.name)[:remaining]
        items.extend(("legacy", profile.name, profile, None) for profile in legacy)
    page = items[:length]
    return page, ":".join(page[-1][:2]) if len(items) > length else None


def page_lookups(company, page):
    """Bulk-load presentation data only for authorized rows on the page."""
    from asoud_erp.api.v1.personnel import _exit_ended
    from asoud_erp.services.office_permission_scope import has_grant, managed
    from asoud_erp.services.personnel_employee import chart_assignment

    people = [person for _, _, person, _ in page]
    employees = {employee.name: employee for _, _, _, employee in page if employee}
    profile_rows = [{"name": person.get("profile_id") if person.get("native_subject") else person.name,
                     "company": company} for person in people]
    codes = profile_codes(company, profile_rows)
    raw_chart = frappe.db.get_value("ASOUD Organization Chart", {"company": company}, "structure_json")
    chart = json.loads(raw_chart or "[]")
    assignments = {name: chart_assignment(company, name, chart=chart) or {} for name in employees}
    labels = {}
    for key in ("department", "job_title", "reports_to"):
        doctype, field = LINK_FIELDS[key]
        employee_field = EMPLOYEE_FIELDS[key]
        names = {employee.get(employee_field) if employee else person.get(key)
                 for _, _, person, employee in page}
        names.difference_update({None, ""})
        filters = {"name": ["in", sorted(names)]}
        if key != "job_title":
            filters["company"] = company
        labels[key] = dict(frappe.get_all(doctype, filters=filters, fields=["name", field],
                                         as_list=True, limit_page_length=0)) if names else {}
    user = frappe.session.user
    ended = _exit_ended(company, employees)
    can_read_contracts = not managed(user) or has_grant(user, company, "Contract", "read")
    contracts = set(employees) if can_read_contracts else {
        employee.name for employee in employees.values()
        if employee.user_id == user and employee.status == "Active" and employee.name not in ended
    }
    return (codes, ended, assignments, labels, _photo_references(company, people, employees, ended),
            frappe.get_meta("Employee"), frappe.get_meta(PARTY), contracts)


def _photo_references(company, people, employees, ended):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    profiles = [person.name for person in people if not person.get("native_subject")]
    visible = set(employees)
    user = frappe.session.user
    if managed(user) and not has_grant(user, company, "ASOUD Personnel Record", "read"):
        visible = {employee.name for employee in employees.values()
                   if employee.user_id == user and employee.status == "Active" and employee.name not in ended}
    images = {(employee.name, employee.image) for employee in employees.values()
              if employee.image and employee.name in visible}
    native = {}
    if images:
        for row in frappe.get_all("File", filters={"attached_to_doctype": "Employee",
                "attached_to_name": ["in", sorted({name for name, _ in images})], "is_private": 1},
                fields=["name", "file_url", "attached_to_name"], order_by="name", limit_page_length=0):
            if (row.attached_to_name, row.file_url) in images:
                native.setdefault(row.attached_to_name, f"native:File:{row.name}")
    legacy = {}
    if profiles:
        clears = {}
        for row in frappe.get_all("ASOUD Personnel Operation", filters={"party": ["in", profiles],
                "action": "portrait_clear"}, fields=["party", "creation"], order_by="creation desc", limit_page_length=0):
            clears.setdefault(row.party, row.creation)
        for row in frappe.get_all("ASOUD Personnel Record", filters={"party": ["in", profiles],
                "company": company, "kind": "photo"}, fields=["party", "name", "creation"],
                order_by="creation desc", limit_page_length=0):
            if row.party not in clears or row.creation > clears[row.party]:
                legacy.setdefault(row.party, row.name)
    return {person.name: (native.get(person.employee) or legacy.get(person.name))
            for person in people if not person.employee or person.employee in visible}
