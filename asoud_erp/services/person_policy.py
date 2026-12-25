"""Company preferences for new individual parties. The detail series owns allocation."""
import json
import re
from dataclasses import dataclass

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.office_structure import coding_policy
from asoud_erp.services.person_identity import PARTY, _lock_series, _structure, fingerprint, organization_for

SETUP = "ASOUD Company Setup"
FIELD = "person_code_policy"
DEFAULTS = {**coding_policy(), "manual_role": "System Manager"}
EDITABLE = {"prefix", "suffix", "width", "start", "allocation", "allow_override", "manual_role"}
NUMBER_LOCK = "ASOUD-FLOATING-DETAIL-ALLOCATION"
GENERATED_NUMBER = object()


def validate_policy(data):
    if not isinstance(data, dict) or data.keys() - EDITABLE:
        raise ValueError("گزینه‌های سیاست کدگذاری معتبر نیستند.")
    value = {**DEFAULTS, **data}
    for key in ("prefix", "suffix"):
        if not isinstance(value[key], str) or not re.fullmatch("[A-Za-z-]{0,8}", value[key]):
            raise ValueError("پیشوند و پسوند حداکثر هشت حرف لاتین یا خط تیره می‌پذیرند.")
        value[key] = value[key].upper()
    if value["allocation"] not in ("manual", "automatic") or type(value["allow_override"]) is not bool:
        raise ValueError("روش تخصیص یا تنظیم شمارهٔ اختصاصی معتبر نیست.")
    if value["manual_role"] not in ("System Manager", "Accounts Manager"):
        raise ValueError("نقش مجاز برای تخصیص دستی معتبر نیست.")
    width = value["width"]
    if width != "group_code" and (type(width) is not int or not 1 <= width <= 18):
        raise ValueError("تعداد ارقام باید بین یک و هجده باشد.")
    start = value["start"] = to_ascii_digits(value["start"])
    if start != "group_code" and (not isinstance(start, str) or not re.fullmatch("[0-9]{1,18}", start)):
        raise ValueError("شمارهٔ آغازین باید رشته‌ای از یک تا هجده رقم باشد.")
    return value


@dataclass(frozen=True)
class CodeFormat:
    prefix: str
    suffix: str
    start: int
    width: int

    def render(self, number):
        return self.prefix + str(number).zfill(self.width) + self.suffix

    def parse(self, code):
        body = code.removeprefix(self.prefix).removesuffix(self.suffix)
        if body.isascii() and body.isdigit() and self.render(int(body)) == code:
            return int(body)
        return None


def code_format(policy, group):
    start = group if policy["start"] == "group_code" else policy["start"]
    width = len(group) if policy["width"] == "group_code" else policy["width"]
    return CodeFormat(policy["prefix"], policy["suffix"], int(start), max(width, len(start)))


def effective(raw, *, editable=False):
    import frappe

    try:
        policy = validate_policy(json.loads(raw or "{}"))
    except (ValueError, TypeError):
        frappe.throw("تنظیمات کد شخص نیازمند بررسی مدیر سیستم است.")
    roles = frappe.get_roles()
    return {**policy, "revision": fingerprint(policy), "can_edit": editable,
            "can_assign_manual": bool({"System Manager", policy["manual_role"]}.intersection(roles))}


def load(company, *, lock=False):
    import frappe

    return effective(frappe.db.get_value(SETUP, company, FIELD, for_update=lock))


def can_edit(company):
    import frappe

    return "System Manager" in frappe.get_roles() and frappe.has_permission(SETUP, "write", doc=company)


def save(company, revision, policy):
    import frappe

    if not can_edit(company):
        frappe.throw("مجوز تغییر سیاست کدگذاری را ندارید.", frappe.PermissionError)
    try:
        values = validate_policy(json.loads(policy) if isinstance(policy, str) else policy)
    except ValueError as exc:
        frappe.throw("تنظیمات کدگذاری معتبر نیست." if isinstance(exc, json.JSONDecodeError) else str(exc))
    doc = frappe.get_doc(SETUP, company, for_update=True)
    if effective(doc.get(FIELD))["revision"] != revision:
        frappe.throw("تنظیمات تغییر کرده است. صفحه را دوباره باز کنید.")
    doc.flags.asoud_policy_write = True
    doc.set(FIELD, json.dumps({k: values[k] for k in sorted(EDITABLE)}, sort_keys=True))
    doc.save()
    return effective(doc.get(FIELD), editable=True)


