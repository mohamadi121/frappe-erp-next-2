import frappe
from frappe.model.document import Document


class ASOUDAccessAssignment(Document):
    def validate(self):
        from asoud_erp.services.action_permissions import validate_assignment_write
        from asoud_erp.services.system_admin import is_system_admin

        validate_assignment_write(self)
        before = self.get_doc_before_save()
        if ((self.user and is_system_admin(self.user))
                or (before and before.user != self.user and is_system_admin(before.user))):
            frappe.throw('تغییر دسترسی مدیر کل از تخصیص‌های دفتر مجاز نیست.', frappe.PermissionError)
        if before and before.get('company') and any(
                before.get(key) != self.get(key) for key in ('company', 'employee', 'user', 'native_role')):
            frappe.throw('انتقال خودکار تخصیص دسترسی به حساب یا دفتر دیگر مجاز نیست.')
        source_write = self.name and frappe.flags.get('asoud_permission_sources_write') == self.name
        if (self.get('permission_sources_json') or '') != ((before.get('permission_sources_json') if before else None) or ''):
            if not source_write:
                frappe.throw('تغییر مستقیم منشأ مجوزها مجاز نیست.', frappe.PermissionError)
        if self.is_new() and self.native_role and self.native_role.startswith('ASOUD-ACCESS-'):
            # Keep legacy technical role assignment behavior; a default Company
            # is not proof that this global row belongs to that office.
            self.company = None
            self.employee = None
        if not self.get('company'):
            if not self.managed_role:
                frappe.throw('تخصیص قدیمی باید پروفایل معتبر داشته باشد.')
            return
        if ((self.managed_role or None) != ((before.get('managed_role') or None) if before else None)
                and not source_write):
            frappe.throw('تغییر پروفایل فقط با بازبینی و ثبت منشأ مجوزها مجاز است.', frappe.PermissionError)
        if not self.get('employee') or frappe.db.get_value('Employee', self.employee, 'company') != self.company:
            frappe.throw('پرونده پرسنلی باید متعلق به همین دفتر باشد.')
        if frappe.db.get_value('Employee', self.employee, 'user_id') != self.user:
            frappe.throw('حساب با پرونده پرسنلی همخوان نیست.')
        from asoud_erp.services.office_permission_profiles import account_role

        if self.user in {'Administrator', 'Guest'} or self.native_role != account_role(self.user, self.company):
            frappe.throw('نقش فنی تخصیص با حساب و دفتر همخوان نیست.')
        if before and not before.get('company'):
            frappe.throw('انتقال خودکار تخصیص دسترسی به حساب یا دفتر دیگر مجاز نیست.')
        duplicate = frappe.db.get_value('ASOUD Access Assignment',
            {'user': self.user, 'company': self.company, 'name': ['!=', self.name or '']}, 'name')
        if duplicate:
            frappe.throw('این حساب در همین دفتر تخصیص دسترسی دارد.')
        if self.managed_role and frappe.db.get_value('ASOUD Role Definition', self.managed_role, 'company') != self.company:
            frappe.throw('پروفایل انتخاب‌شده متعلق به همین دفتر نیست.')

    def on_trash(self):
        from asoud_erp.services.system_admin import is_system_admin

        if self.user and is_system_admin(self.user):
            frappe.throw('حذف تخصیص محافظت‌شدهٔ مدیر کل مجاز نیست.', frappe.PermissionError)
