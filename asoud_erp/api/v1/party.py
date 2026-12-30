import json

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import bank_validation as bank_rules
from asoud_erp.services import business_permissions as business
from asoud_erp.services import party_directory, person_identity
from asoud_erp.services.detail_code_service import next_detail_code
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.geo import iran_geo
from asoud_erp.services.party_validation import (
    financial_amount,
    is_valid_iranian_legal_id,
    is_valid_iranian_mobile,
    is_valid_iranian_national_code,
    normalize_numeric,
    normalize_optional,
)
from asoud_erp.services.personnel_contract import (
    EMPLOYMENT_TYPE_LABELS,
    canonical_mobile,
    clean_operational_roles,
    coordinates,
    operational_roles,
    require_employee_values,
    validate_profile_update,
)
from asoud_erp.services.personnel_employee import (
    NO_POSITIONS,
    ignored_employment_fields,
    link_employee,
    profile_revision,
    ready_for_employee,
    shared_values,
    sync_person_title,
    update_from_general_form,
)

# services.hr_onboarding creates its Employee through ``party._ensure_employee``.
from asoud_erp.services.personnel_employee import ensure_employee as _ensure_employee  # noqa: F401
from asoud_erp.services.request_access import require_company

ALLOWED_ROLES = {"Customer", "Supplier", "Employee", "Shareholder", "Other"}
PARTY_ROLES_WITH_DEFAULT_GROUP = ("Customer", "Supplier", "Employee")


def _default_group_for_role(role: str) -> str | None:
    return frappe.db.get_value(
        "ASOUD Detail Group", {"party_role": role, "disabled": 0}, "name"
    )


def _parse_detail_groups(detail_groups: str | list[str] | None) -> list[str]:
    if not detail_groups:
        return []
    values = json.loads(detail_groups) if isinstance(detail_groups, str) else detail_groups
    normalized = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
    for group in normalized:
        if not frappe.db.exists("ASOUD Detail Group", group):
            frappe.throw(_("Detail group does not exist"))
        if int(frappe.db.get_value("ASOUD Detail Group", group, "disabled") or 0):
            frappe.throw(_("Disabled detail group cannot be selected"))
    return normalized


def _parse_roles(roles: str | list[str]) -> list[str]:
    values = json.loads(roles) if isinstance(roles, str) else roles
    if not isinstance(values, list):
        frappe.throw("حداقل یک نوع ارتباط معتبر انتخاب کنید.")
    normalized = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
    invalid = set(normalized) - ALLOWED_ROLES
    if invalid or not normalized:
        frappe.throw(_("Select at least one valid party role"))
    return normalized


def _native_tax_match(doctype, national_id, company):
    if not national_id:
        return None
    matches = frappe.get_all(doctype, filters={"tax_id": national_id}, pluck="name", limit_page_length=2)
    if len(matches) > 1:
        frappe.throw("شناسه در بیش از یک طرف‌حساب ثبت شده است؛ ارتباط نیازمند بررسی مسئول مجاز است.")
    if not matches:
        return None
    target = frappe.get_doc(doctype, matches[0])
    target.check_permission("write")
    field = "customer" if doctype == "Customer" else "supplier"
    linked = frappe.get_all("ASOUD Party Profile", filters={field: target.name},
        fields=["name", "company"], limit_page_length=0)
    for profile in linked:
        if not profile.company:
            frappe.throw("ارتباط قبلی طرف‌حساب فاقد دفتر مشخص است و نیاز به بررسی دارد.")
        require_company(profile.company)
        frappe.get_doc("ASOUD Party Profile", profile.name).check_permission("write")
    require_company(company)
    return target.name


def _ensure_customer(title: str, party_type: str, national_id: str | None, company: str) -> str:
    existing = _native_tax_match("Customer", national_id, company)
    if existing:
        frappe.get_doc("Customer", existing).check_permission("write")
        return str(existing)
    doc = frappe.get_doc(
        {
            "doctype": "Customer",
            "customer_name": title,
            "customer_type": "Individual" if party_type == "Individual" else "Company",
            "customer_group": frappe.db.get_single_value("Selling Settings", "customer_group"),
            "territory": frappe.db.get_single_value("Selling Settings", "territory"),
            "tax_id": national_id,
        }
    )
    doc.insert()
    return doc.name


def _ensure_supplier(title: str, party_type: str, national_id: str | None, company: str) -> str:
    existing = _native_tax_match("Supplier", national_id, company)
    if existing:
        frappe.get_doc("Supplier", existing).check_permission("write")
        return str(existing)
    doc = frappe.get_doc(
        {
            "doctype": "Supplier",
            "supplier_name": title,
            "supplier_type": "Individual" if party_type == "Individual" else "Company",
            "supplier_group": frappe.db.get_single_value("Buying Settings", "supplier_group"),
            "tax_id": national_id,
        }
    )
    doc.insert()
    return doc.name


