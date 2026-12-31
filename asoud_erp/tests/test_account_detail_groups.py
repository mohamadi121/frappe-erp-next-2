import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def api(monkeypatch):
    frappe = ModuleType("frappe")
    frappe._ = lambda value: value
    frappe.whitelist = lambda *args, **kwargs: lambda fn: fn
    frappe.only_for = lambda *args: None
    frappe.throw = lambda message: (_ for _ in ()).throw(ValueError(message))
    frappe.db = SimpleNamespace(exists=Mock(return_value=True), get_value=Mock())
    # The endpoints are company scoped now; the stub grants the company.
    frappe.session = SimpleNamespace(user="Administrator")
    frappe.get_roles = lambda *args, **kwargs: ["System Manager"]
    frappe.has_permission = lambda *args, **kwargs: True
    utils = ModuleType("frappe.utils")
    utils.getdate = lambda value=None: value
    monkeypatch.setitem(__import__("sys").modules, "frappe.utils", utils)
    monkeypatch.setitem(__import__("sys").modules, "frappe", frappe)
    path = Path(__file__).parents[1] / "api" / "v1" / "account.py"
    spec = importlib.util.spec_from_file_location("account_selection_test_api", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.business, 'allowed', lambda company, action: True)
    return module


def test_selection_deduplicates_and_accepts_json(api):
    assert api._detail_groups('["10000", "30000", "10000"]') == ["10000", "30000"]


def test_readless_mutation_is_denied_without_supported_active_referral(api, monkeypatch):
    monkeypatch.setattr(api.business, 'allowed', lambda company, action: False)
    api.frappe.PermissionError = PermissionError
    api.frappe.throw = lambda message, error: (_ for _ in ()).throw(error(message))
    with pytest.raises(PermissionError):
        api._require_chart_record_access('office', True)


@pytest.mark.parametrize('level,parent', [('Ledger', 'known-id'), ('Group', 'known-id'), ('General', None)])
def test_readless_create_cannot_use_an_arbitrary_parent(api, monkeypatch, level, parent):
    monkeypatch.setattr(api.business, 'allowed', lambda company, action: False)
    api.frappe.PermissionError = PermissionError
    api.frappe.throw = lambda message, error: (_ for _ in ()).throw(error(message))
    with pytest.raises(PermissionError):
        api._create_account('office', 'Title', level, parent, scoped=True)


@pytest.mark.parametrize("operation", ["read", "create", "edit", "delete"])
def test_scoped_chart_operations_require_the_matching_action(api, monkeypatch, operation):
    require = Mock()
    monkeypatch.setattr(api, "managed", lambda user: True)
    monkeypatch.setattr(api.business, "require", require)
    assert api._authorize("office", operation)
    require.assert_called_once_with("office", "accounting.chart." + operation)


@pytest.mark.parametrize("operation", ["create", "edit", "delete"])
def test_scoped_chart_permissions_do_not_edit_shared_detail_catalogue(api, monkeypatch, operation):
    monkeypatch.setattr(api, "_authorize", lambda company, action: True)
    api.frappe.PermissionError = PermissionError
    api.frappe.throw = lambda message, error: (_ for _ in ()).throw(error(message))
    with pytest.raises(PermissionError):
        if operation == "create":
            api.create_account("office", "title", "Ledger", detail_groups=["10000"])
        elif operation == "edit":
            api.update_account("office", "DETAIL::test::account", "title")
        else:
            api.delete_account("office", "DETAIL::test::account")


def test_scoped_edit_preserves_hidden_mappings(api, monkeypatch):
    doc = SimpleNamespace(account_number="1", is_group=0, get=lambda name: "Ledger", save=Mock(),
                          as_dict=lambda: {})
    api.frappe.get_doc = Mock(return_value=doc)
    api.frappe.db.exists.side_effect = lambda dt, *args, **kwargs: dt == "Account" and "name" in args[0]
    monkeypatch.setattr(api, "_authorize", lambda company, action: True)
    monkeypatch.setattr(api, "_selected_groups", lambda company, account: ["10000"])
    save_groups = Mock()
    monkeypatch.setattr(api, "_save_groups", save_groups)
    result = api.update_account("office", "account", "Title", detail_groups=[])
    doc.save.assert_called_once()
    save_groups.assert_not_called()
    assert result["data"]["detail_groups"] == []


@pytest.mark.parametrize("value", [{}, [1], [""]])
def test_invalid_selection_rejected(api, value):
    with pytest.raises(ValueError):
        api._detail_groups(value)


def test_missing_or_disabled_group_rejected(api):
    api.frappe.db.exists.return_value = False
    with pytest.raises(ValueError):
        api._detail_groups(["missing"])


def test_update_with_children_never_saves(api):
    doc = SimpleNamespace(account_number="1", is_group=1,
                          get=lambda name: "Group", save=Mock())
    api.frappe.get_doc = Mock(return_value=doc)
    with pytest.raises(ValueError, match="children"):
        api.update_account("office", "account", "Title", detail_groups=["10000"])
    doc.save.assert_not_called()


@pytest.mark.parametrize("level", ["Group", "General", "Ledger"])
def test_update_keeps_level_and_persists_multiple_groups(api, monkeypatch, level):
    doc = SimpleNamespace(account_number="11", is_group=0,
                          get=lambda name: level, save=Mock(), as_dict=lambda: {})
    api.frappe.get_doc = Mock(return_value=doc)
    api.frappe.db.exists.side_effect = lambda doctype, filters: doctype not in {"GL Entry"} and not (
        doctype == "Account" and "parent_account" in filters)
    save_groups = Mock()
    monkeypatch.setattr(api, "_save_groups", save_groups)
    result = api.update_account("office", "account", "Title", detail_groups=["10000", "30000"])
    assert result["data"]["asoud_level"] == level
    assert result["data"]["detail_groups"] == ["10000", "30000"]
    assert doc.is_group == 0
    save_groups.assert_called_once_with("office", "account", ["10000", "30000"])


@pytest.mark.parametrize("level", ["Group", "General", "Ledger"])
def test_create_terminal_at_requested_level(api, monkeypatch, level):
    payload = {}
    def get_doc(data):
        payload.update(data)
        return SimpleNamespace(name="new", insert=Mock(), as_dict=lambda: dict(data))
    api.frappe.get_doc = get_doc
    save_groups = Mock()
    monkeypatch.setattr(api, "_save_groups", save_groups)
    result = api.create_account("office", "Title", level, parent_account="parent",
                                account_number="11", auto_code=0, detail_groups=["10000"])
    assert payload["is_group"] == 0
    assert payload["asoud_account_level"] == level
    assert result["data"]["detail_groups"] == ["10000"]
    save_groups.assert_called_once_with("office", "new", ["10000"])
