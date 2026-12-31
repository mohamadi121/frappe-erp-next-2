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
def get_profile(company, name=None, preview=0, grants=None, action_permissions=OMITTED,
                enabled=None, title=None, description='', preview_user=None, history_start=0):
    return success(service.get_profile(company, name, preview=bool(frappe.utils.cint(preview)),
        grants=frappe.parse_json(grants),
        action_permissions=frappe.parse_json(action_permissions) if action_permissions is not OMITTED else OMITTED,
        enabled=enabled, title=title, description=description, preview_user=preview_user, history_start=history_start))


@frappe.whitelist(methods=['POST'])
def save_profile(company, title=None, grants=None, description='', name=None, modified=None, action_permissions=OMITTED,
                 action_request_key=None, enabled=None, import_rows=None, import_confirmation=None, preview_confirmation=None):
    if import_rows is not None:
        _strict_request({'company', 'import_rows', 'import_confirmation'})
        return success(service.import_profiles(company, frappe.parse_json(import_rows), import_confirmation))
    grants = frappe.parse_json(grants)
    if action_permissions is OMITTED and action_request_key is None:
        return success(service.save_profile(company, title, description, grants, name, modified, enabled=enabled,
                                            preview_confirmation=preview_confirmation))
    if action_permissions is OMITTED:
        frappe.throw('مجموعه مجوز تخصصی در درخواست مشخص نشده است.')
    _strict_request({'company', 'title', 'grants', 'description', 'name', 'modified',
                     'action_permissions', 'action_request_key', 'enabled', 'preview_confirmation'})
    action_permissions = frappe.parse_json(action_permissions)

    def read(saved):
        doc = frappe.get_doc('ASOUD Role Definition', saved['name'], for_update=True)
        if doc.company != company or not doc.template_key:
            frappe.throw('الگوی این دفتر دیگر معتبر نیست.', frappe.PermissionError)
        return service.profile_row(doc)

    result = online_request(company, 'asoud_erp.api.v1.access_profiles.save_profile', action_request_key,
        [title, grants, description, name, modified, action_permissions, enabled, preview_confirmation],
        lambda: service.save_profile(company, title, description, grants, name, modified, action_permissions, enabled,
                                     preview_confirmation),
        read)
    return success(result)


@frappe.whitelist(methods=['POST'])
def delete_profile(company, name, modified):
    return success(service.delete_profile(company, name, modified))


@frappe.whitelist()
def list_accounts(company, start=0, page_length=50, search='', status='', profile=None, kind='personnel', department=None):
    return success(service.list_accounts(company, start, page_length, search, status, profile, kind, department))


@frappe.whitelist()
def get_account(company, employee=None, profile_operation=None, profile=None, history_start=0, user=None):
    return success(service.get_account(company, employee, profile_operation, profile, history_start, user))


@frappe.whitelist(methods=['POST'])
def change_account_state(company, employee, action, reason):
    from asoud_erp.services.office_account_lifecycle import change

    return success(change(company, employee, action, reason))


@frappe.whitelist(methods=['POST'])
def create_account(company, employee, contact=None, method='email', invite=0, delivery=None,
                   username=None, channels=None, profile=None, grants=None, profile_revision=None, existing_user=None,
                   action_permissions=OMITTED, adoption_token=None, profile_operation=None):
    if adoption_token is not None:
        _strict_request({'company', 'employee', 'adoption_token'})
        return success(service.adopt_account(company, employee, adoption_token))
    if existing_user is not None:
        _strict_request({'company', 'employee', 'existing_user'})
        return success(service.link_account(company, employee, existing_user))
    if action_permissions is OMITTED and all(value is None for value in (username, channels, profile, grants, profile_revision, profile_operation)):
        return success(service.create_account(company, employee, contact, method, bool(frappe.utils.cint(invite)), delivery))
    _strict_request({'company', 'employee', 'username', 'channels', 'profile', 'grants', 'profile_revision',
                     'action_permissions', 'profile_operation'})
    return success(service.create_account(
        company, employee, username=username, channels=frappe.parse_json(channels),
        action_permissions=frappe.parse_json(action_permissions) if action_permissions is not OMITTED else OMITTED,
        profile=profile, grants=frappe.parse_json(grants), profile_revision=profile_revision,
        profile_operation=profile_operation))


