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


def test_cartable_counts_authorized_records_before_view_filter(directives, monkeypatch):
    runtime = types.ModuleType("asoud_erp.api.v1.workflow_runtime")
    runtime._cartable_filters = lambda filters, params: ""
    runtime._cartable_view = lambda view: view or "all"
    runtime._workflow_query = lambda query: query.strip().casefold()
    monkeypatch.setitem(sys.modules, runtime.__name__, runtime)
    directives.frappe.session.user = "actor"
    monkeypatch.setattr(directives, "nowdate", lambda: "2026-01-03")
    monkeypatch.setattr(directives, "getdate", lambda value: str(value)[:10])
    rows = [SimpleNamespace(name=name, company="A", sender=sender, subject=name, status="Sent",
            priority="High", creation="2026-01-01", due_date="2026-01-02", workflow_instance=name)
            for name, sender in [("own", "actor"), ("received", "other"), ("hidden", "other")]]
    recipients = [SimpleNamespace(parent=name, user=user, recipient_type="To", directive_state="Pending")
                  for name, user in [("own", "other"), ("received", "actor"), ("hidden", "other")]]
    monkeypatch.setattr(directives.frappe, "get_list", lambda *a, **k: rows, raising=False)

    def get_all(doctype, **kwargs):
        if doctype == "ASOUD Communication Recipient":
            return recipients
        if doctype == "ASOUD Workflow Task":
            return [SimpleNamespace(workflow_instance="received", status="Open")]
        return []

    monkeypatch.setattr(directives.frappe, "get_all", get_all, raising=False)
    selected, counts = directives._cartable_directives(["A"], view="mine")
    assert [r.name for r in selected] == ["received"]
    assert counts == {"open": 2, "action": 1, "overdue": 2}
    selected, _ = directives._cartable_directives(["A"], view="drafts")
    assert selected == []
