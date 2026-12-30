import json

import frappe
from frappe import _
from frappe.utils import getdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import office_validation, security_audit
from asoud_erp.services.delegation import OFFICE_CREATOR_ROLE
from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.erpnext_base_data import ensure_erpnext_base_data
from asoud_erp.services.jalali import jalali_fiscal_period
from asoud_erp.services.person_identity import _structure, organization_for
from asoud_erp.services.request_access import company_access, require_company
from asoud_erp.services.setup_service import (
    ALLOWED_CHART_TEMPLATES,
    ALLOWED_DISPLAY_CURRENCIES,
    ALLOWED_OFFICE_TYPES,
    normalize_enabled_roles,
    unique_abbreviation,
    validate_economic_code,
)


def _require_site_action(company, action):
    from asoud_erp.services.system_admin import is_system_admin
    from asoud_erp.services.business_permissions import require_site

    if is_system_admin():
        require_site(company, action)


def _setup(company: str):
    if not company or not frappe.db.exists("Company", company):
        frappe.throw(_("Company does not exist"))
    require_company(company)
    if not frappe.has_permission("Company", ptype="read", doc=company) and not _office_scoped_manager_or_user(company):
        frappe.throw(_("You do not have access to this company"), frappe.PermissionError)
    if not frappe.db.exists("ASOUD Company Setup", company):
        frappe.throw(_("ASOUD setup does not exist for this company"))
    return frappe.get_doc("ASOUD Company Setup", company)


def _office_scoped_manager(company: str) -> bool:
    """A manager role held only in this office (per-office assignment) already passed ``require_roles``."""
    from asoud_erp.services.office_access import office_roles

    return bool({"System Manager", "Accounts Manager"} & office_roles(frappe.session.user, company))


def _office_scoped_manager_or_user(company: str) -> bool:
    return bool(frappe.db.table_exists("ASOUD Office Role Assignment") and frappe.db.exists(
        "ASOUD Office Role Assignment", {"user": frappe.session.user, "company": company}))


def _serialize_setup(doc) -> dict:
    from asoud_erp.services.person_policy import effective

    roles = json.loads(doc.enabled_roles_json or "[]")
    return {
        "company": doc.company,
        "coding_policy": effective(doc.get("person_code_policy")),
        "office_type": doc.office_type,
        "national_id": doc.national_id or "",
        "economic_code": doc.economic_code or "",
        "owner_full_name": doc.owner_full_name or "",
        "registration_number": doc.registration_number or "",
        "activity_type": doc.activity_type or "Commercial",
        "company_type": doc.company_type or "",
        "parent_office": doc.parent_office or "",
        "phone": doc.phone or "",
        "landline": doc.get('landline') or "",
        "email": doc.email or "",
        "website": doc.website or "",
        "province": doc.province or "Tehran",
        "city": doc.city or "Tehran",
        "address": doc.address or "",
        "postal_code": doc.postal_code or "",
        "description": doc.description or "",
        "modified": str(doc.modified or ""),
        "accounting_basis": "Accrual",
        "display_currency": doc.display_currency or "Rial",
        "fiscal_year_start_month": int(doc.fiscal_year_start_month or 1),
        "fiscal_year_start_day": int(doc.fiscal_year_start_day or 1),
        "fiscal_year": int(doc.fiscal_year or 1405),
        "chart_template": doc.chart_template or "Iran Standard",
        "auto_generate_detail_code": bool(doc.auto_generate_detail_code),
        "enabled_roles": roles,
        "office_saved": bool(doc.office_saved),
        "accounting_saved": bool(doc.accounting_saved),
        "roles_saved": bool(doc.roles_saved),
        "complete": bool(doc.office_saved and doc.accounting_saved),
    }


def _office_card(doc):
    data = _serialize_setup(doc)
    if frappe.has_permission('ASOUD Company Setup', 'read', doc=doc.company):
        return data
    # Office membership grants selection, not access to the owner's identity/contact details.
    return {key: data[key] for key in ('company', 'office_type', 'province', 'city', 'modified',
        'fiscal_year', 'office_saved', 'accounting_saved', 'roles_saved', 'complete')}


