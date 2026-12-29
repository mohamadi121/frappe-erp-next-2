"""Directives lifecycle and tenant isolation integration tests."""

import base64
import uuid
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_to_date, get_datetime, get_fullname, now_datetime, nowdate

from asoud_erp.api.v1 import directives, sync, workflow_runtime
from asoud_erp.integration_tests.fixtures import (
    APPROVER_USER,
    EMPLOYEE_USER,
    APITestCase,
    _employee,
    _user,
)
from asoud_erp.integration_tests.tenancy import ACCOUNTS_B_USER, setup_tenancy
from asoud_erp.services.directive_access import COMMUNICATION

EXECUTOR2_USER = "asoud.directive-exec2@example.com"
UNRELATED_USER = "asoud.directive-unrelated@example.com"
DIRECTIVE_SUBJECT = "دستور پیگیری تجهیزات"
PROGRESS_BODY = "پیشرفت کار تا این لحظه گزارش شد."
FINAL_BODY = "کار انجام شد و گزارش نهایی ثبت گردید."


class TestDirectivesLifecycle(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

        frappe.set_user("Administrator")
        _user(EXECUTOR2_USER, ["Employee"])
        _user(UNRELATED_USER, ["Employee"])

        approver_emp = frappe.db.get_value("Employee", {"user_id": APPROVER_USER}, "name")
        _employee(EXECUTOR2_USER, "Executor Two", reports_to=approver_emp)
        _employee(UNRELATED_USER, "Unrelated Person", reports_to=None)
        frappe.db.commit()

    def test_attachment_keeps_office_boundary_for_administrator_with_two_offices(self):
        image = b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="
        unique = uuid.uuid4().hex
        content = base64.b64encode(base64.b64decode(image) + unique.encode()).decode()
        frappe.set_user("Administrator")
        frappe.defaults.set_user_default("company", self.company, user="Administrator")
        draft = directives.save_draft(self.company, {
            "subject": "E2E office attachment", "body": "Synthetic office-scoped content",
            "executor_ids": [EMPLOYEE_USER], "primary_id": EMPLOYEE_USER,
        }, _key("office-draft"))["data"]
        row = directives.upload_attachment(
            self.company, draft["id"], f"E2E-{unique}.png", content, _key("office-upload"),
        )["data"]
        file = frappe.get_doc("File", row["id"])
        self.assertTrue(file.is_downloadable())
        frappe.defaults.set_user_default("company", self.second, user="Administrator")
        self.assertFalse(file.has_permission("read"))
        self.assertFalse(file.is_downloadable())
        with self.assertRaises(frappe.PermissionError):
            directives.download_attachment(self.company, file.name)

    def test_full_directive_lifecycle_and_transfer(self):
        # 1. Approver creates a draft directive with Employee as initial executor
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(
            company=self.company,
            payload={
                "subject": "دستور انجام بررسی دوره‌ای تجهیزات",
                "body": "لطفاً بررسی جامع انجام و گزارش ثبت شود.",
                "priority": "Urgent",
                "due_date": str(add_days(nowdate(), 7)),
                "allow_transfer": True,
                "executor_ids": [EMPLOYEE_USER],
                "primary_id": EMPLOYEE_USER,
            },
            request_key="req-draft-" + "1" * 20,
        )["data"]
        directive_id = draft["id"]
        self.assertIsNotNone(directive_id)

        # 2. Before issue, executor cannot see or read draft
        frappe.set_user(EMPLOYEE_USER)
        emp_list = [d["id"] for d in directives.list_directives(company=self.company)["data"]["items"]]
        self.assertNotIn(directive_id, emp_list)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(company=self.company, directive=directive_id)

        # 3. Approver issues the directive
        frappe.set_user(APPROVER_USER)
        issued = directives.issue(company=self.company, directive=directive_id, version=draft["version"], request_key="req-issue-" + "2" * 20)["data"]
        self.assertEqual(issued["id"], directive_id)

        # 4. Employee sees directive with Pending state (all executors Pending reads as "Issued")
        frappe.set_user(EMPLOYEE_USER)
        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "Issued")
        self.assertIn("report", view["allowed_actions"])
        self.assertIn("transfer", view["allowed_actions"])

        # 5. Employee transfers responsibility to Executor 2
        directives.transfer(
            company=self.company,
            directive=directive_id,
            recipient_id=EXECUTOR2_USER,
            reason="ارجاع به همکار به دلیل مأموریت کاری",
            request_key="req-transfer-" + "3" * 20,
        )

        # 6. Verify transfer: Employee no longer has report action, Executor 2 now has report action
        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertNotIn("report", view["allowed_actions"])

        frappe.set_user(EXECUTOR2_USER)
        exec2_view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertIn("report", exec2_view["allowed_actions"])

        # 7. Executor 2 submits report
        directives.report(
            company=self.company,
            directive=directive_id,
            payload={"body": "بررسی انجام شد؛ گزارش اولیه ارسال گردید.", "done_date": str(nowdate())},
            request_key="req-report-" + "4" * 20,
        )

        # 8. Approver reviews and requests changes (returns report)
        frappe.set_user(APPROVER_USER)
        rep_items = directives.reports(company=self.company, directive=directive_id)["data"]["items"]
        self.assertTrue(len(rep_items) >= 1)
        report_task_id = rep_items[0]["id"]

        directives.review(
            company=self.company,
            directive=directive_id,
            report_id=report_task_id,
            approve=False,
            reason="لطفاً شرح تکمیلی موارد بررسی‌شده اضافه شود.",
            request_key="req-review-return-" + "5" * 20,
        )

        # 9. Executor 2 sees Returned state and resubmits
        frappe.set_user(EXECUTOR2_USER)
        exec2_view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertIn("report", exec2_view["allowed_actions"])

        directives.report(
            company=self.company,
            directive=directive_id,
            payload={"body": "شرح تکمیلی و رفع ایرادات با موفقیت اضافه شد.", "done_date": str(nowdate())},
            request_key="req-report-revised-" + "6" * 20,
        )

        # 10. Approver reviews and approves
        frappe.set_user(APPROVER_USER)
        rep_items = directives.reports(company=self.company, directive=directive_id)["data"]["items"]
        latest_report_task_id = [r["id"] for r in rep_items if r["allowed_actions"]][0]

        directives.review(
            company=self.company,
            directive=directive_id,
            report_id=latest_report_task_id,
            approve=True,
            reason="تأیید شد.",
            request_key="req-review-approve-" + "7" * 20,
        )

        # 11. Approver closes the directive
        appr_view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertIn("close", appr_view["allowed_actions"])

        directives.close(
            company=self.company,
            directive=directive_id,
            request_key="req-close-" + "8" * 20,
        )

        # 12. Verify final closed state
        closed_view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(closed_view["status"], "Closed")
        self.assertIn('archive', closed_view['allowed_actions'])
        with self.assertRaises(frappe.ValidationError):
            directives.archive_directive(self.company, directive_id, closed_view['version'] + 1, _key('stale-archive'))
        key = _key('archive')
        directives.archive_directive(self.company, directive_id, closed_view['version'], key)
        directives.archive_directive(self.company, directive_id, closed_view['version'], key)
        archived = directives.get_directive(self.company, directive_id)['data']
        self.assertEqual(archived['status'], 'Archived')
        self.assertTrue(archived['archived'])

    def test_directive_access_control_and_tenant_isolation(self):
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(
            company=self.company,
            payload={
                "subject": "دستور محرمانه واحد",
                "body": "شرح محرمانه",
                "priority": "Medium",
                "due_date": str(add_days(nowdate(), 3)),
                "allow_transfer": False,
                "executor_ids": [EMPLOYEE_USER],
                "primary_id": EMPLOYEE_USER,
            },
            request_key="req-draft-sec-" + "9" * 20,
        )["data"]
        directive_id = draft["id"]

        # Unrelated user in same company cannot read draft or issued directive without recipient/sender link
        frappe.set_user(UNRELATED_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(company=self.company, directive=directive_id)

        # Issue the directive
        frappe.set_user(APPROVER_USER)
        directives.issue(company=self.company, directive=directive_id, version=draft["version"], request_key="req-issue-sec-" + "a" * 20)

        # Unrelated user still cannot read issued directive
        frappe.set_user(UNRELATED_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(company=self.company, directive=directive_id)

        # User in second company cannot access
        frappe.set_user(ACCOUNTS_B_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(company=self.second, directive=directive_id)
        with self.assertRaises(frappe.PermissionError):
            directives.list_directives(company=self.second)


def _key(prefix):
    return f"hk1-{prefix}-{uuid.uuid4().hex}"


def _reminder(days):
    return f"{add_days(nowdate(), days)} 09:00:00"


class TestDirectiveStartProgressAndReminders(APITestCase):
    def test_disabled_manager_defers_review_without_losing_report(self):
        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        sender = frappe.db.get_value(COMMUNICATION, name, 'sender')
        frappe.db.set_value('User', sender, 'enabled', 0)
        try:
            frappe.set_user(EMPLOYEE_USER)
            directives.report(self.company, name, {'body': FINAL_BODY, 'done_date': nowdate()}, _key('deferred'))
            doc = frappe.get_doc(COMMUNICATION, name)
            self.assertEqual(next(row.directive_state for row in doc.recipients if row.user == EMPLOYEE_USER),
                             'Awaiting Review')
            self.assertFalse(frappe.db.exists('ASOUD Workflow Task', {
                'workflow_instance': doc.workflow_instance, 'directive_kind': 'Review', 'status': 'Open'}))
        finally:
            frappe.db.set_value('User', sender, 'enabled', 1)
        frappe.set_user(sender)
        reports = directives.reports(self.company, name)['data']['items']
        self.assertIn('approve', reports[0]['allowed_actions'])
        directives.review(self.company, name, reports[0]['id'], True, '', _key('resumed-review'))
        self.assertEqual(frappe.db.count('ASOUD Workflow Task', {
            'workflow_instance': doc.workflow_instance, 'directive_kind': 'Close', 'status': 'Open'}), 1)

    def test_recovery_list_scans_one_bounded_page_without_document_loads(self):
        from asoud_erp.services import directive_recovery
        with patch.object(directive_recovery, 'authority', return_value=True), \
                patch.object(directive_recovery.frappe, 'get_all', return_value=[]) as rows, \
                patch.object(directive_recovery.frappe, 'get_doc') as documents:
            result = directive_recovery.list_page(self.company)
        self.assertEqual(result['items'], [])
        self.assertIsNone(result['next_cursor'])
        self.assertEqual(rows.call_args.kwargs['limit_page_length'], 50)
        documents.assert_not_called()

    def test_raw_history_and_shares_cannot_bypass_directive_projection(self):
        from frappe.share import add as share_document

        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        from asoud_erp.services.directive_access import service_write

        with service_write():
            comment = frappe.get_doc(COMMUNICATION, name).add_comment('Info', 'Restricted audit detail')
        frappe.set_user('Administrator')
        version = frappe.get_doc({
            'doctype': 'Version', 'ref_doctype': COMMUNICATION, 'docname': name,
            'data': frappe.as_json({'changed': [['subject', 'Previous subject', 'Restricted audit detail']]}),
        }).insert(ignore_permissions=True)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc('Comment', comment.name).check_permission('read')
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc('Version', version.name).check_permission('read')
        with self.assertRaises(frappe.PermissionError):
            frappe.get_list('Comment', filters={'name': comment.name}, pluck='name')
        with self.assertRaises(frappe.PermissionError):
            frappe.get_list('Version', filters={'name': version.name}, pluck='name')
        frappe.set_user('Administrator')
        with self.assertRaises(frappe.PermissionError):
            share_document(COMMUNICATION, name, user=UNRELATED_USER, read=1, notify=0)
        frappe.set_user(EMPLOYEE_USER)
        self.assertTrue(directives.history(self.company, name)['data']['items'])

    def test_recipient_reads_only_the_projected_directive(self):
        name = self._issue([EMPLOYEE_USER, EXECUTOR2_USER], EXECUTOR2_USER)
        frappe.set_user(EMPLOYEE_USER)
        data = directives.get_directive(self.company, name)['data']
        self.assertEqual([row['person']['id'] for row in data['executors']], [EMPLOYEE_USER])
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(COMMUNICATION, name).check_permission('read')
        self.assertNotIn(name, frappe.get_list(COMMUNICATION, filters={'name': name}, pluck='name'))
        self.assertIn(name, [row['id'] for row in directives.list_directives(self.company)['data']['items']])
        instance = self._instance(name)
        summary = workflow_runtime.get_workflow_instance(instance)['data']
        self.assertNotIn(EXECUTOR2_USER, summary['current_assignees'])
        task = self._report_task(name, EMPLOYEE_USER)
        self.assertIn(task, [row['name'] for row in workflow_runtime.list_my_workflow_tasks(paged=1)['data']['items']])
        mixed = workflow_runtime.list_my_workflow_tasks(paged=1, view='all', cartable_counts=1)['data']['items']
        self.assertNotIn(task, [row['name'] for row in mixed])

    def test_candidate_requires_native_write_in_both_lists_and_at_issue(self):
        from asoud_erp.services.office_permission_scope import has_grant

        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(self.company, self._payload([EMPLOYEE_USER], EMPLOYEE_USER), _key('draft'))['data']
        def scoped_grant(user, company, doctype, action, *args, **kwargs):
            if user == EMPLOYEE_USER and doctype == COMMUNICATION and action == 'write':
                return False
            return has_grant(user, company, doctype, action, *args, **kwargs)
        with patch('asoud_erp.services.office_permission_scope.has_grant', side_effect=scoped_grant):
            self.assertNotIn(EMPLOYEE_USER, [p['id'] for p in directives.options(self.company)['data']['people']])
            self.assertNotIn(EMPLOYEE_USER, [p['id'] for p in directives.list_directive_people(self.company)['data']['items']])
            with self.assertRaises(frappe.PermissionError):
                directives.issue(self.company, draft['id'], _key('issue'), version=draft['version'])
        self.assertFalse(self._instance(draft['id']))

    def test_unknown_review_decision_does_not_return_or_approve_report(self):
        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        directives.report(self.company, name, {'body': FINAL_BODY, 'done_date': str(nowdate())}, _key('report'))
        frappe.set_user(APPROVER_USER)
        report = directives.reports(self.company, name)['data']['items'][0]
        with self.assertRaises(frappe.ValidationError):
            directives.review(self.company, name, report['id'], 'unknown', 'reason', _key('review'))
        self.assertEqual(directives.reports(self.company, name)['data']['items'][0]['status'], 'Awaiting Review')

    def test_staged_file_capacity_recovery_and_logical_discard(self):
        frappe.set_user(APPROVER_USER)
        frappe.defaults.set_user_default('company', self.company, user=APPROVER_USER)
        draft = directives.save_draft(self.company, self._payload([EMPLOYEE_USER], EMPLOYEE_USER), _key('draft'))['data']
        image = base64.b64encode(base64.b64decode(b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==') + uuid.uuid4().bytes).decode()
        policy = dict(directives._policy(), max_count=1)
        with patch.object(directives, '_policy', return_value=policy):
            first = directives.upload_attachment(self.company, draft['id'], 'first.png', image, _key('upload'))['data']['id']
            with self.assertRaises(frappe.ValidationError):
                directives.upload_attachment(self.company, draft['id'], 'second.png', image, _key('upload'))
            self.assertEqual([f['id'] for f in directives.get_directive(self.company, draft['id'])['data']['staged_attachments']], [first])
            key = _key('discard-file')
            directives.discard_staged_attachment(self.company, draft['id'], first, key)
            directives.discard_staged_attachment(self.company, draft['id'], first, key)
            self.assertTrue(frappe.db.exists('File', first))
            self.assertEqual(frappe.db.get_value('File', first, 'attached_to_field'), 'directive_retired')
            second = directives.upload_attachment(self.company, draft['id'], 'second.png', image, _key('upload'))['data']['id']
            self.assertNotEqual(frappe.db.get_value('File', first, 'file_url'), frappe.db.get_value('File', second, 'file_url'))
            payload = dict(self._payload([EMPLOYEE_USER], EMPLOYEE_USER), id=draft['id'], version=draft['version'], attachment_ids=[second])
            directives.save_draft(self.company, payload, _key('bind'))
            with self.assertRaises(frappe.PermissionError):
                directives.discard_staged_attachment(self.company, draft['id'], second, _key('discard-bound'))

    def test_issue_requires_the_saved_revision_before_creating_runtime(self):
        frappe.set_user(APPROVER_USER)
        payload = self._payload([EMPLOYEE_USER], EMPLOYEE_USER)
        draft = directives.save_draft(self.company, payload, _key('draft'))['data']
        updated = directives.save_draft(self.company, dict(
            payload, id=draft['id'], version=draft['version'], subject='نسخه تازه'), _key('edit'))['data']
        for version in (None, draft['version'], True, 'invalid'):
            with self.assertRaises(frappe.ValidationError):
                directives.issue(self.company, draft['id'], _key('issue'), version=version)
            self.assertFalse(frappe.db.get_value(COMMUNICATION, draft['id'], 'workflow_instance'))
            self.assertFalse(frappe.db.exists('ASOUD Workflow Definition',
                {'workflow_code': 'ASOUD-DIRECTIVE-' + draft['id']}))
        frappe.defaults.set_user_default('company', self.company, user=APPROVER_USER)
        key = _key('issue')
        directives.issue(self.company, draft['id'], key, version=updated['version'])
        instance = self._instance(draft['id'])
        count = frappe.db.count('ASOUD Workflow Task', {'workflow_instance': instance})
        directives.issue(self.company, draft['id'], key, version=updated['version'])
        self.assertEqual(frappe.db.count('ASOUD Workflow Task', {'workflow_instance': instance}), count)

    def test_notification_creation_does_not_depend_on_selected_office(self):
        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(name, EMPLOYEE_USER)
        frappe.defaults.set_user_default('company', '', user=EMPLOYEE_USER)
        frappe.db.set_value('ASOUD Workflow Task', task, 'reminder_on', add_to_date(now_datetime(), minutes=-5))
        before = self._reminder_count(EMPLOYEE_USER)
        directives.notify_reminder(frappe.get_doc('ASOUD Workflow Task', task))
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), before + 1)
        directives.notify_reminder(frappe.get_doc('ASOUD Workflow Task', task))
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), before + 1)
        from asoud_erp.services.daily_work import notification_target

        log = frappe.get_last_doc('Notification Log', filters={
            'for_user': EMPLOYEE_USER, 'document_name': self._instance(name)})
        self.assertIsNone(notification_target(log, EMPLOYEE_USER))

    def test_unsent_notice_does_not_consume_reminder(self):
        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(name, EMPLOYEE_USER)
        frappe.db.set_value('ASOUD Workflow Task', task, 'reminder_on', add_to_date(now_datetime(), minutes=-5))
        with patch.object(directives, '_notify', return_value=None):
            directives.notify_reminder(frappe.get_doc('ASOUD Workflow Task', task))
        self.assertFalse(frappe.db.get_value('ASOUD Workflow Task', task, 'reminder_sent_on'))

    def test_review_and_close_do_not_inherit_executor_deadline(self):
        name = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        task = self._report_task(name, EMPLOYEE_USER)
        self.assertTrue(frappe.db.get_value('ASOUD Workflow Task', task, 'due_on'))
        frappe.set_user(EMPLOYEE_USER)
        directives.report(self.company, name, {'body': FINAL_BODY, 'done_date': nowdate()}, _key('report'))
        frappe.set_user(APPROVER_USER)
        review_task = frappe.get_doc('ASOUD Workflow Task', {'workflow_instance': self._instance(name),
            'directive_kind': 'Review', 'status': 'Open'})
        self.assertFalse(review_task.due_on)
        directives.review(self.company, name, task, True, '', _key('review'))
        close_task = frappe.get_doc('ASOUD Workflow Task', {'workflow_instance': self._instance(name),
            'directive_kind': 'Close', 'status': 'Open'})
        self.assertFalse(close_task.due_on)
        directives.close(self.company, name, _key('close'))
        self.assertFalse(directives.get_directive(self.company, name)['data']['archived'])
        archived = directives.list_directives(self.company, view='archive')['data']['items']
        self.assertNotIn(name, [row['id'] for row in archived])
        completed = directives.list_directives(self.company, view='done', box='sent')['data']['items']
        self.assertIn(name, [row['id'] for row in completed])

    def test_upload_rejects_mismatched_content_without_creating_file(self):
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(self.company, self._payload([EMPLOYEE_USER], EMPLOYEE_USER), _key('draft'))['data']
        filters = {'attached_to_doctype': COMMUNICATION, 'attached_to_name': draft['id']}
        before = frappe.db.count('File', filters)
        with self.assertRaises(frappe.ValidationError):
            directives.upload_attachment(self.company, draft['id'], 'fake.pdf',
                base64.b64encode(b'not a PDF').decode(), _key('upload'))
        self.assertEqual(frappe.db.count('File', filters), before)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        _user(EXECUTOR2_USER, ["Employee"])
        _user(UNRELATED_USER, ["Employee"])

        approver_emp = frappe.db.get_value("Employee", {"user_id": APPROVER_USER}, "name")
        _employee(EXECUTOR2_USER, "Executor Two", reports_to=approver_emp)
        _employee(UNRELATED_USER, "Unrelated Person", reports_to=None)
        frappe.db.commit()

    def _payload(self, executors, primary, due_days=7, reminder_at=None):
        payload = {
            "subject": DIRECTIVE_SUBJECT,
            "body": "لطفاً پیشرفت کار را گزارش کنید.",
            "priority": "Medium",
            "due_date": str(add_days(nowdate(), due_days)),
            "allow_transfer": False,
            "executor_ids": executors,
            "primary_id": primary,
        }
        if reminder_at:
            payload["reminder_at"] = reminder_at
        return payload

    def _issue(self, executors, primary, reminder_at=None):
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(
            company=self.company,
            payload=self._payload(executors, primary, reminder_at=reminder_at),
            request_key=_key("draft"),
        )["data"]
        directives.issue(company=self.company, directive=draft["id"], version=draft["version"], request_key=_key("issue"))
        return draft["id"]

    def _instance(self, directive):
        return frappe.db.get_value(COMMUNICATION, directive, "workflow_instance")

    def test_candidate_pages_preserve_eligibility_and_native_scope(self):
        second = setup_tenancy()['second']
        frappe.set_user(APPROVER_USER)
        first = directives.list_directive_people(self.company, page_length=1)['data']
        self.assertEqual(len(first['items']), 1)
        seen = {first['items'][0]['id']}
        cursor = first['next_cursor']
        while cursor is not None:
            page = directives.list_directive_people(self.company, start=cursor, page_length=1)['data']
            for row in page['items']:
                self.assertNotIn(row['id'], seen)
                seen.add(row['id'])
            cursor = page['next_cursor']
        self.assertIn(EMPLOYEE_USER, seen)
        self.assertIn(EXECUTOR2_USER, seen)
        self.assertNotIn(UNRELATED_USER, seen)
        frappe.db.set_value('User', EXECUTOR2_USER, 'enabled', 0)
        rows = directives.list_directive_people(self.company, query='Executor Two')['data']['items']
        self.assertEqual(rows, [])
        with self.assertRaises(frappe.PermissionError):
            directives.list_directive_people(second)

    def test_read_receipt_is_idempotent_and_does_not_start_work(self):
        directive = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        key = _key('read')
        directives.mark_directive_read(self.company, directive, key)
        first = directives.get_directive(self.company, directive)['data']
        directives.mark_directive_read(self.company, directive, key)
        second = directives.get_directive(self.company, directive)['data']
        self.assertEqual(first['executors'][0]['read_at'], second['executors'][0]['read_at'])
        self.assertTrue(first['executors'][0]['read_at'])
        self.assertEqual(first['executors'][0]['status'], 'Pending')
        self.assertIsNotNone(self._report_task(directive, EMPLOYEE_USER))
        frappe.set_user(UNRELATED_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.mark_directive_read(self.company, directive, _key('denied-read'))

    def test_structured_progress_keeps_task_open_and_aggregate_scoped(self):
        directive = self._issue([EMPLOYEE_USER, EXECUTOR2_USER], EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        directives.report(self.company, directive, {
            'report_type': 'progress', 'body': PROGRESS_BODY, 'done_date': nowdate(),
            'percentage': 100, 'obstacles': 'dependency', 'next_steps': 'review',
        }, _key('percent'))
        view = directives.get_directive(self.company, directive)['data']
        self.assertIsNone(view['progress'])
        self.assertEqual(view['executors'][0]['progress'], 100)
        self.assertEqual(view['executors'][0]['status'], 'In Progress')
        self.assertIsNotNone(self._report_task(directive, EMPLOYEE_USER))
        frappe.set_user(APPROVER_USER)
        self.assertEqual(directives.get_directive(self.company, directive)['data']['progress'], 50)
        row = directives.reports(self.company, directive)['data']['items'][0]
        self.assertEqual((row['percentage'], row['obstacles'], row['next_steps']), (100, 'dependency', 'review'))
        with self.assertRaises(frappe.PermissionError):
            directives.close(self.company, directive, _key('premature-close'))

    def test_discard_preserves_draft_and_rejects_stale_revision(self):
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(self.company, {
            **self._payload([EMPLOYEE_USER], EMPLOYEE_USER), 'confidential': True,
        }, _key('discard-draft'))['data']
        with self.assertRaises(frappe.ValidationError):
            directives.discard_directive_draft(self.company, draft['id'], draft['version'] + 1, _key('stale'))
        key = _key('discard')
        for _ in range(2):
            directives.discard_directive_draft(self.company, draft['id'], draft['version'], key)
        view = directives.get_directive(self.company, draft['id'])['data']
        self.assertTrue(view['discarded'])
        self.assertTrue(view['confidential'])
        self.assertEqual(view['allowed_actions'], [])
        self.assertEqual(view['version'], draft['version'] + 1)
        self.assertNotIn(draft['id'], [r['id'] for r in directives.list_directives(self.company)['data']['items']])
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(self.company, draft['id'])

    def _report_task(self, directive, user):
        return frappe.db.get_value("ASOUD Workflow Task", {
            "workflow_instance": self._instance(directive), "assigned_to": user,
            "directive_kind": "Report", "status": "Open",
        }, "name")

    def _progress(self, directive, user):
        frappe.set_user(user)
        return directives.report(
            company=self.company,
            directive=directive,
            payload={"report_type": "progress", "body": PROGRESS_BODY, "done_date": nowdate()},
            request_key=_key("progress"),
        )

    def _reminder_count(self, user):
        return frappe.db.count("Notification Log", {
            "for_user": user, "subject": "یادآوری انجام دستور: " + DIRECTIVE_SUBJECT,
        })

    def test_completed_directive_sync_uses_current_access_without_another_action(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        values = {"company": self.company, "directive": directive_id, "request_key": _key("start")}
        key = _key("sync")
        method = "asoud_erp.api.v1.directives.start"
        frappe.defaults.set_user_default("company", self.company, user=EMPLOYEE_USER)
        self.assertEqual(sync.execute_mutation(key, method, values)["error"]["code"], "METHOD_NOT_ALLOWED")
        result = directives.start(**values)
        self.assertTrue(result["ok"])
        # Seed the shape of an already-completed pre-upgrade outbox receipt.
        frappe.get_doc({"doctype": "ASOUD API Request", "request_key": key, "owner": EMPLOYEE_USER,
            "method": method, "payload_hash": sync._fingerprint(method, values), "status": "Completed",
            "response_json": frappe.as_json(result)}).insert(ignore_permissions=True)
        instance = self._instance(directive_id)
        counts = {"workflow_instance": instance, "action": "شروع کار"}
        count = frappe.db.count("ASOUD Workflow Activity", counts)
        self.assertEqual(count, 1)
        receipt = frappe.db.get_value("ASOUD API Request", key, "response_json")
        self.assertEqual(sync.execute_mutation(key, method, values)["data"], {"id": directive_id})
        # A completed receipt does not override the office that is now selected.
        frappe.defaults.set_user_default("company", "", user=EMPLOYEE_USER)
        self.assertEqual(sync.execute_mutation(key, method, values)["error"]["code"], "REPLAY_RESULT_UNAVAILABLE")
        frappe.defaults.set_user_default("company", self.company, user=EMPLOYEE_USER)
        employee = frappe.db.get_value("Employee", {"user_id": EMPLOYEE_USER, "company": self.company})
        frappe.db.set_value("Employee", employee, "status", "Inactive")
        self.assertEqual(sync.execute_mutation(key, method, values)["error"]["code"], "REPLAY_RESULT_UNAVAILABLE")
        self.assertEqual(frappe.db.count("ASOUD Workflow Activity", counts), count)
        self.assertEqual(frappe.db.get_value("ASOUD API Request", key, "response_json"), receipt)

    def test_attachment_policy_tracks_current_office_and_active_recipient(self):
        png = base64.b64decode(b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==")
        # Isolate this recipient fixture from older same-content files in the shared test database.
        image = base64.b64encode(png + uuid.uuid4().bytes)
        frappe.set_user(APPROVER_USER)
        frappe.defaults.set_user_default("company", self.company, user=APPROVER_USER)
        payload = self._payload([EMPLOYEE_USER], EMPLOYEE_USER)
        draft = directives.save_draft(self.company, payload, _key("draft"))["data"]
        attached = directives.upload_attachment(
            self.company, draft["id"], f"E2E-{uuid.uuid4()}.png", image.decode(), _key("upload"),
        )["data"]["id"]
        doc = frappe.get_doc("File", attached)
        self.assertTrue(doc.has_permission("read"))
        self.assertEqual(doc.get_content(), base64.b64decode(image))
        frappe.defaults.set_user_default("company", self.company, user=EMPLOYEE_USER)
        self.assertFalse(doc.has_permission("read", user=EMPLOYEE_USER))
        directives.save_draft(
            self.company, dict(payload, id=draft["id"], version=draft["version"], attachment_ids=[attached]),
            _key("bind"),
        )
        directives.issue(self.company, draft["id"], _key("issue"), version=draft["version"] + 1)
        # A normal share to a currently authorized recipient is not permanent
        # authority to read a private file once the source policy denies access.
        from frappe.share import add as share_file

        frappe.set_user("Administrator")
        share_file("File", attached, user=EMPLOYEE_USER, read=1, notify=0)
        frappe.set_user(EMPLOYEE_USER)
        doc.reload()
        self.assertTrue(doc.is_downloadable())
        self.assertIn(attached, frappe.get_list("File", filters={"name": attached}, pluck="name"))
        report_attachment = directives.upload_attachment(
            self.company, draft["id"], f"E2E-{uuid.uuid4()}.png",
            base64.b64encode(base64.b64decode(image) + b"synthetic report").decode(), _key("report-upload"),
        )["data"]["id"]
        directives.report(self.company, draft["id"], {
            "body": "E2E synthetic report", "done_date": str(nowdate()), "attachment_ids": [report_attachment],
        }, _key("report"))
        task_file = frappe.get_doc("File", report_attachment)
        self.assertEqual(task_file.attached_to_doctype, "ASOUD Workflow Task")
        self.assertTrue(task_file.is_downloadable())
        frappe.defaults.set_user_default("company", "", user=EMPLOYEE_USER)
        self.assertFalse(doc.has_permission("read"))
        self.assertFalse(doc.is_downloadable())
        self.assertNotIn(attached, frappe.get_list("File", filters={"name": attached}, pluck="name"))
        frappe.defaults.set_user_default("company", self.company, user=EMPLOYEE_USER)
        employee = frappe.db.get_value("Employee", {"user_id": EMPLOYEE_USER, "company": self.company})
        frappe.db.set_value("Employee", employee, "status", "Inactive")
        self.assertFalse(doc.is_downloadable())
        self.assertFalse(task_file.is_downloadable())
        frappe.db.set_value("Employee", employee, "status", "Active")
        self.assertTrue(doc.is_downloadable())
        frappe.db.set_value("User", EMPLOYEE_USER, "enabled", 0)
        self.assertFalse(doc.has_permission("read"))
        self.assertFalse(doc.is_downloadable())
        self.assertFalse(task_file.is_downloadable())
        self.assertTrue(frappe.db.exists("DocShare", {
            "share_doctype": "File", "share_name": attached, "user": EMPLOYEE_USER, "read": 1,
        }))

    def test_start_moves_only_the_recipient_from_pending(self):
        directive_id = self._issue([EMPLOYEE_USER, EXECUTOR2_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)
        task = self._report_task(directive_id, EMPLOYEE_USER)

        # Only a recipient can start; the issuer and an unrelated employee cannot.
        frappe.set_user(APPROVER_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.start(company=self.company, directive=directive_id, request_key=_key("start"))
        frappe.set_user(UNRELATED_USER)
        with self.assertRaises(frappe.PermissionError):
            directives.start(company=self.company, directive=directive_id, request_key=_key("start"))

        frappe.set_user(EMPLOYEE_USER)
        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "Issued")
        self.assertIn("start", view["allowed_actions"])

        directives.start(company=self.company, directive=directive_id, request_key=_key("start"))

        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "In Progress")
        self.assertNotIn("start", view["allowed_actions"])
        self.assertIn("report", view["allowed_actions"])
        self.assertIn("progress", view["allowed_actions"])
        # Starting does not complete the execution task.
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", task, "status"), "Open")
        self.assertEqual(frappe.db.count("ASOUD Workflow Activity", {"workflow_instance": instance, "action": "شروع کار"}), 1)

        # A second start is rejected once the recipient is In Progress.
        with self.assertRaises(frappe.PermissionError):
            directives.start(company=self.company, directive=directive_id, request_key=_key("start"))

        # The other executor is still Pending.
        frappe.set_user(APPROVER_USER)
        issuer_view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        states = {row["person"]["id"]: row["status"] for row in issuer_view["executors"]}
        self.assertEqual(states, {EMPLOYEE_USER: "In Progress", EXECUTOR2_USER: "Pending"})

    def test_progress_report_keeps_execution_task_open_until_final_report(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)
        task = self._report_task(directive_id, EMPLOYEE_USER)

        self._progress(directive_id, EMPLOYEE_USER)

        # The execution task stays Open; the progress record is a separate Completed task.
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", task, "status"), "Open")
        progress_tasks = frappe.get_all("ASOUD Workflow Task", filters={
            "workflow_instance": instance, "action": "Progress"},
            fields=["status", "directive_kind", "assigned_to"])
        self.assertEqual(len(progress_tasks), 1)
        self.assertEqual(progress_tasks[0].status, "Completed")
        self.assertEqual(progress_tasks[0].directive_kind, "Report")
        self.assertEqual(progress_tasks[0].assigned_to, EMPLOYEE_USER)

        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "In Progress")
        self.assertIn("report", view["allowed_actions"])
        self.assertNotIn("start", view["allowed_actions"])

        # A final report without report_type is a final report: it completes the task and asks for review.
        directives.report(
            company=self.company,
            directive=directive_id,
            payload={"body": FINAL_BODY, "done_date": nowdate()},
            request_key=_key("report"),
        )
        final = frappe.db.get_value("ASOUD Workflow Task", task, ["status", "action"], as_dict=True)
        self.assertEqual(final.status, "Completed")
        self.assertEqual(final.action, "Report")

        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "Awaiting Review")
        self.assertNotIn("report", view["allowed_actions"])

        frappe.set_user(APPROVER_USER)
        rows = directives.reports(company=self.company, directive=directive_id)["data"]["items"]
        self.assertEqual(sorted(row["status"] for row in rows), ["Awaiting Review", "Progress"])

    def test_report_rejects_unknown_report_type_without_recording(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)

        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.ValidationError):
            directives.report(
                company=self.company,
                directive=directive_id,
                payload={"report_type": "draft", "body": PROGRESS_BODY, "done_date": nowdate()},
                request_key=_key("report"),
            )

        recorded = frappe.get_all("ASOUD Workflow Task", filters={
            "workflow_instance": instance, "action": ["in", ["Report", "Progress"]]}, pluck="name")
        self.assertEqual(recorded, [])
        view = directives.get_directive(company=self.company, directive=directive_id)["data"]
        self.assertEqual(view["status"], "Issued")

    def test_reports_paginate_in_database_with_next_cursor(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)
        for _ in range(51):
            self._progress(directive_id, EMPLOYEE_USER)

        frappe.set_user(APPROVER_USER)
        first = directives.reports(company=self.company, directive=directive_id)["data"]
        last = directives.reports(company=self.company, directive=directive_id, start=50)["data"]

        self.assertEqual(len(first["items"]), 50)
        self.assertEqual(first["next_cursor"], "50")
        self.assertEqual(len(last["items"]), 1)
        self.assertIsNone(last["next_cursor"])
        ids = [row["id"] for row in first["items"] + last["items"]]
        self.assertEqual(len(set(ids)), 51)
        self.assertEqual(
            frappe.db.count("ASOUD Workflow Task", {"workflow_instance": instance, "action": "Progress"}), 51)

    def test_reports_author_filter_is_limited_to_issuer_or_self(self):
        directive_id = self._issue([EMPLOYEE_USER, EXECUTOR2_USER], EMPLOYEE_USER)
        self._progress(directive_id, EMPLOYEE_USER)
        self._progress(directive_id, EXECUTOR2_USER)

        frappe.set_user(APPROVER_USER)
        everyone = directives.reports(company=self.company, directive=directive_id)["data"]["items"]
        self.assertEqual(sorted(row["author"]["id"] for row in everyone), sorted([EMPLOYEE_USER, EXECUTOR2_USER]))
        only_second = directives.reports(
            company=self.company, directive=directive_id, author=EXECUTOR2_USER)["data"]["items"]
        self.assertEqual([row["author"]["id"] for row in only_second], [EXECUTOR2_USER])

        frappe.set_user(EMPLOYEE_USER)
        own = directives.reports(company=self.company, directive=directive_id)["data"]["items"]
        self.assertEqual([row["author"]["id"] for row in own], [EMPLOYEE_USER])
        own_filtered = directives.reports(
            company=self.company, directive=directive_id, author=EMPLOYEE_USER)["data"]["items"]
        self.assertEqual([row["author"]["id"] for row in own_filtered], [EMPLOYEE_USER])
        with self.assertRaises(frappe.PermissionError):
            directives.reports(company=self.company, directive=directive_id, author=EXECUTOR2_USER)

    def test_history_shows_executor_own_and_public_events_only(self):
        directive_id = self._issue([EMPLOYEE_USER, EXECUTOR2_USER], EMPLOYEE_USER)
        self._progress(directive_id, EMPLOYEE_USER)
        self._progress(directive_id, EXECUTOR2_USER)

        frappe.set_user(EMPLOYEE_USER)
        seen = directives.history(company=self.company, directive=directive_id)["data"]["items"]
        frappe.set_user(APPROVER_USER)
        everything = directives.history(company=self.company, directive=directive_id)["data"]["items"]

        # Own progress and own assignment, plus the public issue event, but not the other executor's work.
        seen_actions = [row["action"] for row in seen]
        self.assertEqual(seen_actions.count("ارسال گزارش پیشرفت"), 1)
        self.assertEqual(seen_actions.count("تخصیص وظیفه"), 1)
        self.assertEqual(seen_actions.count("ابلاغ دستور"), 1)
        self.assertNotIn(get_fullname(EXECUTOR2_USER), [row["actor"] for row in seen])

        # The issuer sees every event.
        everything_actions = [row["action"] for row in everything]
        self.assertEqual(everything_actions.count("ارسال گزارش پیشرفت"), 2)
        self.assertEqual(everything_actions.count("تخصیص وظیفه"), 2)
        self.assertIn(get_fullname(EXECUTOR2_USER), [row["actor"] for row in everything])

    def test_history_paginates_every_row_once(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)
        for _ in range(51):
            self._progress(directive_id, EMPLOYEE_USER)

        frappe.set_user(APPROVER_USER)
        total = frappe.db.count("ASOUD Workflow Activity", {"workflow_instance": instance}) + frappe.db.count(
            "Comment", {"reference_doctype": COMMUNICATION, "reference_name": directive_id, "comment_type": "Info"})
        self.assertGreater(total, 50)

        first = directives.history(company=self.company, directive=directive_id)["data"]
        second = directives.history(company=self.company, directive=directive_id, start=50)["data"]
        self.assertEqual(len(first["items"]), 50)
        self.assertEqual(first["next_cursor"], "50")
        self.assertEqual(len(second["items"]), total - 50)
        self.assertIsNone(second["next_cursor"])
        # Newest first across the page boundary.
        self.assertGreaterEqual(first["items"][-1]["created_at"], second["items"][0]["created_at"])

    def test_save_draft_rejects_reminder_after_due_date(self):
        frappe.set_user(APPROVER_USER)
        with self.assertRaises(frappe.ValidationError):
            directives.save_draft(
                company=self.company,
                payload=self._payload([EMPLOYEE_USER], EMPLOYEE_USER, due_days=7, reminder_at=_reminder(8)),
                request_key=_key("draft"),
            )

    def test_reminder_inside_window_is_stored_and_copied_to_report_task(self):
        frappe.set_user(APPROVER_USER)
        reminder = _reminder(2)
        draft = directives.save_draft(
            company=self.company,
            payload=self._payload([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=reminder),
            request_key=_key("draft"),
        )["data"]
        view = directives.get_directive(company=self.company, directive=draft["id"])["data"]
        self.assertEqual(directives._reminder_time(view["reminder_at"]), get_datetime(reminder))

        directives.issue(company=self.company, directive=draft["id"], version=draft["version"], request_key=_key("issue"))
        task = self._report_task(draft["id"], EMPLOYEE_USER)
        self.assertEqual(get_datetime(frappe.db.get_value("ASOUD Workflow Task", task, "reminder_on")),
                         get_datetime(reminder))

    def test_issue_rejects_reminder_in_the_past_or_after_due_date(self):
        # save_draft only rejects a reminder after the due date; issue also rejects a past one.
        # The stored value is changed directly so the issue-time check is what gets exercised.
        for reminder in (_reminder(-1), _reminder(8)):
            with self.subTest(reminder=reminder):
                frappe.set_user(APPROVER_USER)
                draft = directives.save_draft(
                    company=self.company,
                    payload=self._payload([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2)),
                    request_key=_key("draft"),
                )["data"]
                frappe.db.set_value(COMMUNICATION, draft["id"], "reminder_at", reminder)
                with self.assertRaises(frappe.ValidationError):
                    directives.issue(company=self.company, directive=draft["id"], version=draft["version"], request_key=_key("issue"))
                self.assertEqual(frappe.db.get_value(COMMUNICATION, draft["id"], "status"), "Draft")

    def test_notify_reminder_sends_once(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(directive_id, EMPLOYEE_USER)
        frappe.db.set_value("ASOUD Workflow Task", task, "reminder_on", add_to_date(now_datetime(), minutes=-5))

        frappe.set_user("Administrator")
        directives.notify_reminder(frappe.get_doc("ASOUD Workflow Task", task))
        sent_on = frappe.db.get_value("ASOUD Workflow Task", task, "reminder_sent_on")
        self.assertIsNotNone(sent_on)
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), 1)

        directives.notify_reminder(frappe.get_doc("ASOUD Workflow Task", task))
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", task, "reminder_sent_on"), sent_on)
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), 1)

    def test_reminder_is_not_sent_after_due_on(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(directive_id, EMPLOYEE_USER)
        past = add_to_date(now_datetime(), minutes=-5)
        frappe.db.set_value("ASOUD Workflow Task", task, {"reminder_on": past, "due_on": past})

        frappe.set_user("Administrator")
        directives.notify_reminder(frappe.get_doc("ASOUD Workflow Task", task))
        directives.dispatch_reminders()

        self.assertIsNone(frappe.db.get_value("ASOUD Workflow Task", task, "reminder_sent_on"))
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), 0)

    def test_dispatch_reminders_sends_due_reminder_once(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(directive_id, EMPLOYEE_USER)
        frappe.db.set_value("ASOUD Workflow Task", task, "reminder_on", add_to_date(now_datetime(), minutes=-5))

        frappe.set_user("Administrator")
        directives.dispatch_reminders()
        self.assertIsNotNone(frappe.db.get_value("ASOUD Workflow Task", task, "reminder_sent_on"))
        directives.dispatch_reminders()

        self.assertEqual(self._reminder_count(EMPLOYEE_USER), 1)

    def test_list_my_workflow_tasks_paged_shape_keeps_legacy_list(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        task = self._report_task(directive_id, EMPLOYEE_USER)

        frappe.set_user(EMPLOYEE_USER)
        paged = workflow_runtime.list_my_workflow_tasks(status="Open", paged=1)["data"]
        self.assertEqual(set(paged), {"items", "next_cursor", "total", "document_catalog"})
        self.assertIsInstance(paged["document_catalog"], list)
        self.assertIsNone(paged["next_cursor"])
        row = next(item for item in paged["items"] if item["name"] == task)
        self.assertEqual(row["workflow_instance"], self._instance(directive_id))
        self.assertEqual(row["status"], "Open")

        legacy = workflow_runtime.list_my_workflow_tasks(status="Open")
        self.assertIsInstance(legacy["data"], list)
        self.assertEqual(legacy["meta"]["total"], len(legacy["data"]))
        self.assertIn(task, [item["name"] for item in legacy["data"]])

    def test_list_my_workflow_instances_paged_shape(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        instance = self._instance(directive_id)

        # Instances are listed for their starter, which is the issuer here.
        frappe.set_user(APPROVER_USER)
        paged = workflow_runtime.list_my_workflow_instances(status="Running", paged=1)["data"]
        self.assertEqual(set(paged), {"items", "next_cursor", "total", "document_catalog"})
        self.assertIsInstance(paged["document_catalog"], list)
        self.assertIsNone(paged["next_cursor"])
        self.assertIn(instance, [item["name"] for item in paged["items"]])

    def test_reminder_with_utc_offset_is_converted_to_site_time(self):
        from frappe.utils import get_system_timezone

        from asoud_erp.services.directive_paging import site_naive_datetime
        day = add_days(nowdate(), 2)
        frappe.set_user(APPROVER_USER)
        draft = directives.save_draft(
            company=self.company,
            payload=self._payload([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=f"{day}T06:00:00Z"),
            request_key=_key("draft"),
        )["data"]
        stored = get_datetime(frappe.db.get_value(COMMUNICATION, draft["id"], "reminder_at"))
        self.assertEqual(stored, site_naive_datetime(f"{day}T06:00:00+00:00", get_system_timezone()))

    def test_dispatch_reminders_survives_a_broken_task(self):
        broken = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        good = self._issue([EXECUTOR2_USER], EXECUTOR2_USER, reminder_at=_reminder(2))
        past = add_to_date(now_datetime(), minutes=-5)
        bad_task = self._report_task(broken, EMPLOYEE_USER)
        good_task = self._report_task(good, EXECUTOR2_USER)
        frappe.db.set_value("ASOUD Workflow Task", bad_task, "reminder_on", past)
        frappe.db.set_value("ASOUD Workflow Task", good_task, "reminder_on", past)
        frappe.set_user("Administrator")
        original = directives.notify_reminder

        def flaky(task):
            if task.name == bad_task:
                raise RuntimeError("boom")
            return original(task)

        directives.notify_reminder = flaky
        try:
            directives.dispatch_reminders()
        finally:
            directives.notify_reminder = original
        self.assertIsNotNone(frappe.db.get_value("ASOUD Workflow Task", good_task, "reminder_sent_on"))
        self.assertIsNone(frappe.db.get_value("ASOUD Workflow Task", bad_task, "reminder_sent_on"))

    def test_paged_task_list_reports_total_and_no_cursor_on_last_page(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER)
        task = self._report_task(directive_id, EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        result = workflow_runtime.list_my_workflow_tasks(status="Open", paged=1)
        self.assertIsNone(result["data"]["next_cursor"])
        self.assertGreaterEqual(result["meta"]["total"], 1)
        self.assertIn(task, [i["name"] for i in result["data"]["items"]])
        instances = workflow_runtime.list_my_workflow_instances(paged=1)
        self.assertEqual(set(instances["data"]), {"items", "next_cursor", "total", "document_catalog"})
        self.assertIsInstance(instances["data"]["document_catalog"], list)

    def test_generic_minute_scheduler_preserves_directive_reminders(self):
        directive_id = self._issue([EMPLOYEE_USER], EMPLOYEE_USER, reminder_at=_reminder(2))
        task = self._report_task(directive_id, EMPLOYEE_USER)
        self.assertFalse(frappe.db.get_value('ASOUD Workflow Instance', self._instance(directive_id), 'current_stage'))
        frappe.db.set_value('ASOUD Workflow Task', task, 'reminder_on', add_to_date(now_datetime(), minutes=-1))
        frappe.set_user('Administrator')
        workflow_runtime.process_workflow_deadlines()
        workflow_runtime.process_workflow_deadlines()
        self.assertEqual(self._reminder_count(EMPLOYEE_USER), 1)
