import frappe
from frappe.model.document import Document


class ASOUDPersonnelOperation(Document):
    def validate(self):
        if bool(self.party) == bool(self.employee):
            frappe.throw("برای ثبت عملیات، دقیقاً یک شناسهٔ پرسنل یا پرونده لازم است.")
