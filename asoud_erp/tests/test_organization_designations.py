import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

from asoud_erp.services.organization_labels import organization_label, persian_designation


def test_add_persists_native_id_before_returning(monkeypatch):
    class Setup(dict):
        def db_set(self, field, value):
            self[field] = value

    setup = Setup(designation_ids='["STAFF-001"]')
    title = "کارشناس منابع انسانی"
    frappe = SimpleNamespace(
        db=SimpleNamespace(get_value=lambda *_args: "OFFICE-001"),
        get_meta=lambda _doctype: SimpleNamespace(has_field=lambda field: field == "designation_ids"),
        get_doc=lambda *_args, **_kwargs: setup,
        get_list=lambda *_args, **_kwargs: ["STAFF-002"],
    )
    monkeypatch.setitem(sys.modules, "frappe", frappe)
    path = Path(__file__).resolve().parents[1] / "services" / "organization_designations.py"
    spec = spec_from_file_location("designation_registration_test", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.add("OFFICE-001", title) == {"name": "STAFF-002", "designation_name": title}
    assert module._configured(setup) == {"STAFF-001", "STAFF-002"}
    assert module.add("OFFICE-001", title) == {"name": "STAFF-002", "designation_name": title}
    assert module._configured(setup) == {"STAFF-001", "STAFF-002"}


def test_persian_designation_is_the_recorded_label():
    assert persian_designation("  کارشناس فروش  ") == "کارشناس فروش"
    assert persian_designation("Associate") == ""
    assert persian_designation("کارشناس IT") == ""
    assert persian_designation(None) == ""
    assert organization_label("Associate") == "نیازمند تعیین عنوان فارسی"
