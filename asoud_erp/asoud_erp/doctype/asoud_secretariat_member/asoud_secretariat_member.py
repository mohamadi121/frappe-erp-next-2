import frappe
from frappe.model.document import Document

from asoud_erp.services.secretariat_members import MEMBER, is_service_write


def on_doctype_update():
    frappe.db.add_unique(MEMBER, ["secretariat", "employee"], "unique_secretariat_employee")


class ASOUDSecretariatMember(Document):
    def validate(self):
        if not is_service_write():
            frappe.throw("عضویت را فقط از صفحه اعضای دبیرخانه مدیریت کنید.", frappe.PermissionError)
        previous = self.get_doc_before_save()
        if previous and (self.secretariat, self.employee) != (previous.secretariat, previous.employee):
            frappe.throw("شناسه‌های عضویت قابل تغییر نیستند.")

    def on_trash(self):
        frappe.throw("عضویت قابل حذف نیست. از پایان عضویت استفاده کنید.", frappe.PermissionError)
