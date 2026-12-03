from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.model.document import Document

from asoud_erp.services.secretariat_scope import (
    branch_has_company,
    editing_coverage,
    editing_details,
    require_office,
)

_numbering = ContextVar("secretariat_numbering_initial_abbreviation", default=None)


@contextmanager
def numbering_initial_abbreviation(doc):
    token = _numbering.set(doc)
    try:
        yield
    finally:
        _numbering.reset(token)


def on_doctype_update():
    frappe.db.add_unique("ASOUD Secretariat", ["company", "code"], "unique_secretariat_office_code")
    frappe.db.add_unique("ASOUD Secretariat", ["company", "numbering_abbreviation"],
                         "unique_secretariat_office_abbreviation")


class ASOUDSecretariat(Document):
    def before_insert(self):
        from asoud_erp.services.secretariat_create import require_service_insert

        require_service_insert()
        if self.get("numbering_abbreviation"):
            frappe.throw("علامت فقط از مسیر تنظیمات شماره‌گذاری قابل تعریف است.", frappe.PermissionError)
        self.numbering_abbreviation = None

    def validate(self):
        require_office(self.company)
        previous = self.get_doc_before_save()
        shared_changed = previous and self.get("numbering_abbreviation") != previous.get("numbering_abbreviation")
        if _numbering.get() is self:
            if not shared_changed or previous.get("numbering_abbreviation") or any(
                self.get(key) != previous.get(key)
                for key in ("title", "code", "company", "active", "coverage", "primary_contact")
            ):
                frappe.throw("فقط تعریف اولیه علامت مشترک مجاز است.", frappe.PermissionError)
            return
        if shared_changed:
            frappe.throw("علامت فقط از مسیر تنظیمات شماره‌گذاری قابل تعریف است.", frappe.PermissionError)
        if previous and not (editing_details.get() or editing_coverage.get()):
            frappe.throw("برای ویرایش دبیرخانه از فرم ویرایش مشخصات در آسود استفاده کنید.", frappe.PermissionError)
        if previous and previous.company != self.company:
            frappe.throw("شرکت مالک دبیرخانه قابل تغییر نیست.")
        if previous and editing_coverage.get():
            if any(self.get(key) != previous.get(key) for key in ("title", "code", "active", "primary_contact")):
                frappe.throw("تنها تغییر حوزه فعالیت در این عملیات مجاز است.", frappe.PermissionError)
            self._validate_coverage()
            return
        self.title = str(self.title or "").strip()
        self.code = str(self.code or "").strip().upper()
        if previous and previous.code != self.code:
            frappe.throw("کد دبیرخانه قابل تغییر نیست.")
        if not self.title or not self.code or len(self.code) > 40 or len(self.title) > 140:
            frappe.throw("نام دبیرخانه و کد معتبر حداکثر ۴۰ نویسه‌ای وارد کنید.")
        if frappe.db.exists(self.doctype, {"company": self.company, "code": self.code, "name": ["!=", self.name or ""]}):
            frappe.throw("این کد دبیرخانه قبلاً در همین شرکت ثبت شده است.")
        if self.primary_contact and not frappe.db.exists("Employee", {"name": self.primary_contact, "company": self.company}):
            frappe.throw("مسئول اصلی باید از پرسنل همین شرکت باشد.")
        self._validate_coverage()

    def update_child_table(self, fieldname, df=None):
        if fieldname != "coverage_items" or (not editing_details.get() and _numbering.get() is not self):
            super().update_child_table(fieldname, df)

    def _validate_coverage(self):
        items = self.coverage_items or []
        if self.coverage == "Company" and not items:
            return
        if self.coverage != "Selected" or not items:
            frappe.throw("برای پوشش کل شرکت ردیفی وارد نکنید؛ برای پوشش انتخابی دست‌کم یک واحد یا شعبه تعیین کنید.")
        departments, branches = [], []
        for row in items:
            if bool(row.department) == bool(row.branch):
                frappe.throw("در هر ردیف حوزه فعالیت فقط یک واحد یا یک شعبه انتخاب کنید.")
            (departments if row.department else branches).append(row.department or row.branch)
        if branches and not branch_has_company():
            frappe.throw("مالکیت شرکت برای شعبه‌ها تعریف نشده است؛ فعلاً واحد سازمانی انتخاب کنید.")
        for doctype, ids in (("Department", departments), ("Branch", branches)):
            if len(set(ids)) != len(ids):
                frappe.throw("ردیف تکراری در حوزه فعالیت مجاز نیست.")
            if ids and set(frappe.get_all(doctype, filters={"name": ["in", ids], "company": self.company}, pluck="name")) != set(ids):
                frappe.throw("تمام شعبه‌ها و واحدهای انتخاب‌شده باید متعلق به همین شرکت باشند.")
