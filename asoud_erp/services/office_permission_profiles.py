"""Office-bound reusable templates; effective grants remain native Custom DocPerm.

Templates are never attached as shared roles. Applying one is an explicit copy into
one account/office role. Legacy global assignments are reported, not guessed or migrated.
"""
import hashlib
import json
import re

import frappe

from asoud_erp.services import access_catalog_layout, account_state, security_audit
from asoud_erp.services import action_permissions as actions
from asoud_erp.services.permission_catalog import (
    MEDIUM_ACTIONS,
    PROTECTED_HR_DOCTYPES,
    catalog_rows,
    validate_grant,
)

# Native operations, not approvals in the ASOUD workflow runtime. Only publish
# these where the existing office-bound document hooks enforce submit/cancel.
OFFICE_HR_NATIVE_ACTIONS = {
    'Attendance': ('submit', 'cancel'),
    'Full and Final Statement': ('submit', 'cancel'),
}
ACCOUNT_ACTIONS = (*MEDIUM_ACTIONS, 'submit', 'cancel')


def gate(company):
    from asoud_erp.services.request_access import require_company

    if not isinstance(company, str) or not company or len(company) > 140 or not frappe.db.exists('Company', company):
        frappe.throw('دفتر معتبر را مشخص کنید.')
    require_company(company)
    if frappe.session.user != 'Administrator':
        from asoud_erp.services.office_access import office_roles

        held = set(frappe.get_roles()) | office_roles(frappe.session.user, company)
        if 'ASOUD Role Assigner' not in held:
            frappe.throw('مدیریت دسترسی این دفتر به شما واگذار نشده است.', frappe.PermissionError)


def catalog():
    rows = catalog_rows(lambda dt: frappe.db.exists('DocType', dt), lambda dt: frappe.get_meta(dt).is_submittable)
    known = {row['doctype'] for row in rows}
    for provider in frappe.get_hooks('asoud_office_permission_catalog'):
        for row in frappe.get_attr(provider)():
            if row['doctype'] not in known and frappe.db.exists('DocType', row['doctype']):
                rows.append(row)
                known.add(row['doctype'])
    result = []
    for row in rows:
        meta = frappe.get_meta(row['doctype'])
        # Shared native masters without an office owner cannot safely be made office-specific.
        employee_link = meta.get_field('employee')
        if not meta.has_field('company') and not (row['doctype'] == 'Employee Checkin'
                and employee_link and employee_link.options == 'Employee'):
            continue
        candidates = [*row['actions'], *(OFFICE_HR_NATIVE_ACTIONS.get(row['doctype'], ()) if meta.is_submittable else ())]
        supported = [a for a in candidates if any(not p.get('permlevel') and p.get(a) for p in meta.permissions)]
        if not supported:
            continue
        finance = financial_group(row['doctype'])
        group = finance or row.get('group', '')
        row = {**row, 'module': 'مالی' if finance else row['module'],
            'actions': supported, 'group': group, 'details': []}
        # Field-level readers currently combine roles site-wide. Do not advertise
        # office-specific field controls until every reader can enforce them.
        result.append(row)
    return result


def financial_group(doctype):
    if doctype in {'Journal Entry', 'Expense Claim'}:
        return 'ثبت حسابداری'
    if doctype in {'Payment Entry', 'Bank Account'}:
        return 'خزانه‌داری و بانک'
    if doctype in {'Account', 'Fiscal Year'}:
        return 'اطلاعات پایه و دوره مالی'
    if doctype.startswith(('Purchase', 'Sales')) or doctype == 'Quotation':
        return 'خرید و فروش'
    return ''


def normalize(grants):
    if not isinstance(grants, dict):
        frappe.throw('جدول مجوزها معتبر نیست.')
    allowed = {}
    for row in catalog():
        allowed[row['doctype']] = set(row['actions'])
        for detail in row['details']:
            allowed[f"{row['doctype']}::{detail['level']}"] = set(detail['actions'])
    if set(grants) - set(allowed):
        frappe.throw('یکی از اسناد یا جزئیات انتخاب‌شده مجوز قابل اعمال ندارد.')
    result = {}
    for key, native_actions in grants.items():
        error = validate_grant(native_actions, allowed[key])
        if error:
            frappe.throw(error)
        result[key] = sorted(set(native_actions))
    return result


