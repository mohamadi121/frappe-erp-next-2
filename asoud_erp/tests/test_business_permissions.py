"""Contract checks use no Frappe imports or live data."""
import sys
from types import SimpleNamespace

import pytest

from asoud_erp.services import action_permissions, business_permissions


def test_each_business_key_is_unique_persistable_and_has_valid_prerequisites():
    keys = [row[0] for row in business_permissions.ACTIONS]
    assert len(set(keys)) == len(keys)
    assert action_permissions.keys(keys) == sorted(keys)
    for key, module, title, roles, required, grants in business_permissions.ACTIONS:
        assert key and title and module
        assert set(required) <= set(keys) - {key}
        assert all(operations and set(operations) <= {'read', 'create', 'write', 'delete', 'submit'}
                   for operations in grants.values())


def test_ordinary_profiles_cannot_store_admin_or_unknown_keys():
    for key in ['site.admin', 'Administrator', 'business.scope_checked', 'hr.unknown']:
        try:
            action_permissions.keys([key])
        except ValueError:
            continue
        raise AssertionError(key)


def test_native_requirements_fail_closed_on_unavailable_operations():
    assert not business_permissions.supported({'Employee': ['read']}, {})
    assert not business_permissions.supported({'Employee': ['read', 'write']}, {'Employee': {'read'}})
    assert business_permissions.supported({'Employee': ['read']}, {'Employee': {'read'}})


def test_form_assignment_requires_read_without_blocking_legacy_grant_removal(monkeypatch):
    class PermissionError(Exception):
        pass

    def deny(message, error):
        raise error(message)

    monkeypatch.setitem(sys.modules, 'frappe', SimpleNamespace(throw=deny, PermissionError=PermissionError))
    monkeypatch.setattr(action_permissions, 'operational', lambda company, action: True)
    prefix = 'form.' + 'a' * 32
    read, submit = f'{prefix}.read', f'{prefix}.submit'
    validate = action_permissions.validate_additions
    with pytest.raises(PermissionError):
        validate('office', [], [submit])
    with pytest.raises(PermissionError):
        validate('office', [read, submit], [submit])
    validate('office', [], [read, submit])
    validate('office', [submit], [submit])
    validate('office', [submit], [])


def test_office_checks_require_both_checkbox_and_live_native_membership(monkeypatch):
    class Rule(dict):
        role = 'office-a'

    rule = Rule(read=1, create=1)
    fake = SimpleNamespace(db=SimpleNamespace(exists=lambda dt, name: name == 'Account'),
        get_meta=lambda dt: SimpleNamespace(permissions=[rule]), has_permission=lambda dt, action: True)
    monkeypatch.setitem(sys.modules, 'frappe', fake)
    read, create = 'accounting.chart.read', 'accounting.chart.create'
    context = ('assignment', {read, create}, 'office-a')
    allows = business_permissions._allows
    assert allows(context, create)
    assert allows(('assignment', {create}, 'office-a'), create)
    assert not allows(('assignment', {create}, 'office-a'), read)
    assert not allows(('assignment', {read, create}, 'office-b'), create)
    rule['create'] = 0
    assert not allows(context, create)
    assert allows(context, read)
    rule['if_owner'] = 1
    assert not allows(context, read)
    assert not allows(None, read)


def test_checks_do_not_turn_a_label_into_site_authority(monkeypatch):
    fake = SimpleNamespace(db=SimpleNamespace(exists=lambda doctype, name: True),
                           has_permission=lambda doctype, action: True)
    monkeypatch.setitem(sys.modules, 'frappe', fake)
    allows = business_permissions._allows
    assert all(allows(('site', set(), None), key) for key in business_permissions.KEYS)
    assert not allows(('assignment', {'System Manager'}, 'local'), 'access.manage')
    assert not allows(('assignment', {'forms.publish'}, 'local'), 'forms.publish')
    assert allows(('assignment', {'forms.publish', 'forms.design'}, 'local'), 'forms.publish')
    assert not allows(('site', set(), None), 'unknown.permission')


def test_site_actions_keep_real_native_prerequisites(monkeypatch):
    fake = SimpleNamespace(db=SimpleNamespace(exists=lambda doctype, name: True),
                           has_permission=lambda doctype, action: action != 'submit')
    monkeypatch.setitem(sys.modules, 'frappe', fake)
    assert not business_permissions._allows(('site', set(), None), 'salary.orders.apply_financial')
    assert business_permissions._allows(('site', set(), None), 'salary.orders.issue')


@pytest.mark.parametrize('bits', range(16))
def test_chart_combinations_preserve_selection_and_deny_unsupported_readless_mutations(monkeypatch, bits):
    class Rule(dict):
        role = 'office-a'

    pairs = [('read', 'read'), ('create', 'create'), ('edit', 'write'), ('delete', 'delete')]
    actions = {'accounting.chart.' + key for index, (key, _) in enumerate(pairs) if bits & (1 << index)}
    grants = {native for index, (_, native) in enumerate(pairs) if bits & (1 << index)}
    rule = Rule({native: 1 for native in grants})
    monkeypatch.setitem(sys.modules, 'frappe', SimpleNamespace(
        db=SimpleNamespace(exists=lambda dt, name: name == 'Account'),
        get_meta=lambda dt: SimpleNamespace(permissions=[rule]),
        has_permission=lambda dt, action: action in grants))
    effective = {key for key in actions if key.endswith(('.read', '.create')) or 'read' in grants}
    assert set(business_permissions.project_navigation({'Account': grants}, actions)) == effective
    for key, _ in pairs:
        action = 'accounting.chart.' + key
        assert business_permissions._allows(('assignment', actions, 'office-a'), action) == (action in effective)
        assert not business_permissions._allows(('assignment', actions, 'other-office'), action)
