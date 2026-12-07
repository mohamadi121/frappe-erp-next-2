"""Office-scoped adapters for the existing native permission/profile structures."""
import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import office_permission_profiles as service
from asoud_erp.services.action_permissions import OMITTED, online_request


def _strict_request(fields):
    # Frappe drops unknown kwargs before calling a whitelisted method. Inspect
    # the original request too so opaque flags cannot become part of the API.
    payload = getattr(frappe.local, 'form_dict', None) or {}
    if set(payload) - {*fields, 'cmd'}:
        frappe.throw('درخواست ذخیره مجوز تخصصی فیلد نامعتبر دارد.')


@frappe.whitelist()
def list_profiles(company):
    return success(service.list_profiles(company))


@frappe.whitelist(methods=['POST'])
def save_catalog_layout(company, modules, version):
    from asoud_erp.services import access_catalog_layout

    return success(access_catalog_layout.save(company, frappe.parse_json(modules), version))


@frappe.whitelist()
def get_profile(company, name):
    return success(service.get_profile(company, name))


@frappe.whitelist(methods=['POST'])
def save_profile(company, title, grants, description='', name=None, modified=None, action_permissions=OMITTED,
                 action_request_key=None):
    grants = frappe.parse_json(grants)
    if action_permissions is OMITTED and action_request_key is None:
        return success(service.save_profile(company, title, description, grants, name, modified))
    if action_permissions is OMITTED:
        frappe.throw('مجموعه مجوز تخصصی در درخواست مشخص نشده است.')
    _strict_request({'company', 'title', 'grants', 'description', 'name', 'modified',
                     'action_permissions', 'action_request_key'})
    action_permissions = frappe.parse_json(action_permissions)

    def read(saved):
        doc = frappe.get_doc('ASOUD Role Definition', saved['name'], for_update=True)
        if doc.company != company or not doc.enabled or not doc.template_key:
            frappe.throw('الگوی این دفتر دیگر معتبر نیست.', frappe.PermissionError)
        return service.profile_row(doc)

    result = online_request(company, 'asoud_erp.api.v1.access_profiles.save_profile', action_request_key,
        [title, grants, description, name, modified, action_permissions],
        lambda: service.save_profile(company, title, description, grants, name, modified, action_permissions),
        read)
    return success(result)


@frappe.whitelist(methods=['POST'])
def delete_profile(company, name, modified):
    return success(service.delete_profile(company, name, modified))


@frappe.whitelist()
def list_accounts(company):
    return success(service.list_accounts(company))


@frappe.whitelist()
def get_account(company, employee):
    return success(service.get_account(company, employee))


@frappe.whitelist(methods=['POST'])
def change_account_state(company, employee, action, reason):
    from asoud_erp.services.office_account_lifecycle import change

    return success(change(company, employee, action, reason))


@frappe.whitelist(methods=['POST'])
def create_account(company, employee, contact=None, method='email', invite=0, delivery=None,
                   username=None, channels=None, profile=None, grants=None, profile_revision=None):
    if all(value is None for value in (username, channels, profile, grants, profile_revision)):
        return success(service.create_account(company, employee, contact, method, bool(frappe.utils.cint(invite)), delivery))
    _strict_request({'company', 'employee', 'username', 'channels', 'profile', 'grants', 'profile_revision'})
    return success(service.create_account(
        company, employee, username=username, channels=frappe.parse_json(channels),
        profile=profile, grants=frappe.parse_json(grants), profile_revision=profile_revision))


@frappe.whitelist(methods=['POST'])
def save_account_access(company, employee, grants, token, profile=None, action_permissions=OMITTED,
                        action_profile_revision=None, action_request_key=None):
    grants = frappe.parse_json(grants)
    if action_permissions is OMITTED and action_profile_revision is None and action_request_key is None:
        return success(service.save_account_access(company, employee, grants, token, profile))
    if action_permissions is OMITTED:
        frappe.throw('مجموعه مجوز تخصصی در درخواست مشخص نشده است.')
    _strict_request({'company', 'employee', 'grants', 'token', 'profile',
                     'action_permissions', 'action_profile_revision', 'action_request_key'})
    action_permissions = frappe.parse_json(action_permissions)
    _, row = service.assignment(company, employee)

    def read(saved):
        # A completed receipt cannot authorize a now-invalid assignment.
        from asoud_erp.services.office_permission_scope import action_assignment

        live = action_assignment(row.user, company, lock=True)
        if not live or live.employee != employee or live.name != row.name:
            frappe.throw('تخصیص این حساب دیگر معتبر نیست.', frappe.PermissionError)
        revision = frappe.db.get_value('ASOUD Access Assignment', live.name, 'modified', for_update=True)
        if str(revision) != saved['revision']:
            frappe.throw('دسترسی حساب تغییر کرده است؛ نسخه جاری را بازبینی کنید.', frappe.TimestampMismatchError)
        result = service.get_account(company, employee)
        if result.get('action_permissions_invalid') or result.get('user') != row.user or not result.get('token'):
            frappe.throw('تخصیص این حساب دیگر معتبر نیست.', frappe.PermissionError)
        return result

    result = online_request(company, 'asoud_erp.api.v1.access_profiles.save_account_access', action_request_key,
        [employee, grants, token, profile, action_permissions, action_profile_revision],
        lambda: service.save_account_access(company, employee, grants, token, profile, action_permissions,
                                           action_profile_revision),
        read, target=row.user)
    return success(result)


@frappe.whitelist(methods=['POST'])
def invite_account(company, employee, registered=0, delivery=None, channels=None):
    if channels is not None:
        from asoud_erp.services import office_account_invitation

        _strict_request({'company', 'employee', 'channels'})
        return success(office_account_invitation.issue(company, employee, frappe.parse_json(channels)))
    return success(service.invite_account(company, employee, registered=bool(frappe.utils.cint(registered)),
                                          delivery=delivery))


@frappe.whitelist()
def get_legacy_report(company):
    return success(service.legacy_report(company))