@frappe.whitelist()
def list_offices() -> dict:
    """The same authorised offices as login, enriched for the existing office cards."""
    from asoud_erp.api.v1.session import _require_session
    from asoud_erp.services.login_state import accessible_offices, preferred_office
    from asoud_erp.services.system_admin import is_system_admin

    user = _require_session()
    allowed = [row['id'] for row in accessible_offices(user, is_system_admin(user))]
    rows = frappe.get_all('ASOUD Company Setup', filters={'company': ['in', allowed or ['']]},
                          fields=['*'], order_by='modified desc', limit_page_length=0)
    selected = preferred_office(user, allowed) or (allowed[0] if len(allowed) == 1 else None)
    from asoud_erp.services.office_structure import metadata_for
    from asoud_erp.services.person_policy import effective

    metadata = metadata_for(allowed)

    writable = set()
    if "System Manager" in frappe.get_roles() and frappe.has_permission("ASOUD Company Setup", "write"):
        writable = set(frappe.get_list("ASOUD Company Setup", filters={"company": ["in", allowed or [""]]},
                                       pluck="company", limit_page_length=0))
    for row in rows:
        metadata[row.company]["coding_policy"] = effective(
            row.get("person_code_policy"), editable=row.company in writable)
    return success({'offices': [{**_office_card(row), **metadata[row.company]} for row in rows],
                    'selected_office': selected})


@frappe.whitelist(methods=["POST"])
def save_person_code_policy(company: str, revision: str, policy) -> dict:
    require_roles(("System Manager",))
    _require_site_action(company, "setup.structure")
    if not isinstance(company, str) or not company.strip():
        frappe.throw("شرکت معتبر را انتخاب کنید.")
    require_company(company)
    from asoud_erp.services.person_policy import save

    return success(save(company, revision, policy))


@frappe.whitelist(methods=["POST"])
def create_branch(company: str, branch: str, name: str | None = None, workshop_code: str | None = None,
                  insurance_branch_code: str | None = None) -> dict:
    require_roles(("System Manager",))
    _require_site_action(company, "setup.structure")
    if not isinstance(company, str) or not company.strip():
        frappe.throw("شرکت معتبر را انتخاب کنید.")
    require_company(company)
    if not name and not frappe.has_permission("Branch", "create"):
        frappe.throw("مجوز ایجاد شعبه ندارید.", frappe.PermissionError)
    from asoud_erp.services.office_structure import create_native_branch

    return success(create_native_branch(company, branch, name=name, workplace={
        "workshop_code": workshop_code, "insurance_branch_code": insurance_branch_code,
    }))


@frappe.whitelist()
def get_office_organization_options() -> dict:
    require_roles(("System Manager", OFFICE_CREATOR_ROLE))
    tree, offices = _structure()
    return success([{"id": company, "label": company} for company in sorted(offices)
                    if tree.get(company, (None, False))[1] and organization_for(company, tree, offices)
                    and company_access(company) and frappe.has_permission("Company", "write", doc=company)])


@frappe.whitelist()
def get_setup_status(company: str | None = None) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User", "HR Manager"))
    selected = company
    if not selected:
        from asoud_erp.services.login_state import accessible_offices, preferred_office
        from asoud_erp.services.system_admin import is_system_admin

        user = frappe.session.user
        allowed = [row['id'] for row in accessible_offices(user, is_system_admin(user))]
        # Keep the existing native fallback for the not-yet-saved setup flow.
        selected = preferred_office(user, allowed) or frappe.defaults.get_user_default('company', user=user)
    if not selected:
        candidates = frappe.get_all(
            "ASOUD Company Setup", pluck="company", order_by="roles_saved desc, modified desc"
        )
        selected = next(
            (value for value in candidates if frappe.has_permission("Company", ptype="read", doc=value)),
            None,
        )
    if not selected:
        return success({"company": None, "office_saved": False, "accounting_saved": False, "roles_saved": False, "complete": False})
    require_company(str(selected))
    return success(_serialize_setup(_setup(str(selected))))


