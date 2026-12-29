"""Fail-closed reset of owned setup data, never a database/ledger wipe."""
import hashlib
import json

import frappe
from frappe.utils import cint, get_datetime, now_datetime
from frappe.utils.password import check_password

from asoud_erp.services import account_state, security_audit
from asoud_erp.services.system_admin import is_system_admin

CONFIG = 'asoud_allow_setup_reset'
LIMIT = 2000
BUSY_KEY = 'asoud_setup_reset_busy'
RECEIPT_TTL = 86400
RESET_POLICY_VERSION = 6
COMPANY_DATA = ('ASOUD Office Role Assignment', 'ASOUD Personnel Record',
    'ASOUD Organization Chart', 'ASOUD Document Template', 'ASOUD Party Profile',
    'ASOUD Company Setup', 'Employee', 'Department', 'ASOUD Form', 'ASOUD Workflow Definition')
NATIVE_COMPANY_DATA = ('Account', 'Cost Center', 'Warehouse', 'Sales Taxes and Charges Template',
    'Purchase Taxes and Charges Template', 'Item Tax Template')
PRESERVED = ['شناسهٔ حساب مدیر، نام کاربری، رمز و دسترسی مدیر سیستم',
    'نقش‌ها و تنظیمات ضروری سیستمی و سوابق امنیتی', 'اطلاعات دفاتر خارج از محدودهٔ تأییدشده']


def access(require_enabled=True):
    if not is_system_admin():
        frappe.throw('بازنشانی فقط پس از ورود مدیر سیستم مجاز است.', frappe.PermissionError)
    if require_enabled and not cint(frappe.conf.get(CONFIG)):
        frappe.throw('بازنشانی موقت روی این سرور فعال نشده است؛ مدیر سرور باید آن را صریحاً فعال کند.')
    return frappe.session.user


def rows(doctype, filters, order_by='name asc'):
    if not frappe.db.exists('DocType', doctype):
        return []
    result = frappe.get_all(doctype, filters=filters, fields=['name', 'modified'],
        order_by=order_by, limit_page_length=LIMIT + 1)
    if len(result) > LIMIT:
        frappe.throw('حجم اطلاعات برای بازنشانی موقت بیش از حد مجاز است؛ پاک‌سازی باید روی سرور بررسی شود.')
    return [dict(row) for row in result]


