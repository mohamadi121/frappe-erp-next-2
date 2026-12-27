from io import BytesIO

import pytest
from openpyxl import load_workbook

from asoud_erp.services import workflow_excel_workbook as codec
from asoud_erp.services.form_excel_workbook import WorkbookError
from asoud_erp.services.workflow_routes import route_action, select_route


def test_workflow_workbook_round_trips_stable_references_and_treats_titles_as_text():
    raw = codec.write("signed-origin", {
        "Workflows": [{"workflow_ref": "case", "title": "=literal", "module": "HR",
                       "target": "ASOUD Workflow Request"}],
        "Start": [{"workflow_ref": "case", "settings": {"trigger_type": "Manual", "initiator_roles": ["HR Manager"]}}],
        "Routes": [{"workflow_ref": "case", "route_ref": "review-to-done",
                    "from_stage": "review-id", "to_stage": "done-id",
                    "condition": {"action": "تایید"}}],
    }.items())
    ticket, sheets = codec.read(raw)
    assert ticket == "signed-origin"
    assert sheets["Workflows"][0]["title"] == "=literal"
    assert sheets["Routes"][0]["from_stage"] == "review-id"
    assert sheets["Routes"][0]["route_ref"] == "review-to-done"
    assert codec.object_value(sheets["Start"][0], "settings")["trigger_type"] == "Manual"
    route = sheets["Routes"][0]
    route = {**route, "condition": codec.object_value(route, "condition")}
    assert route_action(route) == "Approve"
    assert select_route([route], "تأیید", "Approval") == "done-id"


def test_workflow_workbook_reuses_formula_rejection_and_checks_headers():
    workbook = load_workbook(BytesIO(codec.write("signed-origin")))
    workbook["Routes"]["A2"] = "=1+1"
    raw = BytesIO()
    workbook.save(raw)
    with pytest.raises(WorkbookError):
        codec.read(raw.getvalue())

    workbook["Routes"]["A2"] = None
    workbook["Routes"]["A1"] = "invalid"
    raw = BytesIO()
    workbook.save(raw)
    with pytest.raises(WorkbookError) as error:
        codec.read(raw.getvalue())
    assert error.value.details["sheet"] == "Routes"
    assert error.value.details["row"] == 1
