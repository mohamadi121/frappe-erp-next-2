"""Register ERPNext employments and optionally manage their Frappe login links."""

import secrets
import string

import frappe

from asoud_erp.services import account_recovery, account_state, person_identity, security_audit
from asoud_erp.services import business_permissions as business
from asoud_erp.services.credential_policy import (
    clean_name,
    normalize_email,
    normalize_mobile,
    normalize_national_id,
)
from asoud_erp.services.delegation import DELEGATE_ROLE
from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.system_admin import PROTECTED_USERS, designation_ready, is_system_admin

TEMP_PASSWORD_HOURS = 72


def temporary_password() -> str:
    """14 random characters guaranteed to satisfy the policy."""
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%*-_"]
    chars = [secrets.choice(pool) for pool in pools]
    chars += [secrets.choice("".join(pools)) for _ in range(10)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


PROFILE = "ASOUD Party Profile"
EMPLOYEE_PROFILE = "custom_asoud_party_profile"
ACTIVATION_METHODS = ("invite", "temporary_password")


def find_person(national_id: str | None, user: str | None, company: str):
    """Resolve a linked login in its office; a national ID mismatch is a conflict."""
    if not user:
        return None
    names = frappe.get_all(PROFILE, filters={"user": user, "company": company}, pluck="name", limit_page_length=2)
    if len(names) > 1:
        frappe.throw("این حساب به بیش از یک پروندهٔ شخص متصل است؛ ابتدا پیوندها را بررسی کنید.")
    if not names:
        return None
    stored = frappe.db.get_value(PROFILE, names[0], "national_id", for_update=True)
    if national_id and stored and stored != national_id:
        frappe.throw("اطلاعات هویتی با حساب ورود پروندهٔ موجود سازگار نیست.")
    return names[0]


def _register_gate(company: str) -> None:
    from asoud_erp.services.erp_documents import require_roles
    from asoud_erp.services.request_access import require_company

    require_roles(("System Manager", "HR Manager"), company=company)
    require_company(company)
    if not frappe.db.exists("Company", company):
        frappe.throw("دفتر یافت نشد.")


def search_verified_personnel(company, search):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    business.require(company, "hr.personnel.create")
    user = frappe.session.user
    if managed(user) and not has_grant(user, company, PROFILE, "read"):
        frappe.throw("مجوز جست‌وجوی پروندهٔ شخص در این دفتر وجود ندارد.", frappe.PermissionError)
    if not isinstance(search, str) or not 1 <= len(search.strip()) <= 140:
        frappe.throw("عبارت جست‌وجو معتبر نیست.")
    if not (organization := person_identity.organization_for(company, *person_identity._structure())):
        return []
    search = search.strip()
    pattern = "%" + search.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    candidates = frappe.db.sql("""
        select p.name from `tabASOUD Party Profile` p
        join `tabASOUD Person Identity` i on i.name=p.person_identity
        where p.company=%s and p.party_type='Individual' and coalesce(p.disabled, 0)=0
          and coalesce(p.identity_review_required, 0)=0
          and i.organization=%s and i.verification_status='Verified'
          and (p.display_name like %s escape '!' or p.national_id=%s)
    """, (company, organization, pattern, to_ascii_digits(search)), pluck=True)
    if not candidates:
        return []
    rows = frappe.get_list(PROFILE, filters={"company": company, "name": ["in", candidates]},
        fields=["name", "display_name", "employee", "employee_gender", "birth_date"],
        order_by="display_name asc, name asc", limit_page_length=30)
    employee_names = [row.employee for row in rows if row.employee]
    employees = {row.name: row for row in frappe.get_all(
        "Employee", filters={"name": ["in", employee_names], "company": company},
        fields=["name", "first_name", "last_name", "gender", "date_of_birth"], limit_page_length=0,
    )} if employee_names else {}
    return [{
        "profile_id": row.name, "display_name": row.display_name, "employee_id": employee and employee.name,
        "first_name": employee and employee.first_name, "last_name": employee and employee.last_name,
        "gender": (employee.gender if employee else row.employee_gender) or None,
        "birth_date": str(birth_date) if (birth_date := employee.date_of_birth if employee else row.birth_date) else None,
    } for row in rows for employee in (employees.get(row.employee),)]


def _employment_fields(company, branch, employment_type, personnel_number):
    from asoud_erp.services.person_policy import normalize_number, require_override
    from asoud_erp.services.personnel_employee import resolve_link

    fields = {}
    for key, value in (("branch", branch), ("employment_type", employment_type)):
        if value is not None:
            if not isinstance(value, str) or not value.strip() or len(value) > 140:
                frappe.throw("شعبه یا نوع استخدام معتبر را انتخاب کنید.")
            fields[key] = resolve_link(key, value.strip(), company)
    if personnel_number is not None:
        try:
            fields["employee_number"] = normalize_number(personnel_number)
        except ValueError as exc:
            frappe.throw(str(exc))
        require_override(company, manual=True)
    return fields


def _profile_for_registration(profile_id, company):
    if not frappe.db.exists(PROFILE, {"name": profile_id, "company": company}):
        frappe.throw("پروندهٔ شخص در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    profile = frappe.get_doc(PROFILE, profile_id, for_update=True)
    if profile.company != company:
        frappe.throw("پروندهٔ شخص در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    profile.check_permission("read")
    if profile.party_type != "Individual" or profile.disabled or profile.identity_review_required:
        frappe.throw("برای ثبت همکاری، پروندهٔ معتبر شخص در این دفتر را انتخاب کنید.")
    return profile


def _open_employee(employee, company):
    from asoud_erp.services.form_execution.exit import ended_employees

    if employee.company != company:
        frappe.throw("دفتر پرونده با دفتر پرسنل یکسان نیست.", frappe.PermissionError)
    if employee.status != "Active" or ended_employees(company, [employee.name]):
        frappe.throw("این دورهٔ همکاری پایان یافته یا فعال نیست؛ برای استخدام مجدد دورهٔ جدید ثبت کنید.")


def _receipt_key(actor, request_id, identity_request_id):
    if identity_request_id:
        try:
            return person_identity.request_key(actor, identity_request_id)
        except ValueError:
            frappe.throw("شناسه درخواست ثبت شخص معتبر نیست.")
    if request_id:
        return person_identity.fingerprint(["hr.registration", actor, request_id])
    return None


def register(company, first_name=None, last_name=None, mobile=None, email=None, *, national_id=None, gender=None,
             birth_date=None, date_of_joining=None, job_title=None, department=None, roles=None,
             activation="invite", detail_groups=None, hr_lead=False, request_id=None,
             identity_request_id=None, account_mode=None, profile_id=None, new_employment=False, branch=None,
             employment_type=None, personnel_number=None, manual_person_code=None) -> dict:
    """Create one Employee with optional backward-compatible account provisioning."""
    from asoud_erp.api.v1 import auth, party
    from asoud_erp.services.role_assignment import _lock_definitions
    from asoud_erp.services.role_assignment_service import assign, precheck

    business.require(company, "hr.personnel.create")
    actor = frappe.session.user
    admin = is_system_admin(actor)
    if hr_lead and not admin:
        frappe.throw("تعیین اولین مسئول منابع انسانی فقط توسط مدیر کل سیستم انجام می‌شود.", frappe.PermissionError)
    if activation not in ACTIVATION_METHODS:
        frappe.throw("روش فعال‌سازی معتبر نیست.")
    try:
        first = None if profile_id and first_name is None else clean_name(first_name, "نام")
        last = clean_name(last_name, "نام خانوادگی") if last_name not in (None, "") else None
        mobile_n = normalize_mobile(mobile)
        nid = normalize_national_id(national_id)
        mail = normalize_email(email)
    except ValueError as exc:
        frappe.throw(str(exc), frappe.ValidationError)
    legacy_mode = account_mode is None
    account_mode = account_mode or ("create" if mail or hr_lead else "none")
    if account_mode not in ("none", "create"):
        frappe.throw("روش ثبت حساب کاربری معتبر نیست.")
    with_account = account_mode == "create"
    if with_account or roles or hr_lead:
        _register_gate(company)  # Personal registration alone never delegates user provisioning.
    if with_account and not mail:
        frappe.throw("ایمیل ورود پرسنل الزامی است (نام کاربری حساب).")
    if new_employment and (not profile_id or with_account):
        frappe.throw("برای ثبت دورهٔ جدید پروندهٔ شخص را انتخاب کنید و حساب را جداگانه مدیریت کنید.")
    if not with_account and roles:
        # Check escalation policy before explaining that an account is needed.
        for code in roles:
            precheck(code, company)
        frappe.throw("برای اعطای نقش، ابتدا حساب کاربری را جداگانه ایجاد یا متصل کنید.")

    _lock_definitions()
    title = " ".join(filter(None, (first, last)))
    payload = [title, mobile_n, mail, nid, gender, birth_date, date_of_joining, job_title,
               department, roles, activation, detail_groups, hr_lead]
    if not (legacy_mode and with_account and not profile_id and not new_employment):
        payload += [account_mode, profile_id, new_employment]
    additions = {key: value for key, value in (("branch", branch), ("employment_type", employment_type),
                 ("personnel_number", personnel_number), ("manual_person_code", manual_person_code)) if value is not None}
    if additions:
        payload.append(additions)
    receipt_key = _receipt_key(actor, request_id, identity_request_id)
    digest = person_identity.fingerprint([company, payload])
    if receipt_key:
        done = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": receipt_key},
                                   ["party", "employee", "action", "fingerprint"], as_dict=True, for_update=True)
        if done:
            if done.action != "register_personnel" or done.fingerprint != digest:
                frappe.throw("این شناسه درخواست قبلاً با اطلاعات دیگری ثبت شده است.")
            operation_profile = done.party
            if done.employee:
                # The receipt is a current read after the registration lock. Use
                # the same semantics for its Employee: an earlier repeatable-read
                # snapshot may predate the concurrent registration's commit.
                employment = frappe.get_doc("Employee", done.employee, for_update=True)
                if employment.company == company:
                    operation_profile = _linked_profile(employment, company)
            return replay(operation_profile, company, employee_id=done.employee)
    if request_id and legacy_mode and with_account and not additions:
        done = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": request_id},
                                   ["party", "action"], as_dict=True, for_update=True)
        if done and done.action == "register_personnel":
            return replay(done.party, company, legacy_email=mail)

    if legacy_mode and with_account and nid and not identity_request_id:
        owner = frappe.db.get_value(PROFILE, {"national_id": nid}, "user", for_update=True)
        if owner and owner != mail:
            frappe.throw("اطلاعات هویتی با حساب ورود پروندهٔ موجود سازگار نیست.")

    existing_user = frappe.db.get_value("User", mail, "name", for_update=True) if with_account else None
    person = profile_id or find_person(nid, existing_user, company)
    employment_fields = _employment_fields(company, branch, employment_type, personnel_number)
    if new_employment and "employee_number" not in employment_fields:
        from asoud_erp.services.person_policy import require_override

        require_override(company)
    prepared = None
    if person:
        profile = _profile_for_registration(person, company)
        if nid and profile.national_id and profile.national_id != nid:
            frappe.throw("کد ملی با اطلاعات پروندهٔ انتخاب‌شده سازگار نیست.")
    else:
        if existing_user and employee_exists_for(existing_user):
            frappe.throw("این حساب رکورد پرسنلی موجود دارد؛ ابتدا پیوند پرونده را بررسی کنید.")
        identity_key = identity_request_id or person_identity.legacy_registration_key(company)
        if identity_key:
            prepared = person_identity.prepare_creation(
                company, identity_key, {"flow": "hr", "payload": payload}, title, nid,
            )
            if prepared[0]:
                return replay(prepared[0], company, legacy_email=mail if legacy_mode and with_account else None)
        profile = frappe.new_doc(PROFILE)
        profile.update({"party_type": "Individual", "display_name": title, "company": company,
                        "mobile": mobile_n, "email": mail, "national_id": nid, "roles_text": '["Employee"]',
                        "employee_gender": gender, "birth_date": birth_date, "date_of_joining": date_of_joining,
                        "job_title": job_title, "department": department})

    from asoud_erp.services.person_policy import load

    code_policy = load(company, lock=True) if not person and not (prepared and prepared[2]) else None
    if code_policy and code_policy["allocation"] == "manual":
        if not code_policy["can_assign_manual"]:
            frappe.throw("مجوز تخصیص دستی کد شخص را ندارید.", frappe.PermissionError)
        if not isinstance(manual_person_code, str) or not 1 <= len(manual_person_code.strip()) <= 140:
            frappe.throw("کد جامع شخص را وارد کنید.")
        manual_person_code = to_ascii_digits(manual_person_code.strip()).upper()
    elif manual_person_code is not None:
        frappe.throw("کد جامع دستی فقط برای شخص جدید در سیاست تخصیص دستی مجاز است.")

    for code in roles or []:
        precheck(code, company)
    if with_account and profile.user and profile.user != mail:
        frappe.throw("این پرسنل قبلاً به حساب کاربری دیگری متصل است.")
    employee_name = None
    activation_info = {"method": None}
    granted = []
    account_created = False
    frappe.db.savepoint("asoud_register_personnel")
    # System administrators have the explicit HR-registration grant. Employee validation still
    # runs in the standard controller with all mandatory fields and link rules.
    if admin:
        frappe.set_user("Administrator")
    try:
        new_profile = profile.is_new()
        if prepared:
            person_identity.prepare_new_profile(profile, prepared)
        if new_profile:
            profile.insert(ignore_permissions=True)
        if not profile.identity_review_required:
            employee_name = _register_employment(
                party, profile, new_employment, (first, last), gender, birth_date, date_of_joining,
                mobile_n, mail, job_title, department, employment_fields,
                selected_identity=bool(profile_id), national_id=nid,
            )
            if with_account:
                employee = frappe.get_doc("Employee", employee_name)
                result = auth._link_employee_user(employee, mail, ["employee"], ["Employee"], profile=profile)
                user = result["user_id"]
                if legacy_mode and not existing_user and mobile_n and not frappe.db.exists(
                    "User", {"mobile_no": mobile_n, "name": ["!=", user]}
                ):
                    user_doc = frappe.get_doc("User", user)
                    user_doc.mobile_no = mobile_n
                    user_doc.save(ignore_permissions=True)
                for code in roles or []:
                    granted.append(assign(user, code, company if _scope_of(code) == "office" else None))
                if hr_lead:
                    _grant_native(user, "HR Manager")
                if not existing_user:
                    activation_info = _activate(user, mail, activation)
                    account_created = True
            groups = list(detail_groups or [])
            if groups:
                _tafsili(party, profile, title, groups, new_person=new_profile,
                         code_policy=code_policy, manual_code=manual_person_code)
            elif new_profile:
                party._sync_floating_details(profile.name, title, ["Employee"], primary_role="Employee",
                                             new_person=True, internal_registration=True,
                                             code_policy=code_policy, manual_code=manual_person_code)
        if receipt_key:
            frappe.get_doc({"doctype": "ASOUD Personnel Operation", "employee": employee_name,
                            "party": None if employee_name else profile.name,
                            "request_id": receipt_key, "action": "register_personnel",
                            "fingerprint": digest}).insert(ignore_permissions=True)
        result = replay(profile.name, company, replayed=False, employee_id=employee_name or "")
        result.update({"reused_person": bool(person), "account_created": account_created, "roles": granted,
                       "activation": activation_info, "hr_lead": bool(hr_lead)})
        security_audit.record("hr.first_lead_register" if hr_lead else "hr.personnel_register", actor=actor,
                              target_type=PROFILE, target=profile.name, company=company,
                              details={"employee": result["employee"], "user": result["user"],
                                       "identity_review_required": result["identity_review_required"],
                                       "account_created": account_created, "roles": list(roles or [])})
        return result
    except Exception:
        frappe.db.rollback(save_point="asoud_register_personnel")
        raise
    finally:
        if admin:
            frappe.set_user(actor)


def _register_employment(party, profile, new_employment, names, gender, birth_date, joining, mobile, email,
                         job_title, department, employment_fields, *, selected_identity=False, national_id=None):
    from asoud_erp.services.person_policy import assign_generated_number
    from asoud_erp.services.personnel_directory import employee_profile
    from asoud_erp.services.personnel_employee import (
        employment_identity,
        resolve_link,
        validate_job_pair,
        validate_primary_number,
    )

    primary = frappe.get_doc("Employee", profile.employee, for_update=True) if profile.employee else None
    if primary and primary.company != profile.company:
        frappe.throw("دفتر پرونده با دفتر پرسنل یکسان نیست.", frappe.PermissionError)
    if primary and employee_profile(primary)[0] != profile.name:
        frappe.throw("پیوند هویت پرسنل نیازمند بازبینی است.")
    if selected_identity:
        known = employment_identity(profile, {key: value for key, value in {
            "first_name": names[0], "last_name": names[1], "gender": gender,
            "date_of_birth": birth_date, "national_id": national_id,
        }.items() if value is not None})
        names = (known.get("first_name") or names[0] or profile.display_name, known.get("last_name") or names[1])
        gender = known.get("gender") or gender
        birth_date = known.get("date_of_birth") or birth_date
    if primary and not new_employment:
        _open_employee(primary, profile.company)
        if any(primary.get(key) != value for key, value in employment_fields.items()):
            frappe.throw("برای تغییر اطلاعات همکاری موجود، از فرم پروندهٔ پرسنلی استفاده کنید.")
        return primary.name
    if not primary:
        profile.check_permission("write")
        validate_primary_number(profile, uses_shared="employee_number" not in employment_fields)
    if not frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE):
        frappe.throw("پیوند پروندهٔ شخص روی کارمند در این سایت نصب نشده است.")
    if primary:
        names = (primary.first_name, primary.last_name)
    employee = party._ensure_employee(
        None, profile.display_name, profile.company,
        gender or (primary.gender if primary else profile.employee_gender),
        birth_date or (primary.date_of_birth if primary else profile.birth_date),
        joining or (None if new_employment else profile.date_of_joining), mobile, email, name_parts=names,
    )
    if job_title or department or employment_fields or new_employment:
        document = frappe.get_doc("Employee", employee)
        document.designation = resolve_link("job_title", job_title, profile.company) if job_title else None
        document.department = resolve_link("department", department, profile.company) if department else None
        document.update(employment_fields)
        if new_employment and not document.employee_number:
            assign_generated_number(document)
        validate_job_pair(profile.company, document.department, document.designation)
        document.save()
    frappe.db.set_value("Employee", employee, EMPLOYEE_PROFILE, profile.name)
    if not primary:
        roles = frappe.parse_json(profile.roles_text or "[]")
        if "Employee" not in roles:
            profile.roles_text = frappe.as_json([*roles, "Employee"])
        profile.employee = employee
        profile.save(ignore_permissions=True)
    return employee


