"""Server-filter and cursor contract regressions; no local execution required."""
from types import SimpleNamespace

import pytest

from asoud_erp.tests._workflow_access_world import make_world


@pytest.fixture
def runtime(monkeypatch):
    world, restore = make_world(monkeypatch)
    yield world.runtime
    restore()


def test_cursor_preserves_boundary_after_newer_insert(runtime):
    rows = [SimpleNamespace(name=name) for name in ["new", "first", "anchor", "older"]]
    assert runtime._cartable_start(rows, 0, "after:anchor") == 3
    with pytest.raises(Exception, match="مرجع صفحه"):
        runtime._cartable_start(rows, 0, "after:revoked")


def test_search_normalizes_letters_and_digits(runtime):
    assert runtime._workflow_query("  كد ۱۲۳ ي  ") == "کد 123 ی"


def test_filter_values_are_bound_not_interpolated(runtime):
    params = {}
    sql = runtime._cartable_filters({"priority": "Urgent", "status": "Running"}, params, task=True)
    assert params == {"priority_filter": 4, "instance_status": "Running"}
    assert "%(instance_status)s" in sql and "%(priority_filter)s" in sql
    with pytest.raises(Exception, match="فیلترهای کارتابل"):
        runtime._cartable_filters({"unknown": "value"}, {})


def test_count_and_list_can_share_bound_filters(runtime):
    task_params, instance_params = {}, {}
    filters = {"priority": "Urgent", "status": "Running"}
    task = runtime._cartable_task_where("1=1", task_params, "کد ۱۲۳", "ASOUD Workflow Request", filters)
    instance = runtime._cartable_instance_where("1=1", instance_params, "کد ۱۲۳", "ASOUD Workflow Request", filters)
    assert task_params == instance_params
    assert task_params["query"] == "%کد 123%"
    assert task_params["document_type"] == "ASOUD Workflow Request"
    assert "%(query)s" in task and "%(query)s" in instance
    assert "communication_type='Directive'" in runtime._CARTABLE_NOT_DIRECTIVE_TASK
    assert "communication_type='Directive'" in runtime._CARTABLE_NOT_DIRECTIVE_INSTANCE
