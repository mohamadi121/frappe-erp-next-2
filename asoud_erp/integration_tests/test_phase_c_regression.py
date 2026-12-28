"""Phase C: essential regression coverage for the request decision lifecycle.

These tests close the three gaps the coverage matrix (``c6-be-regression-matrix.md``)
found in the existing suite, all of which need a real site (state, history row, Persian
error text, no second document):

* the final-result recording failure must show the Persian fallback when the underlying
  executor error is not already Persian (``request_native_documents.dispatch``);
* a failed native document must be created exactly once on retry and never twice, driven
  through the dispatcher the completion hook and the retry endpoint both use;
* an invalid task action and an action not allowed for the stage must be refused with the
  exact Persian message, not a raw English error.

These run on an installed bench; they are not run locally.
"""

from unittest.mock import patch

import frappe

from asoud_erp.api.v1 import forms, workflow_request, workflow_runtime
from asoud_erp.integration_tests.fixtures import (
    APPROVER_USER,
    EMPLOYEE_USER,
    APITestCase,
    warehouse,
)
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.request_helpers import create, open_task
from asoud_erp.integration_tests.request_template_support import TemplateTestCase
from asoud_erp.services import request_native_documents as native
from asoud_erp.services.form_execution import EXECUTORS

PERSIAN_FALLBACK = "ایجاد سند انجام نشد؛ تنظیمات و اطلاعات فرم را بررسی کنید."


def _material_requests(request_name: str) -> list:
    return frappe.get_all("Material Request", filters={"asoud_request": request_name}, pluck="name")


class _NonPersianFailingExecutor:
    """A form executor whose final write fails with a non-Persian error."""

    KIND = "phase_c_regression"
    LABEL = "اجرای آزمایشی"
    PARAMETERS = {"amount": {"label": "مبلغ", "types": ["Money"], "required": True}}

    def build(self, params, ctx):
        return {"doctype": "ToDo", "description": str(params.get("amount"))}

    def apply(self, request, params):
        # A raw, non-Persian failure: dispatch must replace it with the Persian fallback.
        raise KeyError("payroll.base_salary")


class TestFinalResultFailureMessage(APITestCase):
    def _submit(self):
        definition, _stages = make_definition(self.company, approvals=1, fields=[
            {"key": "amount", "label": "مبلغ", "type": "Currency", "required": True}])
        schema = {"kind": "Request", "title": "درخواست ثبت نتیجه", "workflow": definition,
                  "execution": {"kind": "phase_c_regression"}, "sections": [{
                      "id": "main", "title": "اصلی", "fields": [
                          {"key": "asked", "label": "مبلغ", "type": "Money",
                           "workflow_key": "amount", "execution_key": "amount"}]}]}
        saved = save_legacy_form(self.company, schema, client_id=frappe.generate_hash(length=24))["data"]
        published = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(saved["name"], published["active_revision"], "ثبت نتیجه آزمون",
                                  {"asked": 125}, frappe.generate_hash(length=24))["data"]
        return workflow_request.get_request(entry["reference_name"])["data"]

    def _decide(self, request):
        task = open_task(request["workflow_instance"])
        frappe.set_user(task.assigned_to)
        try:
            workflow_runtime.complete_workflow_task(task.name, "Approve")
        finally:
            frappe.set_user("Administrator")

    def test_native_failure_with_a_non_persian_error_shows_the_persian_fallback(self):
        with patch.dict(EXECUTORS, {"phase_c_regression": _NonPersianFailingExecutor()}, clear=True):
            request = self._submit()
            self._decide(request)
        # The approval is kept even though the final result recording failed.
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", request["workflow_instance"], "status"),
                         "Completed")
        row = frappe.db.get_value("ASOUD Workflow Request", request["name"],
                                  ["native_status", "native_error", "native_name"], as_dict=True)
        self.assertEqual(row.native_status, "Failed")
        # The raw KeyError is not shown; the Persian fallback is, and no document was created.
        self.assertEqual(row.native_error, PERSIAN_FALLBACK)
        self.assertNotIn("payroll.base_salary", row.native_error)
        self.assertNotIn("KeyError", row.native_error)
        self.assertFalse(row.native_name)


class TestDuplicateRecordingOnRetry(TemplateTestCase):
    def test_failed_native_document_is_created_once_on_retry_and_never_twice(self):
        # No default warehouse: the purchase request's native document cannot be created.
        frappe.db.set_single_value("Stock Settings", "default_warehouse", None)
        name = self.create("purchase", self.purchase_values())["name"]
        self.decide(name)
        row = self.row(name)
        self.assertEqual((row.status_key, row.native_status), ("approved", "Failed"))
        self.assertFalse(_material_requests(name))
        # Fix the cause and drive the dispatcher directly (the same path the completion
        # hook and the retry endpoint use).
        frappe.db.set_single_value("Stock Settings", "default_warehouse", warehouse())
        native.dispatch(frappe.get_doc("ASOUD Workflow Request", name))
        self.assertEqual(self.row(name).native_status, "Created")
        self.assertEqual(len(_material_requests(name)), 1)
        # A second dispatch (as the completion hook would do if it fired again) must not
        # create a second document.
        native.dispatch(frappe.get_doc("ASOUD Workflow Request", name))
        self.assertEqual(len(_material_requests(name)), 1)
        self.assertEqual(self.row(name).native_status, "Created")
        # Even with the result forgotten, the asoud_request lookup finds the document.
        frappe.db.set_value("ASOUD Workflow Request", name, "native_status", "")
        native.dispatch(frappe.get_doc("ASOUD Workflow Request", name))
        self.assertEqual(len(_material_requests(name)), 1)
        self.assertEqual(self.row(name).native_status, "Created")


class TestDecisionActionMessages(APITestCase):
    def setUp(self):
        super().setUp()
        self.definition, _stages = make_definition(self.company, approvals=1)
        self.request = create(self.company, definition=self.definition, values={"reason": "دلیل"})
        self.instance = self.request["workflow_instance"]
        self.task = open_task(self.instance, APPROVER_USER).name

    def test_an_invalid_task_action_is_refused_with_the_persian_message(self):
        frappe.set_user(APPROVER_USER)
        try:
            with self.assertRaisesRegex(frappe.ValidationError, "عمل وظیفهٔ گردش‌کار نامعتبر است"):
                workflow_runtime.complete_workflow_task(self.task, "Bogus")
        finally:
            frappe.set_user("Administrator")
        # Nothing was applied: the task is still open and the instance still running.
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", self.task, "status"), "Open")
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", self.instance, "status"), "Running")

    def test_an_action_not_allowed_for_the_stage_is_refused_with_the_persian_message(self):
        frappe.set_user(APPROVER_USER)
        try:
            with self.assertRaisesRegex(frappe.ValidationError, "این عمل برای این مرحلهٔ گردش‌کار مجاز نیست"):
                workflow_runtime.complete_workflow_task(self.task, "Complete")
        finally:
            frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", self.task, "status"), "Open")
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", self.instance, "status"), "Running")