def employee_exists_for(user: str, *, exclude: str | None = None) -> bool:
    filters = {"user_id": user, "status": "Active"}
    if exclude:
        filters["name"] = ["!=", exclude]
    return bool(frappe.db.get_value("Employee", filters, "name", for_update=True))


def replay(person: str, company: str, replayed=True, *, employee_id=None, legacy_email=None) -> dict:
    if not person:
        frappe.throw("درخواست قبلی به این پرونده و دفتر تعلق ندارد.", frappe.PermissionError)
    profile = frappe.db.get_value(PROFILE, person,
                                  ["name", "employee", "user", "company", "email",
                                   "person_identity", "identity_review_required"], as_dict=True, for_update=True)
    if not profile or profile.company != company or (legacy_email and (profile.user or profile.email) != legacy_email):
        frappe.throw("درخواست قبلی به این پرونده و دفتر تعلق ندارد.", frappe.PermissionError)
    employee_id = profile.employee if employee_id is None else employee_id
    employee = frappe.db.get_value("Employee", {"name": employee_id, "company": company},
                                   ["name", "user_id", "branch", "employee_number", "employment_type"],
                                   as_dict=True, for_update=True) if employee_id else None
    if employee_id and not employee:
        frappe.throw("رابطهٔ استخدامی درخواست در این دفتر یافت نشد.", frappe.PermissionError)
    return _result(company, employee, profile) | {
        "identity_review_required": bool(profile.identity_review_required),
        "replayed": replayed, "activation": {"method": None},
    }