def _collect(actor, include_access_blockers=False):
    offices = frappe.get_all('ASOUD Company Setup', pluck='company', limit_page_length=LIMIT + 1)
    if len(offices) > LIMIT:
        frappe.throw('تعداد دفاتر برای بازنشانی موقت بیش از حد مجاز است.')
    companies = rows('Company', {'name': ['in', offices or ['']], 'owner': actor}, 'lft desc')
    names = [row['name'] for row in companies]
    groups = {'Company': companies}
    blockers = []
    scope = {'company': ['in', names or ['']]}
    # Calendar records are retained, not treated as disposable onboarding data.
    # Include native/dynamic references and file/notification children in the digest.
    for doctype in ('ASOUD Calendar Scope', 'ASOUD Calendar Holiday'):
        groups[doctype] = rows(doctype, scope)
        if groups[doctype]:
            blockers.append('سوابق تقویم محفوظ است؛ تعیین تکلیف توسط مالک از تقویم شخصی/سازمانی و بررسی وابستگی در رکوردهای زیر لازم است. لغو رویداد به معنی حذف سابقه نیست.')
    bound_events = frappe.get_all('ASOUD Calendar Scope', filters=scope, pluck='event', limit_page_length=LIMIT + 1)
    native_events = frappe.get_all('Event', filters={'reference_doctype': 'Company', 'reference_docname': ['in', names or ['']]}, pluck='name', limit_page_length=LIMIT + 1)
    event_names = sorted(set(bound_events + native_events) - {None, ''})
    groups['Event'] = rows('Event', {'name': ['in', event_names or ['']]})
    from asoud_erp.services.working_calendar import _bound_lists
    lists = set()
    for company in names:
        lists.update(_bound_lists(company)[0])
    groups['Holiday List'] = rows('Holiday List', {'name': ['in', sorted(lists) or ['']]})
    groups['Calendar File'] = rows('File', {'attached_to_doctype': 'Event', 'attached_to_name': ['in', event_names or ['']]})
    groups['Calendar Notification'] = rows('Notification Log', {'document_type': 'Event', 'document_name': ['in', event_names or ['']]})
    if event_names:
        blockers.append('جلسه یا رویداد بومی وابسته وجود دارد؛ حذف خودکار Event مشترک یا دارای سابقه ممنوع است. رکورد اصلی و پیوست‌ها باید با حفظ سابقه بررسی شوند.')
    if lists:
        blockers.append('تقویم کاری بومی وابسته وجود دارد؛ انتساب شرکت، پرسنل و شیفت و سوابق پردازش‌شده باید پیش از بازنشانی بررسی شوند. تقویم مشترک حذف نمی‌شود.')
    for doctype in (*COMPANY_DATA, *NATIVE_COMPANY_DATA):
        order = 'lft desc' if doctype == 'Department' else 'name asc'
        groups[doctype] = rows(doctype, scope, order)
    personal = rows('ASOUD Party Profile', {'user': actor})
    if any(frappe.db.get_value('ASOUD Party Profile', r['name'], 'company') not in [None, '', *names] for r in personal):
        blockers.append('مشخصات مدیر به دفتر دیگری متصل است؛ حذف خودکار متوقف شد.')
    groups['ASOUD Party Profile'] = list({r['name']: r for r in [*groups['ASOUD Party Profile'], *personal]}.values())
    profile_names = [r['name'] for r in groups['ASOUD Party Profile']]
    # Shared identities are deleted after the profiles, before the companies;
    # one used by a profile outside the group blocks the whole reset.
    identities = rows('ASOUD Person Identity', {'organization': ['in', names or ['']]})
    identity_names = [r['name'] for r in identities]
    if identity_names:
        outside = frappe.get_all('ASOUD Party Profile',
            filters={'person_identity': ['in', identity_names], 'name': ['not in', profile_names or ['']]},
            pluck='name', limit_page_length=1)
        if outside:
            blockers.append('هویت مشترک به پرونده‌ای خارج از محدودهٔ بازنشانی متصل است؛ حذف خودکار مجاز نیست.')
    groups['ASOUD Person Identity'] = identities
    floating_details = rows('ASOUD Floating Detail', {'linked_doctype': 'ASOUD Party Profile',
        'linked_document': ['in', profile_names or ['']]})
    detail_names = [row['name'] for row in floating_details]
    used_details = set()
    if detail_names:
        used_details.update(frappe.get_all('GL Entry',
            filters={'party_type': 'ASOUD Floating Detail', 'party': ['in', detail_names]},
            pluck='party', distinct=True, order_by='party asc'))
        if frappe.db.has_column('GL Entry', 'floating_detail'):
            used_details.update(frappe.get_all('GL Entry',
                filters={'floating_detail': ['in', detail_names]},
                pluck='floating_detail', distinct=True, order_by='floating_detail asc'))
    if used_details:
        blockers.append('حساب تفصیلی وابسته دارای تراکنش مالی است؛ حذف خودکار مجاز نیست.')
    groups['ASOUD Floating Detail'] = [row for row in floating_details if row['name'] not in used_details]
    fiscal_names = frappe.get_all('Fiscal Year Company', filters={'company': ['in', names or ['']]}, pluck='parent')
    groups['Fiscal Year'] = rows('Fiscal Year', {'name': ['in', fiscal_names or ['']]})
    for row in groups['Fiscal Year']:
        linked = set(frappe.get_all('Fiscal Year Company', filters={'parent': row['name']}, pluck='company'))
        if not linked - set(names) and frappe.db.get_value('Fiscal Year', row['name'], 'owner') != actor:
            blockers.append('سال مالی دفتر متعلق به حساب دیگری است؛ پاک‌سازی خودکار آن مجاز نیست.')
    # Internal graphs and immutable revisions are technical children, not business submissions.
    for parent, children, field in (
        ('ASOUD Workflow Definition', ('ASOUD Workflow Transition', 'ASOUD Workflow Stage'), 'workflow_definition'),
        ('ASOUD Form', ('ASOUD Form Revision',), 'form'),
    ):
        for child in children:
            groups[child] = rows(child, {field: ['in', [r['name'] for r in groups[parent]] or ['']]})
    groups['Version'] = []
    for doctype in ('ASOUD Workflow Definition', 'ASOUD Workflow Stage', 'ASOUD Workflow Transition'):
        groups['Version'].extend(rows('Version', {'ref_doctype': doctype,
            'docname': ['in', [r['name'] for r in groups[doctype]] or ['']]}))
    if len(groups['Version']) > LIMIT:
        frappe.throw('سوابق ویرایش بیش از حد مجاز بازنشانی موقت است؛ پاک‌سازی باید بررسی شود.')
    if frappe.db.exists('ASOUD Workflow Instance',
            {'workflow_definition': ['in', [r['name'] for r in groups['ASOUD Workflow Definition']] or ['']]}):
        blockers.append('دفتر دارای سابقهٔ اجرای گردش‌کار است؛ ابتدا سوابق وابسته باید جداگانه بررسی شوند.')
    employee_names = [r['name'] for r in groups['Employee']]
    users = set(frappe.get_all('Employee', filters={'name': ['in', employee_names or ['']]}, pluck='user_id'))
    users.update(frappe.get_all('ASOUD Company Setup', filters=scope, pluck='first_hr_user'))
    users.discard(None)
    users -= {actor, 'Administrator', 'Guest', ''}
    owned_users = frappe.get_all('User', filters={'name': ['in', sorted(users) or ['']], 'owner': actor}, pluck='name')
    protected = set(frappe.get_all('Has Role', filters={'parent': ['in', owned_users or ['']],
        'parenttype': 'User', 'role': 'System Manager'}, pluck='parent'))
    if protected:
        blockers.append('یکی از حساب‌های وابسته مدیر سیستم است؛ حذف خودکار آن مجاز نیست.')
    owned_users = sorted(set(owned_users) - protected)
    # A user identity is global. Never remove an owned account that still has
    # employment or explicit permission in a company outside this reset.
    for doctype, field in (('Employee', 'user_id'), ('ASOUD Access Assignment', 'user'),
                          ('ASOUD Office Role Assignment', 'user')):
        if frappe.db.exists(doctype, {field: ['in', owned_users or ['']],
                                     'company': ['not in', names or ['']]}):
            blockers.append('حساب وابسته در دفتر دیگری عضویت یا دسترسی دارد؛ حذف خودکار مجاز نیست.')
    if frappe.db.exists('User Permission', {'user': ['in', owned_users or ['']],
            'allow': 'Company', 'for_value': ['not in', names or ['']]}):
        blockers.append('حساب وابسته مجوز دفتر دیگری دارد؛ حذف خودکار مجاز نیست.')
    groups['User'] = rows('User', {'name': ['in', owned_users or ['']]})
    for doctype in ('ASOUD Account State', 'ASOUD Account Token'):
        subjects = [actor, *owned_users] if doctype == 'ASOUD Account Token' else owned_users
        groups[doctype] = rows(doctype, {'user': ['in', subjects or ['']]})
    # Ownership alone is not company scope: one administrator may own many offices.
    # Companyless technical definitions require explicit migration/review and stay intact.
    roles = rows('ASOUD Role Definition', {'owner': actor, 'is_system': 0,
        'company': ['in', names or ['']], 'template_key': ['is', 'set']})
    groups['ASOUD Role Definition'] = roles
    codes = [r['name'] for r in roles]
    if frappe.db.exists('ASOUD Role Definition', {'company': ['in', names or ['']],
            'name': ['not in', codes or ['']]}):
        blockers.append('پروفایل یا نقش این دفتر مالکیت تأییدشده برای بازنشانی ندارد؛ ابتدا وابستگی را بازبینی کنید.')
    role_rows = frappe.get_all('ASOUD Role Definition', filters={'name': ['in', codes or ['']]},
        fields=['name', 'role_profile', 'parent_role'], limit_page_length=LIMIT)
    access_blockers = []
    profiles = [r.role_profile for r in role_rows if r.role_profile]
    # role_profile_name is nullable: Frappe turns `in ('')` into ifnull(col, '') in (''), which would
    # match every user without a profile. With no profiles there is nothing to protect, so skip.
    outside_profiles = frappe.get_all('User', filters={'role_profile_name': ['in', profiles],
        'name': ['not in', [actor, *owned_users]]}, fields=['name', 'role_profile_name']) if profiles else []
    if outside_profiles:
        blockers.append('نقش اختصاصی شما به حسابی خارج از محدوده متصل است؛ ابتدا وابستگی را بررسی کنید.')
        for u in outside_profiles:
            matched = next((r.name for r in role_rows if r.role_profile == u.role_profile_name), '')
            access_blockers.append({'user': u.name, 'role': matched, 'native_role': ''})
    groups['Role Profile'] = rows('Role Profile', {'name': ['in', profiles or ['']]})
    groups['ASOUD Access Assignment'] = rows('ASOUD Access Assignment', scope)
    from asoud_erp.services.office_permission_profiles import account_role
    adapter_roles = set()
    role_by_adapter = {}
    for assignment in frappe.get_all('ASOUD Access Assignment',
            filters=scope, fields=['managed_role', 'user', 'native_role', 'company']):
        expected = {account_role(assignment.user, assignment.company)}
        if assignment.native_role not in expected:
            blockers.append('یک مجوز اختصاصی با نقش سیستمی سازگار نیست؛ حذف خودکار متوقف شد.')
        else:
            adapter_roles.add(assignment.native_role)
            role_by_adapter[assignment.native_role] = assignment.managed_role
    groups['Role'] = rows('Role', {'name': ['in', sorted(adapter_roles) or ['']]})
    groups['Custom DocPerm'] = rows('Custom DocPerm', {'role': ['in', sorted(adapter_roles) or ['']]})
    outside_roles = frappe.get_all('Has Role', filters={'role': ['in', sorted(adapter_roles) or ['']],
        'parenttype': 'User', 'parent': ['not in', [actor, *owned_users]]}, fields=['parent as user', 'role'])
    if outside_roles:
        blockers.append('مجوز اختصاصی نقش به کاربر خارج از محدوده متصل است؛ حذف خودکار مجاز نیست.')
        for hr in outside_roles:
            access_blockers.append({'user': hr.user, 'role': role_by_adapter.get(hr.role, hr.role), 'native_role': hr.role})
    outside_assignments = frappe.get_all('ASOUD Access Assignment',
        filters={'name': ['in', [r['name'] for r in groups['ASOUD Access Assignment']] or ['']],
                 'user': ['not in', [actor, *owned_users]]},
        fields=['user', 'managed_role', 'native_role'])
    outside_assignments += frappe.get_all('ASOUD Access Assignment',
        filters={'managed_role': ['in', codes or ['']],
                 'name': ['not in', [r['name'] for r in groups['ASOUD Access Assignment']] or ['']]},
        fields=['user', 'managed_role', 'native_role'])
    if outside_assignments:
        blockers.append('نقش اختصاصی به حساب دیگری دسترسی داده است؛ حذف این دسترسی بدون بررسی مجاز نیست.')
        for oa in outside_assignments:
            access_blockers.append({'user': oa.user, 'role': oa.managed_role, 'native_role': oa.native_role or ''})
    deduped_access = []
    seen_access = set()
    for item in access_blockers:
        key = (item['user'], item['role'], item.get('native_role', ''))
        if key not in seen_access:
            seen_access.add(key)
            deduped_access.append(item)
    groups['User Permission'] = rows('User Permission', {'allow': 'Company', 'for_value': ['in', names or ['']]})
    # Do not erase operational records: a real linked record blocks the whole reset.
    # The identity has no company field of its own; its organization link is in scope.
    allowed = set(COMPANY_DATA) | set(NATIVE_COMPANY_DATA) | {
        'Company', 'ASOUD Person Identity', 'ASOUD Access Assignment', 'ASOUD Role Definition'}
    links = frappe.get_all('DocField', filters={'fieldtype': 'Link', 'options': 'Company'}, fields=['parent', 'fieldname'])
    links += frappe.get_all('Custom Field', filters={'fieldtype': 'Link', 'options': 'Company'}, fields=['dt as parent', 'fieldname'])
    seen = set()
    for link in links:
        if link.parent in allowed or link.parent in seen:
            continue
        meta = frappe.get_meta(link.parent)
        if meta.istable or meta.issingle or meta.is_virtual:
            continue
        if frappe.db.exists(link.parent, {link.fieldname: ['in', names or ['']]}):
            blockers.append(f'اطلاعات عملیاتی یا وابستگی پشتیبانی‌نشده وجود دارد: {frappe._(link.parent)}')
            seen.add(link.parent)
    # Native HR dependencies without a direct company link must not be orphaned.
    for link in frappe.get_all('DocField', filters={'fieldtype': 'Link', 'options': 'Employee'}, fields=['parent', 'fieldname']):
        if link.parent in allowed or link.parent in seen:
            continue
        meta = frappe.get_meta(link.parent)
        if not meta.istable and not meta.issingle and not meta.is_virtual and frappe.db.exists(
                link.parent, {link.fieldname: ['in', employee_names or ['']]}):
            blockers.append(f'پرسنل دارای سوابق وابسته است: {frappe._(link.parent)}')
            seen.add(link.parent)
    # Delete tree children first; never clear an outside employee/role parent link.
    for doctype, parent_field in (('Employee', 'reports_to'), ('ASOUD Role Definition', 'parent_role')):
        indexed = {r['name']: r for r in groups[doctype]}
        parents = {r.name: r.get(parent_field) for r in frappe.get_all(doctype,
            filters={'name': ['in', list(indexed) or ['']]}, fields=['name', parent_field], limit_page_length=LIMIT)}
        ordered = []
        while parents:
            leaves = [name for name in parents if name not in set(parents.values())]
            if not leaves:
                blockers.append('رابطهٔ دوری در اطلاعات وجود دارد؛ بازنشانی خودکار ممکن نیست.')
                break
            for name in leaves:
                ordered.append(indexed[name])
                parents.pop(name)
        if not parents:
            groups[doctype] = ordered
    # Account identity/profile token participates in the stale-preview check.
    profile = frappe.db.get_value('User', actor, 'modified')
    state_token = frappe.db.get_value('ASOUD Account State', actor, 'modified')
    digest = hashlib.sha256(json.dumps([RESET_POLICY_VERSION, actor, groups, str(profile), str(state_token)],
        sort_keys=True, default=str).encode()).hexdigest()
    if include_access_blockers:
        return groups, list(dict.fromkeys(blockers)), digest, deduped_access
    return groups, list(dict.fromkeys(blockers)), digest


