"""One catalogue of independently assignable office actions and prerequisites."""

_GROUPS = (
    ('management', 'مدیریت دبیرخانه', 'existing', (
        ('مشاهده تنظیمات', 'settings.read'),
        ('ایجاد دبیرخانه', 'settings.create'),
        ('ویرایش مشخصات و وضعیت دبیرخانه', 'settings.update'),
        ('مدیریت اعضا', 'members.manage'),
        ('مدیریت حوزه فعالیت', 'coverage.manage'),
        ('مدیریت دفاتر ثبت', 'registers.manage'),
        ('تنظیم شماره‌گذاری', 'numbering.configure'),
        ('تنظیم گردش کار', 'workflow.configure'),
    )),
    ('access', 'دسترسی به مکاتبات', 'record_acl', (
        ('مشاهده اطلاعات ثبتی', 'registration.read', 'inactive'),
        ('مشاهده محتوای مکاتبات', 'correspondence.read'),
        ('مشاهده فهرست پیوست‌ها', 'attachments.read'),
        ('دریافت پیوست مجاز', 'attachments.download'),
        ('مشاهده مکاتبات محرمانه', 'correspondence.confidential.read'),
    )),
    ('operations', 'عملیات دبیرخانه', 'inactive', (
        ('ثبت رسمی نامه وارده', 'registration.incoming'),
        ('ثبت رسمی نامه صادره', 'registration.outgoing'),
        ('ثبت دریافت', 'delivery.receive'),
        ('ثبت ارسال', 'delivery.send'),
        ('ارجاع مکاتبات', 'correspondence.route'),
    )),
    ('oversight', 'کنترل و نظارت', 'inactive', (
        ('تعیین تکلیف وظایف بلاتکلیف', 'task.reassign'),
        ('ابطال ثبت رسمی', 'registration.void'),
        ('مشاهده سوابق تغییرات', 'correspondence.history.read'),
        ('بایگانی مکاتبات', 'correspondence.archive'),
        ('گزارش مکاتبات', 'correspondence.report'),
        ('چاپ نامه', 'correspondence.print'),
        ('دریافت خروجی گزارش مکاتبات', 'correspondence.export'),
    )),
)

MANAGEMENT = frozenset(entry[1] for entry in _GROUPS[0][3])
GRANTABLE_ACTIONS = frozenset('secretariat.' + entry[1] for group in _GROUPS for entry in group[3])
LETTER_ACTIONS = frozenset(key for key in GRANTABLE_ACTIONS if key != 'secretariat.task.reassign'
                           and key.removeprefix('secretariat.') not in MANAGEMENT)


def requirements(action):
    """Return all prerequisites, including transitive ones, for the existing access editor."""
    if action == 'task.reassign':
        return [], {}  # Subject to the nominated workflow manager and frozen task rules.
    if action in MANAGEMENT:
        grants = {'ASOUD Secretariat': ['read']}
        if action == 'settings.read':
            return [], grants
        grants['ASOUD Secretariat'].append('create' if action == 'settings.create' else 'write')
        if action in ('settings.create', 'coverage.manage'):
            grants['Department'] = ['read']
        elif action == 'members.manage':
            grants['Employee'] = ['read']
        elif action == 'workflow.configure':
            grants['ASOUD Workflow Definition'] = ['read', 'write']
            grants['ASOUD Workflow Stage'] = ['read', 'write']
        return ['secretariat.settings.read'], grants
    requires = []
    if action != 'registration.read':
        requires.append('secretariat.registration.read')
        if action != 'correspondence.read':
            requires.append('secretariat.correspondence.read')
    if action == 'attachments.download':
        requires.append('secretariat.attachments.read')
    elif action == 'correspondence.export':
        requires.append('secretariat.correspondence.report')
    grants = {'ASOUD Internal Communication': ['read']}
    if action in ('registration.incoming', 'registration.outgoing'):
        grants['Employee'] = ['read']
        grants['ASOUD Internal Communication'] += ['create', 'write']
    elif action in ('attachments.read', 'attachments.download'):
        grants['File'] = ['read']
    elif action == 'correspondence.route':
        grants['ASOUD Workflow Definition'] = ['read']
    return requires, grants


def profile_groups(can_edit=False, runtime=False):
    groups = []
    for key, title, default_state, entries in _GROUPS:
        permissions = []
        for label, action, *override in entries:
            # Task recovery is deliberately closed by the existing workflow service.
            live = bool(runtime and action != 'task.reassign')
            state = 'operational' if live else (override[0] if override else default_state)
            requires, native = requirements(action)
            if action == 'task.reassign':
                status = ('تعیین تکلیف در گردش کار فعلاً غیرفعال است. این عملیات فقط برای مدیر '
                          'تعیین‌شده در مرحله واجد شرایط گردش کار تعریف شده است.')
            elif not live:
                status = 'این قابلیت هنوز آماده واگذاری نیست.'
            elif action in MANAGEMENT:
                status = 'تابع مجوز سند و دفتر جاری است.'
            else:
                status = 'تابع مجوز نامه و برای عملیات، عضویت فعال در دبیرخانه است.'
            permissions.append(dict(title=label, action_keys=['secretariat.' + action],
                requires=requires, requires_grants=native, revocable=can_edit,
                grantable=live, editable=live and can_edit, operational=live,
                state=state, status=status))
        groups.append(dict(key=key, title=title, module='secretariat', group=key,
            status='فقط قابلیت عملیاتی قابل واگذاری است.',
            items=[entry['title'] for entry in permissions], permissions=permissions))
    return groups
