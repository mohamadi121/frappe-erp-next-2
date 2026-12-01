"""F-6: the request's confidentiality level applied to the free-comment thread.

FULL (owner, privileged manager, current assignee) reads every comment and may add one.
MASKED (a previous assignee who acted) reads only their own comments and may not add a
new one; a Claim alone is not participation (NONE). NONE and another office are denied
with the existing permission error. Runs on an installed site only (CI).
"""

from uuid import uuid4

import frappe

from asoud_erp.api.v1 import workflow_request
from asoud_erp.integration_tests.fixtures import (
    ACCOUNTANT_USER,
    APPROVER_USER,
    EMPLOYEE_USER,
    APITestCase,
)
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.request_helpers import act, create
from asoud_erp.integration_tests.tenancy import HR_MANAGER_USER, SECOND_COMPANY, setup_tenancy


class CommentVisibilityCase(APITestCase):
    """A request in office A with an Open approval task for APPROVER_USER."""

    def setUp(self):
        super().setUp()
        self.scope = setup_tenancy()
        self.company = self.scope["first"]
        self.definition, _stages = make_definition(self.company, approvals=1)
        self.detail = create(self.company, definition=self.definition)
        self.request = self.detail["name"]
        self.instance = self.detail["workflow_instance"]

    def _hr_manager_of(self, company):
        email = "f6-hr-" + uuid4().hex[:10] + "@example.test"
        frappe.get_doc({"doctype": "User", "email": email, "first_name": "مدیر منابع انسانی",
                        "send_welcome_email": 0, "user_type": "System User",
                        "roles": [{"role": "HR Manager"}]}).insert(ignore_permissions=True)
        if not frappe.db.exists("User Permission", {"user": email, "allow": "Company",
                                                    "for_value": company, "apply_to_all_doctypes": 1}):
            frappe.get_doc({"doctype": "User Permission", "user": email, "allow": "Company",
                            "for_value": company, "apply_to_all_doctypes": 1}).insert(
                                ignore_permissions=True)
        return email

    def _company_user(self, prefix):
        """A user with company access to office A (an active Employee), so the denial is
        decided by the participant policy, not the company gate."""
        email = prefix + uuid4().hex[:8] + "@example.test"
        frappe.get_doc({"doctype": "User", "email": email, "first_name": "کارمند",
                        "send_welcome_email": 0, "user_type": "System User",
                        "roles": [{"role": "Employee"}]}).insert(ignore_permissions=True)
        frappe.get_doc({"doctype": "Employee", "first_name": "کارمند", "gender": "Male",
                        "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                        "company": self.company, "status": "Active", "user_id": email,
                        "create_user_permission": 0}).insert(ignore_permissions=True)
        return email

    def _task(self, assignee, status, action=None):
        return frappe.get_doc({"doctype": "ASOUD Workflow Task", "workflow_instance": self.instance,
                               "workflow_stage": frappe.db.get_value(
                                   "ASOUD Workflow Stage",
                                   {"workflow_definition": self.definition, "stage_type": "Approval"},
                                   "name"),
                               "task_title": "آزمون", "assigned_to": assignee, "status": status,
                               "action": action, "assigned_on": "2026-01-01 00:00:00"}
                              ).insert(ignore_permissions=True).name

    def _activity(self, actor, action, comment=""):
        frappe.get_doc({"doctype": "ASOUD Workflow Activity", "workflow_instance": self.instance,
                        "actor": actor, "action": action, "comment": comment,
                        "created_on": "2026-01-01 00:00:00"}).insert(ignore_permissions=True)

    def _comment_count(self):
        return frappe.db.count("Comment", {"comment_type": "Comment",
                                           "reference_doctype": "ASOUD Workflow Request",
                                           "reference_name": self.request})

    def _as(self, user, function, *args, **kwargs):
        frappe.set_user(user)
        try:
            return function(*args, **kwargs)
        finally:
            frappe.set_user("Administrator")


class TestFullReadsAndAdds(CommentVisibilityCase):
    def test_owner_reads_every_comment_and_adds(self):
        self._as(EMPLOYEE_USER, workflow_request.add_request_comment, self.request, "نظر درخواست‌کننده")
        self._as(APPROVER_USER, workflow_request.add_request_comment, self.request, "نظر تأییدکننده")
        listed = self._as(EMPLOYEE_USER, workflow_request.list_request_comments, self.request)
        self.assertEqual([row["content"] for row in listed["data"]],
                         ["نظر درخواست‌کننده", "نظر تأییدکننده"])
        self.assertEqual(listed["meta"]["total"], 2)
        self.assertEqual(self._as(EMPLOYEE_USER, workflow_request.get_request, self.request)["data"]["comment_count"], 2)

    def test_hr_manager_with_an_independent_role_reads_and_adds(self):
        # FULL via a valid role (HR Manager of the office), not via participation.
        self._as(EMPLOYEE_USER, workflow_request.add_request_comment, self.request, "نظر درخواست‌کننده")
        self._as(HR_MANAGER_USER, workflow_request.add_request_comment, self.request, "نظر مدیر")
        listed = self._as(HR_MANAGER_USER, workflow_request.list_request_comments, self.request)
        self.assertEqual([row["content"] for row in listed["data"]],
                         ["نظر درخواست‌کننده", "نظر مدیر"])
        self.assertEqual(listed["meta"]["total"], 2)