def _sync_floating_details(
    profile_name: str,
    title: str,
    roles: list[str],
    primary_role: str | None = None,
    detail_group: str | None = None,
    detail_groups: list[str] | None = None,
    *,
    allocate_missing: bool = True,
    new_person: bool = False,
    internal_registration: bool = False,
    code_policy=None, manual_code=None,
) -> None:
    profile = frappe.get_doc(person_identity.PARTY, profile_name, for_update=True)
    settings = frappe.get_single("ASOUD Settings")
    digits = int(settings.detail_code_digits or 5)
    requested_groups = list(detail_groups or [])
    if profile.party_type == "Individual":
        if profile.identity_review_required or not profile.company:
            return
        if new_person:
            from asoud_erp.services.person_policy import NUMBER_LOCK

            person_identity._lock_series(NUMBER_LOCK)
        details = person_identity._accounting_details(profile.company, [profile.name], current=True)
        if details:
            if len(details) == 1 and details[0].detail_owner == profile.name:
                # Do not rename the detail owned by a different office.
                detail = frappe.get_doc("ASOUD Floating Detail", details[0].name)
                if detail.title != title and frappe.has_permission("ASOUD Floating Detail", "write", doc=detail):
                    detail.title = title
                    detail.save()
            return
        if not new_person:
            # Historical records without a detail require explicit review; refuse
            # a chosen group instead of ignoring it, a plain save stays silent.
            if not (detail_group or requested_groups):
                return
            if not profile.person_identity or frappe.db.get_value(
                person_identity.IDENTITY, profile.person_identity, "verification_status"
            ) != "Verified":
                frappe.throw("برای تکمیل کد تفصیلی، ابتدا هویت شخص را بررسی و تأیید کنید.")
            from asoud_erp.services.person_policy import NUMBER_LOCK, load

            person_identity._lock_series(NUMBER_LOCK)
            code_policy = load(profile.company, lock=True)
            if code_policy["allocation"] == "manual" and not manual_code:
                frappe.throw("سیاست دفتر تخصیص دستی است؛ کد را از مدیریت کدهای تفصیلی ثبت کنید.")
        if detail_group and requested_groups and requested_groups != [detail_group]:
            frappe.throw("برای شخص فقط یک گروه تفصیلی اولیه انتخاب کنید.")
        if len(requested_groups) > 1:
            frappe.throw("برای شخص فقط یک گروه تفصیلی اولیه انتخاب کنید.")
        role = primary_role or next((role for role in roles if role in PARTY_ROLES_WITH_DEFAULT_GROUP), "Other")
        group = detail_group or (requested_groups[0] if requested_groups else _default_group_for_role(role))
        if not group:
            if manual_code:
                frappe.throw("برای ثبت کد دستی گروه تفصیلی را انتخاب کنید.")
            if role in PARTY_ROLES_WITH_DEFAULT_GROUP and not internal_registration:
                frappe.throw("گروه تفصیلی اولیه برای این نقش در حسابداری تعریف نشده است.")
            return
        group_role = frappe.db.get_value("ASOUD Detail Group", group, "party_role")
        if group_role and group_role != role:
            if not primary_role and group_role in roles:
                role = group_role
            else:
                frappe.throw("گروه تفصیلی اولیه با نقش انتخاب‌شده مطابقت ندارد.")
        from asoud_erp.services.person_policy import shared_code_unavailable

        frappe.get_doc({
            "doctype": "ASOUD Floating Detail",
            "detail_code": next_detail_code(group, digits, policy=code_policy, manual=manual_code,
                                            unavailable=lambda code: shared_code_unavailable(profile, code)),
            "title": title,
            "detail_type": role if role in PARTY_ROLES_WITH_DEFAULT_GROUP else "Other",
            "detail_group": group, "linked_doctype": person_identity.PARTY,
            "linked_document": profile.name,
        }).insert(ignore_permissions=internal_registration)
        return
    group_roles: dict[str, str] = {}
    # An explicit accounting group is authoritative. Role changes must not
    # allocate extra codes in unrelated default groups.
    if not requested_groups:
        for role in PARTY_ROLES_WITH_DEFAULT_GROUP:
            if role not in roles:
                continue
            default_group = _default_group_for_role(role)
            if not default_group:
                continue
            group = detail_group if role == primary_role and detail_group else default_group
            group_roles[group] = role
            if group not in requested_groups:
                requested_groups.append(group)
    for group in requested_groups:
        if not frappe.db.exists("ASOUD Detail Group", group):
            frappe.throw(_("Detail group does not exist"))
        exists = frappe.db.exists(
            "ASOUD Floating Detail",
            {"linked_doctype": "ASOUD Party Profile", "linked_document": profile_name, "detail_group": group},
        )
        if exists:
            detail = frappe.get_doc("ASOUD Floating Detail", exists)
            if detail.title != title:
                detail.check_permission("write")
                detail.title = title
                detail.save()
            continue
        if not allocate_missing:
            continue
        frappe.get_doc(
            {
                "doctype": "ASOUD Floating Detail",
                "detail_code": next_detail_code(group, digits),
                "title": title,
                "detail_type": group_roles.get(group, primary_role or "Other"),
                "detail_group": group,
                "linked_doctype": "ASOUD Party Profile",
                "linked_document": profile_name,
            }
        ).insert()


#: A party's bank details pay suppliers and settle receivables, so they stay with
#: the roles that own the party master. An ``Accounts User`` (cashier) and every
#: personnel role get the profile without them, and the personnel bank data on
#: ``Employee`` is never returned here at all.
BANK_FIELDS = ("bank_name", "iban", "account_number", "card_number", "account_holder")
BANK_ROLES = ("System Manager", "Accounts Manager")


def _may_read_bank_details(company, action="read") -> bool:
    from asoud_erp.services.office_permission_scope import has_grant, managed
    from asoud_erp.services.request_access import company_access

    user = frappe.session.user
    return (bool(set(BANK_ROLES) & set(frappe.get_roles())) and company_access(company, user)
            and frappe.has_permission("Bank Account", action)
            and (not managed(user) or (
                has_grant(user, company, "ASOUD Party Profile", action)
                and has_grant(user, company, "Bank Account", action))))


#: The personnel master: the roles `personnel.update_personnel` accepts.
PERSONNEL_ROLES = ("System Manager", "HR Manager")

def _require_personnel_master() -> None:
    if not set(PERSONNEL_ROLES).intersection(frappe.get_roles()):
        frappe.throw(_("Personnel records can only be edited by an HR manager"), frappe.PermissionError)


def _registration_options(company):
    # Reuse the common field sources without granting party lists or financial data.
    personnel = (business.allowed(company, 'hr.personnel.create')
                 or business.allowed(company, 'hr.personnel.edit'))
    if not personnel:
        business.require(company, 'party.read', business.ACCOUNTS + ('HR Manager',))
    return personnel


@frappe.whitelist()
def get_form_options(company):
    personnel = _registration_options(company)
    require_company(company)
    from asoud_erp.services.person_policy import load

    result = dict(can_edit_financial=_may_read_bank_details(company, "write"), warnings=[], coding_policy=load(company),
                  personnel_registration=True, personnel_registration_version=2)
    from asoud_erp.services.organization_designations import options as designation_options
    from asoud_erp.services.personnel_employee import assignable_departments, chart_jobs

    may_see_chart = personnel or business.allowed(company, 'organization.read')
    jobs = chart_jobs(company) if may_see_chart else []
    result["chart_jobs"] = jobs
    result["chart_jobs_state"] = "not_permitted" if not may_see_chart else "ok" if jobs else "empty"
    result["chart_jobs_unlinked"] = sum(not row["department"] for row in jobs)
    result["employment_type_labels"] = EMPLOYMENT_TYPE_LABELS
    sources = {"gender": "Gender", "employment_type": "Employment Type",
               "job_title": "Designation", "department": "Department", "bank": "Bank", "country": "Country"}
    for key, doctype in sources.items():
        result[key] = []
        if key == "bank" and not result["can_edit_financial"]:
            continue
        filters = {"name": ["in", assignable_departments(company)]} if key == "department" else {}
        try:
            if key == "job_title":
                designations = designation_options(company)
                result["job_title_labels"] = {row.name: row.designation_name for row in designations[:300]}
                rows = [row.name for row in designations]
            elif key == "department":
                departments = frappe.get_list(doctype, filters=filters, fields=["name", "department_name"],
                                              order_by="department_name", limit_page_length=301)
                result["department_labels"] = {row.name: row.department_name for row in departments[:300]}
                rows = [row.name for row in departments]
            else:
                rows = frappe.get_list(doctype, filters=filters, pluck="name",
                                       order_by="name", limit_page_length=301)
            if len(rows) > 300:
                result["warnings"].append("فهرست " + {"department": "واحدها", "job_title": "سمت‌ها"}.get(key, "گزینه‌ها") +
                                          " طولانی است؛ انتخاب را از صفحه اصلی همان بخش انجام دهید.")
            result[key] = rows[:300]
        except frappe.PermissionError:
            result["warnings"].append("بعضی فهرست‌ها با مجوز حساب شما قابل دریافت نیستند.")
    return success(result)