def profile_row(doc):
    native, specialized = actions.template(doc.get('template_permissions'))
    return {'name': doc.name, 'title': doc.title, 'description': doc.description or '',
            'company': doc.get('company'), 'modified': str(doc.modified),
            'readonly': not bool(doc.get('company')), 'enabled': bool(doc.get('enabled')),
            'grants': native, 'action_permissions': specialized}


def list_profiles(company):
    gate(company)
    rows = frappe.get_all('ASOUD Role Definition', or_filters=[['company', '=', company],
        ['company', 'is', 'not set']], fields=['*'], order_by='title asc', limit_page_length=500)
    from asoud_erp.services.office_permission_templates import accountant_example
    from asoud_erp.services.secretariat_permission_contract import profile_groups

    available = catalog()
    example = accountant_example(available)
    return {'profiles': [profile_row(row) for row in rows], 'catalog': available,
        'secretariat_permissions': profile_groups(actions.office_authority(company)),
        'catalog_layout': access_catalog_layout.read(available),
        'examples': [example] if example['grants'] and not any(row.title == example['title'] for row in rows) else []}


def get_profile(company, name):
    gate(company)
    if not isinstance(name, str) or not name or not frappe.db.exists('ASOUD Role Definition', name):
        frappe.throw('پروفایل انتخاب‌شده یافت نشد.')
    doc = frappe.get_doc('ASOUD Role Definition', name)
    if doc.get('company') and doc.company != company:
        frappe.throw('این پروفایل متعلق به دفتر دیگری است.', frappe.PermissionError)
    return profile_row(doc)


def save_profile(company, title, description='', grants=None, name=None, modified=None,
                 action_permissions=actions.OMITTED):
    if action_permissions is actions.OMITTED:
        return _save_profile(company, title, description, grants, name, modified, action_permissions)
    with actions.atomic():
        return _save_profile(company, title, description, grants, name, modified, action_permissions)


def _action_keys(value):
    try:
        return actions.keys(value)
    except ValueError as error:
        frappe.throw(str(error))


def _save_profile(company, title, description, grants, name, modified, action_permissions):
    gate(company)
    explicit = action_permissions is not actions.OMITTED
    if explicit:
        actions.require_authority(company)
        action_permissions = _action_keys(action_permissions)
    title, description = str(title or '').strip(), str(description or '').strip()
    if not title or len(title) > 140 or len(description) > 2000:
        frappe.throw('نام پروفایل الزامی است؛ طول نام یا توضیحات معتبر نیست.')
    wanted = normalize(grants)
    key = hashlib.sha256(json.dumps([company, title.casefold()]).encode()).hexdigest()
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    duplicate = frappe.db.get_value('ASOUD Role Definition', {'template_key': key}, 'name')
    if duplicate and duplicate != name:
        frappe.throw('پروفایلی با این نام در همین دفتر وجود دارد.')
    if name:
        get_profile(company, name)
        doc = frappe.get_doc('ASOUD Role Definition', name, for_update=True)
        if not doc.get('company'):
            frappe.throw('دفتر این پروفایل قدیمی هنوز تأیید نشده است؛ فقط قابل مشاهده است.')
        if str(doc.modified) != modified:
            frappe.throw('پروفایل تغییر کرده است؛ دوباره بارگذاری کنید.', frappe.TimestampMismatchError)
    else:
        code = 'AP_' + frappe.generate_hash(length=25).upper()
        if not frappe.db.exists('ASOUD Role Category', 'ACCESS_PROFILES'):
            frappe.get_doc({'doctype': 'ASOUD Role Category', 'category_code': 'ACCESS_PROFILES',
                'title': 'پروفایل‌های دسترسی', 'style': 'system'}).insert(ignore_permissions=True)
        native = frappe.get_doc({'doctype': 'Role Profile', 'role_profile': 'ASOUD:' + code})
        native.insert(ignore_permissions=True)
        doc = frappe.get_doc({'doctype': 'ASOUD Role Definition', 'role_code': code,
            'role_profile': native.name, 'category': 'ACCESS_PROFILES', 'enabled': 1, 'scope': 'office'})
    old_raw = doc.get('template_permissions')
    old_native, old_actions = actions.template(old_raw)
    specialized = action_permissions if explicit else old_actions
    changed = actions.delta(old_actions, specialized)
    prior_revision = str(doc.modified) if name else None
    if (explicit and name and not any(changed.values()) and old_native == wanted
            and doc.title == title and (doc.description or '') == description):
        return profile_row(doc)
    typed = bool(specialized or 'schema_version' in json.loads(old_raw or '{}'))
    doc.update({'company': company, 'title': title, 'description': description,
        'template_permissions': actions.template_json(wanted, specialized) if typed else json.dumps(wanted),
        'template_key': key})
    previous = frappe.flags.get('asoud_office_template_write')
    frappe.flags.asoud_office_template_write = doc.role_code
    try:
        doc.save(ignore_permissions=True)
    finally:
        frappe.flags.asoud_office_template_write = previous
    if any(changed.values()):
        security_audit.record('access.action_template_change', company=company,
            target_type=doc.doctype, target=doc.name, strict=True,
            details={**changed, 'previous_revision': prior_revision, 'revision': str(doc.modified),
                     'request_ref': frappe.flags.get('asoud_action_receipt')})
    else:
        security_audit.record('access.profile_save', company=company, target_type=doc.doctype, target=doc.name)
    return profile_row(doc)


