"""Optional preview examples filtered through the real installed catalogue."""

ACCOUNTANT_DAILY = frozenset({'Journal Entry', 'Payment Entry', 'Purchase Order',
    'Purchase Invoice', 'Quotation', 'Sales Order', 'Sales Invoice', 'Expense Claim'})
ACCOUNTANT_MASTERS = frozenset({'Account', 'Fiscal Year'})


def administrator_matrix(catalog, groups):
    """Expected operational rights, to be compared with the account's actual grants."""
    grants = {row['doctype']: sorted(set(row['actions']) | set(row.get('advanced_actions', ())))
              for row in catalog if row['actions'] and not row.get('inactive')}
    for row in catalog:
        if row.get('inactive'):
            continue
        for detail in row.get('details', ()):
            if detail['actions']:
                grants[f"{row['doctype']}::{detail['level']}"] = list(detail['actions'])
    keys = sorted({key for group in groups for item in group['permissions']
                   if item.get('operational') for key in item['action_keys']})
    return grants, keys


def inconsistent_copy(profile, source):
    # An old but correctly attributed snapshot is NOT a broken link.
    if profile:
        return source['profile'] != profile or not source['revision']
    return bool(source['profile'] or source['revision'] or any(source['copied'].values()) or source['copied_actions'])


def missing_dependency(groups, old_grants, before, grants, after):
    """Allow unchanged historical grants, but don't add or create broken dependencies."""
    old, chosen = set(before), set(after)
    for group in groups:
        for row in group['permissions']:
            active = chosen.intersection(row['action_keys'])
            if not active or not row.get('operational'):
                continue
            added = bool(active - old)
            for requirement in row.get('requires', ()):
                if requirement not in chosen and (added or requirement in old):
                    return True
            for doc, required in row.get('requires_grants', {}).items():
                missing = set(required).difference(grants.get(doc, ()))
                if missing and (added or missing.intersection(old_grants.get(doc, ()))):
                    return True
    return False


def effective_actions(groups, native, selected):
    """Keep live rights with all prerequisites, independent of display order."""
    rows = {key: item for group in groups for item in group['permissions']
            if item.get('operational') for key in item['action_keys']}
    pending = set(selected) & rows.keys()
    usable = set()
    while pending:
        ready = {key for key in pending if usable.issuperset(rows[key].get('requires', ()))
                 and all(set(values) <= set(native.get(document, ()))
                         for document, values in rows[key].get('requires_grants', {}).items())}
        if not ready:
            break
        usable.update(ready)
        pending.difference_update(ready)
    return sorted(usable)


def merge_grants(*maps):
    result = {}
    for grants in maps:
        for key, values in grants.items():
            result[key] = sorted(set(result.get(key, ())) | set(values))
    return {key: values for key, values in result.items() if values}


def independent_grants(current, copied, independent):
    # Existing personal overlaps survive a later revocation of the copied source.
    return {key: sorted((set(values) - set(copied.get(key, ()))) |
                        (set(values) & set(independent.get(key, ()))))
            for key, values in current.items() if values}


def permission_sources(raw, grants, actions):
    import json

    if not raw:
        return {'schema_version': 1, 'personal': grants, 'personal_actions': actions,
                'copied': {}, 'copied_actions': [], 'profile': None, 'revision': None}
    value = json.loads(raw)
    if (not isinstance(value, dict) or value.get('schema_version') != 1
            or not isinstance(value.get('personal'), dict) or not isinstance(value.get('copied'), dict)
            or not isinstance(value.get('personal_actions'), list) or not isinstance(value.get('copied_actions'), list)):
        raise ValueError('منشأ مجوزها معتبر نیست؛ بازبینی مدیر لازم است.')
    for field in ('personal', 'copied'):
        if any(not isinstance(key, str) or not isinstance(values, list)
               or any(not isinstance(item, str) for item in values)
               for key, values in value[field].items()):
            raise ValueError('منشأ مجوزها معتبر نیست؛ بازبینی مدیر لازم است.')
    if (any(not isinstance(item, str) for field in ('personal_actions', 'copied_actions') for item in value[field])
            or any(field not in value or (value[field] is not None and not isinstance(value[field], str))
                   for field in ('profile', 'revision'))):
        raise ValueError('منشأ مجوزها معتبر نیست؛ بازبینی مدیر لازم است.')
    if value.get('link_mode', 'snapshot') not in ('snapshot', 'live'):
        raise ValueError('نوع اتصال پروفایل معتبر نیست.')
    denied = value.get('denied', {})
    denied_actions = value.get('denied_actions', [])
    if (not isinstance(denied, dict) or any(not isinstance(key, str) or not isinstance(items, list)
            or any(not isinstance(item, str) for item in items) for key, items in denied.items())
            or not isinstance(denied_actions, list) or any(not isinstance(item, str) for item in denied_actions)):
        raise ValueError('منع شخصی پروفایل معتبر نیست.')
    return value


def source_grants(source):
    merged = merge_grants(source['personal'], source['copied'])
    denied = source.get('denied', {})
    return {key: sorted(set(values) - set(denied.get(key, ()))) for key, values in merged.items()
            if set(values) - set(denied.get(key, ()))}


def source_actions(source):
    return sorted((set(source['personal_actions']) | set(source['copied_actions']))
                  - set(source.get('denied_actions', ())))


