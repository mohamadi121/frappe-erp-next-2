"""Pure regression: ``request_level`` excludes only the requester's own form submission.

The 11f852c fix must exclude the submitter completing the request's own form stage (P1),
but NOT a decision on that stage by another user (P3), and NOT a decision whose activity
row has no ``workflow_stage`` (e.g. a ``Reassigned`` row) — a SQL ``!=`` filter would drop
a NULL stage. These cases run ``request_level`` against the in-memory site.
"""

import importlib
import sys
import types

import pytest

from asoud_erp.tests import _fake_site as fake

RELOADED = ["asoud_erp.services.request_access", "asoud_erp.services.certificate_access"]

FORM = "STAGE-FORM"
APPROVAL = "STAGE-APPROVAL"


@pytest.fixture
def world(monkeypatch):
    site = fake.Site()
    frappe, utils = fake.install(site)
    for name, module in {"frappe": frappe, "frappe.utils": utils}.items():
        monkeypatch.setitem(sys.modules, name, module)
    restore = fake.isolate(RELOADED)
    access = importlib.import_module("asoud_erp.services.request_access")
    # A request in office WP, submitted by sara (started_by). Ownership has moved away
    # (as in the doctype test), so sara is no longer the owner and the level is decided by
    # the participant policy, not by ownership.
    site.add("ASOUD Workflow Request", "REQ-1", company="WP", owner="Administrator",
             workflow_instance="WFI-1", workflow_definition="DEF-1")
    site.add("ASOUD Workflow Instance", "WFI-1", started_by="sara@example.com")
    # The form stage is the first stage after Start; the approval stage is later.
    monkeypatch.setattr(access, "_form_stage_of", lambda doc: FORM)
    monkeypatch.setattr(access, "company_access", lambda company, user=None: True)
    site.user = "sara@example.com"
    yield types.SimpleNamespace(site=site, frappe=frappe, access=access)
    restore()


def _doc(world):
    return world.frappe.get_doc("ASOUD Workflow Request", "REQ-1")


def test_assignee_deciding_on_the_form_stage_is_masked(world):
    # A different user (the approver) decided on the first stage after Start (the form
    # stage). That is acting, not the requester's submission -> MASKED.
    world.site.add("ASOUD Workflow Activity", "ACT-1", workflow_instance="WFI-1",
                   actor="approver@example.com", action="Complete", workflow_stage=FORM)
    world.site.user = "approver@example.com"
    assert world.access.request_level(_doc(world)) == "MASKED"


def test_assignee_with_a_null_stage_decision_is_masked(world):
    # A Reassigned activity row has no workflow_stage (NULL). A SQL ``!=`` filter would drop
    # it; the Python filter must keep it, so the reassigned-away user who acted is MASKED.
    world.site.add("ASOUD Workflow Activity", "ACT-1", workflow_instance="WFI-1",
                   actor="approver@example.com", action="Reassigned")
    world.site.user = "approver@example.com"
    assert world.access.request_level(_doc(world)) == "MASKED"


def test_requester_own_form_submission_is_none(world):
    # The submitter (sara) completed their own form stage while submitting. With ownership
    # and the task moved away, that submission must not count as acting -> NONE.
    world.site.add("ASOUD Workflow Activity", "ACT-1", workflow_instance="WFI-1",
                   actor="sara@example.com", action="Complete", workflow_stage=FORM)
    world.site.user = "sara@example.com"
    assert world.access.request_level(_doc(world)) == "NONE"


def test_requester_acting_on_a_later_stage_is_masked(world):
    # The submitter acting on a later stage (an approval) is acting, not a submission.
    world.site.add("ASOUD Workflow Activity", "ACT-1", workflow_instance="WFI-1",
                   actor="sara@example.com", action="Approve", workflow_stage=APPROVAL)
    world.site.user = "sara@example.com"
    assert world.access.request_level(_doc(world)) == "MASKED"


