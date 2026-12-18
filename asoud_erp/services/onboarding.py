"""First-run flow: first office and the system administrator's essential profile."""

from uuid import NAMESPACE_URL, uuid5

import frappe
from frappe.utils import now_datetime

from asoud_erp.services import account_state, person_identity, security_audit
from asoud_erp.services.credential_policy import (
    clean_name,
    normalize_email,
    normalize_mobile,
    normalize_national_id,
)
from asoud_erp.services.login_state import admin_profile_complete, first_office_exists
from asoud_erp.services.system_admin import is_system_admin

NOT_ADMIN = "این مرحله فقط برای مدیر کل سیستم است."
ADMIN_PERSONAL_FIELDS = {"father_name": 140, "birth_date": 10, "phone": 11,
                         "address_line": 2000, "postal_code": 10}


def own_admin_person(user: str):
    """Use the first-login identity link, not an office, name or national-ID match."""
    if not is_system_admin(user):
        return None
    names = frappe.get_all("ASOUD Party Profile", filters={"user": user, "party_type": "Individual"},
                           pluck="name", limit_page_length=2)
    return frappe.get_doc("ASOUD Party Profile", names[0]) if len(names) == 1 else None


def is_admin_person(person) -> bool:
    user = person.get("user")
    if not user or person.get("party_type") != "Individual":
        return False
    profile = own_admin_person(user)
    return bool(profile and profile.name == person.get("name") and is_registered_admin(user))


def is_registered_admin(user: str) -> bool:
    return bool(account_state.get(user).get("admin_profile_completed_on") or admin_profile_complete(user))


def require_admin() -> str:
    user = frappe.session.user
    if not is_system_admin(user):
        security_audit.record("onboarding.denied", result="denied", details={"reason": "not_system_admin"},
                              commit=True)
        frappe.throw(NOT_ADMIN, frappe.PermissionError)
    return user


def lock_bootstrap() -> None:
    # One global lock for first-office creation; held until the request commits.
    frappe.db.sql("select name from tabRole where name=%s for update", ("System Manager",))


def first_office_record() -> dict | None:
    settings = frappe.get_single("ASOUD Settings")
    company = settings.first_office_company or frappe.db.get_value(
        "ASOUD Company Setup", {"office_saved": 1}, "company", order_by="creation asc")
    return {"company": company} if company else None


def mark_first_office(company: str, user: str) -> None:
    settings = frappe.get_single("ASOUD Settings")
    settings.first_office_company = company
    settings.first_office_created_by = user
    settings.first_office_created_on = now_datetime()
    settings.save(ignore_permissions=True)
    frappe.db.set_value("ASOUD Company Setup", company, "office_admin", user, update_modified=False)
    frappe.defaults.set_user_default("company", company, user=user)
    person_identity.assign_staged_first_office_admin(company, user, allow_legacy=True)


# --- admin profile -----------------------------------------------------------------------


def person_for_user(user: str, national_id: str | None):
    """The ASOUD Party Profile of this account: linked, via its Employee, or by national id."""
    name = frappe.db.get_value("ASOUD Party Profile", {"user": user}, "name")
    if name:
        return name
    employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if employee:
        name = frappe.db.get_value("ASOUD Party Profile", {"employee": employee}, "name")
        if name:
            return name
    if national_id:
        name = frappe.db.get_value("ASOUD Party Profile", {"national_id": national_id}, "name")
        if name:
            linked = frappe.db.get_value("ASOUD Party Profile", name, "user")
            if linked and linked != user:
                frappe.throw("این کد ملی برای شخص دیگری با حساب کاربری دیگر ثبت شده است.", frappe.ValidationError)
            return name
    return None


def read_admin_profile(user: str) -> dict:
    row = frappe.db.get_value("User", user, ["first_name", "last_name", "mobile_no", "enabled"], as_dict=True)
    person = person_for_user(user, None)
    profile = frappe.db.get_value("ASOUD Party Profile", person,
                                  ["national_id", "email", *ADMIN_PERSONAL_FIELDS], as_dict=True) if person else None
    national_id = profile.national_id if profile else None
    state = account_state.get(user)
    return {
        "username": user, "role": "مدیر کل سیستم", "active": bool(row.enabled),
        "first_name": row.first_name or "", "last_name": row.last_name or "",
        "mobile": row.mobile_no or "", "national_id": national_id or "",
        "email": (profile.email if profile else "") or "",
        "personal_details": {key: str(profile.get(key) or "") for key in ADMIN_PERSONAL_FIELDS} if profile else {},
        "mobile_verified": bool(state.get("mobile_verified")), "email_verified": bool(state.get("email_verified")),
        "completed": admin_profile_complete(user),
    }


