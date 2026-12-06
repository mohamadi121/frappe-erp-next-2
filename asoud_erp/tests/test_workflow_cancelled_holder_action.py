"""Pure regression: a holder whose own task was Cancelled gets a clear reason, not "no access".

Runs the real ``_assert_task_owner`` against the in-memory fake site. A user whose own task
was Cancelled (e.g. lost a shared claim) still owns it, but the generic access check would
deny them as NONE; the write path must say the task was taken instead. An Open own task still
passes, and another user's task still gets the owner PermissionError.
"""

import pytest

from asoud_erp.tests import _fake_site as fake
from asoud_erp.tests._workflow_access_world import make_world, office_members

TASK = "ASOUD Workflow Task"


@pytest.fixture
def world(monkeypatch):
    w, restore = make_world(monkeypatch)
    yield w
    restore()


def _manual_instance(site, instance="WFI-1", started_by="user-a@example.com"):
    office_members(site, "user-a@example.com", "user-b@example.com")
    site.add("ASOUD Workflow Instance", instance, status="Running", started_by=started_by,
             reference_doctype=None, workflow_definition="DEF-1")


def test_cancelled_own_task_holder_gets_validation_error(world):
    site = world.site
    _manual_instance(site)
    site.add(TASK, "T-CANCELLED", workflow_instance="WFI-1", assigned_to="user-b@example.com",
             status="Cancelled", action="Claimed Elsewhere")
    site.user = "user-b@example.com"
    doc = world.frappe.get_doc(TASK, "T-CANCELLED")
    with pytest.raises(fake.ValidationError, match="همکار دیگری"):
        world.runtime._assert_task_owner(doc)


def test_cancelled_own_task_without_claim_reason_says_the_run_moved_on(world):
    site = world.site
    _manual_instance(site)
    site.add(TASK, "T-CANCELLED-OTHER", workflow_instance="WFI-1", assigned_to="user-b@example.com",
             status="Cancelled", action="")
    site.user = "user-b@example.com"
    doc = world.frappe.get_doc(TASK, "T-CANCELLED-OTHER")
    with pytest.raises(fake.ValidationError, match="عبور کرده"):
        world.runtime._assert_task_owner(doc)


def test_open_own_task_still_passes(world):
    site = world.site
    _manual_instance(site)
    site.add(TASK, "T-OPEN", workflow_instance="WFI-1", assigned_to="user-b@example.com",
             status="Open")
    site.user = "user-b@example.com"
    doc = world.frappe.get_doc(TASK, "T-OPEN")
    world.runtime._assert_task_owner(doc)  # must not raise


def test_another_users_task_still_gets_owner_permission_error(world):
    site = world.site
    _manual_instance(site)  # user-a is the starter (FULL); user-b holds the task
    site.add(TASK, "T-OTHER", workflow_instance="WFI-1", assigned_to="user-b@example.com",
             status="Open")
    site.user = "user-a@example.com"
    doc = world.frappe.get_doc(TASK, "T-OTHER")
    with pytest.raises(fake.PermissionError_):
        world.runtime._assert_task_owner(doc)
