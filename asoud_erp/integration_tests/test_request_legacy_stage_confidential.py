"""PA-055 for a request whose later legacy User Task stage holds a confidential field.

``mask_previous_data`` masks a request's previous task data with the request *form* fields
only. A confidential field of a later legacy stage (its own ``form_fields``) reached a
MASKED viewer unmasked, together with a confidential file it pointed to.

Flow: the requester submits the form (a confidential reason), a reviewer completes a legacy
stage (a confidential assessment, a confidential file, a public note), an approver decides.
"""

import json
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import workflow_request, workflow_runtime
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.request_fixtures import native_workflow
from asoud_erp.integration_tests.request_helpers import valid_pdf_bytes
from asoud_erp.integration_tests.tenancy import setup_tenancy

REASON = "دلیل محرمانهٔ درخواست"
ASSESSMENT = "ارزیابی محرمانهٔ بازبین"
MASK = "محرمانه"
TASK = "ASOUD Workflow Task"


def as_user(user, fn, *args, **kwargs):
    frappe.set_user(user)
    try:
        return fn(*args, **kwargs)
    finally:
        frappe.set_user("Administrator")


def previous_values(data):
    return {item["key"]: item["value"] for section in data.get("previous_data") or []
            for item in section.get("values") or []}


class RequestLegacyStageConfidentialTest(APITestCase):
    def setUp(self):
        super().setUp()
        self.office = setup_tenancy()["first"]
        self.token = uuid4().hex[:8]

    def user(self, tag):
        email = f"a2r-{tag}-{self.token}@example.test"
        frappe.get_doc({"doctype": "User", "email": email, "first_name": f"A2R {tag}", "send_welcome_email": 0,
                        "user_type": "System User", "roles": [{"role": "Employee"}]}).insert(ignore_permissions=True)
        return email, frappe.get_doc({
            "doctype": "Employee", "first_name": f"A2R {tag}", "gender": "Male", "date_of_birth": "1990-01-01",
            "date_of_joining": "2020-01-01", "company": self.office, "status": "Active", "user_id": email,
            "create_user_permission": 0}).insert(ignore_permissions=True).name

    def build(self):
        self.requester, _ = self.user("requester")
        self.reviewer, reviewer_employee = self.user("reviewer")
        self.approver, approver_employee = self.user("approver")
        definition = frappe.get_doc({
            "doctype": "ASOUD Workflow Definition", "workflow_code": f"a2r-{self.token}",
            "workflow_title": f"A2 request {self.token}", "company": self.office, "module_key": "Support",
            "target_doctype": "ASOUD Workflow Request", "status": "Active", "readiness_status": "Ready",
            "allow_user_submission": 1, "frappe_workflow": native_workflow(), "template_key": "",
            "template_version": 0, "is_system_template": 0}).insert(ignore_permissions=True)
        configs = [
            ("Start", {"title": "شروع"}),
            ("User Task", {"title": "ثبت درخواست", "activity_type": "Data Entry", "assignment_type": "Initiator",
                           "form_fields": [{"key": "reason", "label": "دلیل", "type": "Long Text",
                                            "max_length": 2000, "sensitive": True}]}),
            ("User Task", {"title": "بازبینی", "activity_type": "Data Entry", "assignment_type": "Employee",
                           "assignee_employees": [reviewer_employee], "form_fields": [
                               {"key": "assessment", "label": "ارزیابی", "type": "Long Text", "max_length": 2000,
                                "sensitive": True},
                               {"key": "evidence", "label": "مدرک", "type": "Attachment", "sensitive": True},
                               {"key": "note", "label": "توضیح", "type": "Long Text", "max_length": 2000}]}),
            ("Approval", {"title": "تأیید", "assignment_type": "Employee", "approver_employees": [approver_employee],
                          "approval_mode": "Any", "allow_reject": True, "allow_return": True}),
            ("End", {"title": "پایان", "outcome": "Completed"})]
        stages = [frappe.get_doc({
            "doctype": "ASOUD Workflow Stage", "workflow_definition": definition.name,
            "stage_key": f"{kind.lower().replace(' ', '-')}-{index}-{self.token}", "stage_title": config["title"],
            "stage_type": kind, "sequence_no": index + 1, "config_json": json.dumps(config, ensure_ascii=False),
            "configuration_status": "Complete"}).insert(ignore_permissions=True)
            for index, (kind, config) in enumerate(configs)]
        for first, second in zip(stages, stages[1:]):
            frappe.get_doc({"doctype": "ASOUD Workflow Transition", "workflow_definition": definition.name,
                            "from_stage": first.name, "to_stage": second.name,
                            "condition_json": json.dumps({"action": "Approve"}) if first.stage_type == "Approval"
                            else "{}"}).insert(ignore_permissions=True)
        request = as_user(self.requester, workflow_request.create_request, self.office, definition.name,
                          f"A2 request {self.token}", f"a2r-{self.token}", {"reason": REASON})["data"]["name"]
        self.instance = frappe.db.get_value("ASOUD Workflow Request", request, "workflow_instance")
        review = frappe.db.get_value(TASK, {"workflow_instance": self.instance, "assigned_to": self.reviewer,
                                            "status": "Open"}, "name")
        self.evidence = as_user(self.reviewer, lambda: frappe.get_doc({
            "doctype": "File", "file_name": f"a2r-evidence-{self.token}.pdf", "content": valid_pdf_bytes(),
            "is_private": 1}).insert(ignore_permissions=True)).file_url
        as_user(self.reviewer, workflow_runtime.complete_workflow_task, review, "Complete", response={
            "assessment": ASSESSMENT, "evidence": self.evidence, "note": "عمومی"})
        self.approval = frappe.db.get_value(TASK, {"workflow_instance": self.instance, "assigned_to": self.approver,
                                                   "status": "Open"}, "name")
        self.assertTrue(self.approval)

    def test_open_approver_reads_the_legacy_stage_values(self):
        self.build()
        values = previous_values(as_user(self.approver, workflow_runtime.get_workflow_task, self.approval)["data"])
        self.assertEqual(values["assessment"], ASSESSMENT)
        self.assertEqual(values["evidence"], self.evidence)
        self.assertEqual(values["reason"], REASON)

    def test_approver_who_decided_reads_the_legacy_stage_masked(self):
        self.build()
        as_user(self.approver, workflow_runtime.complete_workflow_task, self.approval, "Approve")
        data = as_user(self.approver, workflow_runtime.get_workflow_task, self.approval)["data"]
        values = previous_values(data)
        self.assertEqual(values["reason"], MASK)
        self.assertEqual(values["assessment"], MASK)
        self.assertEqual(values["evidence"], MASK)
        self.assertEqual(values["note"], "عمومی")
        blob = json.dumps(data["previous_data"], ensure_ascii=False, default=str)
        self.assertNotIn(ASSESSMENT, blob)
        self.assertNotIn(self.evidence, blob)