def _result(company, employee, profile=None):
    profile_id = profile.name if profile else None
    employee_id = employee.get("name") if employee else None
    user = (employee.get("user_id") or None) if employee else None
    profile_row = profile if isinstance(profile, dict) else profile.as_dict() if profile else None
    shared = person_identity.profile_codes(company, [profile_row], current=True).get(profile_id) if profile else None
    dedicated = employee.get("employee_number") or None if employee else None
    return {"person": profile_id, "employee": employee_id, "user": user, "company": company,
            "profile_id": profile_id, "person_id": profile.get("person_identity") if profile else None,
            "employee_id": employee_id, "user_id": user, "company_id": company,
            "branch_id": employee.get("branch") if employee else None,
            "personnel_number": dedicated,
            "effective_personnel_number": (dedicated or shared) if employee else None,
            "employment_type": (employee.get("employment_type") or None) if employee else None,
            "shared_person_code": shared}


def _linked_profile(employee, company):
    from asoud_erp.services.personnel_directory import employee_profile

    return employee_profile(employee, current=True)[0] if employee.company == company else None


def manage_personnel_account(company, employee_id, account_mode, email=None, user_id=None, activation="invite"):
    from asoud_erp.api.v1 import auth
    from asoud_erp.services.role_assignment import _lock_definitions

    _register_gate(company)
    actor = frappe.session.user
    if account_mode not in ("create", "link") or activation not in ACTIVATION_METHODS:
        frappe.throw("روش ثبت یا فعال‌سازی حساب کاربری معتبر نیست.")
    try:
        login = normalize_email(email) if account_mode == "create" else (user_id or "").strip()
    except ValueError as exc:
        frappe.throw(str(exc), frappe.ValidationError)
    if not login or (account_mode == "create" and user_id) or (account_mode == "link" and email):
        frappe.throw("برای ایجاد حساب ایمیل و برای اتصال حساب شناسهٔ کاربری را وارد کنید.")
    if login.lower() in {"administrator", "guest", actor.lower()}:
        frappe.throw("تغییر حساب کاربری محافظت‌شده مجاز نیست.", frappe.PermissionError)
    if not frappe.db.exists("Employee", {"name": employee_id, "company": company}):
        frappe.throw("کارمند در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    _lock_definitions()
    employee = frappe.get_doc("Employee", employee_id, for_update=True)
    employee.check_permission("write")
    _open_employee(employee, company)
    if employee.user_id and employee.user_id != login:
        frappe.throw("این پرسنل قبلاً به حساب کاربری دیگری متصل است.")
    existing = frappe.db.get_value("User", login, "name", for_update=True)
    if existing and account_mode == "create" and employee.user_id != existing:
        frappe.throw("این حساب کاربری از قبل وجود دارد؛ روش اتصال حساب را انتخاب کنید.")
    profile_id = _linked_profile(employee, company)
    profile = _profile_for_registration(profile_id, company) if profile_id else None
    primary = profile if profile and profile.employee == employee.name else None
    if primary:
        primary.check_permission("write")
    if primary and primary.user and primary.user != login:
        frappe.throw("این پرونده قبلاً به حساب کاربری دیگری متصل است.")
    frappe.db.savepoint("asoud_manage_personnel_account")
    try:
        if employee.user_id != login:
            auth._link_employee_user(employee, login, ["employee"], ["Employee"],
                                     profile=primary, existing_only=account_mode == "link")
        created = not existing
        activation_info = _activate(login, login, activation) if created else {"method": None}
        security_audit.record("hr.personnel_account", actor=actor, target_type="Employee",
                              target=employee.name, company=company,
                              details={"user": login, "account_created": created})
        return _result(company, employee, profile) | {"account_created": created, "activation": activation_info}
    except Exception:
        frappe.db.rollback(save_point="asoud_manage_personnel_account")
        raise


def _scope_of(code: str) -> str:
    return frappe.db.get_value("ASOUD Role Definition", code, "scope") or "global"


def _grant_native(user: str, role: str) -> None:
    doc = frappe.get_doc("User", user)
    if role not in {r.role for r in doc.roles}:
        doc.append("roles", {"role": role})
        doc.save(ignore_permissions=True)


def _tafsili(party, profile, title, groups, *, new_person=False, code_policy=None, manual_code=None) -> None:
    allowed = {"System Manager", "Accounts Manager", "Accounts User"}
    if not allowed & set(frappe.get_roles()):
        frappe.throw("ایجاد کد تفصیلی نیازمند دسترسی حسابداری است.", frappe.PermissionError)
    groups = party._parse_detail_groups(groups)
    party._sync_floating_details(profile.name, title, ["Employee"], primary_role="Employee",
                                 detail_groups=groups, new_person=new_person, code_policy=code_policy,
                                 manual_code=manual_code)


def _activate(user: str, mail: str, method: str, *, include_login: bool = False, company: str | None = None) -> dict:
    state = account_state.ensure(user, lock=True)
    if method == "manual_code":
        if not company or not state.activation_pending:
            frappe.throw("این حساب در انتظار فعال‌سازی نیست؛ از بازیابی حساب استفاده کنید.")
        code = account_recovery.issue(user, "activation", company=company)
        security_audit.record("account.manual_invitation_issue", company=company,
                              target_type="User", target=user)
        return {"method": "manual_code", "code": code, "login": user.removesuffix("@users.asoud.invalid"),
                "expires_in_hours": account_recovery.TTL_MINUTES["activation"] // 60}
    state.activation_pending = 1
    state.save(ignore_permissions=True)
    if method == "temporary_password":
        from frappe.utils.password import update_password

        password = temporary_password()
        update_password(user, password)
        account_state.set_must_change(user, True, expires_in_hours=TEMP_PASSWORD_HOURS)
        security_audit.record("account.temporary_password_issue", target_type="User", target=user)
        return {"method": "temporary_password", "temporary_password": password,
                "expires_in_hours": TEMP_PASSWORD_HOURS, "must_change_on_first_login": True,
                "note": "این رمز فقط همین یک بار نمایش داده می‌شود."}
    if not account_recovery.recovery_available():
        frappe.throw("برای ارسال دعوت‌نامه، حساب ایمیل خروجی تنظیم نشده است؛ از روش رمز موقت استفاده کنید.",
                     frappe.ValidationError)
    code = account_recovery.issue(user, "activation")
    from html import escape

    login_notice = f"<p>نام کاربری: <b dir='ltr'>{escape(user)}</b></p>" if include_login else ""
    frappe.sendmail(
        recipients=[mail], subject="فعال‌سازی حساب آسود",
        message=(f"{login_notice}<p>برای فعال‌سازی حساب خود در آسود، کد زیر را در برنامه وارد کنید و رمز شخصی خود را تعیین کنید:"
                 f"</p><p><b dir='ltr'>{code}</b></p><p>این کد تا {account_recovery.TTL_MINUTES['activation'] // 60} "
                 "ساعت معتبر و یک‌بارمصرف است.</p>"), now=True)
    security_audit.record("account.invitation_send", target_type="User", target=user)
    return {"method": "invite", "expires_in_hours": account_recovery.TTL_MINUTES["activation"] // 60,
            "sent_to": mail[:2] + "***" + mail[mail.index("@"):]}


def issue_temporary_password(person: str) -> dict:
    """Re-issue a temporary password for personnel whose account never signed in (HR / admin)."""
    profile = frappe.db.get_value(PROFILE, person, ["company", "employee"], as_dict=True)
    if not profile:
        frappe.throw("پروندهٔ شخص در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    _register_gate(profile.company)
    employee = frappe.db.get_value("Employee", {"name": profile.employee, "company": profile.company},
                                   ["name", "company", "status", "user_id"], as_dict=True)
    if not employee or not employee.user_id:
        frappe.throw("برای این پرسنل حساب کاربری وجود ندارد.")
    _open_employee(employee, profile.company)
    if employee.user_id == frappe.session.user:
        frappe.throw("برای حساب خودتان از «تغییر رمز عبور» استفاده کنید.", frappe.PermissionError)
    user = employee.user_id
    frappe.db.get_value("User", user, "name", for_update=True)
    if (user in PROTECTED_USERS or user == frappe.conf.get("asoud_workflow_service_user")
            or (designation_ready() and frappe.db.get_value(
                account_state.DOCTYPE, user, "site_admin_designated", for_update=True))):
        frappe.throw("صدور رمز موقت از مسیر پرسنل برای حساب محافظت‌شده مجاز نیست.", frappe.PermissionError)
    if {"System Manager"} & set(frappe.get_roles(user)) and not is_system_admin():
        frappe.throw("حساب مدیر کل را فقط مدیر کل سیستم می‌تواند مدیریت کند.", frappe.PermissionError)
    return _activate(user, "", "temporary_password")


__all__ = ["register", "issue_temporary_password", "DELEGATE_ROLE"]
