import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from asoud_erp.services.organization_labels import organization_label, persian_designation


@pytest.fixture
def service(monkeypatch):
    fake = ModuleType("frappe")
    stored = {"A": {"designation_ids": '["قبلی"]'}, "B": {"designation_ids": "[]"}}
    masters = {"قبلی": "قبلی"}
    events = []
    fake.throw = lambda message: (_ for _ in ()).throw(ValueError(message))
    fake.db = SimpleNamespace(get_value=lambda doctype, filters, field: filters["company"])
    fake.get_meta = lambda doctype: SimpleNamespace(has_field=lambda field: True)

    def get_doc(doctype, name=None, **kwargs):
        if isinstance(doctype, dict):
            title = doctype["designation_name"]

            def insert():
                assert title not in masters
                masters[title] = title
                return SimpleNamespace(name=title)

            return SimpleNamespace(insert=insert)
        events.append(("lock", name, kwargs.get("for_update")))
        return SimpleNamespace(get=stored[name].get,
                               db_set=lambda field, value: stored[name].update({field: value}))

    def get_list(doctype, filters, **kwargs):
        events.append(("lookup", filters["designation_name"]))
        return [name for name, title in masters.items() if title == filters["designation_name"]]

    fake.get_doc = get_doc
    fake.get_list = get_list
    monkeypatch.setitem(sys.modules, "frappe", fake)
    spec = importlib.util.spec_from_file_location(
        "designation_service_test", Path(__file__).parents[1] / "services" / "organization_designations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, stored, masters, events


def test_add_keeps_new_and_previous_titles_after_reload_and_repeated_add(service):
    module, stored, masters, events = service
    first = module.add("A", "  مدير  مالي ")
    module.add("A", "کارشناس فروش")
    assert module.add("A", "مدیر مالی") == first
    assert json.loads(stored["A"]["designation_ids"]) == sorted(["قبلی", "مدیر مالی", "کارشناس فروش"])
    assert len(masters) == 3
    assert stored["B"]["designation_ids"] == "[]"
    assert events[:2] == [("lock", "A", True), ("lookup", "مدیر مالی")]


def test_shared_native_title_is_linked_only_to_requested_office(service):
    module, stored, masters, _ = service
    module.add("B", "قبلی")
    assert json.loads(stored["B"]["designation_ids"]) == ["قبلی"]
    assert len(masters) == 1


@pytest.mark.parametrize("value", [None, "", "Developer", "آ" * 101, 12, [], {}])
def test_invalid_title_is_validation_error_and_preserves_settings(service, value):
    module, stored, masters, _ = service
    with pytest.raises(ValueError, match="عنوان شغلی"):
        module.add("A", value)
    assert json.loads(stored["A"]["designation_ids"]) == ["قبلی"]
    assert len(masters) == 1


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
    spec = importlib.util.spec_from_file_location("designation_registration_test", path)
    module = importlib.util.module_from_spec(spec)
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