@frappe.whitelist(methods=["POST"])
def set_default_office(company: str) -> dict:
    """Select the active company for the current user."""
    from asoud_erp.api.v1.session import select_office

    select_office(str(company or '').strip())
    doc = frappe.get_doc('ASOUD Company Setup', company)
    return success(_office_card(doc))


@frappe.whitelist(methods=["POST"])
def save_office(
    office_type: str,
    company_name: str,
    national_id: str | None = None,
    economic_code: str | None = None,
    auto_generate_detail_code: int | bool = 1,
    company: str | None = None,
    owner_full_name: str | None = None,
    registration_number: str | None = None,
    activity_type: str | None = None,
    company_type: str | None = None,
    parent_office: str | None = None,
    phone: str | None = None,
    landline: str | None = None,
    email: str | None = None,
    website: str | None = None,
    province: str | None = None,
    city: str | None = None,
    address: str | None = None,
    postal_code: str | None = None,
    fiscal_year: str | None = None,
    chart_template: str | None = None,
    description: str | None = None,
    parent_company: str | None = None,
    is_group: bool | None = None,
    workshop_code: str | None = None,
    insurance_branch_code: str | None = None,
    new_branches: list | str | None = None,
) -> dict:
    # «ایجاد دفتر» is an independent permission: System Manager or the dedicated
    # ``ASOUD Office Creator`` role may create; editing an existing office stays with the managers
    # and does not follow from the right to create. Creating never elevates the creator.
    creator_only = False
    if company:
        require_roles(("System Manager", "Accounts Manager"), company=company)
        require_company(company)
        if not frappe.has_permission("Company", ptype="write", doc=company):
            if not _office_scoped_manager(company):
                frappe.throw(_("You cannot edit this company"), frappe.PermissionError)
            creator_only = True  # authorised by the per-office manager role, not by a global DocPerm
    else:
        try:
            require_roles(("System Manager", OFFICE_CREATOR_ROLE))
        except frappe.PermissionError:
            security_audit.record("office.create", result="denied", details={"reason": "no_create_permission"},
                                  commit=True)
            frappe.throw(_("You do not have the permission to create an office"), frappe.PermissionError)
        creator_only = not frappe.has_permission("Company", ptype="create")
    _require_site_action(company, "setup.structure" if company else "office.create")
    from asoud_erp.services.office_structure import apply_workplace_codes, create_native_branch

    parent_was_supplied = parent_company is not None
    parent_company = (parent_company or "").strip()
    company_doc = frappe.get_doc("Company", company, for_update=True) if company else None
    old_parent = (company_doc.get("parent_company") or "") if company_doc else ""
    old_group = bool(company_doc.get("is_group")) if company_doc else False
    group = old_group if is_group is None else bool(is_group)
    if not parent_was_supplied:
        parent_company = old_parent
    changing_structure = old_parent != parent_company or old_group != group
    if changing_structure and company:
        require_roles(("System Manager",), company=company)
        company_doc.check_permission("write")
        if old_parent:
            require_company(old_parent)
        if frappe.db.exists("Company", {"parent_company": company}):
            frappe.throw("پیش از تغییر ساختار، وضعیت شرکت‌های زیرمجموعه را تعیین کنید.")
        if old_parent != parent_company and frappe.db.exists("ASOUD Party Profile", {"company": company}):
            frappe.throw("تغییر سازمان دفتری که پرونده ثبت‌شده دارد نیازمند انتقال تأییدشده است.")
        if group and frappe.db.exists("Employee", {"company": company}):
            frappe.throw("دفتر دارای پرسنل نمی‌تواند به گروه شرکت‌ها تبدیل شود.")
        from asoud_erp.services.secretariat_scope import branch_has_company

        if group and branch_has_company() and frappe.db.exists("Branch", {"company": company}):
            frappe.throw("دفتر دارای شعبه نمی‌تواند به گروه شرکت‌ها تبدیل شود.")
    if changing_structure and group and parent_company:
        frappe.throw("یک دفتر نمی‌تواند هم‌زمان گروه شرکت‌ها و عضو گروه باشد.")
    if parent_company and parent_company != old_parent:
        if parent_company == company:
            frappe.throw("دفتر نمی‌تواند زیرمجموعهٔ خودش باشد.")
        if not frappe.db.exists("Company", parent_company):
            frappe.throw("سازمان بالادستی معتبر نیست.")
        require_company(parent_company)
        if not frappe.has_permission("Company", "write", doc=parent_company):
            frappe.throw("مجوز ایجاد دفتر زیرمجموعهٔ این سازمان را ندارید.", frappe.PermissionError)
        tree, offices = _structure()
        if not tree.get(parent_company, (None, False))[1] or not organization_for(parent_company, tree, offices):
            frappe.throw("سازمان بالادستی از ساختار ثبت‌شده و معتبر انتخاب نشده است.")
    workplace = {"workshop_code": workshop_code, "insurance_branch_code": insurance_branch_code}
    if any(value is not None for value in workplace.values()):
        require_roles(("System Manager",))
        if company_doc:
            company_doc.check_permission("write")
    if isinstance(new_branches, str):
        new_branches = frappe.parse_json(new_branches)
    if new_branches is not None and (
        not isinstance(new_branches, list) or len(new_branches) > 25
        or any(not isinstance(item, dict) or set(item) - {"id", "label", *workplace}
               or (item.get("id") is not None and (not company or not isinstance(item["id"], str)))
               for item in new_branches)
    ):
        frappe.throw("فهرست شعبه‌های جدید معتبر نیست.")
    if new_branches:
        require_roles(("System Manager",))
        if group or (any(not item.get("id") for item in new_branches)
                     and not frappe.has_permission("Branch", "create")):
            frappe.throw("مجوز ایجاد شعبه برای این دفتر وجود ندارد.", frappe.PermissionError)
        from asoud_erp.services.secretariat_scope import branch_has_company

        if not branch_has_company():
            frappe.throw("ارتباط شعبه با شرکت پیکربندی نشده است.")
        labels = []
        for item in new_branches:
            label = item.get("label")
            if not isinstance(label, str) or not 1 <= len(label.strip()) <= 140:
                frappe.throw("نام شعبه معتبر نیست.")
            if not item.get("id") and frappe.db.exists("Branch", label.strip()):
                frappe.throw("این نام شعبه قابل استفاده نیست.")
            labels.append(label.strip())
        if len(set(labels)) != len(labels):
            frappe.throw("نام شعبه را در یک فرم دوبار وارد نکنید.")
    office_type = str(office_type or "").strip()
    title = str(company_name or "").strip()
    if office_type not in ALLOWED_OFFICE_TYPES:
        frappe.throw(_("Office type must be Personal or Legal"))
    if len(title) < 3:
        frappe.throw(_("Company name must contain at least 3 characters"))
    try:
        normalized_id = office_validation.identity(national_id, legal=office_type == "Legal")
        phone = office_validation.mobile(phone)
        landline = office_validation.landline(landline) if landline is not None else None
        postal_code = office_validation.postal_code(postal_code)
        website = office_validation.website(website)
        normalized_economic_code = validate_economic_code(economic_code)
    except ValueError as exc:
        frappe.throw(_(str(exc)))

    if company:
        company_doc.company_name = title
        if changing_structure:
            company_doc.parent_company = parent_company or None
            company_doc.is_group = int(group)
        apply_workplace_codes(company_doc, workplace)
        company_doc.save(ignore_permissions=creator_only)
    else:
        duplicate = frappe.db.get_value("Company", {"company_name": title}, "name")
        if duplicate:
            if frappe.db.exists("ASOUD Company Setup", duplicate):
                existing = frappe.get_doc("ASOUD Company Setup", duplicate)
                same_identity = (
                    existing.office_type == office_type
                    and (existing.national_id or "") == (normalized_id or "")
                )
                if same_identity:
                    require_company(duplicate)
                    prior = frappe.db.get_value("Company", duplicate, ["parent_company", "is_group"], as_dict=True)
                    if ((parent_was_supplied and (prior.parent_company or "") != parent_company)
                            or (is_group is not None and bool(prior.is_group) != group)):
                        frappe.throw("دفتر موجود به سازمان انتخاب‌شده تعلق ندارد.")
                    from asoud_erp.services.office_structure import metadata_for

                    return success({**_serialize_setup(existing), **metadata_for([duplicate])[duplicate]})
            frappe.throw(_("A company with this name already exists"))
        try:
            abbreviation = unique_abbreviation(title, lambda value: bool(frappe.db.exists("Company", {"abbr": value})))
        except ValueError as exc:
            frappe.throw(_(str(exc)))
        # A site whose ERPNext setup wizard never ran has no base data (Warehouse Type,
        # UOMs, Item Groups); the Company insert below needs it.
        ensure_erpnext_base_data()
        company_doc = frappe.get_doc(
            {
                "doctype": "Company",
                "company_name": title,
                "abbr": abbreviation,
                "default_currency": "IRR",
                "country": "Iran",
                "parent_company": parent_company or None,
                "is_group": int(group),
            }
        )
        # The explicit gate above authorises the creator; Frappe's DocPerm for Company is not
        # what grants it (the creator holds no accounting role).
        # New-company creation was explicitly authorised above. Existing Company
        # User Permissions cannot contain an office that does not exist yet.
        apply_workplace_codes(company_doc, workplace)
        company_doc.insert(ignore_permissions=True)
        from asoud_erp.services.system_admin import is_system_admin

        # Site administrators retain site-wide native scope for future offices.
        actor = frappe.session.user
        if not is_system_admin():
            from frappe.permissions import add_user_permission

            add_user_permission('Company', company_doc.name, actor, ignore_permissions=True)
            frappe.cache.hdel('user_permissions', actor)

    setup_exists = bool(frappe.db.exists("ASOUD Company Setup", company_doc.name))
    setup = (
        frappe.get_doc("ASOUD Company Setup", company_doc.name)
        if setup_exists
        else frappe.new_doc("ASOUD Company Setup")
    )
    setup.company = company_doc.name
    setup.office_type = office_type
    setup.national_id = normalized_id or None
    setup.economic_code = normalized_economic_code
    setup.owner_full_name = str(owner_full_name or "").strip()
    setup.registration_number = normalize_numeric_text(registration_number) or ""
    setup.activity_type = str(activity_type or "Commercial").strip()
    setup.company_type = str(company_type or "").strip()
    if parent_office is not None or not setup_exists:
        legacy_parent = str(parent_office or "").strip()
        setup.parent_office = "" if legacy_parent == "ندارد" else legacy_parent
    setup.phone = normalize_numeric_text(phone) or ""
    if landline is not None:
        setup.landline = landline
    setup.email = str(email or "").strip()
    setup.website = str(website or "").strip()
    setup.province = str(province or "Tehran").strip()
    setup.city = str(city or "Tehran").strip()
    setup.address = str(address or "").strip()
    setup.postal_code = normalize_numeric_text(postal_code) or ""
    setup.fiscal_year = normalize_numeric_text(fiscal_year) or "1405"
    if chart_template:
        setup.chart_template = str(chart_template).strip()
    setup.description = str(description or "").strip()
    setup.auto_generate_detail_code = int(bool(auto_generate_detail_code))
    setup.office_saved = 1
    setup.save(ignore_permissions=creator_only) if setup_exists else setup.insert(ignore_permissions=creator_only)
    for branch in new_branches or []:
        create_native_branch(company_doc.name, branch.get("label"), name=branch.get("id"),
                             workplace={key: branch.get(key) for key in workplace})
    security_audit.record("office.update" if setup_exists else "office.create", target_type="Company",
                          target=company_doc.name, company=company_doc.name,
                          details={"office_type": office_type, "created_by_creator_role": creator_only})
    from asoud_erp.services.office_structure import metadata_for

    data = _serialize_setup(setup)
    data.update(metadata_for([setup.company])[setup.company])
    from asoud_erp.services.person_policy import can_edit, effective

    data["coding_policy"] = effective(setup.get("person_code_policy"), editable=can_edit(setup.company))
    parent = company_doc.get("parent_company")
    if parent and company_access(parent) and frappe.has_permission("Company", "read", doc=parent):
        data["parent_company"] = parent
        data["can_edit_structure"] = ("System Manager" in frappe.get_roles()
                                      and frappe.has_permission("Company", "write", doc=company_doc))
    return success(data)


