"""Pure tests for the ERPNext base-data guard used before a new Company is created."""

from unittest.mock import Mock

from asoud_erp.services.erpnext_base_data import (
    MARKER_DOCTYPE,
    MARKER_NAME,
    base_data_missing,
    ensure_erpnext_base_data,
)


def _exists(missing=True):
    """A fake ``frappe.db.exists`` that only knows the marker record."""
    calls = []

    def exists(doctype, name):
        calls.append((doctype, name))
        return not missing

    return calls, exists


def test_missing_marker_installs_the_base_data_once():
    calls, exists = _exists(missing=True)
    installer = Mock()

    installed = ensure_erpnext_base_data(exists=exists, installer=installer)

    assert installed is True
    installer.assert_called_once_with("Iran")
    assert calls == [(MARKER_DOCTYPE, MARKER_NAME)]


def test_present_marker_installs_nothing():
    calls, exists = _exists(missing=False)
    installer = Mock()

    installed = ensure_erpnext_base_data(exists=exists, installer=installer)

    assert installed is False
    installer.assert_not_called()
    assert base_data_missing(exists=exists) is False


def test_installer_error_is_not_swallowed():
    _, exists = _exists(missing=True)

    def broken(country):
        raise ValueError("Could not find Warehouse Type: Transit")

    try:
        ensure_erpnext_base_data(exists=exists, installer=broken)
    except ValueError as exc:
        assert str(exc) == "Could not find Warehouse Type: Transit"
    else:
        raise AssertionError("the installer error did not reach the caller")


def test_custom_country_reaches_the_installer():
    _, exists = _exists(missing=True)
    installer = Mock()

    installed = ensure_erpnext_base_data(country="Turkey", exists=exists, installer=installer)

    assert installed is True
    installer.assert_called_once_with("Turkey")


def test_second_call_after_a_successful_install_does_nothing():
    state = {"missing": True}

    def exists(doctype, name):
        return not state["missing"]

    def installer(country):
        state["missing"] = False

    assert ensure_erpnext_base_data(exists=exists, installer=installer) is True
    second = Mock()
    assert ensure_erpnext_base_data(exists=exists, installer=second) is False
    second.assert_not_called()


def test_base_data_missing_reads_the_site_when_nothing_is_injected(monkeypatch):
    import sys
    import types

    fake = types.ModuleType("frappe")
    fake.db = types.SimpleNamespace(exists=lambda doctype, name: doctype != MARKER_DOCTYPE
                                    or name != MARKER_NAME)
    monkeypatch.setitem(sys.modules, "frappe", fake)

    assert base_data_missing() is True

    # The default installer is ERPNext's own; it only runs when the marker is missing.
    erpnext = types.ModuleType("erpnext")
    setup = types.ModuleType("erpnext.setup")
    wizard = types.ModuleType("erpnext.setup.setup_wizard")
    operations = types.ModuleType("erpnext.setup.setup_wizard.operations")
    fixtures = types.ModuleType("erpnext.setup.setup_wizard.operations.install_fixtures")
    fixtures.install = Mock()
    for name, module in (("erpnext", erpnext), ("erpnext.setup", setup),
                         ("erpnext.setup.setup_wizard", wizard),
                         ("erpnext.setup.setup_wizard.operations", operations),
                         ("erpnext.setup.setup_wizard.operations.install_fixtures", fixtures)):
        monkeypatch.setitem(sys.modules, name, module)
    erpnext.setup = setup
    setup.setup_wizard = wizard
    wizard.operations = operations
    operations.install_fixtures = fixtures

    assert ensure_erpnext_base_data() is True
    fixtures.install.assert_called_once_with("Iran")
    monkeypatch.setitem(sys.modules, "frappe", types.SimpleNamespace(
        db=types.SimpleNamespace(exists=lambda doctype, name: True)))
    assert ensure_erpnext_base_data() is False
    fixtures.install.assert_called_once_with("Iran")