import frappe
from frappe.model.document import Document

from asoud_erp.services.reset_scope import delete_allowed


class ASOUDPersonIdentity(Document):
    def validate(self):
        previous = self.get_doc_before_save()
        if not previous:
            if not self.flags.asoud_identity_creation or self.verification_status != "Pending":
                frappe.throw("هویت شخص فقط از فرایند ثبت شخص ایجاد می‌شود.", frappe.PermissionError)
        elif any(previous.get(field) != self.get(field) for field in ("organization", "person_code")):
            frappe.throw("سازمان و کد مشترک شخص قابل تغییر نیستند.", frappe.PermissionError)
        elif previous.verification_status != self.verification_status and not self.flags.asoud_identity_verification:
            frappe.throw("تأیید هویت فقط از فرایند بررسی قابل انجام است.", frappe.PermissionError)

    def on_trash(self):
        if not delete_allowed(self.doctype, self.name, self.organization):
            frappe.throw("حذف هویت تخصیص‌یافته مجاز نیست.", frappe.PermissionError)