@frappe.whitelist()
def get_company_settings(company: str) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    from asoud_erp.services.person_policy import can_edit

    data = _serialize_setup(_setup(company))
    data["coding_policy"]["can_edit"] = can_edit(company)
    return success(data)


@frappe.whitelist(methods=["POST"])
def update_company_settings(
    company: str,
    display_currency: str,
    fiscal_year_start_month: int,
    chart_template: str,
    fiscal_year_start_day: int = 1,
    fiscal_year: int = 1405,
    auto_generate_detail_code: int | bool = 1,
) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    _require_site_action(company, "setup.accounting")
    if display_currency not in ALLOWED_DISPLAY_CURRENCIES:
        frappe.throw(_("Display currency must be Rial or Toman"))
    if chart_template not in ALLOWED_CHART_TEMPLATES:
        frappe.throw(_("Chart template is not valid"))
    month = int(normalize_numeric_text(fiscal_year_start_month))
    day = int(normalize_numeric_text(fiscal_year_start_day))
    year = int(normalize_numeric_text(fiscal_year))
    if not 1 <= month <= 12:
        frappe.throw(_("Fiscal year start month must be between 1 and 12"))
    if not 1 <= day <= 31:
        frappe.throw(_("Fiscal year start day must be between 1 and 31"))
    if not 1300 <= year <= 1600:
        frappe.throw(_("Fiscal year must be a valid Solar Hijri year"))
    setup = _setup(company)
    setup.accounting_basis = "Accrual"
    setup.display_currency = display_currency
    setup.fiscal_year_start_month = month
    setup.fiscal_year_start_day = day
    setup.fiscal_year = str(year)
    setup.chart_template = chart_template
    setup.auto_generate_detail_code = int(bool(auto_generate_detail_code))
    setup.accounting_saved = 1
    setup.save()
    security_audit.record("office.settings_change", target_type="Company", target=company, company=company,
                          details={"section": "accounting"})
    return success(_serialize_setup(setup))