def save_admin_profile(first_name, last_name, mobile=None, national_id=None, email=None, personal_details=None,
                       identity_request_id=None) -> dict:
    user = require_admin()
    frappe.db.sql("select name from tabUser where name=%s for update", (user,))
    if personal_details is not None:
        frappe.throw("ویرایش اطلاعات فردی از پروندهٔ پرسنلی انجام می‌شود.", frappe.ValidationError)
    if account_state.get(user).get("admin_profile_completed_on") or admin_profile_complete(user):
        existing = own_admin_person(user)
        if not existing:
            frappe.throw("ارتباط پروندهٔ مدیر کل با حساب کاربری نیازمند بررسی است.")
        from asoud_erp.services.request_access import company_access

        if existing.company and existing.person_identity and company_access(existing.company, user):
            person_identity.allocate_initial_admin_detail(existing)
        elif not existing.person_identity:
            setup = frappe.get_single("ASOUD Settings")
            office = setup.first_office_company
            if (office and setup.first_office_created_by == user and company_access(office, user)
                    and frappe.db.exists("ASOUD Company Setup",
                                         {"name": office, "office_saved": 1, "office_admin": user})):
                person_identity.assign_staged_first_office_admin(office, user, allow_legacy=True)
        return read_admin_profile(user) | {"person": existing.name}
    try:
        first = clean_name(first_name, "نام")
        last = clean_name(last_name, "نام خانوادگی")
        mobile_n = normalize_mobile(mobile)
        nid = normalize_national_id(national_id)
        mail = normalize_email(email)
    except ValueError as exc:
        frappe.throw(str(exc), frappe.ValidationError)

    if mobile_n and frappe.db.get_value("User", {"mobile_no": mobile_n, "name": ["!=", user]}, "name"):
        frappe.throw("این شماره موبایل برای حساب دیگری ثبت شده است.", frappe.ValidationError)
    if len(frappe.get_all("ASOUD Party Profile", filters={"user": user},
                          pluck="name", limit_page_length=2)) > 1:
        frappe.throw("بیش از یک پرونده به این حساب متصل است؛ ابتدا ارتباط پرونده‌ها را بررسی کنید.")
    person = person_for_user(user, None)
    before_mobile = frappe.db.get_value("User", user, "mobile_no")
    before_mail = frappe.db.get_value("ASOUD Party Profile", person, "email") if person else None
    # The login id (User.name / User.email) is never rewritten here; the optional e-mail is a
    # contact detail of the person record.
    doc = frappe.get_doc("User", user)
    doc.first_name, doc.last_name = first, last
    if mobile_n:
        doc.mobile_no = mobile_n
    doc.save(ignore_permissions=True)

    full = f"{first} {last}"
    values = {"display_name": full, "party_type": "Individual", "user": user}
    if mobile_n:
        values["mobile"] = mobile_n
    if nid:
        values["national_id"] = nid
    if mail:
        values["email"] = mail
    if person:
        profile = frappe.get_doc("ASOUD Party Profile", person, for_update=True)
        if profile.party_type != "Individual" or profile.user not in (None, "", user):
            frappe.throw("ارتباط پروندهٔ مدیر کل با حساب کاربری نیازمند بررسی است.")
        profile.update(values)
        profile.save(ignore_permissions=True)
    else:
        office = first_office_record() if identity_request_id is None or first_office_exists() else None
        if office:
            from asoud_erp.services.request_access import company_access

            if not company_access(office["company"], user):
                office = None
        profile = frappe.get_doc({"doctype": "ASOUD Party Profile", "roles_text": "[]",
                                  "company": office["company"] if office else None, **values})
        identity_request_id = identity_request_id or str(uuid5(NAMESPACE_URL, f"asoud:initial-admin:{user}"))
        if profile.company:
            from asoud_erp.services.request_access import require_company

            require_company(profile.company)
            prepared = person_identity.prepare_creation(
                profile.company, identity_request_id, {"flow": "admin", **values}, full, nid,
            )
            if prepared[0]:
                frappe.throw("درخواست قبلی باید از پروندهٔ مرتبط با همین حساب بازخوانی شود.")
            person_identity.prepare_new_profile(profile, prepared)
        else:
            person_identity.stage_first_office_admin(profile, user, identity_request_id)
        profile.insert(ignore_permissions=True)
        person_identity.allocate_initial_admin_detail(profile)

    state = account_state.ensure(user, lock=True)
    if mobile_n and (before_mobile or "") != mobile_n:
        state.mobile_verified = 0
    if mail and (before_mail or "") != mail:
        state.email_verified = 0
    state.admin_profile_completed_on = now_datetime()
    state.save(ignore_permissions=True)
    security_audit.record("admin.profile_complete", target_type="User", target=user,
                          details={"fields": ["first_name", "last_name"] + (["mobile"] if mobile_n else [])
                                   + (["national_id"] if nid else []) + (["email"] if mail else [])})
    return read_admin_profile(user) | {"person": profile.name}


__all__ = ["first_office_exists"]