def normalize_number(value):
    value = to_ascii_digits(value.strip()) if isinstance(value, str) else None
    if not value or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
        raise ValueError("شمارهٔ پرسنلی باید ۱ تا ۴۰ حرف لاتین، رقم، خط تیره یا زیرخط باشد.")
    return value


def require_override(company, *, manual=False):
    import frappe

    policy = load(company, lock=True)
    if not policy["allow_override"]:
        frappe.throw("شمارهٔ پرسنلی اختصاصی در این شرکت مجاز نیست.")
    if manual and not policy["can_assign_manual"]:
        frappe.throw("مجوز تخصیص دستی شمارهٔ پرسنلی را ندارید.", frappe.PermissionError)


def _dedicated_exists(company, number, exclude=None):
    import frappe

    filters = {"company": company, "employee_number": number}
    if exclude:
        filters["name"] = ["!=", exclude]
    return bool(frappe.db.get_value("Employee", filters, "name", for_update=True))


def _same_identity_offices(profile):
    import frappe

    if not profile.person_identity:
        return {profile.company}
    candidates = frappe.db.get_values(PARTY, {"person_identity": profile.person_identity, "party_type": "Individual"},
                                      "company", for_update=True)
    structure = _structure()
    organization = organization_for(profile.company, *structure)
    return {profile.company} | {company for (company,) in candidates
                                if organization and organization_for(company, *structure) == organization}


def _shared_exists(company, number):
    import frappe

    detail = frappe.db.get_value("ASOUD Floating Detail", {"detail_code": number, "linked_doctype": PARTY},
                                 "linked_document", for_update=True)
    if not detail:
        return False
    profile = frappe.db.get_value(PARTY, {"name": detail, "party_type": "Individual"},
                                 ["company", "person_identity"], as_dict=True, for_update=True)
    return bool(profile and company in _same_identity_offices(profile))


def shared_code_unavailable(profile, number):
    """Called in the same allocator lock as native dedicated assignments."""
    _lock_series(NUMBER_LOCK)
    return any(_dedicated_exists(company, number) for company in sorted(_same_identity_offices(profile)))


def assert_shared_code_available(profile, number):
    import frappe

    if number and shared_code_unavailable(profile, number):
        frappe.throw("این کد با یک شمارهٔ پرسنلی اختصاصی در دفتر تداخل دارد.")


def assign_generated_number(employee):
    require_override(employee.company)
    _lock_series(NUMBER_LOCK)
    suffix = re.sub(r"[^A-Za-z0-9_-]", "-", employee.name)[:25]
    base = f"EMP-{suffix}"
    candidate = base
    index = 1
    while _dedicated_exists(employee.company, candidate) or _shared_exists(employee.company, candidate):
        index += 1
        candidate = f"{base}-{index}"
    employee.employee_number = candidate
    employee.flags.asoud_generated_number = GENERATED_NUMBER


def check_employee_number(doc, method=None):
    import frappe

    from asoud_erp.services.person_identity import employee_code
    from asoud_erp.services.personnel_directory import employee_profile

    before = doc.get_doc_before_save()
    previous = before.get("employee_number") if before else None
    raw = doc.get("employee_number")
    changed = (raw or "") != (previous or "")
    if not changed and (not raw or before.company == doc.company):
        return
    if changed:
        require_override(doc.company, manual=doc.flags.get("asoud_generated_number") is not GENERATED_NUMBER)
    _lock_series(NUMBER_LOCK)
    if not raw:
        profile, primary = employee_profile(doc)
        if profile and not primary:
            frappe.throw("برای دورهٔ همکاری دوم باید شمارهٔ پرسنلی اختصاصی ثبت شود.")
        shared = employee_code(doc.company, doc.name)
        if shared and _dedicated_exists(doc.company, shared, doc.name):
            frappe.throw("شمارهٔ مشترک با شمارهٔ پرسنلی اختصاصی دیگری در دفتر تداخل دارد.")
        return
    if changed:
        try:
            doc.employee_number = normalize_number(raw)
        except ValueError as exc:
            frappe.throw(str(exc))
    number = doc.employee_number
    if _dedicated_exists(doc.company, number, doc.name) or _shared_exists(doc.company, number):
        frappe.throw("این شمارهٔ پرسنلی در این شرکت قبلاً استفاده شده است.")