def preview():
    actor = access()
    job = frappe.cache.get_value(f'asoud_setup_reset_latest:{actor}', expires=True)
    if job:
        receipt = _receipt(job)
        if not receipt or receipt.get('state') in {'queued', 'running'}:
            return {'job': job}
    groups, blockers, digest, access_blockers = _collect(actor, include_access_blockers=True)
    token = frappe.generate_hash(length=40)
    frappe.cache.set_value(f'asoud_setup_reset:{token}', {'actor': actor, 'digest': digest}, expires_in_sec=300)
    return {'token': token, 'companies': [r['name'] for r in groups['Company']],
        'counts': {key: len(value) for key, value in groups.items() if value},
        'blockers': blockers,
        'calendar_dependencies': [dict(type=kind, name=row['name'],
            route='/app/' + {'Event': 'event', 'Holiday List': 'holiday-list', 'Calendar File': 'file',
                'Calendar Notification': 'notification-log', 'ASOUD Calendar Scope': 'asoud-calendar-scope',
                'ASOUD Calendar Holiday': 'asoud-calendar-holiday'}[kind] + '/' + row['name'])
            for kind in ('Event', 'Holiday List', 'Calendar File', 'Calendar Notification', 'ASOUD Calendar Scope', 'ASOUD Calendar Holiday')
            for row in groups.get(kind, [])],
        'blocking_roles': access_blockers,
        'blocking_users': sorted(list({b['user'] for b in access_blockers if b.get('user')})),
        'access_blockers': access_blockers,
        'preserved': PRESERVED}