@frappe.whitelist()
def get_geo_options() -> dict:
    """Iranian provinces and their cities for the address pickers."""
    _registration_options(business.active_office())
    return success(iran_geo())


def _party_page(company, search=None, role=None, start=0, page_length=30,
                status="active", kind=None, review=None, name=None):
    business.require(company, 'party.read')
    require_company(company)
    start, page_length = party_directory.page_bounds(start, page_length)
    if role and role not in ALLOWED_ROLES:
        frappe.throw("نوع ارتباط انتخاب‌شده معتبر نیست.")
    if not party_directory.actions(company)["read"]:
        return {"company": company, "items": [], "total": 0, "next_start": None,
                "allowed_actions": party_directory.actions(company)}
    filters = party_directory.options({"company": company}, status=status, kind=kind, review=review)
    if name:
        filters["name"] = name
    if role == "Employee":
        from asoud_erp.api.v1.personnel import registered_admin_profiles

        admins = registered_admin_profiles(company)
        if admins:
            ordinary = frappe.get_list(
                "ASOUD Party Profile", filters={**filters, "roles_text": ["like", '%"Employee"%']},
                pluck="name", limit_page_length=0,
            )
            # Keep status/review/exact-record predicates for administrator
            # profiles as well; the role union must not replace them.
            candidates = set(frappe.get_list("ASOUD Party Profile", filters=filters,
                pluck="name", limit_page_length=0))
            filters["name"] = ["in", sorted(candidates.intersection([*ordinary, *admins])) or [""]]
        else:
            filters["roles_text"] = ["like", '%"Employee"%']
    elif role:
        filters["roles_text"] = ["like", f'%"{role}"%']
    or_filters = None
    if search:
        or_filters = [[field, "like", f"%{term}%"]
                      for term in party_directory.search_terms(search)
                      for field in ("display_name", "alias_name", "national_id", "foreign_identifier", "mobile", "phone",
                                    "secondary_phone", "registration_number", "economic_code")]
        candidates = (person_identity.accounting_code_candidates(company, search)
                      if frappe.has_permission("ASOUD Floating Detail", "read") else [])
        if candidates:
            or_filters.append(["name", "in", list(candidates)])
    may_read_bank = _may_read_bank_details(company)
    names, total = party_directory.authorized_names(filters, or_filters, start, page_length)
    rows = frappe.get_all(
        "ASOUD Party Profile",
        filters={"name": ["in", names]},
        fields=[
            "name",
            "owner",
            "company",
            "party_type",
            "display_name",
            "national_id",
            "nationality",
            "residence_country",
            "foreign_identifier",
            "mobile",
            "phone",
            "email",
            "website",
            "province",
            "city",
            "address_line",
            "postal_code",
            "birth_date",
            "employee_gender",
            "date_of_joining",
            "father_name",
            "birth_certificate_number",
            "birth_certificate_issue_place",
            "employment_type",
            "job_title",
            "department",
            "description",
            "alias_name",
            "manager_name",
            "registration_number",
            "economic_code",
            "founding_date",
            "secondary_phone",
            "credit_limit",
            "opening_balance",
            "balance_type",
            "region",
            "neighborhood",
            "plaque",
            "unit",
            "latitude",
            "longitude",
            "employee_roles",
            "operational_roles",
            "modified",
            "roles_text",
            "user",
            "customer",
            "supplier",
            "employee",
            "person_identity",
            "identity_review_required",
            "identity_request_key",
            "disabled",
            *(BANK_FIELDS if may_read_bank else ()),
        ],
        order_by="modified desc, name asc",
        limit_page_length=page_length,
    ) if names else []
    from asoud_erp.services.personnel_employee import (
        PROFILE_CACHE_FIELDS,
        chart_assignment,
        profile_revisions,
    )

    employee_names = [row.employee for row in rows if row.employee]
    employee_meta = frappe.get_meta("Employee")
    shared_fields = {**PROFILE_CACHE_FIELDS, "first_name": "first_name", "middle_name": "middle_name", "last_name": "last_name"}
    employees = {row.name: row for row in frappe.get_list("Employee",
        filters={"company": company, "name": ["in", employee_names]},
        fields=["name", *dict.fromkeys(field for field in shared_fields.values() if employee_meta.has_field(field))],
        limit_page_length=0)} if employee_names and frappe.has_permission("Employee", "read") else {}
    chart = json.loads(frappe.db.get_value("ASOUD Organization Chart", {"company": company}, "structure_json") or "[]") if employees else []
    revisions = profile_revisions(rows)
    identities = person_identity.profile_identities(company, rows)
    codes, review_codes = (person_identity.profile_code_state(company, rows)
                          if frappe.has_permission("ASOUD Floating Detail", "read") else ({}, set()))
    can_review = person_identity.eligible_review(company, rows, identities)
    detail_rows = frappe.get_list(
        "ASOUD Floating Detail",
        filters={"linked_doctype": "ASOUD Party Profile", "linked_document": ["in", [row.name for row in rows]],
                 "disabled": 0},
        fields=["name", "detail_code", "detail_group", "detail_type", "linked_doctype", "linked_document"],
        order_by="detail_code asc", limit_page_length=0,
    ) if rows and frappe.has_permission("ASOUD Floating Detail", "read") else []
    groups = sorted({item.detail_group for item in detail_rows if item.detail_group})
    group_titles = {group.name: group.group_name for group in frappe.get_all(
        "ASOUD Detail Group", filters={"name": ["in", groups]}, fields=["name", "group_name"], limit_page_length=0,
    )} if groups else {}
    details_by_party = {}
    for detail in detail_rows:
        profile_id = detail["linked_document"]
        detail["group_title"] = group_titles.get(detail.detail_group)
        details_by_party.setdefault(profile_id, []).append(detail)
    for row in rows:
        row.pop("user", None)
    writable = business.allowed(company, 'party.manage')
    for row in rows:
        permission_doc = frappe.get_doc({"doctype": "ASOUD Party Profile", **row})
        # This is an unchanged DB projection, not a submitted write. Supply
        # its stored snapshot so central write-capability checks stay batched.
        permission_doc._doc_before_save = frappe.get_doc(permission_doc.as_dict())
        row["allowed_actions"] = party_directory.actions(company, permission_doc, writable=writable)
        row.pop("owner", None)
        if not may_read_bank:
            for field in party_directory.FINANCE_FIELDS:
                row.pop(field, None)
        row["profile_revision"] = revisions[row.name]
        row.pop("modified", None)
        row["latitude"], row["longitude"] = coordinates(row.latitude, row.longitude)
        row["operational_roles"] = operational_roles(row.operational_roles, row.employee_roles)
        row["shared_person_code"] = codes.get(row.name)
        row["code_review_required"] = row.name in review_codes
        row["identity_verification_status"] = identities.get(row.name, (None, None))[1]
        row["can_review_identity"] = row.name in can_review
        row["identity_review_required"] = bool(row.identity_review_required)
        row.pop("person_identity", None)
        row.pop("identity_request_key", None)
        employee = employees.get(row.employee)
        if employee:
            row.update({key: str(employee[field]) if employee.get(field) is not None else ""
                        for key, field in shared_fields.items() if field in employee})
            row["first_name"] = " ".join(filter(None, (employee.get("first_name"), employee.get("middle_name"))))
        assignment = chart_assignment(company, row.employee, chart=chart) or {}
        if assignment.get("position_id"):
            row["position_code"] = assignment["position_id"]
            row["position_label"] = assignment["title"]
            row["department"] = assignment.get("department") or row["department"]
        row["roles"] = json.loads(row.pop("roles_text") or "[]")
        if not may_read_bank or row.employee or "Employee" in row["roles"]:
            for field in BANK_FIELDS:
                row.pop(field, None)
        details = details_by_party.get(row.name, [])
        row["floating_details"] = details
        row["detail_groups"] = [value["detail_group"] for value in details]
    return {"company": company, "items": rows, "total": total,
            "next_start": start + len(rows) if start + len(rows) < total else None,
            "allowed_actions": party_directory.actions(company)}


