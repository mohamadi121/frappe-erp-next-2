import pytest

from asoud_erp.services.organization_reporting import (
    reporting_save_order,
    suggested_manager,
    validate_reports,
)


def test_suggestion_uses_parent_code_and_one_active_occupant():
    child = {"code": "child", "parent": "parent"}
    positions = {"parent": {"title": "عنوان مشترک", "occupants": ["employee:A"]},
                 "different": {"title": "عنوان مشترک", "occupants": ["employee:B"]}}
    assert suggested_manager(child, positions, {"A", "B"}) == "A"
    assert suggested_manager(child, positions, {"B"}) is None
    positions["parent"]["occupants"].append("employee:B")
    assert suggested_manager(child, positions, {"A", "B"}) is None
    assert suggested_manager(child, {}, {"A", "B"}) is None


def test_final_graph_rejects_self_and_indirect_cycle():
    assert validate_reports({"A": "B", "B": None}, ["A"]) is None
    for edges in ({"A": "A"}, {"A": "B", "B": "C", "C": "A"}):
        with pytest.raises(ValueError, match="حلقه"):
            validate_reports(edges, ["A"])


def test_native_save_order_removes_old_edge_before_reversing_it():
    assert reporting_save_order({"A": "B", "B": None}, {"A", "B"}) == ["B", "A"]
    assert reporting_save_order({"A": "B", "B": "C", "C": None}, {"A", "C"}) == ["C", "A"]