class TestMaskedSeesOwnOnlyAndCannotAdd(CommentVisibilityCase):
    def test_masked_previous_assignee_reads_own_comment_and_cannot_add(self):
        # While the approval task is Open, APPROVER_USER is a current assignee (FULL) and
        # may comment; after acting they are MASKED.
        self._as(EMPLOYEE_USER, workflow_request.add_request_comment, self.request, "نظر درخواست‌کننده")
        self._as(APPROVER_USER, workflow_request.add_request_comment, self.request, "نظر من")
        act(self.instance, "Approve")  # APPROVER_USER acts; their task is Completed -> MASKED
        listed = self._as(APPROVER_USER, workflow_request.list_request_comments, self.request)
        self.assertEqual([row["content"] for row in listed["data"]], ["نظر من"])
        self.assertEqual([row["is_mine"] for row in listed["data"]], [True])
        self.assertEqual(listed["meta"]["total"], 1)
        self.assertEqual(self._as(APPROVER_USER, workflow_request.get_request, self.request)["data"]["comment_count"], 1)
        # A previous participant may not add a new comment.
        before = frappe.db.count("ASOUD Security Audit", {"action": "request.comment_add_denied"})
        with self.assertRaises(frappe.PermissionError):
            self._as(APPROVER_USER, workflow_request.add_request_comment, self.request, "نظر تازه")
        self.assertEqual(self._comment_count(), 2)  # nothing was created
        rows = frappe.get_all("ASOUD Security Audit", filters={"action": "request.comment_add_denied"},
                              fields=["result", "target", "company"])
        self.assertEqual(len(rows), before + 1)
        self.assertEqual((rows[-1].result, rows[-1].target, rows[-1].company),
                         ("denied", self.request, self.company))
        # The owner still sees the whole thread.
        listed = self._as(EMPLOYEE_USER, workflow_request.list_request_comments, self.request)
        self.assertEqual([row["content"] for row in listed["data"]],
                         ["نظر درخواست‌کننده", "نظر من"])

    def test_masked_viewer_does_not_read_the_rejection_reason(self):
        detail = create(self.company, definition=self.definition)
        instance = detail["workflow_instance"]
        act(instance, "Reject", comment="بودجه کافی نیست")  # APPROVER_USER acts -> MASKED
        masked = self._as(APPROVER_USER, workflow_request.get_request, detail["name"])["data"]
        # The actor who recorded the rejection still reads their own reason.
        self.assertEqual(masked["rejection_reason"], "بودجه کافی نیست")
        full = self._as(EMPLOYEE_USER, workflow_request.get_request, detail["name"])["data"]
        self.assertEqual(full["rejection_reason"], "بودجه کافی نیست")

    def test_masked_viewer_does_not_read_another_actors_rejection_reason(self):
        act(self.instance, "Reject", comment="بودجه کافی نیست")  # APPROVER_USER rejects
        other = self._company_user("f6-other-")
        self._task(other, "Completed", "Approve")  # a previous participant (MASKED), not the rejecter
        masked = self._as(other, workflow_request.get_request, self.request)["data"]
        self.assertEqual(masked["rejection_reason"], "")


class TestClaimIsNotParticipation(CommentVisibilityCase):
    def test_a_user_who_only_claimed_is_none_for_comments(self):
        holder = self._company_user("f6-claim-")
        # A shared-claim task that was Cancelled (lost the claim) and never acted on.
        self._task(holder, "Cancelled", "Claimed Elsewhere")
        self._activity(holder, "Claim")
        with self.assertRaises(frappe.PermissionError):
            self._as(holder, workflow_request.list_request_comments, self.request)
        with self.assertRaises(frappe.PermissionError):
            self._as(holder, workflow_request.add_request_comment, self.request, "نظر")
        self.assertEqual(self._comment_count(), 0)


class TestNoneAndOtherOfficeDenied(CommentVisibilityCase):
    def test_a_non_participant_is_denied(self):
        with self.assertRaises(frappe.PermissionError):
            self._as(ACCOUNTANT_USER, workflow_request.list_request_comments, self.request)
        with self.assertRaises(frappe.PermissionError):
            self._as(ACCOUNTANT_USER, workflow_request.add_request_comment, self.request, "نظر")
        self.assertEqual(self._comment_count(), 0)

    def test_another_office_is_denied_even_with_a_manager_role(self):
        hr_b = self._hr_manager_of(SECOND_COMPANY)
        with self.assertRaises(frappe.PermissionError):
            self._as(hr_b, workflow_request.list_request_comments, self.request)
        with self.assertRaises(frappe.PermissionError):
            self._as(hr_b, workflow_request.add_request_comment, self.request, "نظر")
        self.assertEqual(self._comment_count(), 0)
