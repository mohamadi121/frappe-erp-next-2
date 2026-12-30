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
    with patch.dict(sys.modules, frappe=frappe), patch.object(grants, '_active', return_value=False):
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