def person(company, employee):
    gate(company)
    if not isinstance(employee, str) or not employee or not frappe.db.exists('Employee', employee):
        frappe.throw('پرونده پرسنلی انتخاب‌شده یافت نشد.')
    doc = frappe.get_doc('Employee', employee)
    if doc.company != company or doc.status != 'Active':
        frappe.throw('پرسنل فعالِ همان دفتر را انتخاب کنید.', frappe.PermissionError)
    return doc


def delete_profile(company, name, modified):
    gate(company)
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    get_profile(company, name)
    doc = frappe.get_doc('ASOUD Role Definition', name, for_update=True)
    if doc.company != company or not doc.get('template_key'):
        frappe.throw('فقط پروفایل ساخته‌شده برای همین دفتر قابل حذف است.', frappe.PermissionError)
    if str(doc.modified) != modified:
        frappe.throw('پروفایل تغییر کرده است؛ ابتدا فهرست را تازه کنید.', frappe.TimestampMismatchError)
    if (frappe.db.exists('ASOUD Access Assignment', {'managed_role': name})
            or frappe.db.exists('User', {'role_profile_name': doc.role_profile})):
        frappe.throw('این پروفایل به حساب کاربری متصل است؛ ابتدا اتصال را در مدیریت کاربران بردارید.')
    native = doc.role_profile
    previous = frappe.flags.get('asoud_office_template_delete')
    frappe.flags.asoud_office_template_delete = name
    try:
        frappe.delete_doc(doc.doctype, name, ignore_permissions=True)
        frappe.delete_doc('Role Profile', native, ignore_permissions=True)
    finally:
        frappe.flags.asoud_office_template_delete = previous
    security_audit.record('access.profile_delete', company=company, target_type=doc.doctype, target=name)
    return {'deleted': name}


def account_role(user, company):
    return 'ASOUD-OFFICE-' + hashlib.sha256(json.dumps([user, company]).encode()).hexdigest()[:32]


def assignment(company, employee):
    doc = person(company, employee)
    row = frappe.db.get_value('ASOUD Access Assignment', {'company': company, 'employee': employee},
        ['name', 'user', 'native_role', 'managed_role', 'modified'], as_dict=True)
    if not row or doc.user_id != row.user:
        frappe.throw('این پرونده هنوز حساب دفترمحور معتبر ندارد؛ اتصال حساب را بررسی کنید.')
    return doc, row