def reconcile_sources(source, grants, actions):
    result = dict(source)
    result['personal'] = independent_grants(grants, source['copied'], source['personal'])
    if source.get('link_mode') == 'live':
        # A manual revocation is an explicit deny, not loss of provenance.
        previously_denied = merge_grants(source.get('denied', {}), source['copied'])
        result['denied'] = {key: sorted(set(values) - set(grants.get(key, ())))
                            for key, values in previously_denied.items() if set(values) - set(grants.get(key, ()))}
        result['denied_actions'] = sorted((set(source.get('denied_actions', ())) | set(source['copied_actions'])) - set(actions))
        result['personal_actions'] = sorted((set(actions) - set(source['copied_actions'])) |
                                           (set(actions) & set(source['personal_actions'])))
        return result
    result['copied'] = {key: sorted(set(values) & set(grants.get(key, ())))
                        for key, values in source['copied'].items()}
    result['personal_actions'] = sorted((set(actions) - set(source['copied_actions'])) |
                                       (set(actions) & set(source['personal_actions'])))
    result['copied_actions'] = sorted(set(actions) & set(source['copied_actions']))
    return result


def apply_source_operation(source, operation, profile=None):
    result = dict(source)
    if operation == 'base':
        return permission_sources(None, {}, [])
    if operation == 'revoke':
        result.update(copied={}, copied_actions=[], profile=None, revision=None,
                      link_mode='snapshot', denied={}, denied_actions=[])
    elif operation == 'freeze' and source.get('link_mode') == 'live':
        result['copied'] = {key: sorted(set(values) - set(source.get('denied', {}).get(key, ())))
                            for key, values in source['copied'].items()}
        result['copied_actions'] = sorted(set(source['copied_actions']) - set(source.get('denied_actions', ())))
        result.update(link_mode='snapshot', denied={}, denied_actions=[])
    elif operation in ('apply', 'refresh', 'link') and profile:
        result.update(copied=profile['grants'], copied_actions=profile['action_permissions'],
                      profile=profile['name'], revision=profile['modified'])
        if operation == 'link':
            result['link_mode'] = 'live'
        elif operation == 'apply':
            result.update(link_mode='snapshot', denied={}, denied_actions=[])
    else:
        raise ValueError('عملیات پروفایل معتبر نیست.')
    return result


def accountant_example(catalog):
    grants = {}
    for row in catalog:
        doctype = row['doctype']
        wanted = {'read', 'create', 'write'} if doctype in ACCOUNTANT_DAILY else (
            {'read'} if doctype in ACCOUNTANT_MASTERS or row.get('read_only_report') else set())
        actions = sorted(wanted.intersection(row['actions']))
        if 'read' in actions:
            grants[doctype] = actions
    return {'title': 'حسابدار', 'description': 'ثبت و ویرایش عملیات مالی؛ بدون حذف یا تأیید نهایی اسناد.',
        'grants': grants}


# Only propose actions supported by the actual granted documents. Editing a
# suggestion does not prescribe a role, administer accounts or grant approvals.
PRESET_ACTIONS = {
    'ACCOUNTANT': ('accounting.chart.read',),
    'FINANCE_MANAGER': ('accounting.chart.read', 'accounting.chart.create', 'accounting.chart.edit',
                        'party.read', 'party.manage'),
    'HR_MANAGER': ('organization.read', 'organization.manage', 'hr.personnel.view',
                   'hr.personnel.create', 'hr.personnel.edit', 'hr.checkin.review'),
    'HR_USER': ('organization.read', 'hr.personnel.view'),
}


def suggested_actions(code, grants, groups):
    available = {key: item for group in groups if not group.get('site_only')
                 for item in group['permissions'] if item.get('editable') and item.get('operational')
                 for key in item['action_keys']}
    actions = []
    for key in PRESET_ACTIONS.get(code, ()):
        item = available.get(key)
        if not item or not set(item.get('requires', ())).issubset(actions):
            continue
        if all(set(needed).issubset(grants.get(doctype, ()))
               for doctype, needed in item.get('requires_grants', {}).items()):
            actions.append(key)
    return actions


def examples(catalog, permissions, groups=()):
    """Project existing presets onto supported office documents, never onto roles.

    Owner-only and field-level permissions cannot become company-wide grants.
    Technical management delegation and Employee self-service remain their own paths.
    """
    from asoud_erp.services.role_templates import TEMPLATES

    result = []
    for code, title, _, roles in TEMPLATES:
        if code not in {'FINANCE_MANAGER', 'HR_MANAGER', 'HR_USER', 'PAYROLL_MANAGER'}:
            continue
        grants = {}
        for item in catalog:
            selected = set()
            for rule in permissions(item['doctype']):
                if rule.get('role') in roles and not rule.get('if_owner') and not rule.get('permlevel'):
                    selected.update(action for action in item['actions'] if rule.get(action))
            if 'read' in selected:
                grants[item['doctype']] = sorted(selected)
        if grants:
            result.append({'title': title, 'grants': grants,
                'action_permissions': suggested_actions(code, grants, groups), 'description':
                'الگوی اسناد قابل پشتیبانی همین دفتر؛ بدون واگذاری نقش فنی یا مسئولیت گردش کار.'})
    return result
