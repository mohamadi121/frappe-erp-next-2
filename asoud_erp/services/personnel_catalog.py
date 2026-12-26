"""Company-scoped labels and the native Employee Health Insurance master."""

import re

import frappe

from asoud_erp.services.insurance_metadata import PROVIDER_DISABLED, PROVIDER_OFFICE
from asoud_erp.services.personnel_additional_background import (
    QUALIFICATION_LEVELS,
    QUALIFICATION_RANKS,
    QUALIFICATIONS,
)
from asoud_erp.services.personnel_insurer_scope import (
    OFFICE_PROVIDER,
    PROVIDER,
    can_change_provider,
    policy_enabled,
    provider_rows,
    ready,
    set_office_scope,
)

CATALOG = "ASOUD Personnel Catalog Option"
KINDS = {"qualification", "field_of_study", "institution", "insurance_type", "insurance_provider"}
LEVELS = {"Under Graduate", "Graduate", "Post Graduate"}
PROVIDER_PRESETS = ("سازمان تأمین اجتماعی", "سازمان بیمه سلامت ایران", "بیمه خدمات درمانی نیروهای مسلح")
PAGE_SIZE = 50


def catalog_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    from asoud_erp.services.office_permission_scope import has_grant

    user = user or frappe.session.user
    if user == "Administrator":
        return None
    action = ptype or permission_type or "read"
    if action == "select":
        action = "read"
    stored = None if doc.is_new() else frappe.db.get_value(CATALOG, doc.name, "company")
    if (stored and stored != doc.company
            or not has_grant(user, doc.company, "ASOUD Party Profile", "read" if action == "read" else "write")):
        frappe.throw("مرجع پرسنلی به دفتر دیگری تعلق دارد.", frappe.PermissionError)
    return None


def catalog_query(user=None):
    from asoud_erp.services.office_permission_scope import has_grant

    user = user or frappe.session.user
    if user == "Administrator":
        return ""
    companies = [company for company in frappe.get_all("Company", pluck="name")
                 if has_grant(user, company, "ASOUD Party Profile", "read")]
    return ("`tabASOUD Personnel Catalog Option`.`company` IN ("
            + ", ".join(frappe.db.escape(company) for company in companies) + ")") if companies else "1=0"


def _scope(company, kind, write=False):
    from asoud_erp.api.v1.personnel import _company, _manager

    _company(company)
    if not _manager(company, "write" if write else "read"):
        frappe.throw("مجوز مدیریت مراجع این شرکت را ندارید.", frappe.PermissionError)
    if not isinstance(kind, str) or kind not in KINDS:
        frappe.throw("گروه مرجع پرسنلی معتبر نیست.")
    return PROVIDER if kind == "insurance_provider" else CATALOG


def _boolean(value, label):
    if value is None:
        return None
    if value is True or value == "true" or type(value) is int and value == 1:
        return True
    if value is False or value == "false" or type(value) is int and value == 0:
        return False
    frappe.throw(f"مقدار {label} معتبر نیست.")


def list_catalog(company, kind, search=None, start=0, *, manage=False):
    doctype = _scope(company, kind)
    if search is not None and (not isinstance(search, str) or len(search) > 140):
        frappe.throw("عبارت جست‌وجو معتبر نیست.")
    if not re.fullmatch(r"[0-9]{1,6}", str(start)) or int(start) > 100000:
        frappe.throw("شمارهٔ صفحهٔ مرجع معتبر نیست.")
    start = int(start)
    term = (search or "").strip()
    if not frappe.db.exists("DocType", doctype):
        return {"rows": [], "next_start": None, "can_create": False, "state": "unavailable", "presets": []}
    if not frappe.has_permission(doctype, "read"):
        return {"rows": [], "next_start": None, "can_create": False, "state": "forbidden", "presets": []}
    presets = []
    scope = {}
    if doctype == PROVIDER:
        manage = _boolean(manage, "نمای مدیریت") is True
        rows = provider_rows(company, term, start, PAGE_SIZE + 1, manage=manage)
        presets = PROVIDER_PRESETS
        if manage and ready():
            from asoud_erp.api.v1.personnel import _manager

            scope = {
                "scope_restricted": policy_enabled(company),
                "can_manage_scope": _manager(company) and frappe.has_permission(OFFICE_PROVIDER, "write")
                    and frappe.has_permission(OFFICE_PROVIDER, "create"),
            }
    else:
        filters = {"company": company, "kind": kind}
        if term:
            filters["label"] = ["like", f"%{term}%"]
        rows = frappe.get_list(doctype, filters=filters, fields=["name as id", "label", "native_level", "rank"],
                               order_by="rank asc, label asc, name asc", start=start, limit_page_length=PAGE_SIZE + 1)
    options = rows[:PAGE_SIZE]
    if kind == "qualification" and not start:
        saved = {row.label for row in options}
        options = [{"id": f"preset:{i}", "label": label, "native_level": level,
                    "rank": QUALIFICATION_RANKS[label], "preset": True}
                   for i, (label, level) in enumerate(QUALIFICATIONS) if label not in saved and term in label] + options
    return {"rows": options, "next_start": start + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
            "can_create": frappe.has_permission(doctype, "create"), "can_write": frappe.has_permission(doctype, "write"),
            "state": "ok" if options else "empty", "presets": presets, **scope}


