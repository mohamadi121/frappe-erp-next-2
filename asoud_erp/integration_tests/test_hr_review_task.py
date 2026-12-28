"""HR review follow-up task for Needs Review overtime / attendance-correction (B-05).

Runs only in CI (needs a bench site). Submits a form through the real ``forms`` API so the
approval hook dispatches the executor, and the HR review task, permissions and retry path are
exercised end to end.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from asoud_erp.api.v1 import forms, request_followup, workflow_request, workflow_runtime
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.request_helpers import open_task
from asoud_erp.services import hr_review_task as review
from asoud_erp.services import open_tasks, request_followup_runtime
from asoud_erp.services.request_native_documents import dispatch


def _user(email, roles):
    return frappe.get_doc({"doctype": "User", "email": email, "first_name": "HR",
                           "send_welcome_email": 0, "user_type": "System User",
                           "roles": [{"role": role} for role in roles]}).insert().name


def _employee(user, company):
    return frappe.get_doc({"doctype": "Employee", "first_name": "کارمند", "company": company,
                           "user_id": user, "status": "Active", "gender": "Male",
                           "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                           "create_user_permission": 0}).insert().name


class Base(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        self.addCleanup(frappe.set_user, "Administrator")
        self.addCleanup(frappe.db.rollback)
        self.token = frappe.generate_hash(length=8)
        self.company = frappe.get_doc({"doctype": "Company", "company_name": f"HR {self.token}",
                                       "abbr": self.token, "country": "United States",
                                       "default_currency": "USD", "chart_of_accounts": "Standard"}).insert().name
        self.approver = _user(f"appr-{self.token}@example.com", ["Employee"])
        self.approver_employee = _employee(self.approver, self.company)
        self.user = _user(f"hr-{self.token}@example.com", ["Employee"])
        self.employee = frappe.get_doc({"doctype": "Employee", "first_name": "کارمند", "company": self.company,
                                        "user_id": self.user, "status": "Active", "gender": "Male",
                                        "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                                        "create_user_permission": 0, "reports_to": self.approver_employee}).insert().name
        self.definition, _ = make_definition(self.company, token="hr" + self.token)

    def submit(self, kind, fields, values):
        """Publish a form with execution ``kind``, submit and approve it; returns the request detail."""
        schema = {"kind": "Request", "title": "HR", "workflow": self.definition,
                  "execution": {"kind": kind}, "sections": [
                      {"id": "main", "title": "اصلی", "fields": fields}]}
        saved = save_legacy_form(self.company, schema, client_id=frappe.generate_hash(length=24))["data"]
        revision = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]["active_revision"]
        frappe.set_user(self.user)
        entry = forms.submit_form(saved["name"], revision, "درخواست HR", values,
                                  frappe.generate_hash(length=24))["data"]
        frappe.set_user("Administrator")
        request = workflow_request.get_request(entry["reference_name"])["data"]
        task = open_task(request["workflow_instance"])
        frappe.set_user(task.assigned_to)
        workflow_runtime.complete_workflow_task(task.name, "Approve")
        frappe.set_user("Administrator")
        return workflow_request.get_request(request["name"])["data"]

    def overtime_fields(self):
        return [
            {"key": "day", "label": "تاریخ", "type": "Date", "required": True, "execution_key": "work_date"},
            {"key": "from", "label": "شروع", "type": "Time", "required": True, "execution_key": "start_time"},
            {"key": "to", "label": "پایان", "type": "Time", "required": True, "next_day_allowed": True,
             "execution_key": "end_time"},
            {"key": "job", "label": "شرح", "type": "LongText", "required": True, "execution_key": "purpose"}]

    def attendance_fields(self):
        return [
            {"key": "day", "label": "تاریخ", "type": "Date", "required": True, "execution_key": "date"},
            {"key": "kind", "label": "نوع", "type": "Select", "required": True, "execution_key": "kind",
             "options": [{"id": "other", "label": "سایر"}, {"id": "missing_entry", "label": "ورود"}]},
            {"key": "in", "label": "ورود", "type": "Time", "execution_key": "in_time"}]

    def hr_tasks(self, instance):
        return [row.name for row in frappe.get_all("ASOUD Workflow Task",
                                                   filters={"workflow_instance": instance},
                                                   fields=["name", "draft_json"], limit_page_length=0)
                if review.hr_review_of(row.draft_json)]

    def add_hr(self, company=None):
        """An HR Manager who is an active employee of ``company`` (so company_access passes)."""
        company = company or self.company
        user = _user(f"hrm-{self.token}-{frappe.generate_hash(length=4)}@example.com", ["HR Manager"])
        _employee(user, company)
        return user


class TestHrReviewTask(Base):
    def test_overtime_needs_review_creates_one_task_for_the_officer(self):
        hr = self.add_hr()
        request = self.submit("overtime", self.overtime_fields(),
                              {"day": nowdate(), "from": "23:00", "to": "02:00",
                               "to__next_day": True, "job": "استقرار"})
        self.assertEqual(request["native"]["status"], "Needs Review")
        tasks = self.hr_tasks(request["workflow_instance"])
        self.assertEqual(len(tasks), 1)
        row = frappe.db.get_value("ASOUD Workflow Task", tasks[0],
                                  ["assigned_to", "status", "task_title"], as_dict=True)
        self.assertEqual((row.assigned_to, row.status), (hr, "Open"))
        self.assertTrue(row.task_title.startswith("بررسی منابع انسانی"))
        # The request is not Created and the execution lane still says needs_review.
        self.assertEqual(request["execution"]["state"], "needs_review")
        # No financial / attendance record was created.
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee}), 0)
        self.assertEqual(frappe.db.count("Additional Salary", {"employee": self.employee}), 0)

    def test_dispatch_twice_creates_one_task(self):
        self.add_hr()
        request = self.submit("overtime", self.overtime_fields(),
                              {"day": nowdate(), "from": "23:00", "to": "02:00",
                               "to__next_day": True, "job": "استقرار"})
        # The approval hook already dispatched once; a second dispatch is a no-op.
        dispatch(frappe.get_doc("ASOUD Workflow Request", request["name"]))
        self.assertEqual(len(self.hr_tasks(request["workflow_instance"])), 1)

    def test_no_officer_keeps_needs_review_and_retry_creates_the_task(self):
        request = self.submit("overtime", self.overtime_fields(),
                              {"day": nowdate(), "from": "23:00", "to": "02:00",
                               "to__next_day": True, "job": "استقرار"})
        self.assertEqual(request["native"]["status"], "Needs Review")
        self.assertEqual(self.hr_tasks(request["workflow_instance"]), [])
        self.assertIn(review.NO_OFFICER, request["native"]["error"])
        # No officer yet: the retry is an idempotent no-op (still no task, note kept).
        again = workflow_request.create_native_document(request["name"])["data"]
        self.assertEqual(again["native"]["status"], "Needs Review")
        self.assertEqual(self.hr_tasks(request["workflow_instance"]), [])
        self.assertIn(review.NO_OFFICER, again["native"]["error"])
        # An officer is configured; the retry creates the task and drops the no-officer note.
        hr = self.add_hr()
        retried = workflow_request.create_native_document(request["name"])["data"]
        self.assertEqual(retried["native"]["status"], "Needs Review")
        tasks = self.hr_tasks(request["workflow_instance"])
        self.assertEqual(len(tasks), 1)
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", tasks[0], "assigned_to"), hr)
        self.assertNotIn(review.NO_OFFICER, retried["native"]["error"])

    def test_attendance_correction_other_creates_a_task(self):
        self.add_hr()
        request = self.submit("attendance_correction", self.attendance_fields(),
                              {"day": nowdate(), "kind": "other"})
        self.assertEqual(request["native"]["status"], "Needs Review")
        self.assertEqual(len(self.hr_tasks(request["workflow_instance"])), 1)
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee}), 0)

    def test_missing_entry_still_auto_creates_checkin_and_no_task(self):
        self.add_hr()
        request = self.submit("attendance_correction", self.attendance_fields(),
                              {"day": nowdate(), "kind": "missing_entry", "in": "08:05"})
        self.assertEqual(request["native"]["status"], "Created")
        self.assertEqual(self.hr_tasks(request["workflow_instance"]), [])
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee}), 1)

    def test_non_hr_cannot_record_and_hr_records_the_outcome(self):
        hr = self.add_hr()
        request = self.submit("overtime", self.overtime_fields(),
                              {"day": nowdate(), "from": "23:00", "to": "02:00",
                               "to__next_day": True, "job": "استقرار"})
        task = self.hr_tasks(request["workflow_instance"])[0]
        # Create the other-company HR fixture as Administrator (the session is switched to the
        # actor only for the call under test); a User insert as a non-privileged user fails.
        other_company = frappe.get_all("Company", filters={"name": ["!=", self.company]},
                                       pluck="name", limit=1)
        if not other_company:
            other_company = [frappe.get_doc({"doctype": "Company", "company_name": f"HR other {self.token}",
                                             "abbr": "hro" + self.token, "country": "United States",
                                             "default_currency": "USD",
                                             "chart_of_accounts": "Standard"}).insert().name]
        other = self.add_hr(company=other_company[0])
        # A non-HR user (the requester) is refused by the role gate.
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            request_followup.record_hr_review(task, "completed", "ثبت شد")
        # An HR Manager of another company is refused by the company scope.
        frappe.set_user(other)
        with self.assertRaises(frappe.PermissionError):
            request_followup.record_hr_review(task, "completed", "ثبت شد")
        # Before the result: the task is counted, the request shows a pending review.
        frappe.set_user("Administrator")
        counted = open_tasks.count(hr)
        self.assertGreaterEqual(counted, 1)
        self.assertEqual(request_followup_runtime.hr_review_state(
            frappe.get_doc("ASOUD Workflow Request", request["name"])), "pending")
        # The completed approval instance retains its dedicated HR follow-up in
        # the officer's cartable, with the marker needed for the HR review action.
        frappe.set_user(hr)
        listed = workflow_runtime.list_my_workflow_tasks(company=self.company)['data']
        pending = {row['name']: row for row in listed}[task]
        self.assertEqual(pending['followup'], 'hr_review')
        self.assertTrue(pending['can_act'])
        # The officer records the outcome.
        result = request_followup.record_hr_review(task, "completed", "اضافه‌کار ثبت شد")["data"]
        self.assertEqual((result["task"], result["status"], result["request"]),
                         (task, "Completed", request["name"]))
        row = frappe.db.get_value("ASOUD Workflow Task", task, ["status", "comment"], as_dict=True)
        self.assertEqual((row.status, row.comment), ("Completed", "اضافه‌کار ثبت شد"))
        # An activity row with the result text exists on the instance.
        activities = frappe.get_all("ASOUD Workflow Activity",
                                    filters={"workflow_instance": request["workflow_instance"],
                                             "workflow_task": task},
                                    fields=["action", "comment"], limit_page_length=0)
        self.assertTrue(any(a.comment == "اضافه‌کار ثبت شد" for a in activities))
        # The request stays Needs Review (the approval is not an operational result).
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Request", request["name"], "native_status"),
                         "Needs Review")
        # Reviewed, but not an operational result: no Created status, and the closed task
        # is no longer counted as needing the officer's action.
        self.assertEqual(request_followup_runtime.hr_review_state(
            frappe.get_doc("ASOUD Workflow Request", request["name"])), "reviewed")
        self.assertEqual(open_tasks.count(hr), counted - 1)

    def test_empty_reason_is_refused_and_closed_task_is_terminal(self):
        hr = self.add_hr()
        request = self.submit("overtime", self.overtime_fields(),
                              {"day": nowdate(), "from": "23:00", "to": "02:00",
                               "to__next_day": True, "job": "استقرار"})
        task = self.hr_tasks(request["workflow_instance"])[0]
        frappe.set_user(hr)
        with self.assertRaisesRegex(frappe.ValidationError, "نتیجهٔ بررسی را بنویسید."):
            request_followup.record_hr_review(task, "completed", "   ")
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", task, "status"), "Open")
        request_followup.record_hr_review(task, "rejected", "نیاز به بررسی بیشتر")
        with self.assertRaisesRegex(frappe.ValidationError, "قبلاً ثبت شده"):
            request_followup.record_hr_review(task, "completed", "دوباره")
        with self.assertRaisesRegex(frappe.ValidationError, "نتیجهٔ بررسی معتبر نیست."):
            request_followup.record_hr_review(task, "maybe", "متن")