def _execute(actor, expected_digest):
    if access() != actor:
        frappe.throw('حساب پردازش با تأیید بازنشانی مطابقت ندارد.', frappe.PermissionError)
    job = getattr(frappe.flags, 'asoud_setup_reset_job', None)
    receipt = _receipt(job) if job else None
    if (getattr(frappe.flags, 'asoud_setup_reset_worker', False) is not True or not receipt
            or receipt.get('job') != job or receipt.get('actor') != actor or receipt.get('state') != 'running'
            or receipt.get('digest') != expected_digest):
        frappe.throw('بازنشانی فقط در پردازش تأییدشدهٔ همین حساب اجرا می‌شود.', frappe.PermissionError)
    frappe.db.sql('select name from tabRole where name=%s for update', ('System Manager',))
    groups, blockers, digest = _collect(actor)
    if blockers or expected_digest != digest:
        frappe.throw('اطلاعات یا وابستگی‌ها تغییر کرده‌اند؛ پیش‌نمایش تازه را بررسی کنید.')
    frappe.db.savepoint('asoud_setup_reset')
    previous_scope = getattr(frappe.flags, 'asoud_setup_reset_scope', None)
    companies = [r['name'] for r in groups['Company']]
    frappe.flags.asoud_setup_reset_scope = {'actor': actor, 'job': job, 'digest': digest,
        'companies': tuple(companies),
        'targets': {key: tuple(row['name'] for row in value) for key, value in groups.items()}}
    try:
        settings = frappe.get_single('ASOUD Settings')
        companies = [r['name'] for r in groups['Company']]
        if settings.first_office_company in companies:
            for field in ('first_office_company', 'first_office_created_by', 'first_office_created_on'):
                settings.set(field, None)
            settings.save(ignore_permissions=True)
        # Break the form/revision cycle through the existing storage boundary.
        from asoud_erp.api.v1.forms import store
        for row in groups['ASOUD Form']:
            doc = frappe.get_doc('ASOUD Form', row['name'])
            doc.active_revision = None
            store(doc)
        for row in groups['ASOUD Workflow Definition']:
            doc = frappe.get_doc('ASOUD Workflow Definition', row['name'])
            if doc.get('source_form') or doc.get('source_revision'):
                scope = frappe.flags.asoud_setup_reset_scope['targets']
                if (doc.source_form not in scope['ASOUD Form']
                        or doc.source_revision not in scope['ASOUD Form Revision']):
                    frappe.throw('منبع گردش‌کار خارج از محدودهٔ بازنشانی است؛ حذف متوقف شد.')
                doc.flags.submission_source_service = True
                doc.source_form = doc.source_revision = None
                doc.save(ignore_permissions=True)
        for row in groups['Fiscal Year']:
            year = frappe.get_doc('Fiscal Year', row['name'])
            remaining = [r for r in year.companies if r.company not in companies]
            if remaining:
                year.set('companies', remaining)
                year.save()
            else:
                frappe.delete_doc('Fiscal Year', year.name, ignore_permissions=True)
        for row in groups['ASOUD Access Assignment']:
            frappe.delete_doc('ASOUD Access Assignment', row['name'], ignore_permissions=True)
        user = frappe.get_doc('User', actor)
        identity = (user.name, user.username, user.email)
        if user.role_profile_name in [r['name'] for r in groups['Role Profile']]:
            user.role_profile_name = None
        user.set('roles', [r for r in user.roles if r.role not in {item['name'] for item in groups['Role']}])
        user.first_name, user.last_name, user.mobile_no = 'مدیر سیستم', None, None
        for field in ('phone', 'birth_date', 'gender', 'bio', 'location', 'user_image'):
            user.set(field, None)
        user.save(ignore_permissions=True)  # Identity, username, native password hash and roles are not rewritten.
        if (user.name, user.username, user.email) != identity:
            frappe.throw('شناسهٔ ورود مدیر نباید هنگام بازنشانی تغییر کند؛ عملیات متوقف شد.')
        state = account_state.ensure(actor, lock=True)
        state.admin_profile_completed_on = None
        state.mobile_verified = state.email_verified = 0
        state.save(ignore_permissions=True)
        order = ('ASOUD Access Assignment', 'ASOUD Office Role Assignment', 'ASOUD Personnel Record',
            'ASOUD Organization Chart', 'ASOUD Workflow Transition', 'ASOUD Workflow Stage',
            'ASOUD Form Revision', 'ASOUD Form', 'Version', 'ASOUD Workflow Definition', 'ASOUD Document Template',
            'ASOUD Floating Detail', 'ASOUD Party Profile', 'ASOUD Person Identity',
            'Employee', 'Department', 'ASOUD Company Setup', 'User Permission',
            'ASOUD Account Token', 'ASOUD Account State', 'User', 'ASOUD Role Definition',
            'Role Profile', 'Custom DocPerm', 'Role', 'Company')
        for doctype in order:
            for row in groups.get(doctype, []):
                if frappe.db.exists(doctype, row['name']):
                    # Explicit authenticated reset authority; business/link guards are never bypassed.
                    previous_delete = frappe.flags.get('asoud_office_template_delete')
                    try:
                        if doctype == 'ASOUD Role Definition':
                            frappe.flags.asoud_office_template_delete = row['name']
                        frappe.delete_doc(doctype, row['name'], ignore_permissions=True)
                    finally:
                        frappe.flags.asoud_office_template_delete = previous_delete
        security_audit.record('onboarding.reset', target_type='User', target=actor,
            strict=True, details={'counts': {key: len(value) for key, value in groups.items()}, 'credentials_preserved': True})
        # A mandatory durable receipt shares the deletion transaction. Unlike
        # best-effort audit logging, failure here must roll the reset back.
        receipt = security_audit.build_row(actor=actor, action='onboarding.reset.completed',
            target_type='Setup Reset', target=frappe.flags.asoud_setup_reset_job,
            occurred_on=now_datetime(), details={'credentials_preserved': True,
                'company_groups': [companies[i:i + 50] for i in range(0, len(companies), 50)]})
        frappe.get_doc(receipt).insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(title='ASOUD setup reset failed', message=frappe.get_traceback())
        frappe.db.rollback(save_point='asoud_setup_reset')
        frappe.clear_messages()
        frappe.throw('بازنشانی به دلیل وابستگی یا قاعدهٔ حذف متوقف شد؛ هیچ حذف جزئی تأیید نشد. مدیر سرور باید وابستگی را بررسی کند.')
    finally:
        frappe.flags.asoud_setup_reset_scope = previous_scope
    frappe.clear_cache(user=actor)
    return {'reset': True}


