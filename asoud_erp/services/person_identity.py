"""Organization-scoped person codes; never resolves a person by a guessed match."""

import hashlib
import json
import re
from uuid import UUID, uuid4

IDENTITY = "ASOUD Person Identity"
PARTY = "ASOUD Party Profile"
MISSING_CODE = "ثبت نشده"
SERIES = "ASOUD-PERSON-"


def organization_for(company, companies, offices):
    if not company or company not in offices or company not in companies:
        return None
    seen = set()
    node = company
    while node and node in companies and node not in seen:
        seen.add(node)
        parent, is_group = companies[node]
        if node != company and not is_group:
            return None
        if not parent:
            if str(offices.get(node) or "").strip() not in ("", "ندارد"):
                return None
            return node
        node = parent
    return None


def request_key(actor, value):
    return fingerprint([actor, str(UUID(str(value)))])


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _structure():
    import frappe

    return (
        {row.name: (row.parent_company, row.is_group)
         for row in frappe.get_all("Company", fields=["name", "parent_company", "is_group"])},
        {row.company: row.parent_office for row in frappe.get_all(
            "ASOUD Company Setup", fields=["company", "parent_office"])},
    )


def legacy_registration_key(company):
    """Only enable keyless clients where the office already has a trusted scope."""
    return str(uuid4()) if organization_for(company, *_structure()) else None


def prepare_creation(company, request_id, payload, title, national_id):
    """Call only after existing Party authorization, in the save transaction."""
    import frappe

    if not company:
        frappe.throw("برای تخصیص کد شخص، دفتر کار را انتخاب کنید.")
    try:
        key = request_key(frappe.session.user, request_id)
    except ValueError:
        frappe.throw("شناسه درخواست ثبت شخص معتبر نیست.")
    digest = fingerprint(payload)
    structure = _structure()
    organization = organization_for(company, *structure)
    # Lock before reading, even under MariaDB's repeatable-read isolation.
    if not frappe.db.get_value("Company", organization or company, "name", for_update=True):
        frappe.throw("دفتر کار معتبر نیست.")
    _lock_series(SERIES)
    existing = frappe.db.get_value(
        PARTY, {"identity_request_key": key},
        ["name", "company", "identity_request_hash"], as_dict=True, for_update=True,
    )
    if existing:
        if existing.company != company or existing.identity_request_hash != digest:
            frappe.throw("این شناسه درخواست قبلاً با اطلاعات دیگری ثبت شده است.")
        return existing.name, None, False, key, digest, None
    # An existing national ID anywhere is a review signal only; the database
    # retains its old uniqueness rule. Do not expose the owner's office.
    if national_id:
        conflicts = frappe.db.get_value(PARTY, {"national_id": national_id}, "name", for_update=True)
        if conflicts:
            return None, organization, True, key, digest, national_id
    if not organization:
        return None, None, True, key, digest, None
    offices = tuple(office for office in structure[1] if organization_for(office, *structure) == organization)
    # Names are a review signal only, not a way to link or to identify the
    # matching person. Include inactive and historical Party records.
    candidates = frappe.db.sql(
        """select name from `tabASOUD Party Profile`
           where company in %(offices)s and party_type = 'Individual'
             and trim(display_name) = %(title)s limit 1 for update""",
        {"offices": offices, "title": title},
    )
    return None, organization, bool(candidates), key, digest, None


def _lock_series(series):
    import frappe

    # Seed with an upsert rather than getseries's read-then-insert on first use.
    frappe.db.multisql({
        "mariadb": "insert into `tabSeries` (name, current) values (%s, 0) on duplicate key update name = name",
        "postgres": 'insert into "tabSeries" (name, current) values (%s, 0) on conflict (name) do nothing',
    }, (series,))


def allocate(organization):
    import frappe

    _lock_series(SERIES)
    identity = frappe.get_doc({
        "doctype": IDENTITY,
        "organization": organization,
        # This required field is also the DocType's technical primary key.
        # Existing names stay intact; new ones are opaque, not display codes.
        "person_code": uuid4().hex,
        "verification_status": "Pending",
    })
    # Internal record of an already authorized individual Party creation.
    identity.flags.asoud_identity_creation = True
    return identity.insert(ignore_permissions=True).name


