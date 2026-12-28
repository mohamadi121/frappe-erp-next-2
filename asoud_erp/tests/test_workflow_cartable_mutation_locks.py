"""Lock-order regression for both legacy draft and attachment writes."""
from types import SimpleNamespace

import pytest

from asoud_erp.tests._workflow_access_world import make_world


@pytest.mark.parametrize("changed", ["assignee", "stage", "status", "instance"])
def test_edit_rechecks_fresh_task_after_parent_lock(monkeypatch, changed):
    world, restore = make_world(monkeypatch)
    try:
        runtime = world.runtime
        original = SimpleNamespace(workflow_instance="I", assigned_to="actor", status="Open")
        current = SimpleNamespace(workflow_instance="I", workflow_stage="S", assigned_to="actor", status="Open")
        instance = SimpleNamespace(name="I", current_stage="S", status="Running")
        if changed == "assignee":
            current.assigned_to = "other"
        elif changed == "stage":
            instance.current_stage = "OTHER"
        elif changed == "status":
            current.status = "Completed"
        else:
            instance.status = "Completed"
        calls = []

        def get_doc(doctype, name, **kwargs):
            calls.append((doctype, bool(kwargs.get("for_update"))))
            if doctype == "ASOUD Workflow Instance":
                return instance
            return current if kwargs.get("for_update") else original

        def owner(doc):
            if doc.assigned_to != "actor":
                raise PermissionError("changed owner")

        from asoud_erp.services import directive_access
        monkeypatch.setattr(directive_access, "reject_generic", lambda doc: None)
        monkeypatch.setattr(runtime, "_assert_task_owner", owner)
        monkeypatch.setattr(world.frappe, "get_doc", get_doc)
        with pytest.raises((PermissionError, world.frappe.ValidationError)):
            runtime._locked_editable_task("T")
        assert calls == [("ASOUD Workflow Task", False),
                         ("ASOUD Workflow Instance", True), ("ASOUD Workflow Task", True)]
    finally:
        restore()
