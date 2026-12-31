"""Operational gates shared with mobile. Rights live in the existing office assignment.

A native role check is preserved for unconverted accounts. A scoped account needs
its own live copy and the native document prerequisites in the selected office.
No grant here denotes a workflow participant, record owner or a site administrator.
"""

SYSTEM = ('System Manager',)
HR = SYSTEM + ('HR Manager',)
ISSUERS = HR + ('HR User',)
CONFIG = SYSTEM + ('Accounts Manager',)
DESIGNERS = CONFIG + ('Purchase Manager', 'HR Manager')
ACCOUNTS = CONFIG + ('Accounts User',)
WORKFLOW = 'ASOUD Workflow Definition'
CHART = 'ASOUD Organization Chart'
PARTY = 'ASOUD Party Profile'
PERSON = {'Employee': ['read']}
READ = ['read']
EDIT = ['read', 'write']
CREATE_EDIT = ['read', 'create', 'write']
DOCUMENTS = (
    ('contract', 'قرارداد پرسنلی'),
    ('certificate', 'گواهی اشتغال به کار'),
    ('introduction', 'معرفی‌نامه پرسنلی'),
    ('hiring', 'حکم استخدام'),
)

# Key, Persian section and label, existing unconverted roles, prerequisites, native operations.
MESSAGING = ISSUERS + ('Employee',)
MAIL_WRITE = {'ASOUD Internal Communication': EDIT}
MAIL_CREATE = {**PERSON, 'ASOUD Internal Communication': CREATE_EDIT}
ACTIONS = (
    ('access.manage', 'کاربران و دسترسی', 'مدیریت دسترسی دفتر در حدود اختیار تفویض‌شده',
        ('ASOUD Role Assigner',), (), {}),
    ('accounting.chart.read', 'کدینگ حساب‌ها', 'مشاهده درخت حساب‌ها', ACCOUNTS, (), {'Account': READ}),
    ('accounting.chart.create', 'کدینگ حساب‌ها', 'ایجاد و ورود حساب‌ها', CONFIG,
        (), {'Account': ['create']}),
    ('accounting.chart.edit', 'کدینگ حساب‌ها', 'ویرایش حساب‌ها', CONFIG,
        ('accounting.chart.read',), {'Account': EDIT}),
    ('accounting.chart.delete', 'کدینگ حساب‌ها', 'حذف حساب مجاز', CONFIG,
        ('accounting.chart.read',), {'Account': ['read', 'delete']}),
    ('calendar.holidays', 'تقویم سازمانی', 'مدیریت تعطیلات تقویم سازمانی', HR, (), {}),
    ('hr.checkin.review', 'حضور و غیاب', 'بررسی ترددهای پرسنل', HR, (),
        {**PERSON, 'Employee Checkin': EDIT}),
    ('documents.design', 'گردش کار', 'طراحی قالب پیش‌نویس سند حسابداری', CONFIG + ('Purchase Manager',), (),
        {'ASOUD Document Template': CREATE_EDIT, 'Journal Entry': ['read', 'create']}),
    ('correspondence.compose', 'مکاتبات داخلی', 'تنظیم پیش‌نویس مکاتبه داخلی', MESSAGING, (), MAIL_CREATE),
    ('correspondence.send', 'مکاتبات داخلی', 'ارسال مکاتبه داخلی', MESSAGING, ('correspondence.compose',), MAIL_CREATE),
    ('correspondence.reply', 'مکاتبات داخلی', 'پاسخ به مکاتبات مجاز', MESSAGING, (), MAIL_WRITE),
    ('correspondence.archive', 'مکاتبات داخلی', 'بایگانی مکاتبات ارسالی', MESSAGING, (), MAIL_WRITE),
    ('forms.design', 'فرم‌ساز', 'طراحی و ویرایش پیش‌نویس فرم و سند', DESIGNERS, (), {}),
    ('forms.publish', 'فرم‌ساز', 'انتشار نسخه فرم یا سند', SYSTEM, ('forms.design',), {}),
    ('forms.lifecycle', 'فرم‌ساز', 'فعال‌سازی، غیرفعال‌سازی و کنارگذاری قالب', SYSTEM, ('forms.design',), {}),
    ('workflow.design', 'گردش کار', 'طراحی و مدیریت گردش کار', CONFIG, (),
        {WORKFLOW: CREATE_EDIT, 'ASOUD Workflow Stage': CREATE_EDIT, 'ASOUD Workflow Transition': CREATE_EDIT}),
    ('organization.read', 'ساختار سازمانی', 'مشاهده ساختار سازمانی', ISSUERS, (), {CHART: READ}),
    ('organization.manage', 'ساختار سازمانی', 'ویرایش ساختار سازمانی', HR, ('organization.read',),
        {CHART: CREATE_EDIT, 'Department': EDIT}),
    ('hr.personnel.view', 'پرونده پرسنلی', 'مشاهده پرونده‌های مجاز دفتر', HR, (), {**PERSON, PARTY: READ}),
    ('hr.personnel.edit', 'پرونده پرسنلی', 'ویرایش اطلاعات پایه پرسنل', HR, ('hr.personnel.view',),
        {'Employee': EDIT, PARTY: EDIT, 'Department': READ}),
    ('hr.personnel.create', 'پرونده پرسنلی', 'ثبت پرسنل', HR, ('hr.personnel.view',),
        {'Employee': ['read', 'create'], PARTY: ['read', 'create'], 'Department': READ}),
    ('party.read', 'اشخاص و شرکت‌ها', 'مشاهده طرف‌حساب‌های دفتر', ACCOUNTS, (), {PARTY: READ}),
    ('party.manage', 'اشخاص و شرکت‌ها', 'ایجاد و ویرایش طرف‌حساب', ACCOUNTS, ('party.read',), {PARTY: CREATE_EDIT}),
    *((f'hr.{key}.issue', 'اسناد منابع انسانی', 'مشاهده و صدور ' + title, ISSUERS, (),
       {**PERSON, **({'Contract': ['read', 'create']} if key == 'contract' else {})})
      for key, title in DOCUMENTS),
    *((f'hr.{key}.design', 'قالب‌های منابع انسانی', 'طراحی و انتشار قالب ' + title, HR,
       ('forms.design', f'hr.{key}.issue'), {}) for key, title in DOCUMENTS),
    ('salary.orders.design', 'احکام حقوق و مزایا', 'طراحی قالب حکم حقوق', HR, ('forms.design',), {}),
    ('salary.orders.issue', 'احکام حقوق و مزایا', 'صدور و ویرایش حکم حقوق', HR, (),
        {**PERSON, 'Salary Structure Assignment': READ}),
    ('salary.orders.review', 'احکام حقوق و مزایا', 'بررسی و تصمیم‌گیری درباره حکم مجاز', HR, (),
        {**PERSON, 'Salary Structure Assignment': READ}),
    ('salary.orders.apply_financial', 'احکام حقوق و مزایا', 'ثبت قطعی حکم تأییدشده در حقوق و مزایا', HR, (),
        {**PERSON, 'Salary Structure Assignment': ['read', 'create', 'write', 'submit'],
         'Salary Structure': ['read', 'submit']}),
)
BY_KEY = {row[0]: row for row in ACTIONS}
KEYS = frozenset(BY_KEY)