def _accounting_details(company, names, current=False):
    """Find details for authorized Party rows, including explicitly linked offices."""
    import frappe

    if not company or not names:
        return []
    return frappe.db.sql("""
        select p.name as profile, p.identity_review_required, owner.name as detail_owner,
               owner.company as owner_company, i.organization, d.name, d.detail_code,
               d.disabled, g.disabled as group_disabled
        from `tabASOUD Party Profile` p
        left join `tabASOUD Person Identity` i on i.name = p.person_identity
        join `tabASOUD Party Profile` owner on owner.party_type = 'Individual' and
             (owner.name = p.name or (i.name is not null and owner.person_identity = i.name))
        join `tabASOUD Floating Detail` d on d.linked_document = owner.name and d.linked_doctype = %s
        left join `tabASOUD Detail Group` g on g.name = d.detail_group
        where p.company = %s and p.party_type = 'Individual' and p.name in %s
    """ + (" for update" if current else ""), (PARTY, company, tuple(sorted(names))), as_dict=True)


def profile_codes(company, rows, current=False):
    """Expose the code only, never other offices' Party or detail metadata."""
    return profile_code_state(company, rows, current)[0]


def personnel_number(override, shared):
    return str(override or "").strip() or shared or MISSING_CODE


def profile_code_state(company, rows, current=False):
    names = {row.get("name") for row in rows
             if row.get("company") == company and row.get("name")}
    details = _accounting_details(company, names, current)
    if not details:
        return {}, set()
    structure = _structure() if any(row.owner_company != company for row in details) else None
    grouped = {}
    for row in details:
        grouped.setdefault(row.profile, []).append(row)
    codes = {
        profile: row.detail_code
        for profile, values in grouped.items() if len(values) == 1
        for row in values
        if row.detail_code and not row.identity_review_required and not row.disabled
        and row.group_disabled == 0
        and (row.owner_company == company or (
            row.organization and organization_for(company, *structure) == row.organization
            and organization_for(row.owner_company, *structure) == row.organization
        ))
    }
    return codes, set(grouped) - codes.keys()


def profile_identities(company, rows, current=False):
    """Return internal identity and verification state; never use it as display code."""
    import frappe

    links = {row.get("name"): row.get("person_identity") for row in rows
             if row.get("company") == company and row.get("person_identity")}
    if not links or not (organization := organization_for(company, *_structure())):
        return {}
    codes = {name: (code, status) for name, code, status in frappe.db.get_values(
        IDENTITY, {"name": ["in", list(links.values())], "organization": organization},
        ["name", "person_code", "verification_status"],
        for_update=current,
    )}
    return {party: codes[link] for party, link in links.items() if codes.get(link)}


def prepare_new_profile(profile, prepared):
    """Apply the authorized common registration decision before inserting a Party."""
    _, organization, review, key, digest, candidate = prepared
    profile.flags.asoud_identity_creation = {
        "identity_request_key": key, "identity_request_hash": digest, "identity_review_required": int(review),
        "identity_review_national_id": candidate,
    }
    profile.identity_review_required = int(review)
    if candidate:
        profile.national_id = None
    if organization and not review:
        profile.flags.asoud_identity_creation["person_identity"] = allocate(organization)


def _first_office_marker(actor):
    return fingerprint(["first-office-admin-pending", actor])


def stage_first_office_admin(profile, actor, request_id):
    """Reserve this new registration until the first office actually exists."""
    import frappe

    try:
        key = request_key(actor, request_id)
    except ValueError:
        frappe.throw("شناسه درخواست ثبت شخص معتبر نیست.")
    _lock_series(SERIES)
    if frappe.db.get_value(PARTY, {"identity_request_key": key}, "name", for_update=True):
        frappe.throw("این شناسه درخواست قبلاً ثبت شده است.")
    candidate = profile.national_id if profile.national_id and frappe.db.get_value(
        PARTY, {"national_id": profile.national_id}, "name", for_update=True,
    ) else None
    prepare_new_profile(profile, (None, None, True, key, _first_office_marker(actor), candidate))
    # Frappe fills Link fields from global defaults at insert time. An
    # unfinished bootstrap has no office, regardless of that preference.
    profile.flags.asoud_identity_creation["company"] = None


