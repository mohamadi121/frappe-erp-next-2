"""PA-055 for a workflow started from a standard document (here a ToDo).

The run is readable only to its participants: reading the reference document alone shows no
task content, a previous assignee who decided reads masked values, and the raw REST list
hides the tasks from an unrelated Accounts User.
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import frappe
from frappe.share import add as share

from asoud_erp.api.v1 import workflow_runtime
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import setup_tenancy

SECRET = "حقوق محرمانه سند"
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


class DocumentRunAccessTest(APITestCase):
    def setUp(self):
        super().setUp()
        self.office = setup_tenancy()["first"]
        self.token = uuid4().hex[:8]

    def user(self, tag, roles):
        email = f"a2d-{tag}-{self.token}@example.test"
        frappe.get_doc({"doctype": "User", "email": email, "first_name": f"A2D {tag}", "send_welcome_email": 0,
                        "user_type": "System User", "roles": [{"role": role} for role in roles]}
                       ).insert(ignore_permissions=True)
        employee = frappe.get_doc({
            "doctype": "Employee", "first_name": f"A2D {tag}", "gender": "Male", "date_of_birth": "1990-01-01",
            "date_of_joining": "2020-01-01", "company": self.office, "status": "Active", "user_id": email,
            "create_user_permission": 0}).insert(ignore_permissions=True)
        return email, employee.name

    def build(self):
        run = SimpleNamespace()
        run.starter, _ = self.user("starter", ["Employee", "Purchase User"])
        run.first, first_employee = self.user("first", ["Employee"])
        run.approver, approver_employee = self.user("approver", ["Employee"])
        run.reader, _ = self.user("reader", ["Employee"])
        run.accounts_user, _ = self.user("accounts", ["Accounts User"])
        definition = frappe.get_doc({
            "doctype": "ASOUD Workflow Definition", "workflow_code": f"a2d-{self.token}",
            "workflow_title": f"A2 document {self.token}", "company": self.office, "module_key": "Support",
            "target_doctype": "ToDo", "status": "Active", "readiness_status": "Ready",
            "allow_user_submission": 1, "template_key": "", "template_version": 0,
            "is_system_template": 0}).insert(ignore_permissions=True)
        configs = [
            ("Start", {"title": "شروع"}),
            ("User Task", {"title": "فرم", "activity_type": "Data Entry", "assignment_type": "Employee",
                           "assignee_employees": [first_employee], "form_fields": [
                               {"key": "salary", "label": "حقوق", "type": "Long Text", "max_length": 2000,
                                "sensitive": True}]}),
            ("Approval", {"title": "تأیید", "assignment_type": "Employee", "approver_employees": [approver_employee],
                          "approval_mode": "Any", "allow_reject": True, "allow_return": True}),
            ("End", {"title": "پایان", "outcome": "Completed"})]
        stages = [frappe.get_doc({
            "doctype": "ASOUD Workflow Stage", "workflow_definition": definition.name,
            "stage_key": f"s{index}-{self.token}", "stage_title": config["title"], "stage_type": kind,
            "sequence_no": index + 1, "config_json": json.dumps(config, ensure_ascii=False),
            "configuration_status": "Complete"}).insert(ignore_permissions=True)
            for index, (kind, config) in enumerate(configs)]
        for first, second in zip(stages, stages[1:]):
            frappe.get_doc({"doctype": "ASOUD Workflow Transition", "workflow_definition": definition.name,
                            "from_stage": first.name, "to_stage": second.name,
                            "condition_json": json.dumps({"action": "Approve"}) if first.stage_type == "Approval"
                            else "{}"}).insert(ignore_permissions=True)
        todo = as_user(run.starter, lambda: frappe.get_doc({
            "doctype": "ToDo", "description": f"A2 reference {self.token}", "allocated_to": run.starter}).insert())
        for user in (run.first, run.approver, run.reader):
            share("ToDo", todo.name, user, read=1, notify=0, flags={"ignore_share_permission": True})
        run.instance = as_user(run.starter, workflow_runtime.start_workflow_instance, definition.name,
                               f"A2 document run {self.token}", reference_doctype="ToDo",
                               reference_name=todo.name)["data"]["name"]
        first_task = frappe.db.get_value(TASK, {"workflow_instance": run.instance, "status": "Open"}, "name")
        as_user(run.first, workflow_runtime.complete_workflow_task, first_task, "Complete",
                response={"salary": SECRET})
        run.task = frappe.db.get_value(TASK, {"workflow_instance": run.instance, "assigned_to": run.approver,
                                              "status": "Open"}, "name")
        self.assertTrue(run.task)
        return run

    def test_open_approver_reads_the_previous_stage(self):
        run = self.build()
        values = previous_values(as_user(run.approver, workflow_runtime.get_workflow_task, run.task)["data"])
        self.assertEqual(values["salary"], SECRET)
        self.assertTrue(as_user(run.starter, workflow_runtime.get_workflow_instance, run.instance)["data"])

    def test_approver_who_decided_reads_the_previous_stage_masked(self):
        run = self.build()
        as_user(run.approver, workflow_runtime.complete_workflow_task, run.task, "Approve")
        data = as_user(run.approver, workflow_runtime.get_workflow_task, run.task)["data"]
        self.assertEqual(previous_values(data)["salary"], MASK)
        self.assertNotIn(SECRET, json.dumps(data, ensure_ascii=False, default=str))

    def test_reading_the_document_alone_opens_nothing(self):
        run = self.build()
        for call in (lambda: workflow_runtime.get_workflow_instance(run.instance),
                     lambda: workflow_runtime.get_workflow_task(run.task)):
            with self.assertRaises(frappe.PermissionError):
                as_user(run.reader, call)

    def test_unrelated_accounts_user_reads_no_task_in_the_raw_list(self):
        run = self.build()
        rows = as_user(run.accounts_user, frappe.get_list, TASK, filters={"workflow_instance": run.instance},
                       fields=["name", "response_json"])
        self.assertEqual(rows, [])