@frappe.whitelist()
def list_fiscal_years(company: str) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    _setup(company)
    fiscal_year_names = frappe.get_all(
        "Fiscal Year Company",
        filters={"company": company},
        pluck="parent",
        limit_page_length=0,
    )
    rows = frappe.get_all(
        "Fiscal Year",
        filters={"name": ["in", fiscal_year_names]},
        fields=["name", "year", "year_start_date", "year_end_date", "disabled"],
        order_by="year_start_date desc",
        limit_page_length=0,
    )
    return success(rows)


@frappe.whitelist(methods=["POST"])
def create_fiscal_year(
    company: str,
    fiscal_year: int,
    start_month: int,
    start_day: int,
) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    _require_site_action(company, "setup.accounting")
    _setup(company)
    year = int(normalize_numeric_text(fiscal_year))
    if not 1300 <= year <= 1600:
        frappe.throw(_("Fiscal year must be a valid Solar Hijri year"))
    try:
        start_date, end_date = jalali_fiscal_period(
            year, int(normalize_numeric_text(start_month)), int(normalize_numeric_text(start_day))
        )
    except ValueError as exc:
        frappe.throw(_(str(exc)))
    title = str(year)
    if frappe.db.exists("Fiscal Year", title):
        doc = frappe.get_doc("Fiscal Year", title)
        if getdate(doc.year_start_date) != start_date or getdate(doc.year_end_date) != end_date:
            frappe.throw(_("The existing fiscal year uses a different date range"))
        if not any(row.company == company for row in doc.companies):
            doc.append("companies", {"company": company})
            doc.save()
    else:
        doc = frappe.get_doc(
            {
                "doctype": "Fiscal Year",
                "year": title,
                "year_start_date": start_date,
                "year_end_date": end_date,
                "companies": [{"company": company}],
            }
        )
        doc.insert()
    setup = _setup(company)
    setup.fiscal_year = title
    setup.fiscal_year_start_month = int(start_month)
    setup.fiscal_year_start_day = int(start_day)
    setup.save()
    return success(
        {
            "name": doc.name,
            "year": title,
            "year_start_date": str(start_date),
            "year_end_date": str(end_date),
            "disabled": False,
        }
    )


