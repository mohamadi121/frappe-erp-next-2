"""Deliver a single office-bound activation code over selected channels."""

from email.message import EmailMessage

import frappe

from asoud_erp.services import account_recovery, account_state, security_audit

CHANNELS = ('mobile', 'email', 'manual')


def validate_channels(employee, channels):
    from asoud_erp.services.office_permission_profiles import registered_contact

    if (not isinstance(channels, list) or not channels or len(channels) > len(CHANNELS)
            or any(not isinstance(channel, str) or channel not in CHANNELS for channel in channels)
            or len(set(channels)) != len(channels)):
        frappe.throw('حداقل یک روش معتبر دعوت را انتخاب کنید.')
    for channel in channels:
        if channel != 'manual' and not registered_contact(employee, channel):
            label = 'شماره همراه' if channel == 'mobile' else 'ایمیل'
            frappe.throw(f'{label} معتبر در پرونده منابع انسانی ثبت نشده است.')
    return channels


def _send_sms(recipient, body):
    import requests
    from frappe.core.doctype.sms_settings.sms_settings import get_headers

    settings = frappe.get_single('SMS Settings')
    if not (settings.sms_gateway_url and settings.sms_gateway_url.startswith('https://')
            and settings.use_post and settings.receiver_parameter and settings.message_parameter):
        return False
    payload = {p.parameter: p.value for p in settings.get('parameters') if not p.header}
    payload[settings.receiver_parameter] = recipient
    payload[settings.message_parameter] = body
    response = requests.post(settings.sms_gateway_url, data=payload, headers=get_headers(settings),
                             timeout=10, allow_redirects=False)
    return 200 <= response.status_code < 300


def _send_email(recipient, body):
    from frappe.email.doctype.email_account.email_account import EmailAccount

    account = EmailAccount.find_outgoing()
    if not account or not (account.use_tls or account.use_ssl):
        return False
    # Do not persist the activation secret in Email Queue or Communication.
    message = EmailMessage()
    message['From'] = account.email_id
    message['To'] = recipient
    message['Subject'] = 'فعال‌سازی حساب آسود'
    message.set_content(body)
    return not account.get_smtp_server().session.sendmail(account.email_id, [recipient], message.as_bytes())


def issue(company, employee, channels):
    from asoud_erp.services.office_permission_profiles import _check_target, assignment, registered_contact

    _, row = assignment(company, employee)
    state = account_state.ensure(row.user, lock=True)
    user = frappe.get_doc('User', row.user, for_update=True)
    _check_target(user.name)
    doc = frappe.db.get_value('Employee', {'name': employee, 'company': company,
                                          'user_id': row.user, 'status': 'Active'},
                              ['cell_number', 'personal_email', 'company_email'],
                              as_dict=True, for_update=True)
    if (not state.activation_pending or not user.enabled or user.user_type != 'System User'
            or row.user in {'Administrator', 'Guest', frappe.conf.get('asoud_workflow_service_user')} or not doc):
        frappe.throw('این حساب در این دفتر در انتظار فعال‌سازی نیست.', frappe.PermissionError)
    channels = validate_channels(doc, channels)
    if account_recovery._throttle(f'asoud_office_invite:{row.user}'):
        frappe.throw('تعداد تلاش‌های دعوت زیاد است؛ بعداً تلاش کنید.')
    code = account_recovery.issue(row.user, 'activation', company=company)
    hours = account_recovery.TTL_MINUTES['activation'] // 60
    login = row.user
    body = (f'آسود | شناسه ورود: {login}\nکد یک‌بارمصرف: {code}\n'
            f'اعتبار: {hours} ساعت. در صفحه فعال‌سازی آسود رمز خود را تعیین کنید.')
    outcomes = {}
    for channel, send in (('mobile', _send_sms), ('email', _send_email)):
        if channel not in channels:
            continue
        try:
            accepted = send(registered_contact(doc, channel), body)
        except Exception:
            # Provider errors can contain credentials and message bodies.
            accepted = False
        outcomes[channel] = 'accepted' if accepted else 'failed'
    if 'manual' in channels:
        outcomes['manual'] = 'issued'
    security_audit.record('account.office_invitation_attempt',
                          result='success' if any(status != 'failed' for status in outcomes.values()) else 'failure',
                          company=company, target_type='User', target=row.user,
                          details={'delivery_outcomes': outcomes, 'validity_hours': hours})
    return {'method': 'manual_code' if 'manual' in channels else 'channels', 'login': login,
            'expires_in_hours': hours, 'delivery_outcomes': outcomes,
            **({'code': code} if 'manual' in channels else {})}