SITE_ACTIONS = {
    'office.create': ('راه‌اندازی دفتر و انتخاب دفاتر سایت', {'Company': ['read', 'create']}, 'setup.save_office'),
    'setup.structure': ('تنظیم ساختار دفتر و شعبه', {'Company': ['read', 'write'], 'Department': ['read', 'create', 'write'], 'Branch': ['read', 'create', 'write']}, 'setup.create_branch / setup.save_person_code_policy / setup.save_office'),
    'setup.accounting': ('تنظیمات مالی و سال مالی', {'Company': ['read', 'write'], 'Account': ['read', 'create', 'write'], 'Fiscal Year': ['read', 'create', 'write']}, 'setup.update_company_settings / setup.create_fiscal_year / setup.update_account_code_settings'),
    'setup.first_hr': ('تعیین مسئول اولیه منابع انسانی', {'User': ['read', 'write'], 'Employee': ['read']}, 'first_office_setup.create_hr_lead / first_office_setup.complete'),
    'admin.accounts': ('اتصال و مدیریت حساب‌های مجاز سایت', {'User': ['read', 'create', 'write']}, 'access_profiles.create_account'),
    'admin.actions': ('تخصیص مجوزهای تخصصی و کاتالوگ مشترک', {'User': ['read', 'write']}, 'access_profiles.save_account_access'),
}


def site_allowed(company, key, user=None):
    """The real site authority gate; these rights are never ordinary profile grants."""
    import frappe
    from asoud_erp.services.system_admin import is_system_admin
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.office_permission_scope import has_grant

    user = user or frappe.session.user
    if key not in SITE_ACTIONS or not is_system_admin(user) or getattr(frappe.local, 'asoud_personnel_representation', None):
        return False
    if company and not company_access(company, user):
        return False
    return all(frappe.db.exists('DocType', doctype) and all(
        frappe.has_permission(doctype, action, user=user) and (not company or has_grant(user, company, doctype, action))
        for action in rights) for doctype, rights in SITE_ACTIONS[key][1].items())


def require_site(company, key):
    import frappe
    if not site_allowed(company, key):
        frappe.throw('اختیار مدیریتی معتبر و مجوز بومی لازم برای این عملیات برقرار نیست.', frappe.PermissionError)


def site_groups(company=None, user=None):
    return [dict(key='site.operations', title='اختیارات مدیر کل سایت', site_only=True,
        group='management', scope='site', status='محافظت‌شده', items=[value[0] for value in SITE_ACTIONS.values()],
        permissions=[dict(title=value[0], action_keys=[key], requires_grants=value[1], gate=value[2],
            grantable=False, editable=False, revocable=False, operational=True, state='operational',
            effective=site_allowed(company, key, user=user), status='تابع تعیین معتبر مدیر و مجوزهای واقعی بومی')
            for key, value in SITE_ACTIONS.items()])]