def _receipt(job):
    return frappe.cache.get_value(f'asoud_setup_reset_job:{job}', expires=True)


def _save_receipt(job, actor, state, message='', digest=None):
    previous = _receipt(job) or {}
    receipt = {'job': job, 'actor': actor, 'state': state, 'message': message,
        'issued_on': now_datetime().isoformat()}
    digest = digest or previous.get('digest')
    if digest:
        receipt['digest'] = digest
    frappe.cache.set_value(f'asoud_setup_reset_job:{job}', receipt, expires_in_sec=RECEIPT_TTL)


def allows_workflow_cleanup(doc):
    from asoud_erp.services.setup_reset_policy import workflow_reset_allowed

    if getattr(frappe.flags, 'asoud_demo_reset', False):
        from asoud_erp.demo import markers as m
        if doc.company == m.COMPANY:
            return True

    if not cint(frappe.conf.get(CONFIG)) or not is_system_admin():
        return False
    job = getattr(frappe.flags, 'asoud_setup_reset_job', None)
    return workflow_reset_allowed(actor=frappe.session.user, job=job,
        worker=getattr(frappe.flags, 'asoud_setup_reset_worker', False),
        receipt=_receipt(job) if job else None, scope=getattr(frappe.flags, 'asoud_setup_reset_scope', None),
        name=doc.name, company=doc.company)