def get_account(company, employee):
    from asoud_erp.services.person_identity import MISSING_CODE, employee_code

    doc = person(company, employee)
    row = frappe.db.get_value('ASOUD Access Assignment', {'company': company, 'employee': employee},
        ['name', 'user', 'native_role', 'managed_role', 'modified'], as_dict=True)
    grants = {}
    if row:
        for p in frappe.get_all('Custom DocPerm', filters={'role': row.native_role},
                fields=['parent', 'permlevel', *ACCOUNT_ACTIONS], limit_page_length=0):
            key = p.parent + (f'::{p.permlevel}' if p.permlevel else '')
            allowed = (*MEDIUM_ACTIONS, *OFFICE_HR_NATIVE_ACTIONS.get(p.parent, ()))
            grants[key] = [a for a in allowed if p.get(a) and not (a == 'delete' and p.parent in PROTECTED_HR_DOCTYPES)]
    raw_login = doc.user_id or ''
    suffix = '@users.asoud.invalid'
    mobile_login = raw_login.endswith(suffix) and raw_login.removesuffix(suffix).isdigit()
    login = raw_login.removesuffix(suffix) if mobile_login else raw_login
    method = 'mobile' if mobile_login else 'email'
    user = frappe.db.get_value('User', doc.user_id, ['enabled', 'creation', 'last_login', 'modified', 'username'],
                               as_dict=True) if doc.user_id else None
    enabled = bool(user and user.enabled)
    pending = bool(row and row.user == doc.user_id and enabled and account_state.get(row.user)['activation_pending'])
    from asoud_erp.services.office_account_lifecycle import can_manage
    from asoud_erp.services.office_permission_scope import action_assignment
    from asoud_erp.services.secretariat_permission_contract import profile_groups

    live = action_assignment(doc.user_id, company) if row and doc.user_id else None
    specialized, action_invalid = [], bool(row and not live and actions.field_ready())
    if live:
        try:
            specialized = actions.assigned(live.action_permissions_json)
        except (TypeError, ValueError):
            action_invalid = True
            frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', live.name)
    can_edit = bool(live and not action_invalid and actions.office_authority(company))
    available = catalog()
    history = frappe.get_all('ASOUD Security Audit', filters={
        'company': company, 'target_type': 'User', 'target': doc.user_id,
        'action': ['in', ['access.account_create', 'account.office_disable', 'account.office_enable',
                         'account.office_cancel_invitation', 'account.manual_invitation_issue',
                         'account.invitation_send', 'account.office_invitation_attempt', 'access.account_save']],
    }, fields=['occurred_on', 'actor', 'action', 'result'], limit_page_length=15) if row and row.user == doc.user_id else []
    return {'employee': employee, 'title': doc.employee_name, 'designation': doc.designation or '',
        'company': company, 'department': doc.department or '',
        'personnel_code': employee_code(company, employee) or MISSING_CODE,
        'mobile': registered_contact(doc, 'mobile'), 'email': registered_contact(doc, 'email'),
        'created_on': user.creation if user else None, 'last_login': user.last_login if user else None,
        'account_modified_on': user.modified if user else None, 'account_history': history,
        'can_manage_state': bool(row and row.user == doc.user_id and can_manage(doc.user_id)),
        'user': doc.user_id or '', 'legacy': bool(doc.user_id and not row),
        'login': login, 'username': user.get('username') if user else None,
        'registered_delivery': bool(login and login == registered_contact(doc, method)),
        'account_status': ('no_account' if not doc.user_id else 'disabled' if not enabled else
                           'pending' if pending else 'active'),
        'activation_pending': pending,
        'profile': row.managed_role if row else None, 'token': str(row.modified) if row else None,
        'grants': grants, 'catalog': available, 'catalog_layout': access_catalog_layout.read(available),
        'action_permissions': specialized, 'action_permissions_invalid': action_invalid,
        'secretariat_permissions': profile_groups(can_edit)}


def save_account_access(company, employee, grants, token, profile=None, action_permissions=actions.OMITTED,
                        action_profile_revision=None):
    if action_permissions is actions.OMITTED and action_profile_revision is None:
        return _save_account_access(company, employee, grants, token, profile, action_permissions, None)
    with actions.atomic():
        return _save_account_access(company, employee, grants, token, profile,
                                    action_permissions, action_profile_revision)


