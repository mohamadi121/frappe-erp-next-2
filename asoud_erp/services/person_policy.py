"""Company preferences for new individual parties. The detail series owns allocation."""
import json
import re
from dataclasses import dataclass

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.office_structure import coding_policy
from asoud_erp.services.person_identity import fingerprint

SETUP = "ASOUD Company Setup"
FIELD = "person_code_policy"
DEFAULTS = {**coding_policy(), "manual_role": "System Manager"}
EDITABLE = {"prefix", "suffix", "width", "start", "allocation", "allow_override", "manual_role"}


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


def check_employee_number(doc, method=None):
    import frappe

    before = doc.get_doc_before_save()
    if not doc.get("employee_number") or (before and before.employee_number == doc.employee_number):
        return
    if doc.company and not load(doc.company, lock=True)["allow_override"]:
        frappe.throw("شمارهٔ پرسنلی اختصاصی در این شرکت مجاز نیست.")
