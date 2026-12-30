"""Pure tests for the shared open-task rule (no DB, no bench).

``open_tasks`` builds the WHERE clause the home counter, the cartable list and
"needs my action" all share, and applies the D-07 actionability check in Python.
These tests pin the SQL shape (named params only, the office subquery, the
directive-access clause) and the Python actionability filter, with the two
collaborators (``directive_access.instance_clause`` and
``workflow_user_action.users_for``) stubbed so the assertions are about
``open_tasks``' own logic.
"""

import importlib
import json
import re
import sys
import types

from asoud_erp.tests import _fake_site as fake


def _install(monkeypatch):
    site = fake.Site()
    frappe, utils = fake.install(site)
    for name, module in {"frappe": frappe, "frappe.utils": utils}.items():
        monkeypatch.setitem(sys.modules, name, module)

    # Stub the collaborators so the test is about open_tasks' own logic.
    directive_access = types.ModuleType("asoud_erp.services.directive_access")
    directive_access.instance_clause = lambda user=None: "1=1"
    monkeypatch.setitem(sys.modules, "asoud_erp.services.directive_access", directive_access)

    users_for_map = {}
    denied = users_for_map.setdefault("__read_denied__", set())
    request_access = types.ModuleType("asoud_erp.services.request_access")
    request_access.company_access = lambda company, user: True
    request_access.instance_company = lambda instance: "Test Office"
    request_access.workflow_read_allowed = lambda instance, user: instance.name not in denied
    monkeypatch.setitem(sys.modules, "asoud_erp.services.request_access", request_access)

    def users_for(stage, instance):
        value = users_for_map.get(stage.name)
        if isinstance(value, Exception):
            raise value
        return value or []

    workflow_user_action = types.ModuleType("asoud_erp.services.workflow_user_action")
    workflow_user_action.users_for = users_for
    transferred = users_for_map.setdefault("__transferred__", set())
    workflow_user_action.holds_by_transfer = lambda task, stage, instance, config, user: (
        (task.name, user) in transferred)
    monkeypatch.setitem(sys.modules, "asoud_erp.services.workflow_user_action", workflow_user_action)

    # A fresh import each test, bound to this test's fake frappe.
    monkeypatch.delitem(sys.modules, "asoud_erp.services.workflow_graph_snapshot", raising=False)
    monkeypatch.delitem(sys.modules, "asoud_erp.services.open_tasks", raising=False)
    open_tasks = importlib.import_module("asoud_erp.services.open_tasks")
    return site, open_tasks, users_for_map


def test_where_clause_without_company_keeps_all_offices(monkeypatch):
    _, open_tasks, _ = _install(monkeypatch)
    monkeypatch.setattr(open_tasks, "accessible_companies", lambda user: ["Tabaan", "Other"])
    where, params = open_tasks.where_clause("u@example.com", status="Open")
    assert "assigned_to=%(user)s" in where
    assert "status=%(status)s" in where
    assert params == {"user": "u@example.com", "status": "Open", "permitted_companies": ("Tabaan", "Other")}
    # The cartable's directive-access clause is present (the stubbed instance_clause).
    assert "1=1" in where
    # All-office mode scopes to current grants without a single-office parameter.
    assert "company IN %(permitted_companies)s" in where
    assert "company=%(company)s" not in where
    assert "company" not in params


def test_where_clause_with_company_scopes_to_the_office(monkeypatch):
    _, open_tasks, _ = _install(monkeypatch)
    where, params = open_tasks.where_clause("u@example.com", company="Tabaan", status="Open")
    assert "company=%(company)s" in where
    assert params["company"] == "Tabaan"
    # The office link is task -> instance -> workflow_definition -> company.
    assert "workflow_definition IN" in where
    assert "ASOUD Workflow Definition" in where


def test_where_clause_uses_only_named_parameters(monkeypatch):
    _, open_tasks, _ = _install(monkeypatch)
    where, _ = open_tasks.where_clause("u@example.com", company="Tabaan", status="Open")
    assert set(re.findall(r"%\(\w+\)s", where)) == {"%(user)s", "%(status)s", "%(company)s"}
    stripped = where.replace("%(user)s", "").replace("%(status)s", "").replace("%(company)s", "")
    assert "%s" not in stripped


def test_where_clause_history_status_has_no_office_or_actionability_assumption(monkeypatch):
    _, open_tasks, _ = _install(monkeypatch)
    where, params = open_tasks.where_clause("u@example.com", company="Tabaan", status="Completed")
    assert "status=%(status)s" in where
    assert params["status"] == "Completed"
    # The office scope still applies to history rows.
    assert "company=%(company)s" in where


