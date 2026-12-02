"""New-stage canvas position (BUG-2): add_workflow_stage must place the new stage
in the same column as the previous stage, one row below its drawn position.

Pure layout math is tested directly; the real ``add_workflow_stage`` endpoint is
exercised on the in-memory fake site so the actual code path runs without a
Frappe site.
"""
import importlib
import sys
import types

import pytest

from asoud_erp.services.workflow_layout import (
    DEFAULT_COLUMN_X,
    DEFAULT_TOP_Y,
    ROW_STEP,
    effective_stage_position,
    new_stage_position_below,
)
from asoud_erp.tests import _fake_site as fake

# ---------------------------------------------------------------------------
# Pure: services/workflow_layout.py
# ---------------------------------------------------------------------------


def test_effective_position_unset_uses_default_column():
    assert effective_stage_position(0, 0, 1) == (155.0, 215.0)
    assert effective_stage_position(0, 0, 2) == (155.0, 390.0)
    assert effective_stage_position(0, 0, 5) == (155.0, 915.0)


def test_effective_position_none_counts_as_zero():
    assert effective_stage_position(None, None, 3) == (155.0, 565.0)


def test_effective_position_user_set_is_used_verbatim():
    assert effective_stage_position(420, 300, 2) == (420.0, 300.0)
    # A negative x is a valid user position and is kept.
    assert effective_stage_position(-180, 540, 3) == (-180.0, 540.0)
    # Only one coordinate set: the stored point wins over the default column.
    assert effective_stage_position(0, 77, 2) == (0.0, 77.0)


def test_new_stage_position_below_unset_previous():
    # First stage after Start (sequence 1, unset): (155, 40 + 1*175 + 175).
    assert new_stage_position_below(0, 0, 1) == (155.0, 390.0)
    assert new_stage_position_below(None, None, 1) == (155.0, 390.0)
    assert new_stage_position_below(0, 0, 4) == (155.0, 40 + 4 * 175 + 175)


def test_new_stage_position_below_user_positioned_previous():
    assert new_stage_position_below(420, 300, 2) == (420.0, 475.0)
    assert new_stage_position_below(-180, 540, 3) == (-180.0, 715.0)


def test_constants_mirror_canvas_defaults():
    assert (DEFAULT_COLUMN_X, DEFAULT_TOP_Y, ROW_STEP) == (155, 40, 175)


# ---------------------------------------------------------------------------
# Fake-site: add_workflow_stage (api/v1/workflow.py)
# ---------------------------------------------------------------------------

WORKFLOW_RELOADED = [
    "asoud_erp.api.v1.workflow",
    "asoud_erp.services.request_access",
    "asoud_erp.services.erp_documents",
    "asoud_erp.services.workflow_condition_binding",
]


@pytest.fixture
def env(monkeypatch):
    site = fake.Site()
    frappe, utils = fake.install(site)
    naming = types.ModuleType("frappe.model.naming")
    naming.make_autoname = lambda key: key
    model = types.ModuleType("frappe.model")
    model.naming = naming
    frappe.model = model
    utils.cint = int
    utils.now_datetime = lambda: "now"
    runtime_stub = types.ModuleType("asoud_erp.api.v1.workflow_runtime")
    for name, module in {
        "frappe": frappe, "frappe.utils": utils, "frappe.model": model,
        "frappe.model.naming": naming,
        "asoud_erp.api.v1.workflow_runtime": runtime_stub,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    restore = fake.isolate(WORKFLOW_RELOADED)
    site.user = "Administrator"
    frappe.db.sql = lambda *args, **kwargs: None
    site.add("ASOUD Workflow Definition", "DEF", workflow_code="DEF", company=None,
             status="Inactive", target_doctype="ASOUD Workflow Request",
             missing_requirements_json="[]", readiness_status="Ready")
    site.add("ASOUD Workflow Stage", "START", workflow_definition="DEF",
             stage_type="Start", stage_title="شروع", config_json="{}",
             sequence_no=1, position_x=0, position_y=0)
    binding = importlib.import_module("asoud_erp.services.workflow_condition_binding")
    monkeypatch.setattr(binding, "assert_editable", lambda definition: None)
    module = importlib.import_module("asoud_erp.api.v1.workflow")
    module._touch_workflow = lambda definition: None
    module._design_payload = lambda definition: {}
    yield types.SimpleNamespace(site=site, module=module)
    restore()


def _new_stages(site, skip=()):
    return [
        row for row in site.table("ASOUD Workflow Stage").values()
        if row["name"] not in skip
    ]


def test_add_workflow_stage_places_new_stage_below_previous(env):
    # START is unset (0, 0) at sequence 1: the new stage must land at
    # (155, 40 + 1*175 + 175) = (155, 390) — same column, one row below.
    env.module.add_workflow_stage("DEF", "User Task", "START")
    stages = _new_stages(env.site, skip=("START",))
    assert len(stages) == 1
    new_stage = stages[0]
    assert new_stage["position_x"] == 155
    assert new_stage["position_y"] == 390
    # The previous stage is never moved.
    start = env.site.table("ASOUD Workflow Stage")["START"]
    assert start["position_x"] == 0
    assert start["position_y"] == 0


def test_add_workflow_stage_after_user_positioned_previous(env):
    env.site.add("ASOUD Workflow Stage", "TASK", workflow_definition="DEF",
                 stage_type="User Task", stage_title="بررسی یا ویرایش سند",
                 config_json="{}", sequence_no=2, position_x=420, position_y=300)
    env.module.add_workflow_stage("DEF", "Approval", "TASK")
    stages = _new_stages(env.site, skip=("START", "TASK"))
    assert len(stages) == 1
    new_stage = stages[0]
    assert new_stage["position_x"] == 420
    assert new_stage["position_y"] == 475
    # The user-set coordinates of the previous stage stay untouched.
    task = env.site.table("ASOUD Workflow Stage")["TASK"]
    assert task["position_x"] == 420
    assert task["position_y"] == 300


def test_add_condition_branch_still_offsets_by_180(env):
    env.site.add("ASOUD Workflow Stage", "GATE", workflow_definition="DEF",
                 stage_type="Condition", stage_title="شرط و مسیر",
                 config_json="{}", sequence_no=2, position_x=0, position_y=360)
    env.module.add_condition_branch("DEF", "GATE", "User Task", True)
    stages = _new_stages(env.site, skip=("START", "GATE"))
    assert len(stages) == 1
    branch = stages[0]
    assert branch["position_x"] == 180
    assert branch["position_y"] == 540  # sequence 3 * 180