def inactive_modules():
    return ['خرید', 'فروش', 'انبار', 'محاسبه ماهانه حقوق و دستمزد']


def supported(required, available):
    return all(set(values) <= available.get(dt, set()) for dt, values in required.items())


def groups(company, can_edit, available=None):
    """Match the same native catalogue used for this profile, with no row queries."""
    from asoud_erp.services.action_permissions import operational
    from asoud_erp.services.office_permission_profiles import catalog

    live = operational(company, 'forms.design')
    native = {item['doctype']: set(item['actions']) for item in (catalog() if available is None else available)}
    sections, ready = {}, set()
    for key, module, title, _, dependencies, grants in ACTIONS:
        active = live and supported(grants, native) and set(dependencies) <= ready
        if active:
            ready.add(key)
        section = sections.setdefault(module, dict(key=key + '.group', title=module, module=module, group='operations',
            scope='company', status='محدود به دفتر، سند و شرایط عملیات', items=[], permissions=[]))
        section['items'].append(title)
        section['permissions'].append(dict(title=title, action_keys=[key], requires=list(dependencies),
            requires_grants=grants, grantable=active, editable=active and can_edit, revocable=can_edit,
            operational=active, state='operational' if active else 'inactive',
            status='تابع دسترسی رکورد و شرایط عملیات' if active else 'پیش‌نیازهای این عملیات در دفتر فراهم نیست.'))
    return list(sections.values())


def active_office():
    import frappe

    return frappe.defaults.get_user_default('company', user=frappe.session.user)


def _context(company):
    """Resolve once per projection. Never reuse this snapshot for later requests."""
    import frappe

    from asoud_erp.services.action_permissions import assigned
    from asoud_erp.services.office_access import effective_roles
    from asoud_erp.services.office_permission_scope import action_assignment, managed
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.secretariat_routing import office_matches
    from asoud_erp.services.system_admin import is_system_admin

    user = frappe.session.user
    if not company or not company_access(company, user):
        return None
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return ('site', set(), None)
    if not managed(user):
        return ('role', set(effective_roles(user, company)), company)
    if not office_matches(company, user):
        return None
    row = action_assignment(user, company)
    if not row:
        return None
    try:
        return ('assignment', set(assigned(row.action_permissions_json)), row.native_role)
    except (ValueError, TypeError):
        return None


def _allows(context, key, legacy_roles=None):
    import frappe

    if not context or key not in BY_KEY:
        return False
    mode, rights, source = context
    _, _, _, roles, _, grants = BY_KEY[key]
    if mode == 'site':
        return all(frappe.db.exists('DocType', dt) and all(frappe.has_permission(dt, action)
            for action in actions) for dt, actions in grants.items())
    if mode == 'role':
        if key == 'calendar.holidays':
            from asoud_erp.services.office_permission_scope import has_grant

            return has_grant(frappe.session.user, source, 'Holiday List', 'write')
        return bool(rights.intersection(roles if legacy_roles is None else legacy_roles))
    def native(dt, action):
        return frappe.db.exists('DocType', dt) and (
        any(p.role == source and not p.get('if_owner') and not p.get('permlevel') and p.get(action)
            for p in frappe.get_meta(dt).permissions) and frappe.has_permission(dt, action))
    return _requirements_satisfied(key, rights, native)


def _requirements_satisfied(key, rights, native, visiting=frozenset()):
    if key not in BY_KEY or key not in rights or key in visiting:
        return False
    _, _, _, _, dependencies, grants = BY_KEY[key]
    return (all(_requirements_satisfied(dep, rights, native, visiting | {key}) for dep in dependencies)
            and all(native(dt, action) for dt, actions in grants.items() for action in actions))


def project_navigation(native_grants, actions):
    """Same assignment prerequisites, no session switch and no record operation.

    Callers supply the reviewed effective contribution union after personal denies.
    This projects business capability keys only; actor/state and other domain gates
    remain conditional and must be described by the preview caller.
    """
    rights = set(actions)
    return sorted(key for key in BY_KEY if _requirements_satisfied(
        key, rights, lambda dt, action: action in native_grants.get(dt, ())))


def allowed(company, key, legacy_roles=None):
    if not company and key == 'workflow.design':
        # Existing site templates without a Company must never inherit an office grant.
        import frappe

        from asoud_erp.services.system_admin import is_system_admin

        return (is_system_admin() and not getattr(getattr(frappe, 'local', None), 'asoud_personnel_representation', None)
                and _allows(('site', set(), None), key))
    return _allows(_context(company), key, legacy_roles)


def require(company, key, legacy_roles=None):
    import frappe

    if not allowed(company, key, legacy_roles):
        frappe.throw('مجوز این عملیات در دفتر انتخاب‌شده وجود ندارد.', frappe.PermissionError)


def workflow_office(definition):
    import frappe

    if not isinstance(definition, str) or not definition:
        frappe.throw('گردش کار معتبر را انتخاب کنید.')
    return frappe.db.get_value('ASOUD Workflow Definition', definition, 'company')


def navigation(company):
    context = _context(company)
    return {key for key in KEYS if _allows(context, key)}