def assign_staged_first_office_admin(company, actor, *, allow_legacy=False):
    """Bind the same onboarding Party, never by name or by current office."""
    import frappe

    from asoud_erp.services.onboarding import own_admin_person
    from asoud_erp.services.request_access import require_company

    require_company(company)
    structure = _structure()
    organization = organization_for(company, *structure)
    frappe.db.get_value("Company", organization or company, "name", for_update=True)
    _lock_series(SERIES)
    existing = own_admin_person(actor)
    if not existing:
        return
    profile = frappe.get_doc(PARTY, existing.name, for_update=True)
    if (profile.user != actor or profile.person_identity or profile.disabled or not profile.display_name
            or profile.company not in (None, "", company)):
        return
    staged = (not profile.company and not profile.employee and profile.identity_request_key
              and profile.identity_request_hash == _first_office_marker(actor))
    legacy = (allow_legacy and not profile.identity_request_key and not profile.identity_request_hash
              and frappe.db.get_single_value("ASOUD Settings", "first_office_company") == company
              and frappe.db.get_single_value("ASOUD Settings", "first_office_created_by") == actor
              and frappe.db.exists("ASOUD Company Setup", {"name": company, "office_saved": 1, "office_admin": actor}))
    if not staged and not legacy:
        return
    if profile.employee and not frappe.db.exists(
        "Employee", {"name": profile.employee, "company": company, "user_id": actor}
    ):
        return
    offices = [office for office in structure[1] if organization_for(office, *structure) == organization]
    same_name = organization and frappe.db.get_value(
        PARTY, {"name": ["!=", profile.name], "company": ["in", offices],
                "party_type": "Individual", "display_name": profile.display_name},
        "name", for_update=True,
    )
    national_id_match = profile.national_id and frappe.db.get_value(
        PARTY, {"name": ["!=", profile.name], "national_id": profile.national_id}, "name", for_update=True,
    )
    needs_review = bool(not organization or same_name or profile.identity_review_national_id or national_id_match)
    if profile.company:
        # A previously bound first-office owner can receive a Pending code
        # only when the same duplicate checks pass. Conflicts stay in review.
        if not needs_review and not profile.identity_review_required:
            profile.flags.asoud_identity_review = allocate(organization)
            profile.save(ignore_permissions=True)
            allocate_initial_admin_detail(profile)
        return
    profile.company = company
    profile.flags.asoud_first_office_binding = {
        "identity_review_required": int(needs_review),
        "person_identity": None if needs_review else allocate(organization),
    }
    profile.save(ignore_permissions=True)
    if not needs_review:
        allocate_initial_admin_detail(profile)


def allocate_initial_admin_detail(profile):
    """Same initial detail rule without fabricating an Employee or employment."""
    import frappe

    from asoud_erp.api.v1.party import _sync_floating_details

    if not profile.company or not profile.person_identity or profile.disabled or profile.identity_review_required:
        return
    identity_office = frappe.db.get_value(IDENTITY, profile.person_identity, "organization")
    if not identity_office or identity_office != organization_for(profile.company, *_structure()):
        return
    _sync_floating_details(profile.name, profile.display_name, ["Employee"], primary_role="Employee",
                           new_person=True, internal_registration=True)


def _legacy_personnel(row):
    if row.get("identity_request_key") or row.get("party_type") != "Individual":
        return False
    try:
        roles = json.loads(row.get("roles_text") or "[]")
    except (ValueError, TypeError):
        return False
    from asoud_erp.services.onboarding import is_admin_person

    return (isinstance(roles, list) and "Employee" in roles) or is_admin_person(row)


def eligible_review(company, rows, identities):
    import frappe

    if (frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles()) or not company:
        return set()
    if not organization_for(company, *_structure()):
        return set()
    return {row.get("name") for row in rows
            if not row.get("disabled")
            and row.get("party_type") == "Individual"
            and ((row.get("identity_request_key")
                  and (row.get("identity_review_required")
                       or identities.get(row.get("name"), (None, None))[1] == "Pending"))
                 or (_legacy_personnel(row) and not row.get("person_identity")))
            and frappe.has_permission(PARTY, "write", doc=row.get("name"))}


