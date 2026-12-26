import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace


def test_chart_options_keep_full_and_legacy_positions_with_assignment_availability(monkeypatch):
    rows = [
        {"code": "full", "title": "پر", "department_id": "active", "capacity": 1,
         "occupants": ["employee:E"], "designation_id": "سمت"},
        {"code": "vacant", "title": "خالی", "department_id": "active", "capacity": 2, "occupants": []},
        {"code": "legacy", "title": "قدیمی", "department_id": "active", "employee": "employee:E"},
        {"code": "disabled", "title": "غیرفعال", "department_id": "disabled", "occupants": []},
        {"code": "unlinked", "title": "بدون واحد", "occupants": []},
    ]
    fake = ModuleType("frappe")
    fake.db = SimpleNamespace(get_value=lambda *args: json.dumps(rows))
    calls = []

    def get_all(doctype, **kwargs):
        calls.append((doctype, kwargs))
        return ["active"]

    fake.get_all = get_all
    monkeypatch.setitem(sys.modules, "frappe", fake)
    spec = importlib.util.spec_from_file_location(
        "personnel_chart_options_test", Path(__file__).parents[1] / "services" / "personnel_employee.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    jobs = module.chart_jobs("office")
    assert [row["available_capacity"] for row in jobs] == [0, 2, 0, 1, 1]
    assert [row["department_disabled"] for row in jobs] == [False, False, False, True, True]
    assert jobs[0]["designation"] == "سمت"
    assert len(calls) == 1
    assert calls[0][1]["filters"]["company"] == "office"
    assert calls[0][1]["filters"]["disabled"] == 0
