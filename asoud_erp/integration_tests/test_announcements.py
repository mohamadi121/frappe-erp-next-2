"""Native Note audience, publication and read-state regressions on an installed site."""

from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import personnel_file as api
from asoud_erp.integration_tests.fixtures import ACCOUNTANT_USER, EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.test_secretariat_member_eligibility import _row
from asoud_erp.services import announcement_access as access
from asoud_erp.services.notification_delivery import permitted


class TestAnnouncements(APITestCase):
    def test_creation_uses_source_office_but_reads_use_selected_office(self):
        from asoud_erp.services.daily_work import insert_notification, notification_target

        name = self.note(scope="Company", company=self.company, users=["Administrator"])
        frappe.defaults.set_user_default("company", "unregistered-office", user="Administrator")
        log = insert_notification(dict(doctype="Notification Log", subject="Office notice", type="Alert",
            for_user="Administrator", document_type="Note", document_name=name))
        self.assertIsNotNone(log)
        self.assertIsNone(notification_target(log, "Administrator"))
        frappe.defaults.set_user_default("company", self.company, user="Administrator")
        self.assertEqual(notification_target(log, "Administrator")["name"], name)

    def test_dispatch_is_idempotent_and_note_read_marks_its_log(self):
        from frappe.desk.doctype.notification_settings.notification_settings import create_notification_settings

        create_notification_settings(EMPLOYEE_USER)
        frappe.db.set_value("Notification Settings", EMPLOYEE_USER, "enabled", 1)
        name = self.note(users=[EMPLOYEE_USER])
        # Position the bounded candidate scan immediately before the recipient.
        frappe.db.set_value("Note", name, access.CURSOR, EMPLOYEE_USER[:-1])
        access._dispatch_note(name)
        frappe.db.set_value("Note", name, {access.DELIVERY: "Pending", access.CURSOR: EMPLOYEE_USER[:-1]})
        access._dispatch_note(name)
        filters = {"document_type": "Note", "document_name": name, "for_user": EMPLOYEE_USER}
        self.assertEqual(frappe.db.count("Notification Log", filters), 1)
        frappe.set_user(EMPLOYEE_USER)
        api.mark_announcement_read(name)
        self.assertEqual(frappe.db.get_value("Notification Log", filters, "read"), 1)

    def test_draft_management_does_not_make_draft_reader_visible(self):
        name = self.note(status="Draft")
        self.assertEqual(api.get_announcement(name, management=1)["data"]["status"], "Draft")
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            api.get_announcement(name, management=1)
        with self.assertRaises(frappe.PermissionError):
            api.get_announcement(name)

    def setUp(self):
        super().setUp()
        self.marker = "Announcement-" + uuid4().hex
        for user in ("Administrator", EMPLOYEE_USER, ACCOUNTANT_USER):
            frappe.defaults.set_user_default("company", self.company, user=user)

    def note(self, **values):
        frappe.set_user("Administrator")
        payload = dict(title=self.marker, content="Private audience content", scope="Global")
        payload.update(values)
        return api.create_announcement(**payload)["meta"]["created_note"]

    def test_exact_audience_and_native_read_state_are_rechecked(self):
        name = self.note(users=[EMPLOYEE_USER])
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(api.get_announcement(name)["data"]["name"], name)
        api.mark_announcement_read(name)
        api.mark_announcement_read(name)
        self.assertEqual(frappe.db.count("Note Seen By", {"parent": name, "user": EMPLOYEE_USER}), 1)
        self.assertTrue(next(row for row in api.list_announcements()["data"] if row["name"] == name)["read"])
        frappe.set_user(ACCOUNTANT_USER)
        self.assertNotIn(name, [row["name"] for row in api.list_announcements()["data"]])
        with self.assertRaises(frappe.PermissionError):
            api.get_announcement(name)
        with self.assertRaises(frappe.PermissionError):
            api.mark_announcement_read(name)
        with self.assertRaises(frappe.PermissionError):
            access.permission(frappe.get_doc("Note", name), permission_type="read")

    def test_lifecycle_and_expiry_apply_before_page_limit(self):
        allowed = self.note(users=[EMPLOYEE_USER])
        hidden = [self.note(status="Draft"), self.note(status="Cancelled"),
                  self.note(starts_on=add_days(nowdate(), 1)),
                  self.note(expire_on=add_days(nowdate(), -1))]
        frappe.set_user(EMPLOYEE_USER)
        rows = access.listing(limit=1)
        self.assertEqual(rows[0]["name"], allowed)
        for name in hidden:
            with self.assertRaises(frappe.PermissionError):
                api.get_announcement(name)

    def test_legacy_public_note_is_global_without_inferred_company(self):
        legacy = _row("Note", title=self.marker, content="Legacy", public=1)
        private = _row("Note", title=self.marker + " private", content="Private", public=0)
        frappe.set_user(EMPLOYEE_USER)
        frappe.defaults.set_user_default("company", "unregistered-office")
        rows = {row["name"]: row for row in api.list_announcements()["data"]}
        self.assertEqual(rows[legacy.name]["company"], "")
        self.assertEqual(rows[legacy.name]["scope"], "Global")
        self.assertNotIn(private.name, rows)

    def test_company_publication_does_not_use_global_login_popup(self):
        name = self.note(scope="Company", company=self.company)
        doc = frappe.get_doc("Note", name)
        self.assertFalse(doc.public)
        self.assertFalse(doc.notify_on_login)
        self.assertFalse(doc.notify_on_every_login)
        self.assertTrue(access.visible(doc))
        frappe.defaults.set_user_default("company", "unregistered-office")
        self.assertFalse(access.visible(doc))

    def test_cancel_and_revision_conflict_revoke_detail_and_read(self):
        name = self.note(users=[EMPLOYEE_USER])
        revision = str(frappe.get_doc("Note", name).modified)
        with self.assertRaises(frappe.ValidationError):
            api.update_announcement(name, {"title": "Changed title"}, "old-revision")
        api.update_announcement(name, {"status": "Cancelled"}, revision)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            api.get_announcement(name)
        with self.assertRaises(frappe.PermissionError):
            api.mark_announcement_read(name)

    def test_employee_cannot_publish_global_or_change_native_scope(self):
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            api.create_announcement(title=self.marker, content="Denied", scope="Global")
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(doctype="Note", title=self.marker, content="Denied", public=1).insert(ignore_permissions=True)

    def test_queued_mail_rechecks_current_audience_without_sending(self):
        name = self.note(users=[EMPLOYEE_USER])
        log = _row("Notification Log", subject="Private subject", for_user=EMPLOYEE_USER,
                   document_type="Note", document_name=name)
        queue = frappe._dict(reference_doctype="Notification Log", reference_name=log.name,
            recipients=[frappe._dict(recipient=frappe.db.get_value("User", EMPLOYEE_USER, "email"), status="Not Sent")])
        self.assertTrue(permitted(queue))
        frappe.db.set_value("Note", name, access.FIELDS["status"], "Cancelled")
        self.assertFalse(permitted(queue))
        queue.recipients[0].status = "Sent"
        self.assertTrue(permitted(queue))  # Revocation must not rewrite a historical delivery.

    def test_batch_inbox_note_projection_matches_single_record_access(self):
        from asoud_erp.services.daily_work import notification_target, notifications

        name = self.note(users=[EMPLOYEE_USER])
        log = _row("Notification Log", subject="Authorized title", for_user=EMPLOYEE_USER,
                   document_type="Note", document_name=name, read=0)
        frappe.set_user(EMPLOYEE_USER)
        self.assertIsNotNone(notification_target(log, EMPLOYEE_USER, self.company))
        rows = notifications(self.company, EMPLOYEE_USER, limit=200)
        self.assertIn(log.name, [row["id"] for row in rows["items"]])
        frappe.db.set_value("Note", name, access.FIELDS["status"], "Cancelled")
        self.assertIsNone(notification_target(log, EMPLOYEE_USER, self.company))
        self.assertNotIn(log.name, [row["id"] for row in notifications(self.company, EMPLOYEE_USER, limit=200)["items"]])

    def test_native_shares_cannot_expand_scoped_note_or_log_audience(self):
        from asoud_erp.services.communication_access import guard_share, notification_query

        name = self.note(users=[EMPLOYEE_USER])
        log = _row("Notification Log", subject="Private subject", for_user=EMPLOYEE_USER,
                   document_type="Note", document_name=name)
        for kind, target in (("Note", name), ("Notification Log", log.name)):
            with self.assertRaises(frappe.PermissionError):
                guard_share(frappe._dict(share_doctype=kind, share_name=target))
            _row("DocShare", share_doctype=kind, share_name=target, user=ACCOUNTANT_USER, read=1, everyone=0)
        frappe.set_user(ACCOUNTANT_USER)
        with self.assertRaises(frappe.PermissionError):
            access.raw_query(ACCOUNTANT_USER)
        with self.assertRaises(frappe.PermissionError):
            notification_query(ACCOUNTANT_USER)
