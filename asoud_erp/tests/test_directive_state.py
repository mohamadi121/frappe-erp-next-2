"""Directive status summary as a pure function; frappe is stubbed so no site is needed."""

import importlib
import sys
import types
from types import SimpleNamespace

import pytest

MODULE = "asoud_erp.api.v1.directives"
UTILS = ("get_datetime", "get_fullname", "get_system_timezone", "getdate", "now_datetime", "nowdate", "strip_html")


@pytest.fixture
def directives(monkeypatch):
    frappe = types.ModuleType("frappe")
    frappe.session = SimpleNamespace(user="Administrator")
    frappe.whitelist = lambda *args, **kwargs: (lambda function: function)
    utils = types.ModuleType("frappe.utils")
    for name in UTILS:
        setattr(utils, name, lambda *args, **kwargs: None)
    frappe.utils = utils
    monkeypatch.setitem(sys.modules, "frappe", frappe)
    monkeypatch.setitem(sys.modules, "frappe.utils", utils)
    sys.modules.pop(MODULE, None)
    module = importlib.import_module(MODULE)
    yield module
    sys.modules.pop(MODULE, None)


def _doc(status, *states):
    recipients = [SimpleNamespace(recipient_type="To", directive_state=state, user=f"user{i}@example.com")
                  for i, state in enumerate(states)]
    return SimpleNamespace(status=status, recipients=recipients)


@pytest.mark.parametrize(
    ("status", "states", "expected"),
    [
        ("Draft", (), "Draft"),
        ("Closed", ("Approved",), "Closed"),
        ("Sent", ("Pending", "Pending"), "Issued"),
        ("Sent", ("Pending", "In Progress"), "In Progress"),
        ("Sent", ("In Progress",), "In Progress"),
        ("Sent", ("Approved", "Awaiting Review"), "Awaiting Review"),
        ("Sent", ("Approved", "Returned"), "Returned"),
        ("Sent", ("Approved", "Approved"), "Approved"),
        ("Sent", ("Transferred", "Approved"), "Approved"),
        ("Sent", ("Transferred", "Pending"), "Issued"),
    ],
)
def test_state_summarises_active_recipients(directives, status, states, expected):
    assert directives._state(_doc(status, *states)) == expected


def test_cartable_uses_authorized_sql_counts_and_bounded_page(directives, monkeypatch):
    runtime = types.ModuleType("asoud_erp.api.v1.workflow_runtime")
    runtime._cartable_filters = lambda filters, params: ""
    runtime._cartable_view = lambda view: view or "all"
    runtime._workflow_query = lambda query: query.strip().casefold()
    runtime._normalized_search_sql = lambda expression: expression
    monkeypatch.setitem(sys.modules, runtime.__name__, runtime)
    sys.modules.pop("asoud_erp.services.directive_list", None)
    from asoud_erp.services import directive_list

    monkeypatch.setattr(directive_list, 'frappe', directives.frappe)
    monkeypatch.setattr(directive_list, 'communication_query', lambda *a, **k: '1=1')
    monkeypatch.setattr(directive_list, 'has_execution_grant', lambda *a: True)
    monkeypatch.setattr(directive_list, 'task_kinds', lambda *a: {'Report', 'Review', 'Close'})
    calls = []

    def sql(statement, params, **kwargs):
        calls.append((statement, dict(params)))
        if 'SUM(action_flag)' in statement:
            return [dict(open_count=2, action_count=1, overdue_count=2)]
        if 'SELECT COUNT(*)' in statement:
            return [(1,)]
        return [SimpleNamespace(name='received', company='A')]

    monkeypatch.setattr(directives.frappe, 'db', SimpleNamespace(sql=sql), raising=False)
    rows, counts, total, start = directive_list.page(['A'], start=0, size=1, view='mine')
    assert [r.name for r in rows] == ['received']
    assert counts == {'open': 2, 'action': 1, 'overdue': 2}
    assert total == 1 and start == 0
    assert "sender=%(actor)s OR (status!='Draft'" in calls[0][0]
    assert 'd.action_flag=1' not in calls[0][0]
    assert 'd.action_flag=1' in calls[-1][0]
    assert 'LIMIT %(size)s OFFSET %(start)s' in calls[-1][0]
    assert calls[-1][1]['size'] == 1
