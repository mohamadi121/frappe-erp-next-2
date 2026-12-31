"""Office-bound reusable templates; effective grants remain native Custom DocPerm.

Templates are never attached as shared roles. Explicit live links synchronize the
profile contribution into the same account/office role. Legacy copies stay snapshots.
"""
import hashlib
import json
import re

import frappe

from asoud_erp.services import access_catalog_layout, account_state, security_audit
from asoud_erp.services import action_permissions as actions
from asoud_erp.services.office_permission_templates import (
    administrator_matrix,
    apply_source_operation,
    effective_actions,
    inconsistent_copy,
    merge_grants,
    missing_dependency,
    permission_sources,
    reconcile_sources,
    source_actions,
    source_grants,
)
from asoud_erp.services.permission_catalog import (
    ALL_ACTIONS,
    MEDIUM_ACTIONS,
    PROTECTED_HR_DOCTYPES,
    READLESS_ACTIONS,
    catalog_rows,
    validate_grant,
)
from asoud_erp.services.system_admin import active_named_admins, is_system_admin

# Native operations, not approvals in the ASOUD workflow runtime. Only publish
# these where the existing office-bound document hooks enforce submit/cancel.
OFFICE_HR_NATIVE_ACTIONS = {
    'Attendance': ('submit', 'cancel'),
    'Full and Final Statement': ('submit', 'cancel'),
    'Shift Assignment': ('submit',),
    'Contract': ('submit',),
}
OFFICE_REPORT_ACTIONS = {'GL Entry': ('report',)}
ACCOUNT_ACTIONS = ALL_ACTIONS
ADMIN_PROFILE = '__site_admin__'
ADMIN_TITLE = 'مدیر کل سیستم'

# The list, its pagination and the counter use the same test. A different
# modified date on the *template* is a normal unrefreshed copy.
_LINK_MISMATCH = """(
    coalesce(a.managed_role, '') <> coalesce(json_value(a.permission_sources_json, '$.profile'), '')
    or (coalesce(a.managed_role, '') <> '' and
        coalesce(json_value(a.permission_sources_json, '$.revision'), '') = '')
    or (coalesce(a.managed_role, '') = '' and
        (coalesce(json_value(a.permission_sources_json, '$.revision'), '') <> ''
         or coalesce(json_length(if(json_valid(a.permission_sources_json),a.permission_sources_json,'{}'),
                                 '$.copied_actions'), 0) > 0
         or coalesce(json_length(if(json_valid(a.permission_sources_json),a.permission_sources_json,'{}'),
                                 '$.copied'), 0) > 0))
)"""


def gate(company, *, readonly=False):
    from asoud_erp.services.request_access import require_company

    if not isinstance(company, str) or not company or len(company) > 140 or not frappe.db.exists('Company', company):
        frappe.throw('دفتر معتبر را مشخص کنید.')
    if getattr(frappe.local, 'asoud_personnel_representation', None):
        frappe.throw('مدیریت دسترسی در حالت نمایندگی مجاز نیست.', frappe.PermissionError)
    require_company(company)
    if is_system_admin():
        from asoud_erp.services.business_permissions import require_site
        if not readonly:
            require_site(company, 'admin.actions')
    else:
        from asoud_erp.services import business_permissions
        from asoud_erp.services.office_access import effective_roles

        held = effective_roles(frappe.session.user, company)
        if 'ASOUD Role Assigner' not in held and not business_permissions.allowed(company, 'access.manage'):
            frappe.throw('مدیریت دسترسی این دفتر به شما واگذار نشده است.', frappe.PermissionError)


def _reject_admin_profile(name=None, title=None):
    if name == ADMIN_PROFILE or title == ADMIN_TITLE:
        frappe.throw('پروفایل مدیر کل سیستم محافظت‌شده است و قابل تغییر یا تخصیص نیست.', frappe.PermissionError)


def _check_target(user):
    if user and (user == frappe.session.user or is_system_admin(user)):
        frappe.throw('تغییر دسترسی خود یا مدیر کل از این مسیر مجاز نیست.', frappe.PermissionError)


def _administrator(company, available, groups, count, user=None):
    """Measure the protected account, never turn a catalog row into a grant."""
    from asoud_erp.services import business_permissions
    from asoud_erp.services.office_permission_scope import has_grant

    user = user or frappe.session.user
    expected, specialized = administrator_matrix(available, groups)
    grants, gaps = {}, []
    for key, wanted in expected.items():
        doctype, _, raw_level = key.partition('::')
        level = int(raw_level or 0)
        granted = [action for action in wanted if has_grant(user, company, doctype, action, level)
            and frappe.has_permission(doctype, action, user=user)]
        if granted:
            grants[key] = granted
        missing = sorted(set(wanted) - set(granted))
        if missing:
            gaps.append(dict(doctype=doctype, level=level, actions=missing))
    # Use runtime form eligibility for the selected identity, without changing
    # the session or inferring rights from the existence of a published form.
    from asoud_erp.api.v1 import forms
    forms_by_name = {}
    eligible = []
    for key in specialized:
        if key.startswith('form.'):
            name, operation = key.removeprefix('form.').rsplit('.', 1)
            if name not in forms_by_name:
                form = frappe.get_doc('ASOUD Form', name)
                schema = forms.migrate_schema(json.loads(forms.revision(form).schema_json))
                forms_by_name[name] = (form, schema)
            form, schema = forms_by_name[name]
            if not forms._register_allowed(form, schema, action=operation, user=user):
                continue
        if key == 'secretariat.attachments.download' and 'read' not in grants.get('File', ()):
            continue
        eligible.append(key)
    effective = effective_actions(groups, grants, eligible)
    effective = [key for key in effective if key not in business_permissions.SITE_ACTIONS
                 or business_permissions.site_allowed(company, key, user=user)]
    for group in groups:
        for item in group['permissions']:
            if any(key in business_permissions.SITE_ACTIONS for key in item['action_keys']):
                item['effective'] = all(key in effective for key in item['action_keys'])
    missing_actions = sorted(set(specialized) - set(effective))
    return {'name': ADMIN_PROFILE, 'title': ADMIN_TITLE, 'company': company, 'user': user,
            'description': 'مجوزهای مؤثر همین مدیر کل؛ قواعد هر سند همچنان برقرار است.',
            'grants': grants, 'effective_grants': grants, 'action_permissions': effective,
            'effective_actions': effective, 'permission_gaps': gaps, 'action_gaps': missing_actions,
            'access_consistent': not gaps and not missing_actions, 'user_count': count,
            'catalog_layout': {'modules': [], 'editable': False},
            'enabled': True, 'site_admin': True, 'protected': True, 'readonly': True,
            'catalog': available, 'secretariat_permissions': groups}


def groups(company, can_edit, available=None, *, site=False):
    """Same live descriptors for profile, account, import, dependency checks and the site view."""
    from asoud_erp.services import business_permissions
    from asoud_erp.services.directive_action_grants import groups as directive_groups
    from asoud_erp.services.secretariat_permission_contract import profile_groups

    if available is None:
        available = catalog()
    result = [*profile_groups(can_edit, runtime=actions.operational(company, 'secretariat.registration.read')),
              *actions.form_groups(company, can_edit, include_legacy=site), *directive_groups(company, can_edit),
              *business_permissions.groups(company, can_edit, available=available)]
    native = {row['doctype']: set(row['actions']) for row in available if not row.get('inactive')}
    for group in result:
        group.setdefault('module_title', 'دبیرخانه' if str(group.get('key', '')).startswith('secretariat') else
                         'دستورات مدیران' if str(group.get('key', '')).startswith('directive') else
                         'فرم‌ها و اسناد' if str(group.get('key', '')).startswith('form.') else group.get('module') or group['title'])
        group.setdefault('section_title', group['title'])
        for item in group['permissions']:
            for key in item['action_keys']:
                if key.startswith('directives.'):
                    rights = ['read']
                    if key not in ('directives.restrict', 'directives.read_receipt'):
                        rights.append('write')
                    if key in ('directives.draft', 'directives.issue'):
                        rights.append('create')
                    item['requires_grants'] = {'ASOUD Internal Communication': rights}
            if any(not set(required).issubset(native.get(dt, ()))
                   for dt, required in item.get('requires_grants', {}).items()):
                item.update(operational=False, editable=False, grantable=False, state='inactive',
                            status='مجوز سند مورد نیاز در این دفتر قابل تخصیص نیست.')
    return result


def _validate_dependencies(company, old_grants, before, grants, after, descriptors=None):
    if not after:
        return
    if descriptors is None:
        descriptors = groups(company, False)
    live = {key for group in descriptors for item in group['permissions']
            if item.get('operational') and item.get('grantable') for key in item['action_keys']}
    if set(after) - set(before) - live:
        frappe.throw('این اقدام در دفتر جاری مجوز عملیاتی قابل واگذاری ندارد.', frappe.PermissionError)
    if missing_dependency(descriptors, old_grants, before, grants, after):
        frappe.throw('مجوزهای مرتبط با این اقدام را هم انتخاب کنید یا ابتدا تیک اقدام وابسته را بردارید.')


def catalog(*, site=False):
    from asoud_erp.services.office_permission_scope import WORKFLOW_LINKS

    rows = catalog_rows(lambda dt: frappe.db.exists('DocType', dt), lambda dt: frappe.get_meta(dt).is_submittable, site=site)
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
        scoped_link = ((row['doctype'] == 'Employee Checkin' and employee_link and employee_link.options == 'Employee')
                       or (row['doctype'] in WORKFLOW_LINKS and meta.has_field('workflow_definition'))
                       or (row['doctype'] == 'Contract' and meta.has_field('party_type') and meta.has_field('party_name')))
        scoped = bool(meta.has_field('company') or scoped_link)
        if not scoped and not site:
            continue
        candidates = [*row['actions'], *row.get('advanced_actions', ()),
                      *(OFFICE_HR_NATIVE_ACTIONS.get(row['doctype'], ()) if meta.is_submittable else ())]
        if site and row['doctype'] in {'User', 'System Settings', 'Salary Component'}:
            candidates = list(ALL_ACTIONS if meta.is_submittable else [action for action in ALL_ACTIONS if action not in ('submit', 'cancel', 'amend')])
        # Workflow execution records are changed through guarded engine actions,
        # never advertised/provisioned as raw administrator write permissions.
        if row['doctype'] in {'ASOUD Workflow Instance', 'ASOUD Workflow Task'}:
            candidates = ['read']
        candidates.extend(OFFICE_REPORT_ACTIONS.get(row['doctype'], ()))
        supported = sorted({a for a in candidates if any(not p.get('permlevel') and p.get(a) for p in meta.permissions)})
        if not supported:
            continue
        # Retain old ERPNext rights for explicit review. Availability of a raw
        # DocType alone does not mean that its ASOUD module is launched.
        if row['module'] in ('خرید', 'فروش', 'کالا و انبار') or row['doctype'] in ('Payroll Entry', 'Salary Slip'):
            row = {**row, 'inactive': True, 'editable_actions': []}
        finance = financial_group(row['doctype'])
        group = finance or row.get('group', '')
        row = {**row, 'module': 'مالی' if finance else row['module'],
            'actions': supported, 'advanced_actions': [a for a in supported if a not in MEDIUM_ACTIONS],
            'levels': {key: [a for a in values if a in supported] for key, values in row.get('levels', {}).items()},
            'scope': 'company' if scoped else 'site', 'group': group, 'details': []}
        row['independent_actions'] = [action for action in supported if action == 'read' or action in READLESS_ACTIONS.get(row['doctype'], ())]
        row['requires_read_actions'] = [action for action in supported if action not in row['independent_actions']]
        row['operation_conditions'] = {
            action: ('بدون مشاهده مسیر ارجاع معتبر و اختصاصی برای این عملیات پیاده‌سازی نشده است.'
                     if action in row['requires_read_actions'] else
                     'مجوز تخصصی این عملیات، پیش‌نیازهای آن و قواعد رکورد نیز باید برقرار باشند.')
            for action in supported if action != 'read'}
        if site and row['doctype'] in {'User', 'System Settings', 'Salary Component'}:
            row['levels'] = {'simple': [a for a in supported if a == 'read'],
                             'medium': [a for a in supported if a in MEDIUM_ACTIONS],
                             'advanced': supported}
        # Site-admin rights use native level permissions; shared level grants are
        # deliberately not assignable through ordinary office templates.
        if site:
            for level in sorted({int(field.permlevel) for field in meta.fields if field.permlevel}):
                rights = [action for action in ('read', 'write') if any(int(p.permlevel or 0) == level and p.get(action) for p in meta.permissions)]
                if rights:
                    row['details'].append(dict(level=level, title='اطلاعات سطح ' + str(level), actions=rights))
        result.append(row)
    return result


