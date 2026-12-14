import importlib
import sys
from types import ModuleType, SimpleNamespace

fake_frappe = ModuleType("frappe")
fake_frappe._ = lambda value: value
fake_frappe.throw = lambda message: (_ for _ in ()).throw(ValueError(message))
sys.modules.setdefault("frappe", fake_frappe)
detail_code_service = importlib.import_module("asoud_erp.services.detail_code_service")


def test_group_code_is_the_first_detail_code(monkeypatch) -> None:
    responses = iter([[{"group_code": "1000"}], []])
    detail_code_service.frappe.db = SimpleNamespace(
        sql=lambda *args, **kwargs: next(responses), multisql=lambda *args: None,
        get_value=lambda *args, **kwargs: None,
    )

    assert detail_code_service.next_detail_code("customers", 5) == "1000"


def test_next_detail_code_increments_the_highest_group_code(monkeypatch) -> None:
    responses = iter(
        [[{"group_code": "1000"}], [["1000"], ["1002"], ["1001"]]]
    )
    detail_code_service.frappe.db = SimpleNamespace(
        sql=lambda *args, **kwargs: next(responses), multisql=lambda *args: None,
        get_value=lambda *args, **kwargs: None,
    )

    assert detail_code_service.next_detail_code("customers", 5) == "1003"


def test_group_code_preserves_leading_zeroes():
    responses = iter([[{"group_code": "00100"}], [["00100"], ["00102"]]])
    detail_code_service.frappe.db = SimpleNamespace(
        sql=lambda *args, **kwargs: next(responses), multisql=lambda *args: None,
        get_value=lambda *args, **kwargs: None,
    )
    assert detail_code_service.next_detail_code("people", 5) == "00103"


def test_group_range_skips_codes_owned_by_other_groups():
    responses = iter([[{"group_code": "1000"}], [["1000"]]])
    detail_code_service.frappe.db = SimpleNamespace(
        sql=lambda *args, **kwargs: next(responses), multisql=lambda *args: None,
        get_value=lambda doctype, filters, *args, **kwargs: filters["detail_code"] in {"1001", "1002"},
    )
    assert detail_code_service.next_detail_code("employees", 5) == "1003"
