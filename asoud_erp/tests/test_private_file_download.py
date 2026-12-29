"""The download predicate preserves native denials, including controller exceptions."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


@pytest.fixture
def private_file(monkeypatch):
    class NativeFile:
        def is_downloadable(self):
            if isinstance(self.native_result, Exception):
                raise self.native_result
            return self.native_result

    modules = {
        "asoud_erp.services.attachment_retention": {"aliases_denied": lambda *a: False},
        "frappe": {"PermissionError": PermissionError, "local": SimpleNamespace()},
        "frappe.utils": {"cint": lambda value: int(value or 0)},
        "frappe.core.doctype.file.file": {"File": NativeFile},
        "asoud_erp.services.communication_access": {
            "COMMUNICATION": "Communication", "file_access": lambda *a: None,
            "guard_file": lambda *a: None, "related_file": lambda *a: None},
        "asoud_erp.services.directive_access": {"file_permission": lambda *a, **k: None},
        "asoud_erp.services.native_bank_reports": {"bank_report_file_denied": lambda *a: False},
        "asoud_erp.services.request_access": {
            "file_permission": lambda *a, **k: None,
            "guarded_file_denied": lambda *a: False, "hr_file_denied": lambda *a: False},
    }
    for name, attributes in modules.items():
        module = ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)
    path = Path(__file__).parents[1] / "services" / "private_file.py"
    spec = importlib.util.spec_from_file_location("private_file_download_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    document = module.ASOUDPrivateFile()
    document.is_private = True
    document.file_url = None
    return document


@pytest.mark.parametrize("result", [True, False])
def test_native_boolean_result_is_preserved(private_file, result):
    private_file.native_result = result
    assert private_file.is_downloadable() is result


def test_native_controller_denial_is_not_a_download(private_file):
    private_file.native_result = PermissionError("outside personnel scope")
    assert private_file.is_downloadable() is False


def test_unexpected_native_error_is_not_swallowed(private_file):
    private_file.native_result = RuntimeError("storage failure")
    with pytest.raises(RuntimeError, match="storage failure"):
        private_file.is_downloadable()


def test_alias_denial_precedes_native_allow(private_file, monkeypatch):
    module = sys.modules["asoud_erp.services.attachment_retention"]
    monkeypatch.setattr(module, "aliases_denied", lambda *a: True)
    private_file.native_result = True
    assert private_file.is_downloadable() is False
