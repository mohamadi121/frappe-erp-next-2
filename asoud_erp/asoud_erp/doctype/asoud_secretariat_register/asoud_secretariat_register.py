from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.model.document import Document


def on_doctype_update():
    frappe.db.add_unique("ASOUD Secretariat Register", ["secretariat", "register_code"],
                         "unique_secretariat_register_code")


_creating = ContextVar("asoud_register_creating", default=None)
_editing = ContextVar("asoud_register_editing", default=None)


@contextmanager
def register_insert(doc):
    token = _creating.set(doc)
    try:
        yield
    finally:
        _creating.reset(token)


@contextmanager
def register_edit(doc):
    token = _editing.set(doc)
    try:
        yield
    finally:
        _editing.reset(token)


class ASOUDSecretariatRegister(Document):
    # Administrator bypasses normal DocType permissions in Frappe.
    def _deny_write(self, *args, **kwargs):
        frappe.throw("تغییر دفتر ثبت از این مسیر مجاز نیست.", frappe.PermissionError)

    def _require_create(self):
        if _creating.get() is not self or not self.is_new():
            self._deny_write()

    def validate(self):
        if self.is_new():
            self._require_create()
            return
        before = self.get_doc_before_save()
        if (_editing.get() is not self or not before
                or self.secretariat != before.secretariat
                or self.owner != before.owner
                or self.creation != before.creation):
            self._deny_write()

    before_insert = _require_create
    before_update_after_submit = _deny_write
    before_rename = on_trash = _deny_write