def test_completed_form_task_by_the_submitter_is_not_acting(world):
    # The submitter's completed form task (their submission) is not acting; with no other
    # task or activity they are NONE.
    world.site.add("ASOUD Workflow Task", "T-1", workflow_instance="WFI-1",
                   assigned_to="sara@example.com", status="Completed", workflow_stage=FORM)
    world.site.user = "sara@example.com"
    assert world.access.request_level(_doc(world)) == "NONE"


def test_completed_form_task_by_another_user_is_acting(world):
    # A different user completing the form stage (the first stage after Start) is acting.
    world.site.add("ASOUD Workflow Task", "T-1", workflow_instance="WFI-1",
                   assigned_to="approver@example.com", status="Completed", workflow_stage=FORM)
    world.site.user = "approver@example.com"
    assert world.access.request_level(_doc(world)) == "MASKED"


# --- Direct ASOUD Form Entry reads: synthetic permission/serialization policy.

def _entry(world, name="ENT-1", owner="sara@example.com", company="WP"):
    world.site.add("ASOUD Form Entry", name, owner=owner, company=company)
    return world.frappe.get_doc("ASOUD Form Entry", name)


def test_form_entry_owner_read_delegates_to_native(world, monkeypatch):
    # Allow returns None so Frappe's native grants still decide the owner.
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: True)
    assert world.access.form_entry_permission(_entry(world), user="sara@example.com",
                                              permission_type="read") is None


def test_form_entry_non_owner_read_is_a_hard_deny(world, monkeypatch):
    # Company access alone is not a read grant: a guarded throw, not a boolean,
    # so the native DocShare fallback cannot reopen it.
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: True)
    with pytest.raises(world.frappe.PermissionError):
        world.access.form_entry_permission(_entry(world), user="manager@example.com",
                                           permission_type="read")


def test_form_entry_owner_without_company_access_is_denied(world, monkeypatch):
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: False)
    with pytest.raises(world.frappe.PermissionError):
        world.access.form_entry_permission(_entry(world), user="sara@example.com",
                                           permission_type="select")


def test_form_entry_administrator_and_writes_are_untouched(world, monkeypatch):
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: False)
    entry = _entry(world)
    assert world.access.form_entry_permission(entry, user="Administrator", permission_type="read") is None
    # Non-read checks keep the earlier answer; writes are untouched.
    assert world.access.form_entry_permission(entry, user="manager@example.com", permission_type="write") is None


def test_form_entry_list_scope_denies_only_shares_outside_it(world, monkeypatch):
    # The list filter is owner+office; the share guard must use the same scope, so a
    # share of one's own allowed entry is not denied, but a foreign/other-office one is.
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: company == "WP")
    world.frappe.db.escape = lambda value: "'" + str(value) + "'"
    calls = []

    def fake_deny(doctype, user, protected):
        calls.append((doctype, user, protected))

    monkeypatch.setattr(world.access, "_deny_shared_protected_list", fake_deny)
    world.site.add("Company", "WP", owner="other")
    world.site.add("Company", "OTHER", owner="other")
    clause = world.access.form_entry_query(user="sara@example.com")
    assert "owner" in clause and "'WP'" in clause and "'OTHER'" not in clause
    assert calls
    denied = calls[0][2]
    # The guard is the same escaped scope as the filter: a share of someone else's
    # entry (owner inequality) or of another office (company NOT IN ('WP')) is denied.
    assert "'sara@example.com'" in denied
    assert "NOT IN ('WP')" in denied
    assert "'OTHER'" not in denied
    # Administrator sees everything without a share guard.
    assert world.access.form_entry_query(user="Administrator") == ""
    assert world.access.form_entry_query(user="Guest") == "1=0"