@frappe.whitelist()
def get_enabled_roles(company: str) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    setup = _setup(company)
    return success({"company": company, "enabled_roles": json.loads(setup.enabled_roles_json or "[]")})


@frappe.whitelist(methods=["POST"])
def update_enabled_roles(company: str, roles: str | list[str]) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    values = json.loads(roles) if isinstance(roles, str) else roles
    try:
        normalized = normalize_enabled_roles(values)
    except ValueError as exc:
        frappe.throw(_(str(exc)))
    setup = _setup(company)
    setup.enabled_roles_json = json.dumps(normalized)
    setup.roles_saved = 1
    setup.save()
    security_audit.record("office.settings_change", target_type="Company", target=company, company=company,
                          details={"section": "enabled_roles", "roles": normalized})
    return success(_serialize_setup(setup))


@frappe.whitelist()
def get_settings() -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    settings = frappe.get_single("ASOUD Settings")
    return success(
        {
            "accounting_basis": "Accrual",
            "display_currency": settings.display_currency,
            "auto_generate_account_code": bool(settings.auto_generate_account_code),
            "group_code_digits": settings.group_code_digits,
            "general_code_digits": settings.general_code_digits,
            "ledger_code_digits": settings.ledger_code_digits,
            "auto_generate_detail_code": bool(settings.auto_generate_detail_code),
            "detail_code_digits": settings.detail_code_digits,
        }
    )


