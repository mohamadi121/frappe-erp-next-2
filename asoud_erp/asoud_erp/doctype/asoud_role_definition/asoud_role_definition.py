import re

import frappe
from frappe.model.document import Document


class ASOUDRoleDefinition(Document):
    def on_trash(self):
        if self.get('template_key') and frappe.flags.get('asoud_office_template_delete') != self.name:
            frappe.throw('پروفایل دفتر فقط از مسیر پروفایل‌های دسترسی قابل حذف است.', frappe.PermissionError)

    def validate(self):
        before = self.get_doc_before_save()
        if ((self.get('template_permissions') or '') != ((before.get('template_permissions') if before else None) or '')
                and (not self.get('template_key')
                     or frappe.flags.get('asoud_office_template_write') != self.role_code)):
            frappe.throw('تغییر مستقیم الگوی مجوز مجاز نیست.', frappe.PermissionError)
        if self.get('template_key') or (before and before.get('template_key')):
            if frappe.flags.get('asoud_office_template_write') != self.role_code:
                frappe.throw('پروفایل دفتر فقط از مسیر پروفایل‌های دسترسی قابل تغییر است.', frappe.PermissionError)
            if before and before.get('company') != self.get('company'):
                frappe.throw('انتقال پروفایل به دفتر دیگر مجاز نیست.')
        if self.is_new() and not self.get('template_key'):
            # Frappe automatically defaults fields named company. An old technical
            # role has no office provenance: never interpret that default as one.
            self.company = None
        if not re.fullmatch(r"[A-Z][A-Z0-9_-]{1,39}", self.role_code or ""):
            frappe.throw("کد نقش باید ۲ تا ۴۰ حرف انگلیسی بزرگ، عدد، خط تیره یا زیرخط باشد.")
        self.title = (self.title or "").strip()
        if not self.title:
            frappe.throw("نام نقش الزامی است.")
        if self.role_profile != f"ASOUD:{self.role_code}":
            frappe.throw("پروفایل دسترسی با کد نقش سازگار نیست.")
        seen, parent = {self.role_code}, self.parent_role
        while parent:
            if parent in seen:
                frappe.throw("رابطه حلقوی بین نقش‌ها مجاز نیست.")
            seen.add(parent)
            parent = frappe.db.get_value("ASOUD Role Definition", parent, "parent_role")
        if not self.enabled and frappe.db.exists("User", {"role_profile_name": self.role_profile}):
            frappe.throw("این نقش به کاربر متصل است؛ پیش از غیرفعال‌سازی، تخصیص آن را در مدیریت کاربران تغییر دهید.")
        if not self.enabled and not self.get('template_key') and frappe.db.exists("DocType", "ASOUD Access Assignment") and frappe.db.exists(
            "ASOUD Access Assignment", {"managed_role": self.name}
        ):
            frappe.throw("این نقش تخصیص شخصی فعال دارد؛ ابتدا تخصیص‌ها را بررسی کنید.")