def _save_account_access(company, employee, grants, token, profile, action_permissions, action_profile_revision):
    from frappe.permissions import add_permission, update_permission_property

    doc, row = assignment(company, employee)
    explicit = action_permissions is not actions.OMITTED
    if explicit:
        actions.require_authority(company, target=row.user)
        action_permissions = _action_keys(action_permissions)
    elif action_profile_revision is not None:
        frappe.throw('نسخه الگو بدون مجموعه صریح مجوز تخصصی معتبر نیست.')
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    frappe.db.sql('select name from tabUser where name=%s for update', (row.user,))
    record = frappe.get_doc('ASOUD Access Assignment', row.name, for_update=True)
    if str(record.modified) != token:
        frappe.throw('دسترسی تغییر کرده است؛ دوباره بارگذاری کنید.', frappe.TimestampMismatchError)
    if profile:
        selected = get_profile(company, profile)
        if selected['readonly']:
            frappe.throw('پروفایل قدیمی بدون دفتر قابل اعمال نیست.')
    if action_profile_revision is not None:
        if not profile:
            frappe.throw('الگوی ذخیره‌شده را انتخاب کنید.')
        saved = frappe.get_doc('ASOUD Role Definition', profile, for_update=True)
        if (saved.company != company or not saved.enabled or not saved.template_key
                or str(saved.modified) != action_profile_revision):
            frappe.throw('الگوی ذخیره‌شده تغییر کرده است؛ نسخه جدید را بازبینی کنید.', frappe.TimestampMismatchError)
    wanted = normalize(grants)
    changed = {}
    native_changed = True
    if explicit:
        from asoud_erp.services.office_permission_scope import action_assignment

        live = action_assignment(row.user, company, lock=True)
        if not live or live.name != record.name or live.employee != employee:
            frappe.throw('تخصیص فعال این حساب و دفتر معتبر نیست.', frappe.PermissionError)
        try:
            before = actions.assigned(live.action_permissions_json)
        except (TypeError, ValueError):
            frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', record.name)
            frappe.throw('داده مجوز تخصصی تخصیص نیازمند بررسی مدیر است.')
        changed = actions.delta(before, action_permissions)
        if action_profile_revision is not None:
            _, saved_actions = actions.template(saved.template_permissions)
            if action_permissions != saved_actions:
                frappe.throw('مجوزهای ارسالی با نسخه ذخیره‌شده الگو یکسان نیست.')
        current = get_account(company, employee)
        native_changed = ({key: sorted(value) for key, value in current['grants'].items() if value}
                          != {key: value for key, value in wanted.items() if value})
        if not native_changed and not any(changed.values()) and (record.managed_role or None) == (profile or None):
            return current
    if frappe.session.user != 'Administrator':
        # Delegates may copy only native rights that they hold in this office.
        from asoud_erp.services.office_permission_scope import has_grant

        for key, native_actions in wanted.items():
            dt, _, level = key.partition('::')
            if any(not has_grant(frappe.session.user, company, dt, a, int(level or 0)) for a in native_actions):
                frappe.throw('نمی‌توانید مجوزی فراتر از دسترسی خود در این دفتر بدهید.', frappe.PermissionError)
    allowed = {r['doctype']: r for r in catalog()} if native_changed else {}
    existing = frappe.get_all('Custom DocPerm', filters={'role': row.native_role},
        fields=['parent', 'permlevel'], limit_page_length=0) if native_changed else []
    native_keys = set(wanted) | {p.parent + (f'::{p.permlevel}' if p.permlevel else '') for p in existing}
    for key in sorted(native_keys) if native_changed else ():
        dt, _, level = key.partition('::')
        if dt not in allowed:
            frappe.throw('مجوز ذخیره‌شده نیازمند بازبینی است؛ حذف خودکار انجام نشد.')
        level = int(level or 0)
        if not frappe.db.exists('Custom DocPerm', {'parent': dt, 'role': row.native_role, 'permlevel': level}):
            add_permission(dt, row.native_role, permlevel=level)
        for action in (*MEDIUM_ACTIONS, 'submit', 'cancel', 'amend', 'share', 'export', 'import', 'report'):
            update_permission_property(dt, row.native_role, level, action,
                int(action in wanted.get(key, [])), validate=False)
        frappe.clear_cache(doctype=dt)
        if explicit:
            frappe.db.after_commit.add(lambda doctype=dt: frappe.clear_cache(doctype=doctype))
    record.managed_role = profile or None
    if any(changed.values()):
        with actions.writing(record, actions.assignment_json(action_permissions)):
            record.save(ignore_permissions=True)
        security_audit.record('access.action_assignment_change', company=company,
            target_type=record.doctype, target=record.name, strict=True,
            details={**changed, 'target_user': row.user, 'profile': profile,
                     'profile_revision': action_profile_revision, 'previous_revision': token,
                     'revision': str(record.modified), 'request_ref': frappe.flags.get('asoud_action_receipt')})
    else:
        record.save(ignore_permissions=True)
    frappe.clear_cache(user=row.user)
    if explicit and native_changed:
        frappe.db.after_commit.add(lambda: frappe.clear_cache(user=row.user))
    if not any(changed.values()):
        security_audit.record('access.account_save', company=company, target_type='User', target=row.user)
    return get_account(company, employee)