def site_catalog():
    """Same operational registry, including shared documents and native field levels."""
    return catalog(site=True)


def _catalog_for_actor(company):
    from asoud_erp.services.office_permission_scope import managed, native_roles

    available = catalog()
    if is_system_admin():
        return available
    actor = frappe.session.user
    roles = set(frappe.get_roles(actor))
    if managed(actor):
        roles.intersection_update(native_roles(actor, company))
    for item in available:
        if item.get('inactive'):
            continue
        permissions = [p for p in frappe.get_meta(item['doctype']).permissions if p.role in roles
                       and not p.get('if_owner') and not p.get('permlevel')]
        item['editable_actions'] = [key for key in item['actions'] if any(p.get(key) for p in permissions)
                                    and frappe.has_permission(item['doctype'], key, user=actor)]
    return available


def _validate_delegation(company, before, after, available=None):
    # A delegated editor may keep existing rights outside their own remit,
    # but cannot add OR remove them. Do not iterate over unchanged rights.
    available = _catalog_for_actor(company) if available is None else available
    rows = {r['doctype']: r for r in available}
    admin = is_system_admin()
    for key in set(before) | set(after):
        changed = set(before.get(key, ())) ^ set(after.get(key, ()))
        if not changed:
            continue
        row = rows.get(key, {})
        if row.get('inactive') and changed.intersection(after.get(key, ())):
            frappe.throw('تخصیص جدید برای بخش در حال توسعه مجاز نیست.', frappe.PermissionError)
        if not admin and not changed.issubset(row.get('editable_actions', ())):
            frappe.throw('تغییر مجوز فراتر از اختیار شما در این دفتر مجاز نیست.', frappe.PermissionError)


def financial_group(doctype):
    if doctype in {'Journal Entry', 'Expense Claim', 'GL Entry'}:
        return 'ثبت حسابداری'
    if doctype in {'Payment Entry', 'Bank Account'}:
        return 'خزانه‌داری و بانک'
    if doctype in {'Account', 'Fiscal Year'}:
        return 'اطلاعات پایه و دوره مالی'
    if doctype.startswith(('Purchase', 'Sales')) or doctype == 'Quotation':
        return 'خرید و فروش'
    return ''


def normalize(grants, available=None):
    if not isinstance(grants, dict):
        frappe.throw('جدول مجوزها معتبر نیست.')
    allowed = {}
    required = {}
    for row in (catalog() if available is None else available):
        allowed[row['doctype']] = set(row['actions'])
        required[row['doctype']] = set(row.get('requires_read_actions',
            set(row['actions']) - {'read'} - READLESS_ACTIONS.get(row['doctype'], frozenset())))
        for detail in row['details']:
            allowed[f"{row['doctype']}::{detail['level']}"] = set(detail['actions'])
            required[f"{row['doctype']}::{detail['level']}"] = set(detail['actions']) - {'read'}
    if set(grants) - set(allowed):
        frappe.throw('یکی از اسناد یا جزئیات انتخاب‌شده مجوز قابل اعمال ندارد.')
    result = {}
    for key, native_actions in grants.items():
        error = validate_grant(native_actions, allowed[key], requires_read=required[key])
        if error:
            frappe.throw(error)
        result[key] = sorted(set(native_actions))
    return result


def profile_row(doc):
    native, specialized = actions.template(doc.get('template_permissions'))
    return {'name': doc.name, 'title': doc.title, 'description': doc.description or '',
            'company': doc.get('company'), 'modified': str(doc.modified),
            'readonly': not bool(doc.get('company') and doc.get('template_key')), 'enabled': bool(doc.get('enabled')),
            'grants': native, 'action_permissions': specialized}