def save_option(company, kind, label, name=None, native_level=None, rank=None, *, active=None,
                action=None, restricted=None, allowed=None):
    doctype = _scope(company, kind, write=True)
    if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 140):
        frappe.throw("شناسهٔ مرجع معتبر نیست.")
    if action == "office_scope" and doctype == PROVIDER:
        if label is not None or native_level is not None or rank is not None or active is not None:
            frappe.throw("برای محدودهٔ دفتر فقط شناسه و وضعیت مجاز را ارسال کنید.")
        if (not ready() or not frappe.has_permission(PROVIDER, "read")
                or not all(frappe.has_permission(OFFICE_PROVIDER, operation) for operation in ("create", "write"))):
            frappe.throw("مجوز مدیریت محدودهٔ بیمه‌گران وجود ندارد.", frappe.PermissionError)
        restricted = _boolean(restricted, "محدودهٔ دفتر")
        allowed = _boolean(allowed, "مجوز تخصیص")
        if restricted is False or (name is None and (restricted is not True or allowed is not None)):
            frappe.throw("برای تغییر محدودهٔ دفتر، سیاست محدود یا بیمه‌گر را مشخص کنید.")
        return set_office_scope(company, name, restricted, allowed)
    if action is not None or restricted is not None or allowed is not None:
        frappe.throw("عملیات مرجع معتبر نیست.")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 140 or "\0" in label:
        frappe.throw("عنوان مرجع را به‌صورت متن معتبر وارد کنید.")
    if doctype != PROVIDER and active is not None:
        frappe.throw("وضعیت فعال فقط برای بیمه‌گر قابل ثبت است.")
    if kind == "qualification":
        if not isinstance(native_level, str) or native_level not in LEVELS or not re.fullmatch(r"[0-9]{1,3}", str(rank)):
            frappe.throw("سطح استاندارد و ترتیب معتبر مقطع را مشخص کنید.")
        rank = int(rank)
    elif native_level is not None or rank is not None:
        frappe.throw("سطح و ترتیب فقط برای مقطع تحصیلی قابل ثبت است.")
    label = label.strip()
    if kind == "qualification" and label in QUALIFICATION_LEVELS and native_level != QUALIFICATION_LEVELS[label]:
        frappe.throw("سطح استاندارد با مقطع تحصیلی مطابقت ندارد.")
    if name:
        if not frappe.db.exists(doctype, name):
            frappe.throw("مرجع انتخاب‌شده پیدا نشد.")
        doc = frappe.get_doc(doctype, name)
        doc.check_permission("write")
        if doctype == CATALOG and (doc.company != company or doc.kind != kind):
            frappe.throw("مرجع انتخاب‌شده به این گروه شرکت تعلق ندارد.", frappe.PermissionError)
    else:
        if not frappe.has_permission(doctype, "create"):
            frappe.throw("مجوز افزودن مرجع وجود ندارد.", frappe.PermissionError)
        doc = frappe.new_doc(doctype)
    if doctype == PROVIDER:
        scoped = ready()
        if not scoped and active is not None:
            frappe.throw("تنظیمات وضعیت بیمه‌گران هنوز نصب نشده است.")
        if not scoped and not can_change_provider(None):
            frappe.throw("مجوز تغییر بیمه‌گران مشترک را ندارید.", frappe.PermissionError)
        if scoped:
            if not name:
                doc.set(PROVIDER_OFFICE, company)
            owner = doc.get(PROVIDER_OFFICE)
            if owner not in (None, "", company) or not can_change_provider(owner):
                frappe.throw("مجوز تغییر این بیمه‌گر را ندارید.", frappe.PermissionError)
            if active is not None:
                doc.set(PROVIDER_DISABLED, int(not _boolean(active, "فعال بودن بیمه‌گر")))
        doc.health_insurance_name = label
    else:
        frappe.get_doc("Company", company, for_update=True)
        duplicate = frappe.db.get_value(CATALOG, {"company": company, "kind": kind, "label": label}, "name")
        if duplicate and duplicate != name:
            frappe.throw("این عنوان قبلاً در همین گروه شرکت ثبت شده است.")
        doc.update({"company": company, "kind": kind, "label": label, "native_level": native_level, "rank": rank})
    try:
        if name:
            doc.save(ignore_version=False if doctype == PROVIDER else None)
        else:
            doc.insert()
    except frappe.DuplicateEntryError:
        frappe.throw("عنوان دیگری برای مرجع انتخاب کنید.")
    result = {"id": doc.name, "label": label, "native_level": native_level, "rank": rank}
    if doctype == PROVIDER and scoped:
        if not name:
            set_office_scope(company, doc.name, None, True)
        result["active"] = not doc.get(PROVIDER_DISABLED)
    return result