def test_actionable_rows_drops_a_task_the_user_lost_permission_for(monkeypatch):
    site, open_tasks, users_for_map = _install(monkeypatch)
    site.add("ASOUD Workflow Stage", "STAGE-OK", config_json=json.dumps({"assignment_rule": {"basis": "Role"}}))
    site.add("ASOUD Workflow Stage", "STAGE-LOST", config_json=json.dumps({"assignment_rule": {"basis": "Role"}}))
    site.add("ASOUD Workflow Instance", "WFI-1", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-OK")
    site.add("ASOUD Workflow Instance", "WFI-2", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-LOST")
    users_for_map["STAGE-OK"] = ["u@example.com"]
    users_for_map["STAGE-LOST"] = ["someone-else@example.com"]
    rows = [
        fake.Dict(name="T-1", workflow_instance="WFI-1", workflow_stage="STAGE-OK"),
        fake.Dict(name="T-2", workflow_instance="WFI-2", workflow_stage="STAGE-LOST"),
    ]
    kept = open_tasks.actionable_rows(rows, "u@example.com")
    assert [row.name for row in kept] == ["T-1"]


def test_actionable_rows_keeps_a_task_reassigned_outside_the_stage_rule(monkeypatch):
    # A-1: the stage rule does not include the user, but the task was reassigned to them.
    site, open_tasks, users_for_map = _install(monkeypatch)
    site.add("ASOUD Workflow Stage", "STAGE-1", config_json=json.dumps({"assignment_rule": {"basis": "Subject"}}))
    site.add("ASOUD Workflow Instance", "WFI-1", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-1")
    for name in ("T-1", "T-2"):
        site.add("ASOUD Workflow Task", name, workflow_instance="WFI-1", workflow_stage="STAGE-1")
    users_for_map["STAGE-1"] = ["initiator@example.com"]
    users_for_map["__transferred__"].add(("T-1", "u@example.com"))
    rows = [
        fake.Dict(name="T-1", workflow_instance="WFI-1", workflow_stage="STAGE-1"),
        fake.Dict(name="T-2", workflow_instance="WFI-1", workflow_stage="STAGE-1"),
    ]
    kept = open_tasks.actionable_rows(rows, "u@example.com")
    assert [row.name for row in kept] == ["T-1"]


def test_actionable_rows_keeps_a_task_without_a_stage(monkeypatch):
    site, open_tasks, users_for_map = _install(monkeypatch)
    # An instance-less task has no stage to resolve; the current rules apply.
    rows = [fake.Dict(name="T-1", workflow_instance=None, workflow_stage=None)]
    kept = open_tasks.actionable_rows(rows, "u@example.com")
    assert [row.name for row in kept] == ["T-1"]
    assert set(users_for_map) == {"__transferred__", "__read_denied__"}  # users_for was never consulted


def test_actionable_rows_keeps_a_stage_without_an_assignment_rule(monkeypatch):
    site, open_tasks, users_for_map = _install(monkeypatch)
    # A directive/legacy stage has no assignment_rule: the current rules apply.
    site.add("ASOUD Workflow Stage", "STAGE-DIR", config_json="{}")
    site.add("ASOUD Workflow Instance", "WFI-1", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-DIR")
    rows = [fake.Dict(name="T-1", workflow_instance="WFI-1", workflow_stage="STAGE-DIR")]
    kept = open_tasks.actionable_rows(rows, "u@example.com")
    assert [row.name for row in kept] == ["T-1"]
    assert set(users_for_map) == {"__transferred__", "__read_denied__"}  # users_for was never consulted


def test_actionable_rows_treats_a_broken_stage_as_not_actionable(monkeypatch):
    site, open_tasks, users_for_map = _install(monkeypatch)
    site.add("ASOUD Workflow Stage", "STAGE-BAD", config_json=json.dumps({"assignment_rule": {"basis": "Role"}}))
    site.add("ASOUD Workflow Instance", "WFI-1", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-BAD")
    users_for_map["STAGE-BAD"] = RuntimeError("no valid assignees")
    rows = [fake.Dict(name="T-1", workflow_instance="WFI-1", workflow_stage="STAGE-BAD")]
    kept = open_tasks.actionable_rows(rows, "u@example.com")
    assert kept == []


def test_count_counts_only_actionable_rows(monkeypatch):
    site, open_tasks, users_for_map = _install(monkeypatch)
    site.add("ASOUD Workflow Stage", "STAGE-OK", config_json=json.dumps({"assignment_rule": {"basis": "Role"}}))
    site.add("ASOUD Workflow Stage", "STAGE-LOST", config_json=json.dumps({"assignment_rule": {"basis": "Role"}}))
    site.add("ASOUD Workflow Instance", "WFI-1", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-OK")
    site.add("ASOUD Workflow Instance", "WFI-2", workflow_definition="DEF-1",
             status="Running", current_stage="STAGE-LOST")
    users_for_map["STAGE-OK"] = ["u@example.com"]
    users_for_map["STAGE-LOST"] = ["other@example.com"]
    rows = [
        fake.Dict(name="T-1", workflow_instance="WFI-1", workflow_stage="STAGE-OK"),
        fake.Dict(name="T-2", workflow_instance="WFI-2", workflow_stage="STAGE-LOST"),
    ]
    monkeypatch.setattr(open_tasks.frappe.db, "sql", lambda query, params, as_dict=False: rows)
    assert open_tasks.count("u@example.com") == 1


def test_read_revocation_precedes_actionability(monkeypatch):
    site, open_tasks, users = _install(monkeypatch)
    site.add("ASOUD Workflow Instance", "I", workflow_definition="D", status="Running", current_stage="S")
    site.add("ASOUD Workflow Stage", "S", config_json="{}")
    users["__read_denied__"].add("I")
    assert open_tasks.actionable_rows([fake.Dict(name="T", workflow_instance="I", workflow_stage="S")], "u") == []


def test_previous_stage_is_not_actionable(monkeypatch):
    site, open_tasks, _ = _install(monkeypatch)
    site.add("ASOUD Workflow Instance", "I", workflow_definition="D", status="Running", current_stage="NEXT")
    assert open_tasks.actionable_rows([fake.Dict(name="T", workflow_instance="I", workflow_stage="OLD")], "u") == []


def test_directive_parallel_task_uses_its_native_adapter(monkeypatch):
    site, open_tasks, _ = _install(monkeypatch)
    site.add("ASOUD Workflow Instance", "I", workflow_definition="D", status="Running",
             current_stage=None, reference_doctype="ASOUD Internal Communication")
    site.add("ASOUD Workflow Stage", "REPORT", config_json="{}")
    access = sys.modules["asoud_erp.services.directive_access"]
    directive = fake.Dict(company="Tabaan", status="Sent", sender="issuer", recipients=[])
    site.add("ASOUD Workflow Task", "T", workflow_instance="I", workflow_stage="REPORT", directive_kind="Report")
    from asoud_erp.services import directive_action_grants
    monkeypatch.setattr(directive_action_grants, "task_kinds", lambda *a: {"Report"})
    monkeypatch.setattr(access, "directive_for", lambda instance: directive, raising=False)
    monkeypatch.setattr(access, "has_execution_grant", lambda *a: True, raising=False)
    monkeypatch.setattr(access, "action_task_allowed", lambda *a: True, raising=False)
    row = fake.Dict(name="T", workflow_instance="I", workflow_stage="REPORT")
    assert open_tasks.actionable_rows([row], "u") == [row]
    monkeypatch.setattr(access, "has_execution_grant", lambda *a: False)
    assert open_tasks.actionable_rows([row], "u") == []
    monkeypatch.setattr(access, "directive_for", lambda instance: None)
    assert open_tasks.actionable_rows([row], "u") == []


def test_native_receipt_remains_actionable_after_approval_completed(monkeypatch):
    site, open_tasks, _ = _install(monkeypatch)
    site.add("ASOUD Workflow Instance", "I", workflow_definition="D", status="Completed", current_stage=None)
    task = site.add("ASOUD Workflow Task", "T", status="Open", assigned_to="u", draft_json=json.dumps({
        "followup": {"kind": "confirm_receipt", "doctype": "Asset Movement", "name": "A"}}))
    row = fake.Dict(name="T", workflow_instance="I", workflow_stage="END")
    assert open_tasks.actionable_rows([row], "u") == [row]
    task["draft_json"] = "{}"
    assert open_tasks.actionable_rows([row], "u") == []


def test_hr_review_remains_actionable_after_approval_completed(monkeypatch):
    site, open_tasks, _ = _install(monkeypatch)
    instance = site.add("ASOUD Workflow Instance", "I", workflow_definition="D",
                        status="Completed", current_stage=None)
    task = site.add("ASOUD Workflow Task", "T", status="Open", assigned_to="u",
                    draft_json=json.dumps({"followup": {"kind": "hr_review", "request": "REQ"}}))
    row = fake.Dict(name="T", workflow_instance="I", workflow_stage="END")
    assert open_tasks.actionable_rows([row], "u") == [row]
    assert open_tasks.actionable_rows([row], "other") == []
    task["status"] = "Completed"
    assert open_tasks.actionable_rows([row], "u") == []
    task["status"] = "Open"
    instance["status"] = "Cancelled"
    assert open_tasks.actionable_rows([row], "u") == []