def _committed(job, actor):
    # Locking current read, not an old repeatable-read snapshot: a worker can
    # commit between polling the receipt and querying its native queue state.
    rows = frappe.db.sql('select details from `tabASOUD Security Audit` where action=%s '
        'and actor=%s and target_type=%s and target=%s and result=%s limit 1 lock in share mode',
        ('onboarding.reset.completed', actor, 'Setup Reset', job, 'success'), as_dict=True)
    if not rows:
        return None
    try:
        details = json.loads(rows[0].details or '{}')
    except (TypeError, ValueError):
        details = {}
    from asoud_erp.services.setup_reset_policy import completed_companies

    return {'job': job, 'state': 'completed', 'actor': actor, 'message': 'بازنشانی سرور ثبت شده است.',
        'companies': completed_companies(details)}


def status(job=None, preview_token=None):
    actor = access(require_enabled=False)
    if preview_token is not None:
        if not isinstance(preview_token, str) or len(preview_token) != 40:
            frappe.throw('شناسهٔ پیش‌نمایش برای پیگیری معتبر نیست.')
        authorization = frappe.cache.get_value(f'asoud_setup_reset_authorization:{preview_token}', expires=True)
        if not authorization or authorization.get('actor') != actor:
            frappe.throw('عملیات پذیرفته‌شده‌ای برای این پیش‌نمایش پیدا نشد؛ موفقیتی تأیید نشده است.')
        job = authorization['job']
    if not isinstance(job, str) or not 20 <= len(job) <= 80:
        frappe.throw('شناسهٔ پیگیری بازنشانی معتبر نیست.')
    if completed := _committed(job, actor):
        return completed
    receipt = _receipt(job)
    if not receipt or receipt.get('actor') != actor:
        frappe.throw('وضعیت این عملیات در دسترس نیست؛ هیچ موفقیتی تأیید نشده است. مدیر سرور باید بررسی کند.')
    if receipt.get('state') in {'queued', 'running'}:
        from frappe.utils.background_jobs import get_job_status

        queue_state = get_job_status(f'asoud-setup-reset-{job}')
        if queue_state in {'failed', 'stopped', 'canceled', 'finished'}:
            if completed := _committed(job, actor):
                return completed
            _save_receipt(job, actor, 'failed', 'پردازش متوقف شد و رسید تکمیل وجود ندارد؛ پیش‌نمایش تازه و وضعیت سرور را بررسی کنید.')
            if frappe.cache.get_value(BUSY_KEY) == job:
                frappe.cache.delete_value(BUSY_KEY)
            receipt = _receipt(job)
        elif receipt['state'] == 'queued':
            receipt['message'] = 'در انتظار پردازش سرور؛ پردازشگر صف باید فعال باشد.'
    if receipt.get('state') == 'completed':
        frappe.throw('رسید نهایی حذف از پایگاه داده تأیید نشد؛ عملیات را تکرار نکنید و وضعیت سرور را بررسی کنید.')
    return {key: receipt.get(key) for key in ('job', 'state', 'message')}