def list_accounts(company):
    from asoud_erp.services.personnel_representation import enabled as representation_is_enabled

    gate(company)
    representation_enabled = (
        frappe.session.user == 'Administrator'
        and representation_is_enabled()
    )
    rows = frappe.get_all('Employee', filters={'company': company, 'status': 'Active'},
        fields=['name', 'employee_name', 'employee_number', 'designation', 'department', 'user_id',
                'cell_number', 'personal_email', 'company_email'],
        order_by='employee_name asc', limit_page_length=500)
    users = [row.user_id for row in rows if row.user_id]
    profiles = {(row.employee, row.user): row.managed_role for row in frappe.get_all(
        'ASOUD Access Assignment', filters={'company': company, 'user': ['in', users or ['']]},
        fields=['employee', 'user', 'managed_role'], limit_page_length=0)}
    user_rows = frappe.get_all('User', filters={'name': ['in', users or ['']]},
        fields=['name', 'enabled'], limit_page_length=0)
    enabled = {row.name: bool(row.enabled) for row in user_rows}
    states = {}
    if users and frappe.db.table_exists('ASOUD Account State'):
        states = {row.user: bool(row.activation_pending) for row in frappe.get_all(
            'ASOUD Account State', filters={'user': ['in', users]},
            fields=['user', 'activation_pending'], limit_page_length=0)}
    for row in rows:
        row['contact_methods'] = [method for method in ('mobile', 'email') if registered_contact(row, method)]
        for field in ('cell_number', 'personal_email', 'company_email'):
            row.pop(field, None)
        user = row.user_id
        row['profile'] = profiles.get((row.name, user))
        row['account_status'] = ('no_account' if not user else
            'disabled' if not enabled.get(user, False) else
            'pending' if states.get(user, False) else 'active')
        row['can_represent'] = representation_enabled and row['account_status'] == 'active' and user != 'Administrator'
    return rows


def registered_contact(doc, method):
    from asoud_erp.services.credential_policy import normalize_email, normalize_mobile

    try:
        if method == 'mobile':
            return normalize_mobile(doc.get('cell_number')) or ''
        if method == 'email':
            for field in ('personal_email', 'company_email'):
                try:
                    if email := normalize_email(doc.get(field)):
                        return email
                except ValueError:
                    continue
    except ValueError:
        pass
    return ''