@frappe.whitelist()
def list_parties(company: str, search=None, role=None, start=0, page_length=30,
                 status="active", kind=None, review=None):
    return success(_party_page(company, search, role, start, page_length, status, kind, review)["items"])


@frappe.whitelist()
def get_party_page(company: str, search=None, role=None, start=0, page_length=30,
                   status="active", kind=None, review=None):
    return success(_party_page(company, search, role, start, page_length, status, kind, review))


@frappe.whitelist()
def get_party(company: str, name: str):
    page = _party_page(company, status="all", name=name, page_length=1)
    if not page["items"]:
        frappe.throw("پرونده شخص در محدوده مجاز شما موجود نیست.", frappe.PermissionError)
    return success(page["items"][0])


_UNSENT = object()


@frappe.whitelist(methods=["POST"])
def save_party(
    party_type: str,
    display_name: str,
    roles: str | list[str],
    national_id: str | None = None,
    nationality: str | None = None,
    residence_country: str | None = None,
    foreign_identifier: str | None = None,
    mobile: str | None = _UNSENT,
    email: str | None = _UNSENT,
    name: str | None = None,
    company: str | None = None,
    phone: str | None = None,
    website: str | None = None,
    province: str | None = None,
    city: str | None = None,
    address_line: str | None = _UNSENT,
    postal_code: str | None = None,
    bank_name: str | None = None,
    iban: str | None = None,
    account_number: str | None = None,
    birth_date: str | None = _UNSENT,
    employee_gender: str | None = _UNSENT,
    date_of_joining: str | None = None,
    father_name: str | None = None,
    birth_certificate_number: str | None = None,
    birth_certificate_issue_place: str | None = None,
    employment_type: str | None = None,
    job_title: str | None = None,
    department: str | None = None,
    description: str | None = None,
    primary_role: str | None = None,
    detail_group: str | None = None,
    detail_groups: str | list[str] | None = None,
    secondary_phone: str | None = None,
    alias_name: str | None = None,
    manager_name: str | None = None,
    registration_number: str | None = None,
    economic_code: str | None = None,
    founding_date: str | None = None,
    credit_limit: str | float | None = None,
    opening_balance: str | float | None = None,
    balance_type: str | None = None,
    card_number: str | None = None,
    account_holder: str | None = None,
    region: str | None = None,
    neighborhood: str | None = None,
    plaque: str | None = None,
    unit: str | None = None,
    latitude: str | float | None = None,
    longitude: str | float | None = None,
    employee_roles: str | list[str] | None = None,
    identity_request_id: str | None = None,
    manual_person_code: str | None = None,
    position_code: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    revision: str | None = None,
    operational_roles: str | list[str] | None = None,
) -> dict:
    creation_payload = {key: None if value is _UNSENT else value for key, value in locals().items()
                        if key not in {"identity_request_id", "revision"}
                        and (key not in {"position_code", "first_name", "last_name", "operational_roles", "manual_person_code"}
                             or value is not None)
                        and (key != "position_code" or value)}
    supplied_shared = {key for key, value in (
        ("display_name", display_name), ("mobile", mobile), ("email", email), ("address_line", address_line),
        ("birth_date", birth_date), ("employee_gender", employee_gender),
    ) if value is not _UNSENT}
    mobile, email, address_line, birth_date, employee_gender = (
        None if value is _UNSENT else value for value in (mobile, email, address_line, birth_date, employee_gender)
    )
    if company:
        business.require(company, 'party.manage')
    else:
        require_roles(business.ACCOUNTS)
    if manual_person_code is not None and (party_type != "Individual" or not company
                                           or not isinstance(manual_person_code, str)):
        frappe.throw("کد دستی فقط برای شخص حقیقی در دفتر مشخص مجاز است.")
    if party_type not in {"Individual", "Organization"}:
        frappe.throw(_("Party type must be Individual or Organization"))
    if not isinstance(display_name, str) or len(display_name.strip()) < 3:
        frappe.throw(_("Display name must contain at least 3 characters"))
    selected_roles = _parse_roles(roles)
    ignored_fields = []
    stored_employee = frappe.db.get_value("ASOUD Party Profile", name, "employee") if name else None
    if stored_employee and "Employee" not in selected_roles:
        # Leaving the company is the exit flow's job, not this checkbox.
        selected_roles.append("Employee")
        ignored_fields.append("roles")
    name_parts = None
    if first_name is not None or last_name is not None:
        name_parts = (str(first_name or "").strip(), str(last_name or "").strip())
        if (party_type != "Individual" or "Employee" not in selected_roles or not all(name_parts)
                or any(len(part) > 140 for part in name_parts)
                or " ".join(name_parts) != display_name.strip()):
            frappe.throw(_("نام و نام خانوادگی با نام نمایشی پرسنل مطابقت ندارند."))
    if "Employee" in selected_roles:
        # The Employee branch writes ERPNext HR master data (gender, birth date,
        # date of joining) and mirrors `job_title` onto the designation, so it is
        # the HR path of personnel.update_personnel and not a party field. Refuse
        # before any payload is applied, exactly like update_personnel does.
        _require_personnel_master()
    selected_groups = _parse_detail_groups(detail_groups)
    if primary_role and primary_role not in selected_roles:
        frappe.throw(_("Primary role must be one of the selected roles"))
    # A linked person's position is not assigned here; it is only compared below.
    if position_code and not stored_employee:
        if "Employee" not in selected_roles or not company:
            frappe.throw("برای انتساب سازمانی، دفتر و نقش پرسنلی لازم است.")
        from asoud_erp.api.v1.organization import _access
        _access(company, write=True)
        frappe.db.sql("select name from tabCompany where name=%s for update", company)
        frappe.db.sql("select name from tabEmployee where company=%s order by name for update", company)
    if detail_group and not primary_role:
        frappe.throw(_("Primary role is required when selecting a detail group"))
    national_id = normalize_numeric(national_id)
    mobile = normalize_numeric(mobile)
    email = normalize_optional(email)

    if name:
        doc = frappe.get_doc("ASOUD Party Profile", name)
        # The profile's own company is the tenant it was created in; never let a
        # caller scoped to another company load and move it (F-P1).
        if doc.company:
            require_company(doc.company)
        doc.check_permission("write")
        if doc.employee or "Employee" in json.loads(doc.roles_text or "[]"):
            _require_personnel_master()
            if party_type != 'Individual':
                frappe.throw('پرونده متصل به پرسنل نمی‌تواند به شخص حقوقی تبدیل شود.')
        if doc.employee:
            from asoud_erp.services.personnel_employee import employee_for

            employee_for(doc, lock=True).check_permission("write")
        doc = frappe.get_doc("ASOUD Party Profile", name, for_update=True)
    else:
        doc = frappe.new_doc("ASOUD Party Profile")

    # The company the profile belongs to: the argument, or the one it already has.
    # An omitted argument never moves a profile out of its company.
    target_company = normalize_optional(company) or doc.company
    if not target_company:
        frappe.throw("برای ثبت یا ویرایش شخص، دفتر معتبر را انتخاب کنید.")
    if name and not doc.company:
        frappe.throw("دفتر این پرونده قدیمی مشخص نیست؛ ابتدا تعیین تکلیف دفتر انجام شود.")
    if target_company:
        require_company(target_company)
        if "Employee" in selected_roles or (name and (doc.employee or "Employee" in json.loads(doc.roles_text or "[]"))):
            from asoud_erp.services.office_permission_scope import has_grant, managed
            actor = frappe.session.user
            if actor != "Administrator" and managed(actor) and not has_grant(
                actor, target_company, "ASOUD Party Profile", "write" if name else "create",
            ):
                frappe.throw("برای ثبت یا ویرایش پرونده پرسنلی در این دفتر مجوز ندارید.", frappe.PermissionError)

    if name and doc.company and target_company != doc.company:
        frappe.throw("دفتر پرونده از این فرم قابل تغییر نیست.", frappe.PermissionError)
    previous_title = doc.display_name if name else None
    if name and not revision:
        frappe.throw("نسخه پرونده ارسال نشده است؛ فرم را دوباره باز کنید.", frappe.TimestampMismatchError)
    linked = bool(name and doc.employee)
    if name and revision and revision != profile_revision(doc, lock=True):
        frappe.throw("اطلاعات این شخص پس از باز شدن فرم تغییر کرده است؛ فرم را دوباره باز کنید.",
                     frappe.TimestampMismatchError)
    previous = doc.as_dict()
    for field, value in (("registration_number", registration_number), ("economic_code", economic_code)):
        value = normalize_numeric(value)
        if value and value != normalize_numeric(doc.get(field)) and (
            not isinstance(value, str) or not value.isdecimal() or len(value) > 20
        ):
            frappe.throw("شماره ثبت و کد اقتصادی باید عددی و حداکثر ۲۰ رقم باشند.")
    nationality = normalize_optional(nationality) or doc.get("nationality") or "Iran"
    residence_country = normalize_optional(residence_country) or doc.get("residence_country") or "Iran"
    for country in (nationality, residence_country):
        if not frappe.db.exists("Country", country):
            frappe.throw("کشور انتخاب‌شده معتبر نیست.")
    foreign_identifier = normalize_optional(foreign_identifier) or doc.get("foreign_identifier")
    if foreign_identifier:
        import re

        foreign_identifier = (normalize_numeric(foreign_identifier) or "").upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{1,49}", foreign_identifier):
            frappe.throw("شناسه خارجی باید بین ۲ تا ۵۰ نویسه از حروف لاتین، عدد و جداکننده معتبر باشد.")
    if nationality != "Iran" and national_id:
        frappe.throw("برای هویت خارجی، شناسه خارجی را وارد کنید؛ کد ملی ایران را خالی بگذارید.")
    if linked:
        previous.update(shared_values(doc, combine_given_names=True))
        try:
            require_employee_values({key: value for key, value in (
                ("employee_gender", employee_gender), ("birth_date", birth_date)) if key in supplied_shared})
        except ValueError as exc:
            frappe.throw(str(exc))
        # An omitted value keeps the Employee's; the HR columns are edited in the file only.
        employee_gender = employee_gender or previous.get("employee_gender")
        birth_date = birth_date or previous.get("birth_date")
        ignored_fields = ignored_employment_fields(doc, {
            "department": department, "job_title": job_title, "employment_type": employment_type,
            "date_of_joining": date_of_joining, "position_code": position_code,
        }) + ignored_fields
        date_of_joining = job_title = department = employment_type = position_code = None
    if operational_roles is not None:
        try:
            operational_roles = clean_operational_roles(operational_roles)
        except ValueError as exc:
            frappe.throw(str(exc))
    if party_type in {"Individual", "Organization"}:
        if mobile and mobile != doc.get("mobile") and residence_country == "Iran":
            mobile = canonical_mobile(mobile)
        entered = {"mobile": mobile, "phone": normalize_numeric(phone), "email": email,
                   "secondary_phone": normalize_numeric(secondary_phone), "birth_date": birth_date,
                   "postal_code": normalize_numeric(postal_code),
                   "birth_certificate_number": normalize_numeric(birth_certificate_number),
                   "latitude": normalize_numeric(latitude), "longitude": normalize_numeric(longitude),
                   "residence_country": residence_country}
        if name_parts:
            entered.update(first_name=name_parts[0], last_name=name_parts[1])
        try:
            validate_profile_update(entered, previous)
        except ValueError as exc:
            frappe.throw(str(exc))
        latitude, longitude = entered["latitude"], entered["longitude"]
    identity_unchanged = bool(name and doc.party_type == party_type and
                              normalize_numeric(doc.national_id) == national_id)
    if not identity_unchanged and national_id and party_type == "Individual" and (
        len(national_id) != 10 or not national_id.isdecimal() or not is_valid_iranian_national_code(national_id)
    ):
        frappe.throw(_("Iranian national code is not valid"))
    if not identity_unchanged and national_id and party_type == "Organization" and not is_valid_iranian_legal_id(national_id):
        frappe.throw(_("Iranian legal entity ID must contain 11 valid digits"))
    if party_type == "Organization" and residence_country == "Iran" and mobile and mobile != doc.get("mobile") and not is_valid_iranian_mobile(mobile):
        frappe.throw(_("Iranian mobile number is not valid"))

    prepared = None
    if not name and party_type == "Organization" and identity_request_id:
        existing, receipt = party_directory.prepare_organization(target_company, identity_request_id, creation_payload)
        if existing:
            replay = frappe.get_doc("ASOUD Party Profile", existing, for_update=True)
            replay.check_permission("read")
            return _saved_party_response(replay, selected_groups, replay=True)
        doc.flags.asoud_identity_creation = receipt
    if not name and party_type == "Individual" and identity_request_id is None:
        identity_request_id = person_identity.legacy_registration_key(target_company)
    if not name and party_type == "Individual" and identity_request_id is not None and target_company:
        prepared = person_identity.prepare_creation(
            target_company, identity_request_id, creation_payload, display_name.strip(), national_id,
        )
        existing, _organization, review, _key, _digest, review_national_id = prepared
        if existing:
            replay = frappe.get_doc("ASOUD Party Profile", existing, for_update=True)
            replay.check_permission("read")
            return _saved_party_response(replay, selected_groups, replay=True)
        # Preserve the existing unique national_id index. A candidate ID is
        # review evidence, not a second authoritative national-ID registration.
        if review_national_id:
            national_id = None
        doc.identity_review_required = int(review)
    elif not name and national_id and frappe.db.exists("ASOUD Party Profile", {"national_id": national_id}):
        frappe.throw(_("A party with this national ID already exists"))

    code_policy = None
    if name and manual_person_code is not None and doc.identity_review_required:
        frappe.throw("ابتدا بررسی هویت شخص را تکمیل کنید.")
    if (not name or manual_person_code is not None) and party_type == "Individual" and target_company and not doc.identity_review_required:
        from asoud_erp.services.digits import to_ascii_digits
        from asoud_erp.services.person_policy import load

        code_policy = load(target_company, lock=True)
        if name and person_identity._accounting_details(target_company, [doc.name], current=True):
            frappe.throw("این شخص کد تفصیلی دارد؛ جایگزینی کد از فرم عمومی مجاز نیست.")
        if name and not (detail_group or selected_groups):
            frappe.throw("برای تکمیل کد دستی، گروه تفصیلی را صریحاً انتخاب کنید.")
        if code_policy["allocation"] == "manual":
            if not code_policy["can_assign_manual"]:
                frappe.throw("مجوز تخصیص دستی کد شخص را ندارید.", frappe.PermissionError)
            manual_person_code = to_ascii_digits((manual_person_code or "").strip()).upper()
            if not manual_person_code:
                frappe.throw("کد جامع شخص را وارد کنید.")
        elif manual_person_code is not None:
            frappe.throw("سیاست این شرکت تخصیص خودکار کد است.")

    if normalize_optional(website) != normalize_optional(doc.get("website")):
        from asoud_erp.services.office_validation import website as validate_website

        try:
            website = validate_website(website)
        except ValueError:
            frappe.throw("نشانی وب‌سایت معتبر نیست.")
    if department and department != doc.get("department"):
        actual_company = frappe.db.get_value("Department", department, "company")
        if not actual_company or actual_company != target_company:
            frappe.throw("واحد سازمانی متعلق به این دفتر نیست.", frappe.PermissionError)
    if birth_date:
        try:
            if getdate(birth_date) > getdate(nowdate()):
                frappe.throw("تاریخ تولد نباید در آینده باشد.")
        except (TypeError, ValueError):
            frappe.throw("تاریخ تولد معتبر نیست.")
    if date_of_joining:
        try:
            getdate(date_of_joining)
        except (TypeError, ValueError):
            frappe.throw("تاریخ شروع همکاری معتبر نیست.")
    try:
        old_credit = financial_amount(doc.get("credit_limit"))
        old_opening = financial_amount(doc.get("opening_balance"))
        # Optional API fields omitted by partial edits must not silently reset
        # values already stored on the party profile.
        credit = old_credit if name and credit_limit is None else financial_amount(credit_limit)
        opening = old_opening if name and opening_balance is None else financial_amount(opening_balance)
    except ValueError as exc:
        frappe.throw(str(exc))
    requested_balance_type = (
        (doc.get("balance_type") or "None")
        if name and balance_type is None
        else (normalize_optional(balance_type) or "None")
    )
    if requested_balance_type not in ("None", "Debit", "Credit"):
        frappe.throw("نوع مانده اول دوره معتبر نیست.")
    if opening != old_opening or requested_balance_type != (doc.get("balance_type") or "None"):
        frappe.throw("مانده اول دوره باید با دوره مالی و سند حسابداری ثبت شود؛ از بخش حسابداری اقدام کنید.")
    may_write_bank = _may_read_bank_details(target_company, "write" if name else "create")
    if not may_write_bank and any(value is not None for value in (
        bank_name, account_holder, iban, account_number, card_number,
    )):
        frappe.throw("مجوز ثبت یا تغییر اطلاعات بانکی این شخص را ندارید.", frappe.PermissionError)
    if credit != financial_amount(doc.get("credit_limit")) and not may_write_bank:
        frappe.throw("مجوز تغییر سقف اعتبار را ندارید.", frappe.PermissionError)
    if linked and any(value is not None for value in (bank_name, account_holder, iban, account_number, card_number)):
        frappe.throw("اطلاعات بانکی پرسنل را از بخش بانکی پرونده پرسنلی تغییر دهید.", frappe.PermissionError)
    bank_values = {}
    if may_write_bank and not linked:
        new_bank_name = doc.get("bank_name") if name and bank_name is None else normalize_optional(bank_name)
        from asoud_erp.services.bank_reference import banks

        new_numbers = {}
        selected_bank = banks().get(new_bank_name)
        for field, sent in (("iban", iban), ("account_number", account_number), ("card_number", card_number)):
            # Same rules as the bank form. Only a changed number is rewritten and checked.
            normalize = bank_rules.NORMALIZERS[field]
            clean = normalize(sent)
            if (name and sent is None) or clean == normalize(doc.get(field)):
                new_numbers[field] = doc.get(field)
                continue
            if clean and (error := bank_rules.error_for(field, clean, selected_bank)):
                frappe.throw(error)
            new_numbers[field] = clean or None
        new_account_holder = (
            doc.get("account_holder")
            if name and account_holder is None
            else normalize_optional(account_holder)
        )
        bank_values = {**new_numbers, "bank_name": new_bank_name, "account_holder": new_account_holder}
    title = display_name.strip()
    doc.party_type = party_type
    doc.nationality = nationality
    doc.residence_country = residence_country
    doc.foreign_identifier = foreign_identifier
    doc.company = target_company
    doc.display_name = title
    doc.national_id = national_id
    doc.mobile = mobile
    doc.phone = normalize_numeric(phone)
    doc.email = email
    doc.website = normalize_optional(website)
    doc.province = normalize_optional(province)
    doc.city = normalize_optional(city)
    doc.address_line = normalize_optional(address_line)
    doc.postal_code = normalize_numeric(postal_code)
    doc.birth_date = normalize_optional(birth_date)
    doc.employee_gender = normalize_optional(employee_gender)
    if not linked:
        doc.date_of_joining = normalize_optional(date_of_joining)
    doc.father_name = normalize_optional(father_name)
    doc.birth_certificate_number = normalize_numeric(birth_certificate_number)
    doc.birth_certificate_issue_place = normalize_optional(birth_certificate_issue_place)
    if not linked:
        doc.employment_type = normalize_optional(employment_type)
        doc.job_title = normalize_optional(job_title)
        doc.department = normalize_optional(department)
    doc.description = normalize_optional(description)
    doc.secondary_phone = normalize_numeric(secondary_phone)
    doc.alias_name = normalize_optional(alias_name)
    doc.manager_name = normalize_optional(manager_name)
    doc.registration_number = normalize_numeric(registration_number)
    doc.economic_code = normalize_numeric(economic_code)
    doc.founding_date = normalize_optional(founding_date)
    # Field-level metadata hides this value from raw APIs and automatic Version.
    # The authorized writer below changes it without storing the amount in logs.
    doc.credit_limit = doc.get("credit_limit") or 0
    # Preserve existing opening metadata; this form is not an accounting posting.
    doc.balance_type = requested_balance_type
    doc.region = normalize_optional(region)
    doc.neighborhood = normalize_optional(neighborhood)
    doc.plaque = normalize_optional(plaque)
    doc.unit = normalize_optional(unit)
    doc.latitude = float(latitude) if latitude not in (None, "") else None
    doc.longitude = float(longitude) if longitude not in (None, "") else None
    if operational_roles is not None:
        doc.operational_roles = json.dumps(operational_roles, ensure_ascii=False)
    doc.employee_roles = json.dumps(
        json.loads(employee_roles) if isinstance(employee_roles, str) else (employee_roles or [])
    )
    doc.roles_text = json.dumps(selected_roles)
    if "Customer" in selected_roles and not doc.customer and not doc.get("identity_review_required"):
        doc.customer = _ensure_customer(title, party_type, national_id, target_company)
    if "Supplier" in selected_roles and not doc.supplier and not doc.get("identity_review_required"):
        doc.supplier = _ensure_supplier(title, party_type, national_id, target_company)
    if "Employee" in selected_roles:
        if party_type != "Individual":
            frappe.throw(_("An employee must be an individual party"))
        if not target_company:
            frappe.throw("برای ثبت پرونده پرسنلی، دفتر کار را انتخاب کنید.")
        if doc.employee_gender and not frappe.db.exists("Gender", doc.employee_gender):
            frappe.throw("جنسیت انتخاب‌شده معتبر نیست.")
    if doc.employee:
        update_from_general_form(doc, name_parts, values={key: doc.get(key) for key in supplied_shared})
        title = doc.display_name
    elif ("Employee" in selected_roles and ready_for_employee(doc)
          and not doc.get("identity_review_required")):
        link_employee(doc, name_parts)
        selected_roles = json.loads(doc.roles_text)
    if position_code:
        if not doc.employee:
            frappe.throw("برای انتساب جایگاه، ابتدا اطلاعات ضروری استخدام را تکمیل کنید.")
        _assign_initial_position(doc, position_code, department)
    if prepared:
        person_identity.prepare_new_profile(doc, prepared)
    doc.save() if name else doc.insert()
    if credit != old_credit:
        party_directory.store_credit(doc, credit, "write" if name else "create")
    if bank_values:
        from asoud_erp.services.personnel_bank import store_party_bank_fields

        store_party_bank_fields(doc, bank_values)
    if name:
        sync_person_title(doc.name, previous_title)
    with party_directory.registration_scope(doc, not name):
        _sync_floating_details(
            doc.name,
            title,
            selected_roles,
            code_policy=code_policy, manual_code=manual_person_code,
            primary_role=primary_role,
            detail_group=detail_group,
            detail_groups=selected_groups,
            allocate_missing=not name or bool(detail_group or selected_groups),
            new_person=not name,
        )

    return _saved_party_response(doc, selected_groups, ignored_fields=ignored_fields)