def perform(token=None, password=None, confirmation=None, backup_confirmed=0):
    actor = access()
    if not isinstance(password, str) or not password or confirmation != 'شروع دوباره' or cint(backup_confirmed) != 1:
        frappe.throw('رمز حساب، تأیید نسخهٔ پشتیبان و عبارت «شروع دوباره» لازم است.')
    # Fresh verification is explicitly rate limited; secret is never queued.
    rate_key = f'asoud_setup_reset_password:{actor}'
    if cint(frappe.cache.get_value(rate_key, expires=True)) >= 8:
        frappe.throw('تلاش‌های ناموفق زیاد است؛ ده دقیقه دیگر دوباره تلاش کنید.')
    try:
        check_password(actor, password)
    except frappe.AuthenticationError:
        frappe.cache.set_value(rate_key, cint(frappe.cache.get_value(rate_key, expires=True)) + 1, expires_in_sec=600)
        raise
    frappe.cache.delete_value(rate_key)
    with frappe.cache.lock('asoud_setup_reset_authorize', timeout=30, blocking_timeout=3):
        previous = frappe.cache.get_value(f'asoud_setup_reset_latest:{actor}', expires=True)
        if previous:
            receipt = _receipt(previous)
            if not receipt or receipt.get('state') in {'queued', 'running'}:
                return {'job': previous}
        if frappe.cache.get_value(BUSY_KEY):
            frappe.throw('بازنشانی دیگری روی سرور در حال اجراست؛ پس از پایان دوباره تلاش کنید.')
        if not isinstance(token, str) or len(token) != 40:
            frappe.throw('پیش‌نمایش بازنشانی معتبر نیست.')
        stored = frappe.cache.get_value(f'asoud_setup_reset:{token}', expires=True)
        if not stored or stored.get('actor') != actor:
            frappe.throw('پیش‌نمایش بازنشانی منقضی شده است؛ دوباره دریافت کنید.')
        groups, blockers, digest = _collect(actor)
        if blockers or stored.get('digest') != digest:
            frappe.throw('اطلاعات تغییر کرده‌اند؛ پیش‌نمایش تازه را بررسی کنید.')
        job = frappe.generate_hash(length=40)
        _save_receipt(job, actor, 'queued', digest=digest)
        frappe.cache.set_value(f'asoud_setup_reset_authorization:{token}',
            {'actor': actor, 'job': job}, expires_in_sec=RECEIPT_TTL)
        frappe.cache.set_value(f'asoud_setup_reset_latest:{actor}', job, expires_in_sec=RECEIPT_TTL)
        frappe.cache.delete_value(f'asoud_setup_reset:{token}')
        try:
            frappe.enqueue('asoud_erp.services.setup_reset.run', job=job,
                job_id=f'asoud-setup-reset-{job}', queue='long', timeout=900)
        except Exception:
            _save_receipt(job, actor, 'failed', 'صف پردازش در دسترس نیست؛ هیچ بازنشانی اجرا نشد.')
            raise
    return {'job': job}