def create_account(company, employee, contact=None, method='email', invite=False, delivery=None,
                   *, username=None, channels=None, profile=None, grants=None, profile_revision=None):
    from asoud_erp.services.credential_policy import normalize_email, normalize_mobile

    doc = person(company, employee)
    channel_flow = username is not None or channels is not None
    if channel_flow:
        from asoud_erp.services import office_account_invitation

        channels = office_account_invitation.validate_channels(doc, channels)
        username = username.strip().lower() if isinstance(username, str) else ''
        if not re.fullmatch(r'[a-z][a-z0-9_]{2,39}', username) or username in {'administrator', 'guest'}:
            frappe.throw('نام کاربری باید ۳ تا ۴۰ نویسه باشد، با حرف انگلیسی آغاز شود و فقط حرف، عدد یا زیرخط داشته باشد.')
        if frappe.db.exists('User', {'username': username}):
            frappe.throw('این نام کاربری قبلاً ثبت شده است.')
    if delivery not in (None, 'manual_code') or (delivery and not invite):
        frappe.throw('روش تحویل دعوت‌نامه معتبر نیست.')
    use_registered_contact = contact is None
    if use_registered_contact:
        contact = registered_contact(doc, method)
    if doc.user_id:
        frappe.throw('این پرونده حساب دارد؛ از جزئیات حساب استفاده کنید.')
    try:
        if channel_flow:
            mobile = ''
            login = username + '@users.asoud.invalid'
        elif method == 'mobile':
            mobile = normalize_mobile(contact)
            if not mobile:
                raise ValueError('شماره موبایل الزامی است.')
            login = mobile + '@users.asoud.invalid'
        elif method == 'email':
            mobile = ''
            login = normalize_email(contact)
            if not login:
                raise ValueError('ایمیل ورود الزامی است.')
        else:
            raise ValueError('روش ورود معتبر نیست.')
    except ValueError as exc:
        frappe.throw(str(exc))
    if frappe.db.exists('User', login):
        frappe.throw('این شناسه حساب دارد؛ اتصال آن باید جداگانه توسط مدیر بررسی شود.')
    frappe.db.savepoint('office_account_create')
    try:
        if channel_flow and (profile is not None or grants is not None or profile_revision is not None):
            frappe.db.get_value('Company', company, 'name', for_update=True)
            if profile:
                template = frappe.db.get_value('ASOUD Role Definition',
                    {'name': profile, 'company': company, 'enabled': 1},
                    ['template_key', 'modified'], as_dict=True, for_update=True)
                if not template or not template.template_key or str(template.modified) != profile_revision:
                    frappe.throw('پروفایل این دفتر تغییر کرده یا معتبر نیست؛ دوباره انتخاب کنید.',
                                 frappe.TimestampMismatchError)
            elif profile_revision is not None:
                frappe.throw('نسخهٔ پروفایل بدون انتخاب پروفایل معتبر نیست.')
            if not isinstance(grants, dict):
                frappe.throw('جدول مجوزهای حساب معتبر نیست.')
            grants = normalize(grants)
            for key, chosen in grants.items():
                parent, separator, _ = key.partition('::')
                if separator and not set(chosen).issubset(grants.get(parent, [])):
                    frappe.throw('برای مجوز جزئیات باید مجوز متناظر سند هم انتخاب شود.')
        # Native Employee linking never creates a new Employee or a personnel profile.
        live_employee = frappe.db.get_value('Employee', employee,
            ['user_id', 'company', 'status', 'cell_number', 'personal_email', 'company_email'],
            as_dict=True, for_update=True)
        if not live_employee or live_employee.company != company or live_employee.status != 'Active':
            frappe.throw('پروندهٔ پرسنلی فعال در این دفتر پیدا نشد.', frappe.PermissionError)
        if live_employee.user_id:
            frappe.throw('این پرونده هم‌زمان به حساب دیگری متصل شده است.')
        if channel_flow:
            office_account_invitation.validate_channels(live_employee, channels)
        role = account_role(login, company)
        frappe.get_doc({'doctype': 'Role', 'role_name': role, 'desk_access': 1}).insert(ignore_permissions=True)
        user = frappe.get_doc({'doctype': 'User', 'email': login, 'first_name': doc.first_name,
            'last_name': doc.last_name, 'mobile_no': mobile or None, 'send_welcome_email': 0,
            'user_type': 'System User', 'roles': [{'role': 'Employee'}]})
        if channel_flow:
            user.username = username
        user.insert(ignore_permissions=True)
        doc.user_id = user.name
        # A global Employee/Department User Permission would also restrict a later
        # HR grant to self. Personal scope is enforced by native Employee policies
        # and the office boundary, not a permanent filter across every DocType.
        doc.create_user_permission = 0
        doc.save(ignore_permissions=True)
        from frappe.permissions import add_user_permission

        add_user_permission('Company', company, user.name, ignore_permissions=True)
        frappe.get_doc({'doctype': 'ASOUD Access Assignment', 'user': user.name,
            'company': company, 'employee': employee, 'native_role': role}).insert(ignore_permissions=True)
        user.reload()
        user.save(ignore_permissions=True)
        state = account_state.ensure(user.name)
        state.activation_pending = 1
        state.save(ignore_permissions=True)
        result = get_account(company, employee)
        if channel_flow and (profile is not None or grants is not None):
            result = save_account_access(company, employee, grants, result['token'], profile)
        if invite and not channel_flow:
            result['activation'] = invite_account(company, employee, registered=use_registered_contact,
                                                  delivery=delivery)
        security_audit.record('access.account_create', company=company, target_type='User', target=user.name)
        if channel_flow:
            result['login'] = user.name
        return result
    except Exception:
        frappe.db.rollback(save_point='office_account_create')
        raise


