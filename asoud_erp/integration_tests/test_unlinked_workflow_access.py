"""PA-055 for a manually started workflow (no request behind the instance).

A manual instance carries a confidential value and a confidential file in a legacy form
stage. Before PA-055 reached these instances, the next assignee read them unmasked in
``previous_data``, a holder whose task was Cancelled kept reading them, the history was not
scoped, and the raw REST read of ASOUD Workflow Task fell back to the doctype role, so any
Accounts User or Accounts Manager (even of another office) read ``response_json``.

The matrix: the starter, the current assignee before and after deciding, a previous
assignee who acted, a holder who reassigned the task away, an approver whose Any task was
Cancelled, an unrelated employee, an Accounts User and an Accounts Manager of the office,
an Accounts Manager of another office, and a System Manager of the office.
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import forms, workflow, workflow_runtime
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.request_fixtures import native_workflow
from asoud_erp.integration_tests.request_helpers import valid_pdf_bytes
from asoud_erp.integration_tests.tenancy import SECOND_COMPANY, setup_tenancy

SECRET = "حقوق محرمانه ۹۸۷۶"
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


class UnlinkedWorkflowAccessTest(APITestCase):
    def setUp(self):
        super().setUp()
        self.scope = setup_tenancy()
        self.office = self.scope["first"]
        self.token = uuid4().hex[:8]

    def user(self, tag, roles, company=None):
        email = f"a2-{tag}-{self.token}@example.test"
        frappe.get_doc({"doctype": "User", "email": email, "first_name": f"A2 {tag}", "send_welcome_email": 0,
                        "user_type": "System User", "roles": [{"role": role} for role in roles]}
                       ).insert(ignore_permissions=True)
        employee = frappe.get_doc({
            "doctype": "Employee", "first_name": f"A2 {tag}", "gender": "Male", "date_of_birth": "1990-01-01",
            "date_of_joining": "2020-01-01", "company": company or self.office, "status": "Active",
            "user_id": email, "create_user_permission": 0}).insert(ignore_permissions=True)
        return email, employee.name

    def private_file(self, user, name):
        return as_user(user, lambda: frappe.get_doc({
            "doctype": "File", "file_name": f"{name}-{self.token}.pdf", "content": valid_pdf_bytes(),
            "is_private": 1}).insert(ignore_permissions=True))

    def build(self):
        """Start -> legacy form (confidential) -> reassignable action -> Any approval -> End."""
        role = f"A2 Stage Role {self.token}"
        frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
        run = SimpleNamespace()
        run.starter, _ = self.user("starter", ["Employee", "Purchase User"])
        run.first, first_employee = self.user("first", ["Employee"])
        run.reassigner, _ = self.user("reassigner", ["Employee", role])
        run.current, current_employee = self.user("current", ["Employee", role])
        run.cancelled, cancelled_employee = self.user("cancelled", ["Employee"])
        run.stranger, _ = self.user("stranger", ["Employee"])
        run.accounts_user, _ = self.user("acc-user", ["Accounts User"])
        run.accounts_manager, _ = self.user("acc-manager", ["Accounts Manager"])
        run.other_manager, _ = self.user("acc-manager-b", ["Accounts Manager"], company=SECOND_COMPANY)
        run.system_manager, _ = self.user("system", ["System Manager"])

        saved = forms.save_form(self.office, {"kind": "Request", "title": f"A2 action {self.token}", "sections": [
            {"id": "main", "title": "اصلی", "fields": [{"key": "remark", "label": "نتیجه", "type": "Text"}]}]},
            client_id=uuid4().hex)["data"]
        published = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]
        definition = frappe.get_doc({
            "doctype": "ASOUD Workflow Definition", "workflow_code": f"a2-{self.token}",
            "workflow_title": f"A2 manual {self.token}", "company": self.office, "module_key": "Support",
            "target_doctype": "ASOUD Workflow Request", "status": "Inactive", "readiness_status": "Ready",
            "allow_user_submission": 1, "frappe_workflow": native_workflow(), "template_key": "",
            "template_version": 0, "is_system_template": 0}).insert(ignore_permissions=True)
        configs = [
            ("Start", {"title": "شروع"}),
            ("User Task", {"title": "ثبت اطلاعات", "activity_type": "Data Entry", "assignment_type": "Employee",
                           "assignee_employees": [first_employee], "form_fields": [
                               {"key": "salary", "label": "حقوق", "type": "Long Text", "max_length": 2000,
                                "sensitive": True},
                               {"key": "note", "label": "توضیح", "type": "Long Text", "max_length": 2000},
                               {"key": "proof", "label": "مدرک", "type": "Attachment", "sensitive": True},
                               {"key": "invoice", "label": "فاکتور", "type": "Attachment"}]}),
            ("User Task", {"title": "بررسی", "activity_type": "Data Entry", "assignment_type": "Initiator",
                           "action_contract_version": 1, "result_mode": "Form",
                           "result_form": {"form": saved["name"], "revision": published["active_revision"]},
                           "assignment_rule": {"basis": "Role", "role": role}, "allow_reassign": True,
                           "allow_add_attachments": False}),
            ("Approval", {"title": "تأیید", "assignment_type": "Employee",
                          "approver_employees": [current_employee, cancelled_employee], "approval_mode": "Any",
                          "allow_reject": True, "allow_return": True}),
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
        workflow.save_stage_settings(definition.name, stages[2].name, json.loads(stages[2].config_json))
        workflow.save_start_settings(definition.name, "Manual", ["Employee"], "General Subject")
        frappe.db.set_value("ASOUD Workflow Definition", definition.name, "status", "Active")

        run.instance = as_user(run.starter, workflow_runtime.start_workflow_instance, definition.name,
                               f"A2 manual run {self.token}", reason="شروع دستی")["data"]["name"]
        self.assertFalse(frappe.db.get_value("ASOUD Workflow Instance", run.instance, "reference_doctype"))
        run.form_task = frappe.db.get_value(TASK, {"workflow_instance": run.instance, "status": "Open"}, "name")
        run.proof = self.private_file(run.first, "a2-proof").file_url
        run.invoice = self.private_file(run.first, "a2-invoice").file_url
        as_user(run.first, workflow_runtime.complete_workflow_task, run.form_task, "Complete", response={
            "salary": SECRET, "note": "عمومی", "proof": run.proof, "invoice": run.invoice})
        run.action_task = frappe.db.get_value(TASK, {"workflow_instance": run.instance, "assigned_to": run.reassigner,
                                                     "status": "Open"}, "name")
        as_user(run.reassigner, workflow_runtime.complete_workflow_task, run.action_task, "Claim")
        as_user(run.reassigner, workflow_runtime.complete_workflow_task, run.action_task, "Reassign",
                assignee=run.current)
        as_user(run.current, workflow_runtime.complete_workflow_task, run.action_task, "Complete",
                response={"remark": "بررسی شد"})
        run.approval = frappe.db.get_value(TASK, {"workflow_instance": run.instance, "assigned_to": run.current,
                                                  "status": "Open"}, "name")
        run.cancelled_task = frappe.db.get_value(TASK, {"workflow_instance": run.instance,
                                                        "assigned_to": run.cancelled, "status": "Open"}, "name")
        self.assertTrue(run.approval and run.cancelled_task)
        return run

    def approve(self, run):
        as_user(run.current, workflow_runtime.complete_workflow_task, run.approval, "Approve")
        self.assertEqual(frappe.db.get_value(TASK, run.cancelled_task, "status"), "Cancelled")

    def raw_tasks(self, user, run):
        return as_user(user, frappe.get_list, TASK, filters={"workflow_instance": run.instance},
                       fields=["name", "response_json"])

    def raw_read(self, user, doctype, name):
        return as_user(user, lambda: frappe.get_doc(doctype, name).has_permission("read"))

    def denied(self, user, fn, *args):
        with self.assertRaises(frappe.PermissionError):
            as_user(user, fn, *args)

    def test_open_assignee_reads_everything_and_decides(self):
        run = self.build()
        values = previous_values(as_user(run.current, workflow_runtime.get_workflow_task, run.approval)["data"])
        self.assertEqual(values["salary"], SECRET)
        self.assertEqual(values["proof"], run.proof)
        self.approve(run)
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", run.instance, "status"), "Completed")

    def test_assignee_who_decided_reads_masked_values_and_own_history(self):
        run = self.build()
        self.approve(run)
        data = as_user(run.current, workflow_runtime.get_workflow_task, run.approval)["data"]
        values = previous_values(data)
        self.assertEqual(values["salary"], MASK)
        self.assertEqual(values["proof"], MASK)
        self.assertEqual(values["note"], "عمومی")
        self.assertEqual(values["invoice"], run.invoice)
        self.assertNotIn(SECRET, json.dumps(data, ensure_ascii=False, default=str))
        self.assertTrue(data["history"])
        self.assertEqual({row["actor"] for row in data["history"]}, {run.current})
        activities = as_user(run.current, workflow_runtime.get_workflow_instance, run.instance)["data"]["activities"]
        self.assertEqual({row["actor"] for row in activities}, {run.current})

    def test_previous_and_reassigned_assignees_see_only_their_own_history(self):
        run = self.build()
        self.approve(run)
        for user in (run.first, run.reassigner):
            activities = as_user(user, workflow_runtime.get_workflow_instance, run.instance)["data"]["activities"]
            self.assertTrue(activities, user)
            self.assertEqual({row["actor"] for row in activities}, {user})

    def test_cancelled_holder_without_a_decision_reads_nothing(self):
        run = self.build()
        self.approve(run)
        self.denied(run.cancelled, workflow_runtime.get_workflow_task, run.cancelled_task)
        self.denied(run.cancelled, workflow_runtime.get_workflow_instance, run.instance)

    def test_starter_keeps_the_full_history(self):
        run = self.build()
        self.approve(run)
        activities = as_user(run.starter, workflow_runtime.get_workflow_instance, run.instance)["data"]["activities"]
        self.assertTrue({run.first, run.current}.issubset({row["actor"] for row in activities}))

    def test_workflow_manager_and_accounts_roles_get_nothing_by_role(self):
        run = self.build()
        for user in (run.accounts_user, run.accounts_manager, run.other_manager):
            self.assertEqual(self.raw_tasks(user, run), [], user)
            self.assertFalse(self.raw_read(user, TASK, run.form_task), user)
            self.assertFalse(self.raw_read(user, "ASOUD Workflow Instance", run.instance), user)
            self.assertEqual(as_user(user, frappe.get_list, "ASOUD Workflow Activity",
                                     filters={"workflow_instance": run.instance}), [], user)
            self.denied(user, workflow_runtime.get_workflow_instance, run.instance)
        self.denied(run.stranger, workflow_runtime.get_workflow_instance, run.instance)
        self.assertFalse(self.raw_read(run.stranger, TASK, run.form_task))

    def test_previous_assignee_cannot_read_raw_responses(self):
        run = self.build()
        self.approve(run)
        self.assertFalse(self.raw_read(run.current, TASK, run.form_task))

    def test_system_manager_reads_through_the_workflow_api_but_not_raw_rest(self):
        # The office's System Manager keeps FULL in the dedicated API; the raw document and
        # REST layer (get_list/get_doc) must not be a way around the masking.
        run = self.build()
        self.assertTrue(as_user(run.system_manager, workflow_runtime.get_workflow_instance, run.instance)["data"])
        self.assertFalse(self.raw_read(run.system_manager, TASK, run.form_task))
        self.assertEqual(self.raw_tasks(run.system_manager, run), [])
        self.assertEqual(as_user(run.system_manager, frappe.get_list, "ASOUD Workflow Instance",
                                 filters={"name": run.instance}), [])


    def test_cartable_omits_cancelled_holder_and_blocks_closed_legacy_draft(self):
        run = self.build()
        self.approve(run)
        page = as_user(run.cancelled, workflow_runtime.list_my_workflow_tasks,
                       status="Cancelled", company=self.office, paged=1)["data"]
        self.assertNotIn(run.cancelled_task, [row["name"] for row in page["items"]])
        before = frappe.db.get_value(TASK, run.approval, "draft_json")
        with self.assertRaises(frappe.ValidationError):
            as_user(run.current, workflow_runtime.save_workflow_task_draft, run.approval, {})
        self.assertEqual(frappe.db.get_value(TASK, run.approval, "draft_json"), before)

    def test_history_pages_do_not_starve_masked_actor(self):
        run = self.build()
        self.approve(run)
        from frappe.utils import now_datetime

        for index in range(205):
            frappe.get_doc({"doctype": "ASOUD Workflow Activity", "workflow_instance": run.instance,
                            "workflow_task": run.approval, "actor": run.starter, "action": "Note",
                            "comment": f"private {index}", "created_on": now_datetime()}).insert(ignore_permissions=True)
        own = as_user(run.current, workflow_runtime.get_workflow_instance, run.instance)["data"]
        self.assertTrue(own["activities"])
        self.assertEqual({row["actor"] for row in own["activities"]}, {run.current})
        first = as_user(run.starter, workflow_runtime.get_workflow_instance, run.instance)["data"]
        self.assertEqual(len(first["activities"]), 200)
        second = as_user(run.starter, workflow_runtime.get_workflow_instance, run.instance,
                         history_cursor=first["history_next_cursor"])["data"]
        self.assertTrue(second["activities"])
        self.assertFalse({row["name"] for row in first["activities"]} &
                         {row["name"] for row in second["activities"]})


    def test_cartable_views_and_bound_filters_execute_against_native_schema(self):
        run = self.build()
        for view in ("all", "active", "archive", "mine", "others", "done", "drafts", "referrals", "overdue"):
            for method in (workflow_runtime.list_my_workflow_tasks, workflow_runtime.list_my_workflow_instances):
                page = as_user(run.starter, method, company=self.office, paged=1, keyset=1,
                    view=view, query="request", filters={"priority": "Normal", "status": "Running",
                    "date_from": "2020-01-01", "due_to": "2099-12-31"})["data"]
                self.assertIsInstance(page["items"], list)
                self.assertGreaterEqual(page["total"], 0)


    def test_cancelled_task_with_existing_history_permission_is_read_only(self):
        run = self.build()
        self.approve(run)
        frappe.db.set_value(TASK, run.approval, "status", "Cancelled")
        detail = as_user(run.current, workflow_runtime.get_workflow_task, run.approval)["data"]
        self.assertEqual(detail["status"], "Cancelled")
        self.assertFalse(detail["can_act"])
        with self.assertRaises(frappe.ValidationError):
            as_user(run.current, workflow_runtime.save_workflow_task_draft, run.approval, {})
