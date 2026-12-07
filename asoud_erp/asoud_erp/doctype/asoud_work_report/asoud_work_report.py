import frappe
from frappe.model.document import Document


class ASOUDWorkReport(Document):
    def validate(self):
        from asoud_erp.services.request_access import require_company

        require_company(self.company)
        before = self.get_doc_before_save()
        if before and any(self.get(key) != before.get(key) for key in ("company", "reporter", "employee")):
            frappe.throw("دفتر و هویت ثبت‌کنندهٔ گزارش قابل تغییر نیست.")
        if before and before.status in {"Approved", "Archived"}:
            frappe.throw("گزارش خاتمه‌یافته قابل تغییر نیست.")
        if before and getattr(frappe.flags, "asoud_review_work_report", None) == self.name:
            if before.status in {"Submitted", "Under Review"} and self.status in {"Under Review", "Returned", "Approved"}:
                return
            frappe.throw("وضعیت گزارش برای رسیدگی معتبر نیست.")
        user = frappe.session.user
        employee_user = frappe.db.get_value("Employee", {"name": self.employee, "company": self.company,
            "status": "Active"}, "user_id") if self.employee else None
        if (self.reporter and self.reporter != user) or (self.employee and employee_user != user):
            frappe.throw("فقط ثبت‌کنندهٔ معتبر می‌تواند گزارش را تغییر دهد.", frappe.PermissionError)
        if not self.employee:
            from asoud_erp.services.system_admin import is_system_admin

            if not self.reporter or not is_system_admin(user):
                frappe.throw("این حساب پروندهٔ فعال گزارش کار ندارد.", frappe.PermissionError)
        if self.status not in {"Draft", "Submitted"} or (before and before.status == "Under Review"):
            frappe.throw("وضعیت رسیدگی فقط از مسیر بررسی گزارش تغییر می‌کند.")
        if (self.manager_comment or "") != ((before.manager_comment if before else None) or ""):
            frappe.throw("یادداشت مدیر فقط از مسیر بررسی گزارش ثبت می‌شود.")