def invite_account(company, employee, registered=False, delivery=None):
    from asoud_erp.services import account_recovery
    from asoud_erp.services.hr_onboarding import _activate

    doc, row = assignment(company, employee)
    account_state.ensure(row.user, lock=True)
    user = frappe.get_doc('User', row.user, for_update=True)
    if not user.enabled or row.user in {'Administrator', 'Guest'}:
        frappe.throw('ارسال دعوت برای این حساب مجاز نیست.', frappe.PermissionError)
    if account_recovery._throttle(f'asoud_office_invite:{row.user}'):
        frappe.throw('تعداد تلاش‌های دعوت زیاد است؛ بعداً دوباره تلاش کنید.')
    if delivery == 'manual_code':
        return _activate(row.user, '', 'manual_code', company=company)
    if delivery is not None:
        frappe.throw('روش تحویل دعوت‌نامه معتبر نیست.')
    if frappe.db.get_value('User', row.user, 'last_login'):
        frappe.throw('این حساب قبلاً وارد شده است؛ از مسیر بازیابی رمز استفاده کنید.')
    if registered:
        is_mobile = row.user.endswith('@users.asoud.invalid')
        recipient = registered_contact(doc, 'mobile' if is_mobile else 'email')
        login = row.user.removesuffix('@users.asoud.invalid')
        if not recipient or recipient != login:
            frappe.throw('اطلاعات تماس پرونده با شناسه ورود حساب یکسان نیست؛ پرونده را بررسی کنید.')
        if not is_mobile:
            return _activate(row.user, recipient, 'invite', include_login=True)

        from frappe.core.doctype.sms_settings.sms_settings import get_headers, send_request

        settings = frappe.get_single('SMS Settings')
        if not (settings.sms_gateway_url and settings.use_post and settings.receiver_parameter
                and settings.message_parameter and settings.sms_gateway_url.startswith('https://')):
            frappe.throw('برای ارسال دعوت‌نامه پیامکی، درگاه امن پیامک با روش POST باید تنظیم شود.')
        activation = _activate(row.user, '', 'temporary_password')
        payload = {p.parameter: p.value for p in settings.get('parameters') if not p.header}
        payload.update({
            settings.receiver_parameter: recipient,
            settings.message_parameter: (f"آسود | نام کاربری: {login}\n"
                f"رمز موقت: {activation['temporary_password']}\n"
                f"اعتبار: {activation['expires_in_hours']} ساعت؛ پس از ورود رمز را تغییر دهید."),
        })
        try:
            status = send_request(settings.sms_gateway_url, payload, get_headers(settings), use_post=True)
            if not 200 <= status < 300:
                raise ValueError('SMS not accepted')
        except Exception:
            frappe.throw('درگاه پیامک دعوت‌نامه را نپذیرفت. تنظیمات ارسال را بررسی کنید.')
        security_audit.record('account.invitation_send', company=company, target_type='User', target=row.user)
        return {'method': 'sms', 'sent_to': '***' + recipient[-4:]}
    if row.user.endswith('@users.asoud.invalid'):
        # Existing one-time temporary-password delivery; never pretend SMS was sent.
        return _activate(row.user, '', 'temporary_password')
    return _activate(row.user, row.user, 'invite')


def legacy_report(company):
    gate(company)
    people = list_accounts(company)
    users = [row.user_id for row in people if row.user_id]
    return {'assignments': frappe.get_all('ASOUD Access Assignment',
        filters={'user': ['in', users or ['']], 'company': ['is', 'not set']},
        fields=['name', 'user', 'managed_role', 'native_role'], limit_page_length=500),
        'profiles': [row for row in list_profiles(company)['profiles'] if row['readonly']],
        'notice': 'دفتر مجوزهای سراسری قبلی مشخص نیست؛ هیچ انتقال یا حذفی انجام نشده است.'}