@frappe.whitelist(methods=["POST"])
def update_settings(
    display_currency: str,
    auto_generate_account_code: int | bool = 1,
    group_code_digits: int = 1,
    general_code_digits: int = 2,
    ledger_code_digits: int = 2,
    auto_generate_detail_code: int | bool = 1,
    detail_code_digits: int = 5,
) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    if display_currency not in {"Rial", "Toman"}:
        frappe.throw(_("Display currency must be Rial or Toman"))
    digits = int(normalize_numeric_text(detail_code_digits))
    if not 3 <= digits <= 12:
        frappe.throw(_("Detail code digits must be between 3 and 12"))
    level_digits = [
        int(normalize_numeric_text(group_code_digits)),
        int(normalize_numeric_text(general_code_digits)),
        int(normalize_numeric_text(ledger_code_digits)),
    ]
    if any(value < 1 or value > 4 for value in level_digits):
        frappe.throw(_("Account level code digits must be between 1 and 4"))

    settings = frappe.get_single("ASOUD Settings")
    settings.accounting_basis = "Accrual"
    settings.display_currency = display_currency
    settings.auto_generate_account_code = int(bool(auto_generate_account_code))
    settings.group_code_digits = level_digits[0]
    settings.general_code_digits = level_digits[1]
    settings.ledger_code_digits = level_digits[2]
    settings.auto_generate_detail_code = int(bool(auto_generate_detail_code))
    settings.detail_code_digits = digits
    settings.save()
    return get_settings()


@frappe.whitelist()
def get_account_code_settings(company: str) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    setup = _setup(company)
    return success(
        {
            "company": company,
            "auto_generate_account_code": bool(setup.auto_generate_account_code),
            "group_code_digits": int(setup.group_code_digits or 1),
            "general_code_digits": int(setup.general_code_digits or 2),
            "ledger_code_digits": int(setup.ledger_code_digits or 2),
        }
    )


@frappe.whitelist(methods=["POST"])
def update_account_code_settings(
    company: str,
    auto_generate_account_code: int | bool = 1,
    group_code_digits: int = 1,
    general_code_digits: int = 2,
    ledger_code_digits: int = 2,
) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    _require_site_action(company, "setup.accounting")
    setup = _setup(company)
    values = [
        int(normalize_numeric_text(group_code_digits)),
        int(normalize_numeric_text(general_code_digits)),
        int(normalize_numeric_text(ledger_code_digits)),
    ]
    if any(value < 1 or value > 4 for value in values):
        frappe.throw(_("Account level code digits must be between 1 and 4"))
    setup.auto_generate_account_code = int(bool(auto_generate_account_code))
    setup.group_code_digits, setup.general_code_digits, setup.ledger_code_digits = values
    setup.save()
    return get_account_code_settings(company)