def run(job):
    """Trusted worker entry; not whitelisted and contains no password."""
    receipt = _receipt(job)
    if not receipt or receipt.get('state') != 'queued':
        return
    actor = receipt['actor']
    if (now_datetime() - get_datetime(receipt['issued_on'])).total_seconds() > 300:
        _save_receipt(job, actor, 'failed', 'تأیید بازنشانی پیش از شروع پردازش منقضی شد؛ دوباره پیش‌نمایش و تأیید کنید.')
        return
    previous_user = frappe.session.user
    committed = False
    try:
        with frappe.cache.lock('asoud_setup_reset_site', timeout=1200, blocking_timeout=3):
            frappe.set_user(actor)
            access()
            frappe.flags.asoud_setup_reset_worker = True
            frappe.flags.asoud_setup_reset_job = job
            frappe.cache.set_value(BUSY_KEY, job, expires_in_sec=1200)
            _save_receipt(job, actor, 'running')
            try:
                frappe.db.rollback()  # Fresh snapshot after the application write barrier.
                _execute(actor, receipt['digest'])
                frappe.db.commit()
                committed = True
                _save_receipt(job, actor, 'completed', 'بازنشانی ثبت شد؛ نام کاربری و رمز مدیر حفظ شدند.')
            except Exception:
                if not committed:
                    frappe.db.rollback()
                    frappe.clear_messages()
                    _save_receipt(job, actor, 'failed',
                        'بازنشانی متوقف و تغییرات این عملیات برگردانده شد؛ وابستگی‌ها و پیش‌نمایش را دوباره بررسی کنید.')
            finally:
                frappe.cache.delete_value(BUSY_KEY)
                frappe.flags.asoud_setup_reset_worker = False
    except Exception:
        if not committed:
            frappe.db.rollback()
            _save_receipt(job, actor, 'failed', 'شروع بازنشانی ممکن نشد؛ دسترسی مدیر، صف و قفل سرور را بررسی کنید.')
    finally:
        frappe.set_user(previous_user)


def guard_write(doc=None, method=None):
    if not cint(frappe.conf.get(CONFIG)):
        return
    # Also check at commit: a request validated before the worker's barrier must
    # not commit stale setup writes while deletion is running.
    frappe.db.before_commit.add(_guard_commit)
    _guard_commit()


def _guard_commit():
    if not getattr(frappe.flags, 'asoud_setup_reset_worker', False) and frappe.cache.get_value(BUSY_KEY):
        frappe.throw('بازنشانی راه‌اندازی در حال انجام است؛ ثبت اطلاعات موقتاً متوقف است.')


def guard_request():
    if not cint(frappe.conf.get(CONFIG)):
        return
    request = getattr(frappe.local, 'request', None)
    path = getattr(request, 'path', '')
    allowed = ('/api/method/asoud_erp.api.v1.setup_reset.status',
        # Authorization/enqueue only: deletion never runs in the HTTP request.
        '/api/method/asoud_erp.api.v1.setup_reset.perform',
        '/api/method/asoud_erp.api.v1.session.logout', '/api/method/logout')
    if path in allowed:
        return
    frappe.db.before_commit.add(_guard_commit)
    if frappe.cache.get_value(BUSY_KEY):
        frappe.throw('بازنشانی راه‌اندازی در حال انجام است؛ کمی بعد دوباره تلاش کنید.')


def guard_job(method=None, kwargs=None, transaction_type=None):
    if not cint(frappe.conf.get(CONFIG)) or method == 'asoud_erp.services.setup_reset.run':
        return
    frappe.db.before_commit.add(_guard_commit)
    _guard_commit()