def _assign_initial_position(profile, position_code, department):
    from asoud_erp.api.v1.organization import get_chart, save_chart
    from asoud_erp.services.personnel_employee import resolve_link

    snapshot = get_chart(profile.company)["data"]
    key = f"employee:{profile.employee}"
    target = next((row for row in snapshot["rows"] if row["code"] == position_code), None)
    if not department:
        frappe.throw("برای انتساب جایگاه، واحد سازمانی را انتخاب کنید.")
    unit = resolve_link("department", department, profile.company)
    if not any(row.get("department_id") == unit for row in snapshot["rows"]):
        frappe.throw(NO_POSITIONS)
    if not target:
        frappe.throw("جایگاه انتخاب‌شده در ساختار سازمانی وجود ندارد؛ صفحه را تازه کنید.")
    if target.get("department_id") != unit:
        frappe.throw("جایگاه به واحد انتخاب‌شدهٔ همین دفتر تعلق ندارد.")

    def occupants(row):
        return row.get("occupants") or ([row["employee"]] if row.get("employee") else [])

    assigned = [row for row in snapshot["rows"] if key in occupants(row)]
    if assigned:
        if len(assigned) == 1 and assigned[0]["code"] == position_code:
            return
        frappe.throw("انتساب موجود را از مسیر ثبت تغییرات سازمانی تغییر دهید.")
    target["occupants"] = [*occupants(target), key]
    save_chart({"company": profile.company, "revision": snapshot["revision"], "rows": snapshot["rows"]})