def employee_codes(company, employees):
    """Call with authorized same-office Employee IDs; reject ambiguous mappings."""
    import frappe

    from asoud_erp.services.personnel_directory import profile_choice
    from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

    if not company or not employees or not frappe.get_meta(PARTY).has_field("person_identity"):
        return {}
    employee_fields = ["name"]
    if frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK):
        employee_fields.append(EMPLOYEE_PROFILE_LINK)
    employees = frappe.get_all("Employee", filters={"company": company, "name": ["in", list(employees)]},
                               fields=employee_fields)
    if not employees:
        return {}
    rows = frappe.get_all(
        PARTY, filters={"company": company, "employee": ["in", [row.name for row in employees]],
                        "party_type": "Individual"},
        fields=["name", "company", "employee", "person_identity"],
    )
    by_employee = {}
    for row in rows:
        by_employee.setdefault(row.employee, []).append(row)
    links = {row.get(EMPLOYEE_PROFILE_LINK) for row in employees} - {None, ""}
    valid_links = set(frappe.get_all(PARTY, filters={"company": company, "party_type": "Individual",
                                                      "name": ["in", sorted(links)]}, pluck="name")) if links else set()
    profiles = {}
    for row in employees:
        matches = [match.name for match in by_employee.get(row.name, [])]
        direct = row.get(EMPLOYEE_PROFILE_LINK)
        profiles[row.name] = profile_choice(matches, direct, direct if direct in valid_links else None)[0]
    codes = profile_codes(company, [{"name": profile, "company": company} for profile in profiles.values()])
    return {employee: codes[profile] for employee, profile in profiles.items() if profile in codes}


def employee_code(company, employee):
    return employee_codes(company, [employee]).get(employee) if employee else None


def employees_matching_code(company, query):
    """Only candidate IDs; the caller must still apply its Employee filters."""
    from asoud_erp.services.party_validation import normalize_numeric

    term = (normalize_numeric(query) or "").upper()
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,34}", term):
        return []
    return [employee for employee in accounting_code_candidates(company, term).values() if employee]


def accounting_code_candidates(company, term):
    """Scoped candidate Party IDs; validate the primary code before returning."""
    import frappe

    from asoud_erp.services.party_validation import normalize_numeric

    term = (normalize_numeric(term) or "").upper()
    if not company or not re.fullmatch(r"[a-zA-Z0-9-]{1,34}", term):
        return {}
    rows = frappe.db.sql("""
        select distinct p.name, p.company, p.employee
        from `tabASOUD Party Profile` p
        join `tabASOUD Party Profile` owner on owner.name = p.name or
             (coalesce(p.person_identity, '') <> '' and owner.person_identity = p.person_identity)
        join `tabASOUD Floating Detail` d on d.linked_document = owner.name and d.linked_doctype = %s
        where p.company = %s and p.disabled = 0 and d.disabled = 0 and d.detail_code like %s
    """, (PARTY, company, term + "%"), as_dict=True)
    valid = profile_codes(company, rows)
    return {row.name: row.employee for row in rows if (valid.get(row.name) or "").startswith(term)}