@frappe.whitelist(methods=['POST'])
def save_account_access(company, employee, grants, token, profile=None, action_permissions=OMITTED,
                        action_profile_revision=None, action_request_key=None, profile_operation=None, profile_revision=None):
    grants = frappe.parse_json(grants)
    if action_permissions is OMITTED and action_profile_revision is None and action_request_key is None:
        return success(service.save_account_access(company, employee, grants, token, profile,
            profile_operation=profile_operation, profile_revision=profile_revision))
    if action_permissions is OMITTED:
        frappe.throw('مجموعه مجوز تخصصی در درخواست مشخص نشده است.')
    _strict_request({'company', 'employee', 'grants', 'token', 'profile',
                     'action_permissions', 'action_profile_revision', 'action_request_key', 'profile_operation', 'profile_revision'})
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
        [employee, grants, token, profile, action_permissions, action_profile_revision, profile_operation, profile_revision],
        lambda: service.save_account_access(company, employee, grants, token, profile, action_permissions,
                                           action_profile_revision, profile_operation, profile_revision),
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


@frappe.whitelist()
def get_system_administration(start=0, query=''):
    from asoud_erp.services.system_admin import administration
    return success(administration(start, query))


@frappe.whitelist(methods=['POST'])
def set_system_admin(user, enabled, reason):
    from asoud_erp.services.system_admin import set_designation
    if str(enabled) not in ('0', '1', 'True', 'False'):
        frappe.throw('وضعیت تعیین مدیر کل معتبر نیست.')
    return success(set_designation(user, str(enabled) in ('1', 'True'), reason))


@frappe.whitelist(methods=['POST'])
def transfer_system_owner(user, reason, expected_owner=None):
    from asoud_erp.services.system_admin import transfer_ownership
    return success(transfer_ownership(user, reason, expected_owner))


@frappe.whitelist(methods=['POST'])
def sync_system_admin_permissions(user):
    from asoud_erp.services.site_operational_grants import ensure_user_grants
    return success(ensure_user_grants(user))


from asoud_erp.services.site_operational_grants import _guard_permission_manager, _guard_permission_user


@frappe.whitelist(methods=['POST'])
def native_permission_add(parent, role, permlevel):
    from frappe.core.page.permission_manager.permission_manager import add
    _guard_permission_manager(role=role)
    return add(parent, role, permlevel)


@frappe.whitelist(methods=['POST'])
def native_permission_update(doctype, role, permlevel, ptype, value=None, if_owner=0):
    from frappe.core.page.permission_manager.permission_manager import update
    _guard_permission_manager(role=role)
    return update(doctype, role, permlevel, ptype, value, if_owner)


@frappe.whitelist(methods=['POST'])
def native_permission_remove(doctype, role, permlevel, if_owner=0):
    from frappe.core.page.permission_manager.permission_manager import remove
    _guard_permission_manager(role=role)
    return remove(doctype, role, permlevel, if_owner)


@frappe.whitelist(methods=['POST'])
def native_permission_reset(doctype):
    from frappe.core.page.permission_manager.permission_manager import reset
    _guard_permission_manager(doctype=doctype)
    return reset(doctype)


@frappe.whitelist(methods=['POST'])
def native_clear_user_permissions(user, for_doctype):
    from frappe.core.doctype.user_permission.user_permission import clear_user_permissions
    _guard_permission_user(user)
    return clear_user_permissions(user, for_doctype)


@frappe.whitelist(methods=['POST'])
def native_add_user_permissions(data):
    from frappe.core.doctype.user_permission.user_permission import add_user_permissions
    parsed = frappe.parse_json(data) if isinstance(data, str) else data
    _guard_permission_user(parsed.get('user') if isinstance(parsed, dict) else None)
    return add_user_permissions(data)