def _saved_party_response(doc, selected_groups, replay=False, ignored_fields=()):
    result = doc.as_dict()
    result["allowed_actions"] = party_directory.actions(doc.company, doc)
    if not _may_read_bank_details(doc.company):
        for field in party_directory.FINANCE_FIELDS:
            result.pop(field, None)
    result["ignored_fields"] = list(ignored_fields)
    result["profile_revision"] = profile_revision(doc)
    result["latitude"], result["longitude"] = coordinates(doc.latitude, doc.longitude)
    result["operational_roles"] = operational_roles(doc.get("operational_roles"), doc.get("employee_roles"))
    if doc.employee:
        names = frappe.db.get_value("Employee", {"name": doc.employee, "company": doc.company},
                                    ["first_name", "middle_name", "last_name"], as_dict=True)
        if names:
            result["first_name"] = " ".join(filter(None, (names.first_name, names.middle_name)))
            result["last_name"] = names.last_name
    identities = person_identity.profile_identities(doc.company, [result], current=replay)
    codes, review_codes = (person_identity.profile_code_state(doc.company, [result], current=replay)
                          if frappe.has_permission("ASOUD Floating Detail", "read") else ({}, set()))
    result["shared_person_code"] = codes.get(doc.name)
    result["code_review_required"] = doc.name in review_codes
    result["identity_verification_status"] = identities.get(doc.name, (None, None))[1]
    result["can_review_identity"] = doc.name in person_identity.eligible_review(doc.company, [result], identities)
    result["identity_review_required"] = bool(result.get("identity_review_required"))
    for field in ("person_identity", "identity_request_key", "identity_request_hash", "identity_review_national_id"):
        result.pop(field, None)
    if not {"System Manager", "HR Manager"}.intersection(frappe.get_roles()):
        from asoud_erp.services.personnel_contract import FINANCIAL_FIELDS

        for field in FINANCIAL_FIELDS:
            result.pop(field, None)
    result["roles"] = json.loads(doc.roles_text or "[]")
    if not _may_read_bank_details(doc.company) or doc.employee or "Employee" in result["roles"]:
        for field in BANK_FIELDS:
            result.pop(field, None)
    result["floating_details"] = frappe.get_list(
        "ASOUD Floating Detail",
        filters={"linked_doctype": person_identity.PARTY, "linked_document": doc.name, "disabled": 0},
        fields=["name", "detail_code", "detail_group", "detail_type", "linked_doctype", "linked_document"],
        order_by="detail_code asc", limit_page_length=0,
    ) if frappe.has_permission("ASOUD Floating Detail", "read") else []
    groups = list({row.detail_group for row in result["floating_details"] if row.detail_group})
    group_titles = dict(frappe.get_all("ASOUD Detail Group", filters={"name": ["in", groups]},
        fields=["name", "group_name"], as_list=True, limit_page_length=0)) if groups else {}
    for row in result["floating_details"]:
        row["group_title"] = group_titles.get(row.detail_group)
    result["detail_groups"] = list(dict.fromkeys(row.detail_group for row in result["floating_details"]))
    allowed = ('name', 'company', 'party_type', 'display_name', 'national_id', 'nationality', 'residence_country', 'foreign_identifier', 'mobile', 'phone', 'email', 'website', 'province', 'city', 'address_line', 'postal_code', 'birth_date', 'employee_gender', 'date_of_joining', 'father_name', 'birth_certificate_number', 'birth_certificate_issue_place', 'employment_type', 'job_title', 'department', 'description', 'alias_name', 'manager_name', 'registration_number', 'economic_code', 'founding_date', 'secondary_phone', 'credit_limit', 'opening_balance', 'balance_type', 'region', 'neighborhood', 'plaque', 'unit', 'latitude', 'longitude', 'employee_roles', 'operational_roles', 'customer', 'supplier', 'employee', 'identity_review_required', 'disabled', 'roles', 'ignored_fields', 'profile_revision', 'first_name', 'last_name', 'shared_person_code', 'code_review_required', 'identity_verification_status', 'can_review_identity', 'floating_details', 'detail_groups', 'allowed_actions', 'bank_name', 'iban', 'account_number', 'card_number', 'account_holder')
    return success({key: value for key, value in result.items() if key in allowed})


