"""Site role synchronisation and last-admin checks without a Frappe site."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from asoud_erp.services import site_operational_grants as grants
from asoud_erp.services import system_admin


def test_revoke_fresh_user_without_a_pre_save_snapshot_is_idempotent():
    ordinary = SimpleNamespace(role='Employee')
    roles = [ordinary, SimpleNamespace(role=grants.ROLE)]
    doc = SimpleNamespace(name='manager@example.com', roles=roles, save=Mock(), remove=roles.remove)
    frappe = SimpleNamespace(clear_cache=Mock())
    with patch.dict(sys.modules, frappe=frappe), patch.object(grants, '_active', return_value=False), \
            patch.object(system_admin, 'ownership_ready', return_value=False):
        grants.sync_user(doc)
        grants.sync_user(doc)
    assert roles == [ordinary]
    doc.save.assert_called_once_with(ignore_permissions=True)
    frappe.clear_cache.assert_called_once_with(user=doc.name)


def test_forged_site_role_still_fails_user_validation():
    frappe = SimpleNamespace(throw=Mock(side_effect=PermissionError), PermissionError=PermissionError)
    doc = SimpleNamespace(get=lambda field: [SimpleNamespace(role=grants.ROLE)], get_doc_before_save=lambda: None)
    with patch.dict(sys.modules, frappe=frappe), patch.object(grants, '_active', return_value=False):
        with pytest.raises(PermissionError):
            grants.protect(doc)


def test_last_admin_delete_uses_current_membership_and_actor_after_lock():
    user = 'manager@example.com'
    sql = Mock(side_effect=[[], [(user,)]])
    frappe = SimpleNamespace(db=SimpleNamespace(sql=sql, has_column=lambda *args: True),
        session=SimpleNamespace(user='Administrator'), local=SimpleNamespace(),
        throw=Mock(side_effect=PermissionError), PermissionError=PermissionError)
    with patch.dict(sys.modules, frappe=frappe):
        with pytest.raises(PermissionError):
            system_admin.guard_user_trash(SimpleNamespace(name=user))
        frappe.throw.assert_called_once_with(system_admin.LAST_ADMIN_MESSAGE, PermissionError)
        frappe.session.user = 'previously-designated@example.com'
        assert not system_admin._current_admin_actor({user})
    assert len(sql.call_args_list) == 2
    assert all(call.args[0].lower().endswith('for update') for call in sql.call_args_list)


def test_designation_is_authority_even_without_native_manager_role():
    user = 'designated@example.com'
    row = SimpleNamespace(enabled=1, user_type='System User')
    frappe = SimpleNamespace(session=SimpleNamespace(user=user), db=SimpleNamespace(get_value=Mock(return_value=row)))
    with patch.dict(sys.modules, frappe=frappe), patch.object(system_admin, 'is_designated', return_value=True), \
            patch.object(system_admin, 'roles_of', side_effect=AssertionError('Role must not define authority')):
        assert system_admin.is_system_admin(user)
        row.enabled = 0
        assert not system_admin.is_system_admin(user)
        row.enabled = 1
        row.user_type = 'Website User'
        assert not system_admin.is_system_admin(user)


def test_primary_and_native_snapshot_cannot_be_forged_in_account_state():
    frappe = SimpleNamespace(flags={}, throw=Mock(side_effect=PermissionError), PermissionError=PermissionError)
    before = {'site_admin_designated': 1, 'site_admin_primary': 0, 'site_admin_native_snapshot': None}
    values = {**before, 'site_admin_primary': 1}
    doc = SimpleNamespace(user='named@example.com', get=values.get, get_doc_before_save=lambda: SimpleNamespace(get=before.get))
    with patch.dict(sys.modules, frappe=frappe):
        with pytest.raises(PermissionError):
            system_admin.guard_designation_state(doc)
        values['site_admin_primary'] = 0
        values['site_admin_native_snapshot'] = '{}'
        with pytest.raises(PermissionError):
            system_admin.guard_designation_state(doc)

@pytest.mark.parametrize('operation', ['role', 'reset'])
def test_native_permission_manager_cannot_mutate_reserved_projection(operation):
    frappe = SimpleNamespace(db=SimpleNamespace(exists=Mock(return_value=True)),
        throw=Mock(side_effect=PermissionError), PermissionError=PermissionError)
    with patch.dict(sys.modules, frappe=frappe):
        with pytest.raises(PermissionError):
            grants._guard_permission_manager(role=grants.ROLE if operation == 'role' else None,
                doctype='Employee' if operation == 'reset' else None)
        grants._guard_permission_manager(role='Employee', doctype='Employee')
    frappe.throw.assert_called_once()


def test_native_bulk_user_permission_mutation_rejects_designated_target_only():
    frappe = SimpleNamespace(throw=Mock(side_effect=PermissionError), PermissionError=PermissionError)
    with patch.dict(sys.modules, frappe=frappe), patch.object(system_admin, 'is_designated', side_effect=lambda user: user == 'admin@example.com'):
        with pytest.raises(PermissionError):
            grants._guard_permission_user('admin@example.com')
        grants._guard_permission_user('ordinary@example.com')
    frappe.throw.assert_called_once()
