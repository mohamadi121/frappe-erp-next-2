"""Office-managed account lifecycle using native User, sessions and account tokens."""

import frappe
from frappe.utils import now_datetime

from asoud_erp.services import account_state, security_audit


def can_manage(user):
    # The login record and its sessions are global. A grant to manage office
    # roles does not authorise changing another person's global login.
    from asoud_erp.services.system_admin import is_system_admin

    return bool(is_system_admin() and user
                and user not in {'Administrator', 'Guest', frappe.conf.get('asoud_workflow_service_user')})


def change(company, employee, action, reason):
    from asoud_erp.services.action_permissions import atomic

    with atomic('asoud_account_lifecycle'):
        return _change(company, employee, action, reason)


def _change(company, employee, action, reason):
    from frappe.sessions import clear_sessions

    from asoud_erp.services.office_permission_profiles import person

    subject = person(company, employee)
    row = frappe._dict(user=subject.user_id)
    if not can_manage(row.user):
        frappe.throw('تغییر وضعیت حساب فقط برای مدیر کل و حساب‌های پرسنلی مجاز است.', frappe.PermissionError)
    if not isinstance(action, str) or action not in {'disable', 'enable', 'cancel_invitation'}:
        frappe.throw('اقدام حساب معتبر نیست.')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 250:
        frappe.throw('دلیل اقدام را بین ۱ تا ۲۵۰ نویسه وارد کنید.')
    state = account_state.ensure(row.user, lock=True)
    user = frappe.get_doc('User', row.user, for_update=True)
    if {'System Manager', 'HR Manager'} & {item.role for item in user.roles}:
        frappe.throw('تغییر وضعیت حساب مدیریتی محافظت‌شده از این مسیر مجاز نیست.', frappe.PermissionError)
    if frappe.db.get_value('Employee', {'name': employee, 'company': company, 'user_id': user.name},
                           'status', for_update=True) != 'Active':
        frappe.throw('اتصال حساب به پرونده فعال این دفتر تغییر کرده است.', frappe.PermissionError)
    was_enabled = bool(user.enabled)
    if action == 'cancel_invitation' and (not was_enabled or not state.activation_pending):
        frappe.throw('فقط دعوت حساب در انتظار فعال‌سازی قابل لغو است.')
    if action != 'cancel_invitation' and was_enabled == (action == 'enable'):
        return {'changed': False}
    if action != 'enable':
        stamp = now_datetime()
        token = frappe.qb.DocType('ASOUD Account Token')
        (frappe.qb.update(token).set(token.consumed_on, stamp)
         .where((token.user == user.name) & token.consumed_on.isnull())).run()
        if state.must_change_password:
            from frappe.utils import add_to_date

            state.temp_password_expires_on = add_to_date(stamp, seconds=-1)
            state.save(ignore_permissions=True)
        user.reset_password_key = None
        if action == 'disable':
            user.api_key = None
            user.api_secret = None
    if action != 'cancel_invitation':
        user.enabled = int(action == 'enable')
    user.save(ignore_permissions=True)
    if action != 'enable':
        # Native revocation after the transaction succeeds.
        frappe.db.after_commit.add(lambda: clear_sessions(user.name, keep_current=False, force=True))
    security_audit.record(f'account.office_{action}', company=company, target_type='User', target=user.name,
                          details={'before': {'enabled': was_enabled},
                                   'after': {'enabled': bool(user.enabled)}, 'reason': reason.strip()},
                          strict=True)
    return {'changed': True}