def import_profiles(company, rows, confirmation=None):
    gate(company)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        frappe.throw('هر فایل باید بین یک تا دویست پروفایل داشته باشد.')
    normalized, seen = [], set()
    available = _catalog_for_actor(company)
    descriptors = None
    for row in rows:
        if not isinstance(row, dict) or set(row) - {'title', 'description', 'enabled', 'grants', 'action_permissions'}:
            frappe.throw('ستون‌های پروفایل واردشده معتبر نیست.')
        title, description = str(row.get('title') or '').strip(), str(row.get('description') or '').strip()
        _reject_admin_profile(title=title)
        if not title or len(title) > 140 or len(description) > 2000 or title.casefold() in seen:
            frappe.throw('نام پروفایل خالی، تکراری یا بیش از حد مجاز است.')
        if row.get('enabled', 1) not in (0, 1):
            frappe.throw('وضعیت پروفایل واردشده معتبر نیست.')
        seen.add(title.casefold())
        grants = normalize(row.get('grants', {}), available)
        _validate_delegation(company, {}, grants, available)
        item = {'title': title, 'description': description, 'enabled': row.get('enabled', 1), 'grants': grants}
        specialized = _action_keys(row.get('action_permissions', []))
        if specialized:
            if descriptors is None:
                actions.require_authority(company)
                descriptors = groups(company, True, available)
            _validate_dependencies(company, {}, [], grants, specialized, descriptors)
            item['action_permissions'] = specialized
        normalized.append(item)
    with actions.atomic('asoud_profile_import'):
        frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
        existing = frappe.get_all('ASOUD Role Definition', filters={'company': company},
            fields=['title', 'modified'], order_by='name', limit_page_length=0)
        duplicates = [row['title'] for row in normalized if row['title'].casefold() in
                      {item.title.casefold() for item in existing}]
        signature = hashlib.sha256(json.dumps([company, normalized, [str(r.modified) for r in existing]],
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if confirmation is None:
            return {'rows': normalized, 'duplicates': duplicates, 'confirmation': signature, 'created': []}
        if confirmation != signature or duplicates:
            frappe.throw('فهرست پروفایل‌ها تغییر کرده یا نام تکراری است؛ پیش‌نمایش را دوباره بگیرید.')
        created = [_save_profile(company, row['title'], row['description'], row['grants'], None, None,
                                row.get('action_permissions', actions.OMITTED), row['enabled'],
                                available=available, descriptors=descriptors) for row in normalized]
        return {'created': created}


def list_profiles(company):
    from asoud_erp.services import business_permissions
    from asoud_erp.services.office_permission_templates import accountant_example, examples, suggested_actions

    gate(company, readonly=True)
    rows = frappe.get_all('ASOUD Role Definition', filters={'company': company, 'template_key': ['is', 'set']},
        fields=['*'], order_by='title asc', limit_page_length=0)
    site_admins = tuple(sorted(set(active_named_admins()) | {'Administrator'}))
    counts = {row.managed_role: (row.user_count, row.review_count, row.live_user_count) for row in frappe.db.sql(
        'select a.managed_role, '
        f'count(distinct case when not {_LINK_MISMATCH} then a.user end) as user_count, '
        f'count(distinct case when {_LINK_MISMATCH} then a.user end) as review_count, '
        f"count(distinct case when not {_LINK_MISMATCH} and json_value(a.permission_sources_json, '$.link_mode')='live' then a.user end) as live_user_count "
        'from `tabASOUD Access Assignment` a '
        'join tabEmployee e on e.name=a.employee and e.company=a.company and e.user_id=a.user '
        'where a.company=%s and a.user not in %s group by a.managed_role', (company, site_admins), as_dict=True)}
    departments = frappe.db.sql(
        'select d.name, d.department_name as title, count(e.name) as `count` '
        'from tabDepartment d left join tabEmployee e on e.department=d.name and e.company=d.company '
        'where d.company=%s group by d.name,d.department_name order by d.department_name,d.name',
        (company,), as_dict=True)
    available = _catalog_for_actor(company)
    editable = actions.office_authority(company)
    permissions = groups(company, editable, available)
    site_admin = is_system_admin()
    if site_admin:
        # Site-only descriptors must never enter groups() used for validation
        # of ordinary templates, Excel imports and account assignments.
        permissions.extend(business_permissions.site_groups(company))
    assignable = [{**item, 'actions': item.get('editable_actions', item['actions'])}
                  for item in available if not item.get('inactive')]
    example = accountant_example(assignable)
    example['action_permissions'] = suggested_actions('ACCOUNTANT', example['grants'], permissions)
    presets = examples(assignable, lambda dt: frappe.get_meta(dt).permissions, permissions)
    presets = [example, *[item for item in presets if item['title'] != example['title']]]
    admin_catalog = site_catalog() if site_admin else []
    admin_groups = [*groups(company, False, admin_catalog, site=True), *business_permissions.site_groups(company)] if site_admin else []
    return {'profiles': [{**profile_row(row), 'user_count': counts.get(row.name, (0, 0, 0))[0],
                         'review_count': counts.get(row.name, (0, 0, 0))[1],
                         'live_user_count': counts.get(row.name, (0, 0, 0))[2],
                         'snapshot_count': counts.get(row.name, (0, 0, 0))[0] - counts.get(row.name, (0, 0, 0))[2]} for row in rows],
        'departments': departments, 'personnel_count': frappe.db.count('Employee', {'company': company}),
        'catalog': available, 'native_inactive': business_permissions.inactive_modules(),
        'can_edit_actions': editable, 'secretariat_permissions': permissions,
        'admin_profile': _administrator(company, admin_catalog, admin_groups, len(site_admins)) if site_admin else None,
        'admin_catalog': admin_catalog,
        'all_offices': [dict(name=row.name, title=row.company_name or row.name) for row in frappe.get_all('Company',
            fields=['name', 'company_name'], order_by='company_name,name', limit_page_length=0)] if site_admin else [],
        'catalog_layout': access_catalog_layout.read(available),
        'examples': [item for item in presets if item['grants'] and not any(row.title == item['title'] for row in rows)]}


def get_profile(company, name=None, *, lock=False, preview=False, grants=None,
                action_permissions=actions.OMITTED, enabled=None, title=None, description='', preview_user=None, history_start=0):
    gate(company, readonly=True)
    _reject_admin_profile(name)
    if preview:
        current = get_profile(company, name) if name else {'modified': None, 'enabled': True, 'grants': {}, 'action_permissions': []}
        if current.get('readonly'):
            frappe.throw('تعریف قدیمی فقط قابل مشاهده است؛ پیش‌نمایش تغییر آن مجاز نیست.', frappe.PermissionError)
        wanted = normalize(grants)
        specialized = _action_keys(action_permissions) if action_permissions is not actions.OMITTED else current['action_permissions']
        if enabled is not None and enabled not in (0, 1, '0', '1', False, True):
            frappe.throw('وضعیت پروفایل معتبر نیست.')
        enabled = current['enabled'] if enabled is None else bool(int(enabled))
        _validate_delegation(company, current['grants'], wanted)
        actions.validate_additions(company, current['action_permissions'], specialized)
        _validate_dependencies(company, current['grants'], current['action_permissions'], wanted, specialized)
        impact, changes = _profile_impact(company, name, wanted, specialized, enabled,
            str(title or current.get('title') or '').strip(), str(description or '').strip(), current['modified'])
        selected = next((item for item in changes if item['row'].user == preview_user), None) if preview_user else None
        if preview_user and selected is None:
            frappe.throw('کاربر انتخاب‌شده به این پروفایل اتصال زنده ندارد.', frappe.PermissionError)
        preview_native = source_grants(selected['source']) if selected else wanted if enabled else {}
        preview_actions = source_actions(selected['source']) if selected else specialized if enabled else []
        projected_native = {}
        for row in catalog():
            if row.get('inactive'):
                continue
            for key, supported in [(row['doctype'], row['actions']), *[
                    (f"{row['doctype']}::{detail['level']}", detail['actions']) for detail in row['details']]]:
                chosen = set(preview_native.get(key, ())) & set(supported)
                if 'read' not in chosen:
                    chosen &= READLESS_ACTIONS.get(key, frozenset())
                if chosen:
                    projected_native[key] = sorted(chosen)
        preview_native = projected_native
        eligible = True
        if selected:
            from asoud_erp.services.office_permission_scope import action_assignment
            from asoud_erp.services.request_access import company_access

            eligible = bool(action_assignment(preview_user, company) and company_access(company, preview_user))
            if not eligible:
                preview_native, preview_actions = {}, []
        impact.update(effective_grants=preview_native,
            effective_actions=effective_actions(groups(company, False), preview_native, preview_actions),
            account_eligible=eligible,
            scope_notice='پیش‌نمایش سهم پروفایل و استثناهای شخصی در همین دفتر است؛ نقش‌های سراسری خارج از این تخصیص محاسبه نمی‌شوند. سطح فیلد، وضعیت حساب، مجوزهای بومی، ارجاع معتبر و قواعد هر سند همچنان هنگام عملیات بررسی می‌شوند.')
        from asoud_erp.services.business_permissions import project_navigation

        impact['navigation'] = project_navigation(preview_native, impact['effective_actions'])
        impact['decisions'] = _preview_decisions(company, preview_native, impact['effective_actions'],
            selected['source'] if selected else {'personal': {}, 'personal_actions': [],
                'copied': wanted if enabled else {}, 'copied_actions': specialized if enabled else []}, eligible)
        before_keys = {(key, action) for key, values in current['grants'].items() for action in values} | {('action', key) for key in current['action_permissions']}
        after_keys = {(key, action) for key, values in wanted.items() for action in values} | {('action', key) for key in specialized}
        if not current['enabled']:
            before_keys = set()
        if not enabled:
            after_keys = set()
        impact.update(added_count=len(after_keys - before_keys), removed_count=len(before_keys - after_keys))
        return {**current, 'preview': impact}
    if not isinstance(name, str) or not name or not frappe.db.exists('ASOUD Role Definition', name):
        frappe.throw('پروفایل انتخاب‌شده یافت نشد.')
    doc = frappe.get_doc('ASOUD Role Definition', name, for_update=lock)
    if (doc.get('company') and doc.company != company) or (not doc.get('company') and not is_system_admin()):
        frappe.throw('این پروفایل متعلق به دفتر دیگری است.', frappe.PermissionError)
    try:
        history_start = int(history_start)
        if history_start < 0:
            raise ValueError()
    except (ValueError, TypeError):
        frappe.throw('صفحه سوابق معتبر نیست.')
    history = frappe.get_all('ASOUD Security Audit', filters={'company': company,
        'target_type': 'ASOUD Role Definition', 'target': name,
        'action': ['in', ['access.profile_save', 'access.action_template_change']]},
        fields=['occurred_on', 'actor', 'action', 'details'], order_by='occurred_on desc,name desc',
        limit_start=history_start, limit_page_length=31)
    counts = frappe.db.sql('select '
        f'count(distinct case when not {_LINK_MISMATCH} then a.user end) as user_count, '
        f'count(distinct case when {_LINK_MISMATCH} then a.user end) as review_count, '
        f"count(distinct case when not {_LINK_MISMATCH} and json_value(a.permission_sources_json, '$.link_mode')='live' then a.user end) as live_user_count "
        'from `tabASOUD Access Assignment` a '
        'join tabEmployee e on e.name=a.employee and e.company=a.company and e.user_id=a.user '
        'where a.company=%s and a.managed_role=%s and a.user not in %s',
        (company, name, tuple(sorted(set(active_named_admins()) | {'Administrator'}))), as_dict=True)[0]
    return {**profile_row(doc), **counts, 'snapshot_count': counts.user_count - counts.live_user_count, 'history': history[:30],
            'history_next': history_start + 30 if len(history) > 30 else None}


def _preview_decisions(company, native, effective, source, eligible):
    """Explain the same contribution projection; never impersonate or load records."""
    result = []

    def origins(key, action=None):
        labels = []
        if action is None:
            personal = key in source['personal_actions']
            copied = key in source['copied_actions']
            denied = key in source.get('denied_actions', ())
        else:
            personal = action in source['personal'].get(key, ())
            copied = action in source['copied'].get(key, ())
            denied = action in source.get('denied', {}).get(key, ())
        if copied:
            labels.append('سهم پروفایل')
        if personal:
            labels.append('مجوز شخصی مستقل')
        if denied:
            labels.append('منع صریح شخصی')
        return labels

    labels = {'read': 'مشاهده', 'create': 'ثبت', 'write': 'ویرایش', 'delete': 'حذف'}
    for row in catalog():
        levels = [(row['doctype'], row['actions']), *[(f"{row['doctype']}::{detail['level']}", detail['actions'])
            for detail in row['details']]]
        for document, operations in levels:
            for action in operations:
                active = eligible and not row.get('inactive') and action in native.get(document, ())
                result.append(dict(key=f'{document}::{action}',
                    title=f"{row.get('title') or row['doctype']} — {labels.get(action, action)}"
                          + (' (اطلاعات حساس)' if '::' in document else ''),
                    status='conditional' if active else 'denied', sources=origins(document, action),
                    reason=('مجوز انتخاب شده؛ قواعد بومی، سطح اطلاعات و شرایط همان رکورد در لحظه اقدام بررسی می‌شوند.'
                            if active else 'این مجوز در سهم مؤثر انتخاب‌شده برقرار نیست یا قابلیت غیرفعال است.')))
    for group in groups(company, False):
        for row in group['permissions']:
            for key in row['action_keys']:
                active = eligible and key in effective
                result.append(dict(key=key, title=row['title'], sources=origins(key),
                    status='conditional' if active else 'denied',
                    reason=('پیش‌نیازهای مجوز برقرارند؛ دفتر، عضویت، وضعیت سند و مسئول مجاز مرحله هنگام اقدام بررسی می‌شوند.'
                            if active else 'مجوز انتخاب نشده، منع شده، غیرفعال است یا پیش‌نیاز تخصصی آن برقرار نیست.')))
    return result


def save_profile(company, title, description='', grants=None, name=None, modified=None,
                 action_permissions=actions.OMITTED, enabled=None, preview_confirmation=None):
    try:
        with actions.atomic():
            return _save_profile(company, title, description, grants, name, modified, action_permissions, enabled,
                                 preview_confirmation=preview_confirmation)
    except Exception:
        # A savepoint rollback does not run full-transaction rollback hooks.
        # A later read in this request must not retain tentative permission caches.
        frappe.clear_cache()
        raise


def _action_keys(value):
    try:
        return actions.keys(value)
    except ValueError as error:
        frappe.throw(str(error))


def _save_profile(company, title, description, grants, name, modified, action_permissions, enabled=None, *,
                  available=None, descriptors=None, preview_confirmation=None):
    gate(company)
    if enabled is not None and enabled not in (0, 1, '0', '1', False, True):
        frappe.throw('وضعیت پروفایل معتبر نیست.')
    explicit = action_permissions is not actions.OMITTED
    if explicit:
        actions.require_authority(company)
        action_permissions = _action_keys(action_permissions)
    title, description = str(title or '').strip(), str(description or '').strip()
    _reject_admin_profile(name, title)
    if not title or len(title) > 140 or len(description) > 2000:
        frappe.throw('نام پروفایل الزامی است؛ طول نام یا توضیحات معتبر نیست.')
    wanted = normalize(grants, available)
    key = hashlib.sha256(json.dumps([company, title.casefold()]).encode()).hexdigest()
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    duplicate = frappe.db.get_value('ASOUD Role Definition', {'template_key': key}, 'name')
    if duplicate and duplicate != name:
        frappe.throw('پروفایلی با این نام در همین دفتر وجود دارد.')
    if name:
        get_profile(company, name)
        doc = frappe.get_doc('ASOUD Role Definition', name, for_update=True)
        if not doc.get('company') or not doc.get('template_key'):
            frappe.throw('این تعریف قدیمی هنوز به‌عنوان پروفایل دفتر تأیید نشده است؛ فقط قابل مشاهده است.')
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
    if enabled is not None and name and bool(doc.enabled) != bool(int(enabled)):
        if old_actions and not explicit:
            actions.require_authority(company)
        _validate_delegation(company, old_native, {}, available)
    _validate_delegation(company, old_native, wanted, available)
    actions.validate_additions(company, old_actions, specialized)
    _validate_dependencies(company, old_native, old_actions, wanted, specialized, descriptors)
    impact, linked_changes = _profile_impact(company, name, wanted, specialized,
        bool(doc.enabled) if enabled is None else bool(int(enabled)), title, description,
        str(doc.modified) if name else None)
    if linked_changes and preview_confirmation != impact['confirmation']:
        frappe.throw('کاربران متأثر یا تغییرات پروفایل را دوباره بررسی و تأیید کنید.', frappe.TimestampMismatchError)
    prior_revision = str(doc.modified) if name else None
    if (explicit and name and not any(changed.values()) and old_native == wanted
            and doc.title == title and (doc.description or '') == description
            and (enabled is None or bool(doc.enabled) == bool(int(enabled)))):
        return profile_row(doc)
    if enabled is not None:
        doc.enabled = int(enabled)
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
    _propagate_profile(company, doc, linked_changes, available)
    if any(changed.values()):
        security_audit.record('access.action_template_change', company=company,
            target_type=doc.doctype, target=doc.name, strict=True,
            details={**changed, 'previous_revision': prior_revision, 'revision': str(doc.modified),
                     'request_ref': frappe.flags.get('asoud_action_receipt')})
    else:
        security_audit.record('access.profile_save', company=company, target_type=doc.doctype, target=doc.name,
            strict=True, details={'before': old_native, 'after': wanted, 'enabled': doc.enabled})
    return profile_row(doc)


def _profile_impact(company, name, grants, specialized, enabled, title, description, revision):
    rows = frappe.get_all('ASOUD Access Assignment', filters={'company': company, 'managed_role': name},
        fields=['name', 'user', 'employee', 'native_role', 'modified', 'permission_sources_json', 'action_permissions_json'],
        order_by='user,name', limit_page_length=0) if name else []
    native = {}
    for permission in frappe.get_all('Custom DocPerm', filters={'role': ['in', [row.native_role for row in rows]]},
            fields=['role', 'parent', 'permlevel', *ACCOUNT_ACTIONS], limit_page_length=0) if rows else []:
        key = permission.parent + (f'::{permission.permlevel}' if permission.permlevel else '')
        native.setdefault(permission.role, {})[key] = [action for action in ACCOUNT_ACTIONS if permission.get(action)]
    names = {row.name: row.full_name for row in frappe.get_all('User', filters={'name': ['in', [row.user for row in rows]]},
        fields=['name', 'full_name'], limit_page_length=0)} if rows else {}
    employees = {row.name: row for row in frappe.get_all('Employee',
        filters={'name': ['in', [row.employee for row in rows]]},
        fields=['name', 'company', 'user_id', 'status', 'modified'], limit_page_length=0)} if rows else {}
    changes, users, snapshots, dependency_changes = [], [], 0, []
    descriptors = groups(company, False) if rows else []
    for row in rows:
        before = native.get(row.native_role, {})
        try:
            selected = actions.assigned(row.action_permissions_json)
            source = permission_sources(row.permission_sources_json, before, selected)
        except (TypeError, ValueError):
            frappe.throw('منشأ مجوز یکی از کاربران پروفایل معتبر نیست؛ ابتدا همان حساب را بازبینی کنید.')
        if source.get('link_mode') != 'live':
            snapshots += 1
            continue
        if inconsistent_copy(name, source) or row.native_role != account_role(row.user, company):
            frappe.throw('منشأ یکی از اتصال‌های زنده معتبر نیست؛ ابتدا همان حساب را بازبینی کنید.')
        _check_target(row.user)
        employee = employees.get(row.employee)
        if not employee or employee.company != company or employee.user_id != row.user:
            frappe.throw('اتصال پرونده پرسنلی کاربر تغییر کرده است؛ ابتدا همان حساب را بازبینی کنید.', frappe.PermissionError)
        source = reconcile_sources(source, before, selected)
        proposed = {**source, 'copied': grants if enabled else {}, 'copied_actions': specialized if enabled else []}
        after = source_grants(proposed)
        after_actions = source_actions(proposed)
        dependency_blocked = missing_dependency(descriptors, before, selected, after, after_actions)
        native_blocked = any('read' not in values and
            bool(set(values) - {'read'} - (READLESS_ACTIONS.get(key, frozenset()) if '::' not in key else set()))
            for key, values in after.items() if set(values) != set(before.get(key, ())))
        dependency_blocked = dependency_blocked or native_blocked
        if dependency_blocked:
            dependency_changes.append(dict(user=row.user, title=names.get(row.user) or 'کاربر متصل',
                reason='این تغییر پیش‌نیاز مجوز مستقل کاربر را برمی‌دارد یا ترکیب بدون مشاهده پشتیبانی نمی‌شود؛ ابتدا دسترسی همان حساب را بازبینی کنید.'))
        old_set = {(key, action) for key, values in before.items() for action in values} | {('action', key) for key in selected}
        new_set = {(key, action) for key, values in after.items() for action in values} | {('action', key) for key in after_actions}
        users.append(dict(user=row.user, employee=row.employee, title=names.get(row.user) or 'کاربر متصل',
            link_mode='live', added_count=len(new_set - old_set), removed_count=len(old_set - new_set),
            personal_denies_preserved=bool(proposed.get('denied') or proposed.get('denied_actions')),
            dependency_blocked=dependency_blocked))
        changes.append(dict(row=row, employee=employee, before=before, before_actions=selected, source=proposed))
    payload = [company, name, revision, title, description, grants, specialized, enabled,
               [[row.name, str(row.modified), row.permission_sources_json, row.action_permissions_json] for row in rows], native,
               [[key, value.company, value.user_id, value.status, str(value.modified)] for key, value in sorted(employees.items())]]
    confirmation = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return dict(confirmation=confirmation, affected_users=users[:100], affected_count=len(users),
        users_truncated=len(users) > 100, snapshot_count=snapshots,
        dependency_changes=dependency_changes[:100], can_save=not dependency_changes,
        added_count=sum(row['added_count'] for row in users), removed_count=sum(row['removed_count'] for row in users)), changes


def _write_native_grants(role, before, wanted, available):
    from frappe.permissions import add_permission, update_permission_property

    allowed = {row['doctype']: row for row in available}
    for key in sorted(set(before) | set(wanted)):
        if set(before.get(key, ())) == set(wanted.get(key, ())):
            continue
        doctype, _, raw_level = key.partition('::')
        level = int(raw_level or 0)
        if doctype not in allowed:
            frappe.throw('مجوز ذخیره‌شده نیازمند بازبینی است؛ حذف خودکار انجام نشد.')
        options = allowed[doctype]['actions'] if not level else next(
            (detail['actions'] for detail in allowed[doctype]['details'] if detail['level'] == level), [])
        if not options:
            frappe.throw('سطح اطلاعات حساس این سند قابل تغییر نیست.')
        required = set(options) - {'read'} - (READLESS_ACTIONS.get(doctype, frozenset()) if not level else set())
        error = validate_grant(wanted.get(key, []), set(options), requires_read=required)
        if error:
            frappe.throw(error)
        if key not in before:
            add_permission(doctype, role, permlevel=level)
        for action in options:
            update_permission_property(doctype, role, level, action, int(action in wanted.get(key, ())), validate=False)
        frappe.clear_cache(doctype=doctype)
        frappe.db.after_commit.add(lambda dt=doctype: frappe.clear_cache(doctype=dt))
        frappe.db.after_rollback.add(lambda dt=doctype: frappe.clear_cache(doctype=dt))


def _propagate_profile(company, profile, changes, available=None):
    available = catalog() if available is None else available
    for change in changes:
        row, source = change['row'], change['source']
        frappe.db.sql('select name from tabUser where name=%s for update', (row.user,))
        record = frappe.get_doc('ASOUD Access Assignment', row.name, for_update=True)
        employee = frappe.db.get_value('Employee', row.employee,
            ['company', 'user_id', 'status', 'modified'], as_dict=True, for_update=True)
        if (str(record.modified) != str(row.modified) or record.company != company or record.managed_role != profile.name
                or record.user != row.user or record.employee != row.employee
                or record.native_role != account_role(row.user, company)
                or not employee or employee.company != company or employee.user_id != row.user
                or str(employee.modified) != str(change['employee'].modified)):
            frappe.throw('اتصال کاربر تغییر کرده است؛ پیش‌نمایش را دوباره بررسی کنید.', frappe.TimestampMismatchError)
        _check_target(row.user)
        wanted, specialized = source_grants(source), source_actions(source)
        # Recheck native rows under lock: edits outside the account workflow
        # must not be overwritten using an earlier provenance projection.
        native_rows = frappe.db.sql('select parent, permlevel, '
            + ', '.join('`' + action + '`' for action in ACCOUNT_ACTIONS)
            + ' from `tabCustom DocPerm` where role=%s for update', (row.native_role,), as_dict=True)
        live_native = {p.parent + (f'::{p.permlevel}' if p.permlevel else ''):
            [action for action in ACCOUNT_ACTIONS if p.get(action)] for p in native_rows}
        if live_native != change['before']:
            frappe.throw('مجوز بومی حساب تغییر کرده است؛ پیش‌نمایش را دوباره بررسی کنید.', frappe.TimestampMismatchError)
        _validate_delegation(company, change['before'], wanted, available)
        actions.validate_additions(company, change['before_actions'], specialized)
        if change['before_actions'] != specialized:
            actions.require_authority(company, target=row.user)
        _validate_dependencies(company, change['before'], change['before_actions'], wanted, specialized)
        _write_native_grants(row.native_role, change['before'], wanted, available)
        source['revision'] = str(profile.modified)
        previous = frappe.flags.get('asoud_permission_sources_write')
        frappe.flags.asoud_permission_sources_write = record.name
        try:
            record.permission_sources_json = json.dumps(source, ensure_ascii=False, sort_keys=True)
            with actions.writing(record, actions.assignment_json(specialized)):
                record.save(ignore_permissions=True)
        finally:
            frappe.flags.asoud_permission_sources_write = previous
        frappe.clear_cache(user=row.user)
        frappe.db.after_commit.add(lambda user=row.user: frappe.clear_cache(user=user))
        frappe.db.after_rollback.add(lambda user=row.user: frappe.clear_cache(user=user))
        security_audit.record('access.profile_propagate', company=company, target_type='User', target=row.user,
            strict=True, details={'profile': profile.name, 'before': change['before'], 'after': wanted,
                'actions_before': change['before_actions'], 'actions_after': specialized,
                'previous_revision': str(row.modified), 'revision': str(record.modified)})


def person(company, employee, *, active=True, readonly=False):
    gate(company, readonly=readonly)
    if not isinstance(employee, str) or not employee or not frappe.db.exists('Employee', employee):
        frappe.throw('پرونده پرسنلی انتخاب‌شده یافت نشد.')
    doc = frappe.get_doc('Employee', employee)
    if doc.company != company or (active and doc.status != 'Active'):
        frappe.throw('پرسنل فعالِ همان دفتر را انتخاب کنید.', frappe.PermissionError)
    return doc


def delete_profile(company, name, modified):
    with actions.atomic('asoud_profile_delete'):
        return _delete_profile(company, name, modified)


def _delete_profile(company, name, modified):
    gate(company)
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    get_profile(company, name)
    doc = frappe.get_doc('ASOUD Role Definition', name, for_update=True)
    if doc.company != company or not doc.get('template_key'):
        frappe.throw('فقط پروفایل ساخته‌شده برای همین دفتر قابل حذف است.', frappe.PermissionError)
    if str(doc.modified) != modified:
        frappe.throw('پروفایل تغییر کرده است؛ ابتدا فهرست را تازه کنید.', frappe.TimestampMismatchError)
    native_permissions, specialized = actions.template(doc.get('template_permissions'))
    if specialized:
        actions.require_authority(company)
    _validate_delegation(company, native_permissions, {})
    if (frappe.db.exists('ASOUD Office Role Assignment', {'role_definition': name})
            or frappe.db.exists('Has Role', {'parenttype': 'Role Profile', 'parent': doc.role_profile})
            or frappe.db.exists('ASOUD Access Assignment', {'managed_role': name})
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
    security_audit.record('access.profile_delete', company=company, target_type=doc.doctype, target=name, strict=True)
    return {'deleted': name}


def account_role(user, company):
    return 'ASOUD-OFFICE-' + hashlib.sha256(json.dumps([user, company]).encode()).hexdigest()[:32]


def assignment(company, employee):
    doc = person(company, employee)
    _check_target(doc.user_id)
    row = frappe.db.get_value('ASOUD Access Assignment', {'company': company, 'employee': employee},
        ['name', 'user', 'native_role', 'managed_role', 'modified'], as_dict=True)
    if not row or doc.user_id != row.user:
        frappe.throw('این پرونده هنوز حساب دفترمحور معتبر ندارد؛ اتصال حساب را بررسی کنید.')
    return doc, row


def get_account(company, employee=None, profile_operation=None, profile=None, history_start=0, user=None):
    from asoud_erp.services import business_permissions
    from asoud_erp.services.person_identity import MISSING_CODE, employee_code

    if user is not None:
        gate(company, readonly=True)
        if not isinstance(user, str) or not is_system_admin(user) or employee or profile_operation or profile:
            frappe.throw('نمای حساب محافظت‌شده باید با هویت معتبر مدیر کل و بدون عملیات پروفایل باز شود.', frappe.PermissionError)
        return _administrator_account(company, user, history_start=history_start)
    doc = person(company, employee, active=False, readonly=True)
    if doc.user_id and is_system_admin(doc.user_id):
        if profile_operation or profile:
            _reject_admin_profile(ADMIN_PROFILE)
        return _administrator_account(company, doc.user_id, employee=doc.name, history_start=history_start)
    administrator = bool(doc.user_id and is_system_admin(doc.user_id))
    protected = administrator or doc.user_id == frappe.session.user
    if profile_operation and protected:
        _check_target(doc.user_id)
    row = frappe.db.get_value('ASOUD Access Assignment', {'company': company, 'employee': employee},
        ['name', 'user', 'native_role', 'managed_role', 'modified'], as_dict=True)
    if row and (row.user != doc.user_id or administrator):
        row = None
    grants = {}
    if row:
        for p in frappe.get_all('Custom DocPerm', filters={'role': row.native_role},
                fields=['parent', 'permlevel', *ACCOUNT_ACTIONS], limit_page_length=0):
            key = p.parent + (f'::{p.permlevel}' if p.permlevel else '')
            allowed = ACCOUNT_ACTIONS
            grants[key] = [a for a in allowed if p.get(a) and not (a == 'delete' and p.parent in PROTECTED_HR_DOCTYPES)]
    raw_login = doc.user_id or ''
    suffix = '@users.asoud.invalid'
    mobile_login = raw_login.endswith(suffix) and raw_login.removesuffix(suffix).isdigit()
    login = raw_login.removesuffix(suffix) if mobile_login else raw_login
    method = 'mobile' if mobile_login else 'email'
    user = frappe.db.get_value('User', doc.user_id, ['enabled', 'creation', 'last_login', 'modified', 'username'],
                               as_dict=True) if doc.user_id else None
    enabled = bool(user and user.enabled)
    pending = bool(doc.user_id and enabled and account_state.get(doc.user_id)['activation_pending'])
    from asoud_erp.services.office_account_lifecycle import can_manage
    from asoud_erp.services.office_permission_scope import action_assignment, native_roles

    live = action_assignment(doc.user_id, company) if row and doc.user_id else None
    native_live = bool(row and enabled and row.native_role == account_role(doc.user_id, company)
        and row.native_role in native_roles(doc.user_id, company)
        and row.native_role in frappe.get_roles(doc.user_id))
    specialized, action_invalid = [], False
    if row and actions.field_ready():
        try:
            specialized = actions.assigned(frappe.db.get_value(
                'ASOUD Access Assignment', row.name, 'action_permissions_json'))
        except (TypeError, ValueError):
            action_invalid = True
            frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', row.name)
    can_edit = bool(not protected and live and not action_invalid and actions.office_authority(company))
    available = _catalog_for_actor(company)
    permissions = groups(company, can_edit, available)
    if administrator and is_system_admin():
        permissions.extend(business_permissions.site_groups(company))
    history = frappe.get_all('ASOUD Security Audit', filters={
        'company': company, 'target_type': 'User', 'target': doc.user_id,
        'action': ['in', ['access.account_create', 'account.office_disable', 'account.office_enable',
                         'account.office_cancel_invitation', 'account.manual_invitation_issue',
                         'account.invitation_send', 'account.office_invitation_attempt', 'access.account_save']],
    }, fields=['occurred_on', 'actor', 'action', 'result'], limit_page_length=15) if doc.user_id else []
    source_raw = frappe.db.get_value('ASOUD Access Assignment', row.name, 'permission_sources_json') if row else None
    try:
        sources = reconcile_sources(permission_sources(source_raw, grants, specialized), grants, specialized)
    except (ValueError, TypeError, KeyError):
        frappe.throw('منشأ مجوزهای این حساب نیازمند بازبینی مدیر است.')
    result = {'employee': employee, 'title': doc.employee_name, 'designation': doc.designation or '',
        'company': company, 'department': doc.department or '', 'personnel_status': doc.status,
        'personnel_code': employee_code(company, employee) or MISSING_CODE,
        'mobile': registered_contact(doc, 'mobile'), 'email': registered_contact(doc, 'email'),
        'created_on': user.creation if user else None, 'last_login': user.last_login if user else None,
        'account_modified_on': user.modified if user else None, 'account_history': history,
        'can_manage_state': bool(not protected and doc.status == 'Active' and doc.user_id and can_manage(doc.user_id)
            and not ({'System Manager', 'HR Manager'} & set(frappe.get_roles(doc.user_id)))),
        'user': doc.user_id or '', 'site_admin': administrator, 'legacy': bool(doc.user_id and not row and not administrator),
        'can_link_account': is_system_admin() and not doc.user_id and doc.status == 'Active',
        'login': login, 'username': user.get('username') if user else None,
        'registered_delivery': bool(login and login == registered_contact(doc, method)),
        'account_status': ('no_account' if not doc.user_id else 'disabled' if not enabled else
                           'pending' if pending else 'active'),
        'activation_pending': pending,
        'profile': row.managed_role if row else None,
        'token': str(row.modified) if native_live and not protected else None,
        'grants': grants, 'catalog': available, 'catalog_layout': access_catalog_layout.read(available),
        'action_permissions': specialized, 'action_permissions_invalid': action_invalid,
        'can_edit_actions': can_edit, 'native_inactive': business_permissions.inactive_modules(),
        'secretariat_permissions': permissions, 'permission_sources': sources,
        'can_adopt': False, 'adoption_token': None, 'adoption_notice': '',
        'profile_mismatch': False, 'profile_warning': ''}
    if row:
        result['profile_mismatch'], result['profile_warning'] = _profile_warning(company, row.managed_role, sources)
    try:
        history_start = int(history_start)
        if history_start < 0:
            raise ValueError
    except (ValueError, TypeError):
        frappe.throw('صفحه سوابق معتبر نیست.')
    result['access_history'] = frappe.get_all('ASOUD Security Audit', filters={
        'company': company, 'target_type': 'User', 'target': doc.user_id,
        'action': ['in', ['access.account_save', 'access.permission_change', 'access.account_link', 'access.account_adopt', 'access.profile_propagate']],
    }, fields=['occurred_on', 'actor', 'action', 'details'], order_by='occurred_on desc, name desc',
        limit_start=history_start, limit_page_length=30) if doc.user_id else []
    result['scope_notice'] = ('حساب یا همکاری غیرفعال است؛ مجوز ذخیره‌شده به معنی دسترسی اجرایی نیست.'
        if not enabled or doc.status != 'Active' else
        'مجوزهای این دفتر؛ محدودیت اسناد شخصی، مجوزهای کاربر و قواعد هر سند همچنان اعمال می‌شوند.')
    # Do not expose identifiers or values belonging to a different office.
    result['user_restrictions'] = frappe.db.sql(
        "select allow as document_type, count(*) as restriction_count from `tabUser Permission` "
        "where user=%s and (allow<>'Company' or for_value=%s) group by allow order by allow",
        (doc.user_id, company), as_dict=True) if doc.user_id else []
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.request_access import company_access

    executable = bool((administrator or native_live) and company_access(company, doc.user_id))
    result['effective_grants'] = {
        key: [action for action in chosen if has_grant(doc.user_id, company,
            key.partition('::')[0], action, int(key.partition('::')[2] or 0))
            and frappe.has_permission(key.partition('::')[0], action, user=doc.user_id)]
        for key, chosen in grants.items()
    } if executable else {}
    # This is a projection for review, not a runtime grant. Use the same live
    # assignment already checked above and the same operational catalogue as
    # the editor. Do not query every form and assignment once again per key.
    result['effective_actions'] = (effective_actions(permissions, result['effective_grants'], specialized)
        if executable and (administrator or live) and not action_invalid else [])
    if result['legacy']:
        result['scope_notice'] = 'حساب متصل‌شده مجوزهای قبلی خود را دارد؛ این ماتریس فقط مجوزهای دفترمحور ثبت‌شده را نشان می‌دهد. نقش‌های سراسری قبلی نیازمند بازبینی مدیر هستند.'
        adoption = _adoption_review(doc)
        result.update(can_adopt=bool(adoption), adoption_token=adoption,
                      adoption_notice='یک تخصیص خالی در همین دفتر ساخته می‌شود. هیچ مجوزی از سوابق کپی نمی‌شود.'
                      if adoption else 'انتقال این حساب ممکن نیست. مدیر کل باید عضویت دفتر، نقش‌ها و مجوزهای قبلی را بازبینی کند.')
    result['scope_notice'] += ' نمایش مجوز اجرایی در سطح نوع سند است؛ دسترسی به هر رکورد هنگام عملیات و با محدودیت‌های همان سند کنترل می‌شود.'
    if profile_operation:
        if not result['token'] or action_invalid:
            frappe.throw('تخصیص معتبر برای پیش‌نمایش مجوز وجود ندارد.', frappe.PermissionError)
        proposed = _profile_operation(company, sources, profile_operation, profile)
        _check_specialist_source(company, doc.user_id, sources, proposed)
        result.update(proposed_grants=source_grants(proposed),
            proposed_actions=source_actions(proposed),
            profile_revision=proposed['revision'], proposed_profile=proposed['profile'])
        _validate_delegation(company, grants, result['proposed_grants'], available)
        _validate_dependencies(company, grants, specialized, result['proposed_grants'], result['proposed_actions'], permissions)
    return result


def _administrator_account(company, user, employee=None, history_start=0):
    from asoud_erp.services import business_permissions

    available = site_catalog()
    permissions = [*groups(company, False, available, site=True), *business_permissions.site_groups(company, user=user)]
    profile = _administrator(company, available, permissions, len(active_named_admins()), user=user)
    account = frappe.db.get_value('User', user, ['full_name', 'enabled', 'creation', 'last_login', 'modified'], as_dict=True)
    try:
        history_start = int(history_start)
        if history_start < 0:
            raise ValueError
    except (ValueError, TypeError):
        frappe.throw('صفحه سوابق معتبر نیست.')
    audit_filters = {'target_type': 'User', 'target': user,
                     'action': ['like', 'system_admin.%']}
    # Global authority events are visible only to another official administrator.
    if not is_system_admin():
        audit_filters['company'] = company
    history = frappe.get_all('ASOUD Security Audit', filters=audit_filters,
        fields=['occurred_on', 'actor', 'action', 'result', 'details'],
        order_by='occurred_on desc, name desc', limit_start=history_start, limit_page_length=30)
    return {**profile, 'employee': employee, 'title': account.full_name or ADMIN_TITLE,
        'profile': ADMIN_PROFILE, 'catalog': available, 'secretariat_permissions': permissions,
        'login': user, 'account_history': history[:15], 'access_history': history,
        'account_status': 'active' if account.enabled else 'disabled', 'created_on': account.creation,
        'last_login': account.last_login, 'account_modified_on': account.modified, 'can_edit_actions': False,
        'can_manage_state': False, 'can_adopt': False, 'can_link_account': False, 'legacy': False,
        'activation_pending': False, 'token': None, 'permission_sources': {}, 'user_restrictions': [],
        'scope_notice': 'مجوزهای واقعی مدیر کل در دفتر انتخاب‌شده؛ تغییر این حساب فقط از مدیریت رسمی مدیران سایت مجاز است.'}


def _profile_warning(company, name, source):
    if inconsistent_copy(name, source):
        return True, 'نام و منشأ کپی پروفایل یکسان نیستند. پس از بررسی، پروفایل را دوباره اعمال یا کپی را لغو کنید.'
    if not name:
        return False, ''
    profile = frappe.db.get_value('ASOUD Role Definition', {'name': name, 'company': company},
                                  ['modified', 'enabled', 'template_permissions'], as_dict=True)
    if not profile:
        return True, 'پروفایل ثبت‌شده در این دفتر قابل تأیید نیست. منشأ دسترسی را بازبینی کنید.'
    if not profile.enabled:
        return False, ('پروفایل غیرفعال است؛ سهم اتصال زنده برداشته شده و مجوزهای مستقل حفظ شده‌اند.'
                       if source.get('link_mode') == 'live' else 'پروفایل غیرفعال است. مجوزهای کپی‌شده قبلی حفظ شده‌اند.')
    if source['revision'] != str(profile.modified):
        return False, 'نسخهٔ پروفایل تغییر کرده است. به‌روزرسانی کپی نیاز به تأیید دارد.'
    _, expected = actions.template(profile.template_permissions)
    if set(expected) - set(source['copied_actions']):
        return False, 'برخی اقدامات پروفایل در کپی حساب نیستند. پیش از به‌روزرسانی استثناهای شخصی را بررسی کنید.'
    return False, ''


def _check_specialist_source(company, user, before, after, *, lock=False):
    # Even changing attribution alone could make a previously personal right
    # removable by a later revoke operation.
    if ((before['copied_actions'] or after['copied_actions']
            or before['personal_actions'] != after['personal_actions'])
            and (user == frappe.session.user or not actions.office_authority(company, lock=lock))):
        frappe.throw('تغییر منشأ مجوز تخصصی فقط در اختیار مدیر کل دفتر جاری است.', frappe.PermissionError)


def _profile_operation(company, sources, operation, profile, *, lock=False):
    if operation == 'refresh' and profile != sources['profile']:
        frappe.throw('پروفایل کپی‌شده قبلی را برای به‌روزرسانی انتخاب کنید.')
    selected = None
    if operation in ('apply', 'refresh', 'link'):
        selected = get_profile(company, profile, lock=lock)
        if selected['readonly'] or not selected['enabled']:
            frappe.throw('فقط پروفایل فعال همین دفتر قابل اتصال یا کپی است.')
    try:
        return apply_source_operation(sources, operation, selected)
    except ValueError as error:
        frappe.throw(str(error))


def save_account_access(company, employee, grants, token, profile=None, action_permissions=actions.OMITTED,
                        action_profile_revision=None, profile_operation=None, profile_revision=None):
    try:
        with actions.atomic():
            return _save_account_access(company, employee, grants, token, profile,
                                        action_permissions, action_profile_revision, profile_operation, profile_revision)
    except Exception:
        frappe.clear_cache()
        raise


def _save_account_access(company, employee, grants, token, profile, action_permissions, action_profile_revision,
                         profile_operation=None, profile_revision=None):
    doc, row = assignment(company, employee)
    explicit = action_permissions is not actions.OMITTED
    if explicit:
        actions.require_authority(company, target=row.user)
        action_permissions = _action_keys(action_permissions)
    elif action_profile_revision is not None:
        frappe.throw('نسخه الگو بدون مجموعه صریح مجوز تخصصی معتبر نیست.')
    frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
    frappe.db.sql('select name from tabUser where name=%s for update', (row.user,))
    _check_target(row.user)
    record = frappe.get_doc('ASOUD Access Assignment', row.name, for_update=True)
    live_employee = frappe.db.get_value('Employee', employee, ['company', 'user_id', 'status'], as_dict=True, for_update=True)
    if (not live_employee or live_employee.company != company or live_employee.status != 'Active'
            or live_employee.user_id != row.user or record.company != company or record.user != row.user
            or record.employee != employee or record.native_role != account_role(row.user, company)):
        frappe.throw('اتصال حساب یا تخصیص دفتر تغییر کرده است؛ دوباره بارگذاری کنید.', frappe.PermissionError)
    if str(record.modified) != token:
        frappe.throw('دسترسی تغییر کرده است؛ دوباره بارگذاری کنید.', frappe.TimestampMismatchError)
    if action_profile_revision is not None:
        # Older clients sent the reviewed profile version with the specialist
        # copy only. It must now also match the full server-side preview.
        if not profile or profile_operation not in (None, 'apply') or profile_revision not in (None, action_profile_revision):
            frappe.throw('نسخهٔ پروفایل با عملیات انتخاب‌شده یکسان نیست.')
        profile_operation, profile_revision = 'apply', action_profile_revision
    if not profile_operation and ((record.managed_role or None) != (profile or None) or profile_revision is not None):
        frappe.throw('برای تغییر پروفایل، ابتدا پیش‌نمایش اعمال یا لغو کپی را تأیید کنید.')
    if profile and not profile_operation:
        selected = get_profile(company, profile)
        if selected['readonly'] or (not selected['enabled'] and record.managed_role != profile):
            frappe.throw('فقط پروفایل فعال همین دفتر قابل اعمال است.')
    from asoud_erp.services.office_permission_scope import native_roles

    if (not frappe.db.get_value('User', row.user, 'enabled')
            or row.native_role not in native_roles(row.user, company)):
        frappe.throw('حساب یا همکاری فعال و معتبر نیست؛ تغییر مجوز مجاز نیست.', frappe.PermissionError)
    current = get_account(company, employee)
    if current['token'] != token:
        frappe.throw('تخصیص دفتر یا نسخهٔ حساب تغییر کرده است.', frappe.TimestampMismatchError)
    wanted = normalize(grants, current['catalog'])
    before_native = current['grants']
    corrupt_actions = False
    try:
        before_actions = actions.assigned(record.get('action_permissions_json'))
    except (TypeError, ValueError):
        frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', record.name)
        if explicit or profile_operation or (record.managed_role or None) != (profile or None):
            frappe.throw('داده مجوز تخصصی تخصیص نیازمند بررسی مدیر است.')
        # Native-only updates do not repair, re-encode or discard corrupt
        # specialized grants or their provenance. Runtime grants stay denied.
        corrupt_actions = True
        before_actions = []
    sources = reconcile_sources(permission_sources(record.get('permission_sources_json'), before_native,
        before_actions), before_native, before_actions)
    previous_profile, previous_revision = record.managed_role or None, sources['revision']
    if profile_operation:
        proposed = _profile_operation(company, sources, profile_operation, profile, lock=True)
        _check_specialist_source(company, row.user, sources, proposed, lock=True)
        expected_actions = source_actions(proposed)
        if (proposed['revision'] != profile_revision
                or merge_grants(wanted) != source_grants(proposed)
                or (action_permissions if explicit else before_actions) != expected_actions):
            frappe.throw('پیش‌نمایش مجوز تغییر کرده است؛ دوباره بازبینی و تأیید کنید.', frappe.TimestampMismatchError)
        sources = proposed
        profile = proposed['profile']
    else:
        if current['profile_mismatch']:
            frappe.throw(current['profile_warning'])
        sources = reconcile_sources(sources, wanted, action_permissions if explicit else before_actions)
    changed = {}
    native_keys = {key for key in set(before_native) | set(wanted)
                   if set(before_native.get(key, ())) != set(wanted.get(key, ()))}
    native_changed = bool(native_keys)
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
        actions.validate_additions(company, before, action_permissions)
        if (not profile_operation and not native_changed and not any(changed.values())
                and (record.managed_role or None) == (profile or None)):
            return current
    _validate_delegation(company, before_native, wanted, current['catalog'])
    _validate_dependencies(company, before_native, before_actions, wanted,
                           action_permissions if explicit else before_actions, current['secretariat_permissions'])
    _write_native_grants(row.native_role, before_native, wanted, current['catalog'])
    record.managed_role = profile or None
    previous_source_flag = frappe.flags.get('asoud_permission_sources_write')
    frappe.flags.asoud_permission_sources_write = record.name
    try:
        if corrupt_actions:
            record.save(ignore_permissions=True)
        else:
            record.permission_sources_json = json.dumps(sources, ensure_ascii=False, sort_keys=True)
            with actions.writing(record, actions.assignment_json(action_permissions if explicit else before_actions)):
                record.save(ignore_permissions=True)
    finally:
        frappe.flags.asoud_permission_sources_write = previous_source_flag
    if any(changed.values()):
        security_audit.record('access.action_assignment_change', company=company,
            target_type=record.doctype, target=record.name, strict=True,
            details={**changed, 'target_user': row.user, 'profile': profile,
                     'profile_revision': sources['revision'], 'previous_revision': token,
                     'revision': str(record.modified), 'request_ref': frappe.flags.get('asoud_action_receipt')})
    frappe.clear_cache(user=row.user)
    if explicit and native_changed:
        frappe.db.after_commit.add(lambda: frappe.clear_cache(user=row.user))
    security_audit.record('access.account_save', company=company, target_type='User', target=row.user,
        strict=True, details={'before': before_native, 'after': wanted, 'profile': profile,
                              'previous_revision': token, 'revision': str(record.modified)})
    if profile_operation:
        titles = {r.name: r.title for r in frappe.get_all('ASOUD Role Definition',
            filters={'company': company, 'name': ['in', [previous_profile or '', profile or '']]},
            fields=['name', 'title'])}
        security_audit.record('access.permission_change', company=company, target_type='User', target=row.user,
            strict=True, details={'document': 'profile', 'operation': profile_operation,
                'profile_before_title': titles.get(previous_profile), 'profile_after_title': titles.get(profile),
                'profile_before_revision': previous_revision, 'profile_after_revision': sources['revision']})
    for key in sorted(set(before_native) | set(wanted)):
        if sorted(before_native.get(key, [])) != sorted(wanted.get(key, [])):
            security_audit.record('access.permission_change', company=company, target_type='User', target=row.user,
                strict=True, details={'document': key, 'before': before_native.get(key, []),
                    'after': wanted.get(key, []), 'operation': profile_operation or 'manual'})
    if explicit and before_actions != action_permissions:
        security_audit.record('access.permission_change', company=company, target_type='User', target=row.user,
            strict=True, details={'document': 'specialized', 'before': before_actions,
                'after': action_permissions, 'operation': profile_operation or 'manual'})
    return get_account(company, employee)


def list_accounts(company, start=0, page_length=50, search='', status='', profile=None, kind='personnel', department=None):
    from asoud_erp.services.personnel_representation import enabled as representation_is_enabled

    gate(company, readonly=True)
    try:
        start, page_length = int(start), int(page_length)
    except (TypeError, ValueError):
        frappe.throw('شماره صفحه معتبر نیست.')
    if start < 0 or not 1 <= page_length <= 100:
        frappe.throw('محدوده صفحه معتبر نیست.')
    if not isinstance(search, str) or len(search) > 140:
        frappe.throw('عبارت جست‌وجو معتبر نیست.')
    if status not in ('', 'active', 'pending', 'disabled', 'no_account', 'inactive_personnel', 'review'):
        frappe.throw('وضعیت حساب معتبر نیست.')
    if department not in (None, '') and (not isinstance(department, str) or len(department) > 140 or
            not frappe.db.exists('Department', {'name': department, 'company': company})):
        frappe.throw('واحد سازمانی معتبرِ همین دفتر را انتخاب کنید.', frappe.PermissionError)
    if profile:
        get_profile(company, profile)
    if kind not in ('personnel', 'system'):
        frappe.throw('نوع فهرست حساب معتبر نیست.')
    site_admins = set(active_named_admins()) | {'Administrator'}
    if kind == 'system':
        if department or profile or status in ('pending', 'no_account', 'inactive_personnel', 'review'):
            return []
        state_filter = ' and u.enabled=' + ('1' if status == 'active' else '0') if status else ''
        # Membership is explicit; never infer access from a site-wide manager role.
        # Read-only accounts without personnel are never fabricated as Employees.
        rows = frappe.db.sql(
            "select u.name, u.name as user_id, u.full_name as employee_name, '' as employee_number, "
            "'' as department, '' as designation, 1 as system_account, u.enabled "
            "from tabUser u where u.user_type='System User' and u.name<>'Guest' "
            "and not exists (select 1 from tabEmployee e where e.user_id=u.name and e.company=%s) "
            "and (u.name in %s or exists (select 1 from tabCompany c where c.name=%s and c.owner=u.name) "
            "or exists (select 1 from `tabUser Permission` p where p.user=u.name and p.allow='Company' "
            "and p.for_value=%s and p.apply_to_all_doctypes=1) "
            "or exists (select 1 from `tabASOUD Office Role Assignment` a join `tabASOUD Role Definition` d on d.name=a.role_definition and d.enabled=1 join `tabHas Role` h on h.parent=d.role_profile and h.parenttype='Role Profile' join tabRole r on r.name=h.role and r.disabled=0 where a.user=u.name and a.company=%s)) "
            "and (u.full_name like %s or u.name like %s)" + state_filter + " order by u.full_name, u.name limit %s offset %s",
            (company, tuple(sorted(site_admins)), company, company, company, '%' + search.strip() + '%', '%' + search.strip() + '%',
             page_length, start), as_dict=True)
        for row in rows:
            row['account_status'] = 'active' if row.enabled else 'disabled'
            row['can_represent'] = False
            row['site_admin'] = row.user_id in site_admins
        return rows
    representation_enabled = (
        frappe.session.user == 'Administrator'
        and representation_is_enabled()
    )
    # Filter before LIMIT so a common account state/profile cannot hide later matches.
    pending = ("exists (select 1 from `tabASOUD Account State` s where s.user=e.user_id "
               "and s.activation_pending=1)" if frappe.db.table_exists('ASOUD Account State') else '0=1')
    conditions, params = ['e.company=%s'], [company]
    if department:
        conditions.append('e.department=%s')
        params.append(department)
    if search.strip():
        conditions.append("(e.employee_name like %s or e.employee_number like %s or e.user_id like %s)")
        params.extend(['%' + search.strip() + '%'] * 3)
    status_sql = {
        'no_account': "coalesce(e.user_id, '')=''",
        'disabled': "coalesce(e.user_id, '')<>'' and coalesce(u.enabled, 0)=0",
        'pending': f'u.enabled=1 and ({pending})',
        'active': f"u.enabled=1 and not ({pending})",
        'inactive_personnel': "e.status<>'Active'",
    }
    if status and status != 'review':
        conditions.append('(' + status_sql[status] + ')')
    if profile or status == 'review':
        conditions.append('e.user_id not in %s')
        params.append(tuple(sorted(site_admins)))
        conditions.append(_LINK_MISMATCH if status == 'review' else 'not ' + _LINK_MISMATCH)
    if profile:
        conditions.append('a.managed_role=%s')
        params.append(profile)
    rows = frappe.db.sql(
        'select e.name, e.employee_name, e.employee_number, e.designation, e.department, e.user_id, '
        f'a.managed_role as profile, {_LINK_MISMATCH} as profile_mismatch, '
        'e.status as personnel_status, e.cell_number, e.personal_email, e.company_email '
        'from `tabEmployee` e left join tabUser u on u.name=e.user_id '
        'left join `tabASOUD Access Assignment` a on a.company=e.company and a.employee=e.name and a.user=e.user_id where '
        + ' and '.join(conditions) + ' order by e.employee_name asc, e.name asc limit %s offset %s',
        (*params, page_length, start), as_dict=True)
    users = [row.user_id for row in rows if row.user_id]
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
        row['site_admin'] = user in site_admins
        row['profile_mismatch'] = bool(row.profile_mismatch) and not row['site_admin']
        if row['site_admin']:
            row['profile'] = ADMIN_PROFILE
        row['account_status'] = ('no_account' if not user else
            'disabled' if not enabled.get(user, False) else
            'pending' if states.get(user, False) else 'active')
        row['can_represent'] = (representation_enabled and row.personnel_status == 'Active'
                                and row['account_status'] == 'active' and not row['site_admin'])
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


def link_account(company, employee, user):
    if is_system_admin():
        from asoud_erp.services.business_permissions import require_site
        require_site(company, 'admin.accounts')
    from asoud_erp.services.office_account_lifecycle import can_manage
    from asoud_erp.services.request_access import company_access

    person(company, employee)
    if not isinstance(user, str) or not can_manage(user) or user == frappe.session.user:
        frappe.throw('اتصال حساب موجود فقط توسط مدیر کل و برای حساب غیرمحافظت‌شده مجاز است.', frappe.PermissionError)
    _check_target(user)
    if not company_access(company, user):
        frappe.throw('حساب موجود باید از قبل به همین دفتر تعلق داشته باشد.', frappe.PermissionError)
    with actions.atomic('asoud_account_link'):
        frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
        account = frappe.get_doc('User', user, for_update=True)
        _check_target(account.name)
        if not company_access(company, user):
            frappe.throw('عضویت حساب در این دفتر تغییر کرده است؛ دوباره بررسی کنید.', frappe.PermissionError)
        doc = frappe.get_doc('Employee', employee, for_update=True)
        if (not account.enabled or account.user_type != 'System User'
                or {'System Manager', 'HR Manager'} & set(frappe.get_roles(user))):
            frappe.throw('اتصال این حساب مدیریتی یا غیرفعال مجاز نیست.', frappe.PermissionError)
        if doc.company != company or doc.status != 'Active' or doc.user_id:
            frappe.throw('پرسنل فعال و بدون حساب همین دفتر را انتخاب کنید.')
        if frappe.db.exists('Employee', {'user_id': user, 'status': 'Active'}):
            frappe.throw('این حساب به پرسنل فعال دیگری متصل است.')
        # Preserve existing roles and native User Permissions exactly. Linking identity
        # is not permission migration and must not change another company's access.
        doc.user_id = user
        doc.create_user_permission = 0
        doc.save(ignore_permissions=True)
        security_audit.record('access.account_link', company=company, target_type='User', target=user,
            strict=True, details={'employee': employee, 'operation': 'link_existing'})
        return get_account(company, employee)


def _adoption_review(doc, locked_user=None):
    """Only adopt a single-office, unprivileged employee login. No guessed legacy ownership."""
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.office_account_lifecycle import can_manage
    from asoud_erp.services.request_access import company_access

    user, company = doc.user_id, doc.company
    if (not user or not can_manage(user) or user == frappe.session.user or is_system_admin(user)
            or doc.status != 'Active' or ended_employees(company, [doc.name])
            or not company_access(company, user)):
        return None
    account = locked_user or frappe.get_doc('User', user)
    roles = {r.role for r in account.roles}
    if (user != account.name or not account.enabled or account.user_type != 'System User'
            or account.role_profile_name or roles - {'Employee', 'All', 'Desk User'}
            or frappe.db.exists('Company', {'owner': user})
            or frappe.db.exists('ASOUD Office Role Assignment', {'user': user})
            or frappe.db.exists('ASOUD Access Assignment', {'user': user})
            or frappe.db.exists('ASOUD Access Assignment', {'employee': doc.name})
            or frappe.db.exists('Employee', {'name': ['!=', doc.name], 'user_id': user, 'status': 'Active'})
            or frappe.db.exists('Role', account_role(user, company))):
        return None
    restrictions = frappe.db.sql(
        'select `allow`,for_value,apply_to_all_doctypes,modified from `tabUser Permission` '
        'where user=%s limit 2' + (' for update' if locked_user else ''), (user,), as_dict=True)
    if (len(restrictions) != 1 or restrictions[0].allow != 'Company'
            or restrictions[0].for_value != company or not restrictions[0].apply_to_all_doctypes):
        return None
    return hashlib.sha256(json.dumps([frappe.session.user, company, user, doc.name, sorted(roles),
        str(doc.modified), str(account.modified), str(restrictions[0].modified)]).encode()).hexdigest()


def _attach_assignment(company, employee, user, role):
    frappe.get_doc({'doctype': 'ASOUD Access Assignment', 'user': user.name,
        'company': company, 'employee': employee, 'native_role': role}).insert(ignore_permissions=True)
    user.reload()
    user.save(ignore_permissions=True)
    frappe.clear_cache(user=user.name)


def adopt_account(company, employee, adoption_token):
    if is_system_admin():
        from asoud_erp.services.business_permissions import require_site
        require_site(company, 'admin.accounts')
    doc = person(company, employee)
    if not is_system_admin() or not doc.user_id or not isinstance(adoption_token, str) or not adoption_token:
        frappe.throw('ابتدا اتصال و دسترسی حساب را با اختیار مدیر کل بازبینی کنید.', frappe.PermissionError)
    _check_target(doc.user_id)
    with actions.atomic('asoud_account_adopt'):
        frappe.db.sql('select name from tabCompany where name=%s for update', (company,))
        user = frappe.get_doc('User', doc.user_id, for_update=True)
        locked = frappe.get_doc('Employee', employee, for_update=True)
        if locked.company != company or locked.user_id != user.name:
            frappe.throw('اتصال دفتر و حساب تغییر کرده است.', frappe.TimestampMismatchError)
        if _adoption_review(locked, user) != adoption_token:
            frappe.throw('اطلاعات یا مجوزهای حساب تغییر کرده است. دوباره بازبینی کنید.', frappe.TimestampMismatchError)
        role = account_role(user.name, company)
        frappe.get_doc({'doctype': 'Role', 'role_name': role, 'desk_access': 1}).insert(ignore_permissions=True)
        _attach_assignment(company, employee, user, role)
        result = get_account(company, employee)
        if not result['token'] or merge_grants(result['grants']) or result['action_permissions']:
            frappe.throw('ایجاد تخصیص خالی همین دفتر ممکن نشد. مجوزهای حساب را بازبینی کنید.')
        security_audit.record('access.account_adopt', company=company, target_type='User', target=user.name,
            strict=True, details={'employee': employee, 'operation': 'adopt_empty_office'})
        return result


def create_account(company, employee, contact=None, method='email', invite=False, delivery=None,
                   *, username=None, channels=None, profile=None, grants=None, profile_revision=None,
                   action_permissions=actions.OMITTED, profile_operation=None):
    if is_system_admin():
        from asoud_erp.services.business_permissions import require_site
        require_site(company, 'admin.accounts')
    from asoud_erp.services.credential_policy import normalize_email, normalize_mobile

    doc = person(company, employee)
    if profile_operation not in (None, 'apply', 'link') or (profile_operation and not profile):
        frappe.throw('نوع اتصال پروفایل هنگام ایجاد حساب معتبر نیست.')
    channel_flow = username is not None or channels is not None
    if not channel_flow and (profile is not None or grants is not None or profile_revision is not None
                             or action_permissions is not actions.OMITTED or profile_operation is not None):
        frappe.throw('برای تخصیص پروفایل هنگام ایجاد، نام کاربری و روش فعال‌سازی را تعیین کنید.')
    _reject_admin_profile(profile)
    specialized = _action_keys(action_permissions) if action_permissions is not actions.OMITTED else []
    if specialized and not profile:
        frappe.throw('برای مجوز تخصصی هنگام ساخت حساب، یک پروفایل فعال را انتخاب کنید.')
    if specialized:
        actions.require_authority(company)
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
                    ['template_key', 'modified', 'template_permissions'], as_dict=True, for_update=True)
                if not template or not template.template_key or str(template.modified) != profile_revision:
                    frappe.throw('پروفایل این دفتر تغییر کرده یا معتبر نیست؛ دوباره انتخاب کنید.',
                                 frappe.TimestampMismatchError)
            elif profile_revision is not None:
                frappe.throw('نسخهٔ پروفایل بدون انتخاب پروفایل معتبر نیست.')
            if not isinstance(grants, dict):
                frappe.throw('جدول مجوزهای حساب معتبر نیست.')
            grants = normalize(grants)
            if profile:
                native, expected = actions.template(template.template_permissions)
                if merge_grants(grants) != merge_grants(native) or specialized != expected:
                    frappe.throw('مجوزها با نسخهٔ انتخاب‌شدهٔ پروفایل یکسان نیستند.')
                actions.validate_additions(company, [], specialized)
                _validate_dependencies(company, {}, [], grants, specialized)
            _validate_delegation(company, {}, grants)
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
        _attach_assignment(company, employee, user, role)
        state = account_state.ensure(user.name)
        state.activation_pending = 1
        state.save(ignore_permissions=True)
        result = get_account(company, employee)
        if channel_flow and (profile is not None or grants is not None):
            result = save_account_access(company, employee, grants, result['token'], profile,
                action_permissions=specialized if specialized else actions.OMITTED,
                profile_operation=(profile_operation or 'apply') if profile else None, profile_revision=profile_revision)
        if invite and not channel_flow:
            result['activation'] = invite_account(company, employee, registered=use_registered_contact,
                                                  delivery=delivery)
        security_audit.record('access.account_create', company=company, target_type='User', target=user.name, strict=True)
        if channel_flow:
            result['login'] = user.name
        return result
    except Exception:
        frappe.db.rollback(save_point='office_account_create')
        raise


def invite_account(company, employee, registered=False, delivery=None):
    if is_system_admin():
        from asoud_erp.services.business_permissions import require_site
        require_site(company, 'admin.accounts')
    from asoud_erp.services import account_recovery
    from asoud_erp.services.hr_onboarding import _activate

    doc, row = assignment(company, employee)
    account_state.ensure(row.user, lock=True)
    user = frappe.get_doc('User', row.user, for_update=True)
    _check_target(user.name)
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
    gate(company, readonly=True)
    if not is_system_admin():
        frappe.throw('بازبینی دسترسی‌های فاقد محدوده فقط برای مدیر کل مجاز است.', frappe.PermissionError)
    # Review is independent of the paginated management directory.
    people = frappe.get_all('Employee', filters={'company': company}, fields=['user_id'], limit_page_length=0)
    users = [row.user_id for row in people if row.user_id]
    return {'assignments': frappe.get_all('ASOUD Access Assignment',
        filters={'user': ['in', users or ['']], 'company': ['is', 'not set']},
        fields=['name', 'user', 'managed_role', 'native_role'], limit_page_length=500),
        'profiles': [profile_row(row) for row in frappe.get_all('ASOUD Role Definition',
            filters={'company': ['is', 'not set']}, fields=['*'], limit_page_length=500)],
        'notice': 'دفتر مجوزهای سراسری قبلی مشخص نیست؛ هیچ انتقال یا حذفی انجام نشده است.'}


def migrate_legacy_profiles():
    """Adopt provably scoped template records in place; preserve all technical identities.

    Global/native-role and workflow responsibilities are intentionally not translated
    into document grants. Unresolved records get a durable review receipt and audit.
    Retrying skips unchanged reviewed states and already adopted records.
    """
    if not is_system_admin():
        frappe.throw('انتقال اطلاعات دسترسی فقط توسط مدیر کل مجاز است.', frappe.PermissionError)
    from asoud_erp.services.role_assignment import _native

    definitions = frappe.get_all('ASOUD Role Definition', filters={'template_key': ['is', 'not set']},
        fields=['name', 'company', 'modified'], order_by='name', limit_page_length=0)
    report = []
    for row in definitions:
        receipt_key = 'access-migration-' + hashlib.sha256(json.dumps([row.name, str(row.modified)]).encode()).hexdigest()
        if frappe.db.exists('ASOUD API Request', receipt_key):
            continue
        try:
            with actions.atomic('asoud_access_migration'):
                reason = None
                if not row.company or not frappe.db.exists('Company', row.company):
                    reason = 'مالکیت دفتر مشخص نیست؛ دسترسی قبلی حفظ شد.'
                if row.company:
                    frappe.db.sql('select name from tabCompany where name=%s for update', (row.company,))
                doc = frappe.get_doc('ASOUD Role Definition', row.name, for_update=True)
                if (frappe.db.exists('Has Role', {'parenttype': 'Role Profile', 'parent': doc.role_profile})
                        or frappe.db.exists('User', {'role_profile_name': doc.role_profile})
                        or frappe.db.exists('ASOUD Office Role Assignment', {'role_definition': doc.name})
                        or frappe.db.exists('Custom DocPerm', {'role': _native(doc.name)})
                        or frappe.db.exists('Role', _native(doc.name))):
                    reason = 'نقش فنی یا مسئولیت سازمانی وابسته است؛ تبدیل خودکار انجام نشد.'
                native, specialized = actions.template(doc.get('template_permissions'))
                if normalize(native) != native or specialized:
                    reason = 'مجوزهای قدیمی نیازمند تأیید مستقل هستند.'
                assignments = frappe.get_all('ASOUD Access Assignment', filters={'managed_role': doc.name},
                    fields=['company', 'employee', 'user', 'native_role'], limit_page_length=0)
                if not assignments:
                    reason = 'مالکیت دفتر تخصیص تأییدشده ندارد؛ بازبینی لازم است.'
                employees = {e.name: e for e in frappe.get_all('Employee',
                    filters={'name': ['in', [a.employee for a in assignments if a.employee] or ['']]},
                    fields=['name', 'company', 'user_id'], limit_page_length=0)}
                for assignment in assignments:
                    employee = employees.get(assignment.employee)
                    if (assignment.company != row.company or not employee or employee.company != row.company
                            or employee.user_id != assignment.user
                            or assignment.native_role != account_role(assignment.user, row.company)):
                        reason = 'محدوده یا اتصال تخصیص قبلی قابل احراز نیست؛ مجوزها حفظ شدند.'
                key = hashlib.sha256(json.dumps([row.company, doc.title.casefold()]).encode()).hexdigest()
                if frappe.db.exists('ASOUD Role Definition', {'template_key': key}):
                    reason = 'نام پروفایل در دفتر تکراری است؛ نیازمند بازبینی است.'
                if not reason:
                    previous = frappe.flags.get('asoud_office_template_write')
                    frappe.flags.asoud_office_template_write = doc.role_code
                    try:
                        doc.template_key = key
                        doc.save(ignore_permissions=True)
                    finally:
                        frappe.flags.asoud_office_template_write = previous
                details = {'definition': row.name, 'adopted': not bool(reason), 'reason': reason or 'انتقال با حفظ شناسه و تخصیص‌ها'}
                security_audit.record('access.legacy_migration', company=row.company or '', target_type=doc.doctype,
                    target=doc.name, strict=True, details=details)
                frappe.get_doc({'doctype': 'ASOUD API Request', 'request_key': receipt_key,
                    'method': 'access.legacy_migration', 'status': 'Completed',
                    'response_json': json.dumps(details, ensure_ascii=False)}).insert(ignore_permissions=True)
                report.append(details)
        except Exception:
            # The savepoint preserves all old grants; the next migrate can retry.
            frappe.log_error(title='Access migration requires review', message=frappe.get_traceback())
            report.append({'definition': row.name, 'adopted': False, 'reason': 'خطا؛ هیچ تغییری اعمال نشد.'})
    return report