def replay_person_registration(values, result):
    """Reauthorize receipt reads without invoking the creation path."""
    company = values.get("company")
    request_id = values.get("identity_request_id")
    name = result.get("name") if isinstance(result, dict) else None
    if not name or not company or not request_id:
        return None
    business.require(company, 'party.manage')
    require_company(company)
    if not frappe.db.exists("ASOUD Party Profile", {
        "name": name, "company": company,
        "identity_request_key": person_identity.request_key(frappe.session.user, request_id),
    }):
        return None
    doc = frappe.get_doc("ASOUD Party Profile", name)
    doc.check_permission("read")
    if "Employee" in json.loads(doc.roles_text or "[]"):
        _require_personnel_master()
    return _saved_party_response(doc, _parse_detail_groups(values.get("detail_groups")))


@frappe.whitelist(methods=["POST"])
def review_person_identity(profile: str, source_profile: str | None = None) -> dict:
    require_roles(("System Manager",))
    if not isinstance(profile, str) or not profile.strip() or (
        source_profile is not None and (not isinstance(source_profile, str) or not source_profile.strip())
    ):
        frappe.throw("پروندهٔ شخص برای بررسی معتبر نیست.")
    return success(person_identity.review_identity(profile.strip(), source_profile and source_profile.strip()))


