from frappe.model.document import Document


class ASOUDForm(Document):
    def validate(self):
        import frappe

        from asoud_erp.services.form_schema import guard_storage

        guard_storage(self)
        before = self.get_doc_before_save()
        if before and bool(before.get('explicit_access')) != bool(self.get('explicit_access')):
            frappe.throw('روش دسترسی فرم موجود با ویرایش یا انتشار تغییر نمی‌کند.', frappe.PermissionError)