def test_form_entry_task_deny_is_a_hard_throw(world, monkeypatch):
    # A False decision on a task of a Form Entry run must throw, so the native
    # DocShare fallback cannot reopen it. Other references keep the old behavior.
    monkeypatch.setattr(world.access, "workflow_record_permission",
                        lambda doc, user=None, permission_type=None, ptype=None: False)
    world.site.add("ASOUD Workflow Instance", "WFI-2", reference_doctype="ASOUD Form Entry",
                   reference_name="ENT-1")
    world.site.add("ASOUD Workflow Task", "T-2", workflow_instance="WFI-2",
                   assigned_to="approver@example.com")
    task = world.frappe.get_doc("ASOUD Workflow Task", "T-2")
    with pytest.raises(world.frappe.PermissionError):
        world.access.task_document_permission(task, user="approver@example.com",
                                              permission_type="read")
    # An unlinked instance keeps returning False (no throw).
    world.site.add("ASOUD Workflow Instance", "WFI-3", reference_doctype=None, reference_name=None)
    world.site.add("ASOUD Workflow Task", "T-3", workflow_instance="WFI-3",
                   assigned_to="approver@example.com")
    assert world.access.task_document_permission(world.frappe.get_doc("ASOUD Workflow Task", "T-3"),
                                                 user="approver@example.com", permission_type="read") is False


def test_form_entry_instance_wrapper_hard_throws_only_for_linked_runs(world, monkeypatch):
    # The wrapper keeps the predicate's answer for allow and other references, and
    # throws only for a denied read/select of a Form Entry-linked run.
    monkeypatch.setattr(world.access, "workflow_record_permission",
                        lambda doc, user=None, permission_type=None, ptype=None: False)
    world.site.add("ASOUD Workflow Instance", "WFI-4", reference_doctype="ASOUD Form Entry",
                   reference_name="ENT-1")
    instance = world.frappe.get_doc("ASOUD Workflow Instance", "WFI-4")
    with pytest.raises(world.frappe.PermissionError):
        world.access.workflow_document_permission(instance, user="manager@example.com",
                                                  permission_type="read")
    # A write check is not a read: the bare False passes through unchanged.
    assert world.access.workflow_document_permission(instance, user="manager@example.com",
                                                     permission_type="write") is False
    # A Workflow Request-linked instance keeps the old behavior (False, no throw).
    world.site.add("ASOUD Workflow Instance", "WFI-5", reference_doctype="ASOUD Workflow Request",
                   reference_name="REQ-1")
    other = world.frappe.get_doc("ASOUD Workflow Instance", "WFI-5")
    assert world.access.workflow_document_permission(other, user="manager@example.com",
                                                     permission_type="read") is False
    # Allow (None/True) is never turned into a denial: no read rights are added.
    monkeypatch.setattr(world.access, "workflow_record_permission",
                        lambda doc, user=None, permission_type=None, ptype=None: None)
    assert world.access.workflow_document_permission(instance, user="manager@example.com",
                                                     permission_type="read") is None


def test_form_entry_file_non_owner_needs_an_open_task(world, monkeypatch):
    # A non-owner reads a private entry file only through their current Open task;
    # a completed or cancelled task no longer grants it. The submitter is unchanged.
    monkeypatch.setattr(world.access, "company_access", lambda company, user=None: True)
    world.site.add("ASOUD Form Entry", "ENT-1", owner="sara@example.com", company="WP")
    world.site.add("ASOUD Workflow Task", "T-9", workflow_instance="WFI-1",
                   assigned_to="approver@example.com", status="Completed")
    completed = world.frappe.get_doc("ASOUD Workflow Task", "T-9")
    assert world.access.form_entry_file_permission("ENT-1", user="approver@example.com", task=completed) is False
    world.site.table("ASOUD Workflow Task")["T-9"]["status"] = "Open"
    open_task = world.frappe.get_doc("ASOUD Workflow Task", "T-9")
    assert world.access.form_entry_file_permission("ENT-1", user="approver@example.com", task=open_task) is True
    # The submitter keeps access without any task.
    assert world.access.form_entry_file_permission("ENT-1", user="sara@example.com") is True
