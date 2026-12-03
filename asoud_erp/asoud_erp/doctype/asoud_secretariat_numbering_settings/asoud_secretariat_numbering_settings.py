from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.model.document import Document

DOCTYPE = "ASOUD Secretariat Numbering Settings"
_mutation = ContextVar("secretariat_numbering_mutation", default=None)


def on_doctype_update():
    frappe.db.add_unique(DOCTYPE, ["register", "jalali_year"], "unique_secretariat_numbering_period")
    frappe.db.add_unique(DOCTYPE, ["company", "jalali_year", "secretariat_abbreviation", "register_abbreviation"],
                         "unique_secretariat_numbering_pattern")


@contextmanager
def numbering_write(doc):
    token = _mutation.set(doc)
    try:
        yield
    finally:
        _mutation.reset(token)


class ASOUDSecretariatNumberingSettings(Document):
    def _deny(self, *args, **kwargs):
        frappe.throw("ویرایش یا حذف تنظیمات شماره‌گذاری از این مسیر مجاز نیست.", frappe.PermissionError)

    def validate(self):
        if _mutation.get() is not self:
            self._deny()
        owner = frappe.db.get_value("ASOUD Secretariat Register", self.register, "secretariat")
        if not owner or frappe.db.get_value("ASOUD Secretariat", owner, "company") != self.company:
            self._deny()
        before = self.get_doc_before_save()
        if before and any(self.get(key) != before.get(key) for key in (
            "company", "register", "jalali_year", "secretariat_abbreviation", "shared_version", "owner", "creation",
        )):
            self._deny()

    before_rename = on_trash = before_update_after_submit = _deny