def review_options(company, profile):
    import frappe

    from asoud_erp.services.party_validation import is_valid_iranian_national_code, normalize_numeric
    from asoud_erp.services.request_access import company_access

    if not frappe.db.exists(PARTY, {"name": profile, "company": company}):
        frappe.throw("پرونده در این دفتر قابل بررسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc(PARTY, profile)
    doc.check_permission("write")
    row = doc.as_dict()
    if not eligible_review(company, [row], profile_identities(company, [row])):
        return {"can_confirm": False, "sources": []}
    national_id = normalize_numeric(doc.national_id or doc.get("identity_review_national_id"))
    if not national_id or not is_valid_iranian_national_code(national_id):
        return {"can_confirm": False, "sources": []}
    sources = []
    structure = _structure()
    organization = organization_for(company, *structure)
    if not doc.person_identity:
        others = frappe.get_all(
            PARTY, filters={"national_id": national_id, "party_type": "Individual", "disabled": 0},
            fields=["name", "display_name", "company", "person_identity"],
        )
        for other in others:
            if (other.company and other.company != company and other.person_identity
                    and organization_for(other.company, *structure) == organization
                    and company_access(other.company) and frappe.has_permission(PARTY, "read", doc=other.name)
                    and profile_identities(other.company, [other]).get(other.name, (None, None))[1] == "Verified"
                    and not frappe.db.exists(PARTY, {"company": company, "person_identity": other.person_identity})):
                sources.append({"profile": other.name, "name": other.display_name, "office": other.company})
    return {"can_confirm": bool(doc.national_id), "sources": sources}


def review_identity(profile, source_profile=None):
    """Explicit confirmation of an authorized, individual personnel identity."""
    import frappe

    from asoud_erp.services.party_validation import is_valid_iranian_national_code, normalize_numeric
    from asoud_erp.services.request_access import require_company

    def reject():
        frappe.throw("هویت برای این اقدام قابل تأیید نیست؛ دفتر، پرونده و کد ملی را بررسی کنید.")

    ids = sorted({profile, source_profile} - {None})
    authorized = {}
    structure = _structure()
    for key in ids:
        company = frappe.db.get_value(PARTY, key, "company")
        if not company:
            reject()
        require_company(company)
        document = frappe.get_doc(PARTY, key)
        document.check_permission("write" if key == profile else "read")
        scope = organization_for(company, *structure)
        if not scope:
            reject()
        authorized[key] = (company, scope)
    if source_profile == profile or len({scope for _, scope in authorized.values()}) != 1:
        reject()
    organization = authorized[profile][1]
    frappe.db.get_value("Company", organization, "name", for_update=True)
    _lock_series(SERIES)
    documents = {key: frappe.get_doc(PARTY, key, for_update=True) for key in ids}
    for key, document in documents.items():
        if (document.company != authorized[key][0] or document.party_type != "Individual"
                or document.disabled or not (document.get("identity_request_key")
                                             or _legacy_personnel(document.as_dict()))):
            reject()
    target = documents[profile]
    if (target.employee and not frappe.db.exists(
            "Employee", {"name": target.employee, "company": target.company})):
        reject()
    national_id = normalize_numeric(target.national_id or target.get("identity_review_national_id"))
    if source_profile and target.person_identity and target.person_identity == documents[source_profile].person_identity:
        national_id = national_id or normalize_numeric(documents[source_profile].national_id)
    if not national_id or not is_valid_iranian_national_code(national_id):
        reject()
    if source_profile:
        source = documents[source_profile]
        if (source.company == target.company or normalize_numeric(source.national_id) != national_id
                or not source.person_identity or target.person_identity not in (None, "", source.person_identity)
                or (not target.person_identity and not target.identity_review_required)):
            reject()
        identity = frappe.get_doc(IDENTITY, source.person_identity, for_update=True)
        if identity.organization != organization or identity.verification_status != "Verified":
            reject()
        if target.person_identity != identity.name:
            from asoud_erp.services.person_policy import assert_shared_code_available
            from asoud_erp.services.personnel_employee import employment_identity

            employment_identity(source, employment_identity(target, {}))
            assert_shared_code_available(target, profile_codes(source.company, [source.as_dict()], current=True).get(source.name))
            if frappe.db.get_value(
                PARTY, {"company": target.company, "person_identity": identity.name}, "name", for_update=True,
            ):
                reject()
            target.flags.asoud_identity_review = identity.name
            target.save()
    else:
        link = target.person_identity
        if not link:
            if (not (target.identity_review_required or _legacy_personnel(target.as_dict()))
                    or normalize_numeric(target.national_id) != national_id):
                reject()
            # A reviewer may clear a name-only false match after the target has
            # its own confirmed national ID, without guessing another person.
            if frappe.db.get_value(
                PARTY, {"national_id": national_id, "name": ["!=", target.name]}, "name", for_update=True,
            ):
                reject()
            link = allocate(organization)
            target.flags.asoud_identity_review = link
            target.save()
        identity = frappe.get_doc(IDENTITY, link, for_update=True)
        if identity.organization != organization:
            reject()
        conflicts = frappe.db.sql(
            """select p.name from `tabASOUD Party Profile` p
               join `tabASOUD Person Identity` i on i.name = p.person_identity
               where p.national_id = %s and i.organization = %s and i.name != %s
                 and i.verification_status = 'Verified' limit 1 for update""",
            (national_id, organization, identity.name),
        )
        if conflicts:
            reject()
        if identity.verification_status != "Verified":
            identity.verification_status = "Verified"
            identity.flags.asoud_identity_verification = True
            identity.save(ignore_permissions=True)
    return {"shared_person_code": profile_codes(target.company, [target.as_dict()], current=True).get(target.name),
            "verification_status": identity.verification_status}