@frappe.whitelist(methods=["POST"])
def get_identity_review_options(company: str, profile: str) -> dict:
    require_roles(("System Manager",))
    require_company(company)
    return success(person_identity.review_options(company, profile))


@frappe.whitelist(methods=["POST"])
def disable_party(name: str, reason=None, revision=None) -> dict:
    """Logically disable a party profile; linked ERPNext records are preserved."""
    require_roles(("System Manager", "Accounts Manager"))
    if not frappe.db.exists("ASOUD Party Profile", name):
        frappe.throw(_("Party profile does not exist"))
    target = frappe.db.get_value("ASOUD Party Profile", name, "company")
    if target:
        require_company(target)
    from asoud_erp.services.party_related import set_status

    return success(set_status(target, name, 1, reason, revision))


@frappe.whitelist()
def get_party_related(company, name, section, start=0, page_length=30):
    from asoud_erp.services.party_related import list_related

    return success(list_related(company, name, section, start, page_length))


@frappe.whitelist(methods=["POST"])
def save_party_related(company, name, section, values, record=None, revision=None, request_id=None):
    from asoud_erp.services.party_related import save_related

    return success(save_related(company, name, section, values, record, revision, request_id))


@frappe.whitelist(methods=["POST"])
def set_party_status(company, name, disabled, reason, revision):
    from asoud_erp.services.party_related import set_status

    return success(set_status(company, name, disabled, reason, revision))


@frappe.whitelist(methods=["POST"])
def import_party_rows(company, rows, preview=1):
    business.require(company, 'party.manage')
    from asoud_erp.services.party_workbook import import_rows

    return success(import_rows(company, rows, preview))


@frappe.whitelist()
def export_party_page(company, search=None, role=None, start=0, page_length=30,
                      status="all", kind=None, review=None):
    business.require(company, 'party.read')
    from asoud_erp.services.party_workbook import export_page

    return success(export_page(company, search=search, role=role, start=start, page_length=page_length,
                               status=status, kind=kind, review=review))
