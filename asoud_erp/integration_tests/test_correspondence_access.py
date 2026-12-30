"""Existing internal correspondence, against a real office assignment on the isolated test site."""

import frappe

from asoud_erp.api.v1 import correspondence
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase
from asoud_erp.services import office_permission_profiles as access
from asoud_erp.services.communication_access import COMMUNICATION


class TestCorrespondenceAccess(APITestCase):
    def test_draft_does_not_authorize_sending_or_archiving(self):
        setup = (frappe.get_doc("ASOUD Company Setup", self.company)
                 if frappe.db.exists("ASOUD Company Setup", self.company)
                 else frappe.new_doc("ASOUD Company Setup"))
        setup.company, setup.office_saved = self.company, 1
        setup.save(ignore_permissions=True)
        frappe.defaults.set_user_default("company", self.company)
        employee = frappe.get_doc(dict(doctype="Employee", first_name="Internal Sender", gender="Male",
            date_of_birth="1990-01-01", date_of_joining="2020-01-01", company=self.company, status="Active",
            create_user_permission=0)).insert(ignore_permissions=True)
        account = access.create_account(self.company, employee.name, "sender." + frappe.generate_hash(length=12)
            + "@example.com")
        user = account["user"]
        frappe.defaults.set_user_default("company", self.company, user=user)
        grants = {COMMUNICATION: ["read", "create", "write"], "Employee": ["read"]}
        draft_grant = access.save_account_access(self.company, employee.name, grants, account["token"],
            action_permissions=["correspondence.compose"])
        payload = dict(subject="Draft", content="Internal letter", recipients=[dict(user=EMPLOYEE_USER, kind="To")])
        try:
            frappe.set_user(user)
            listing = correspondence.list_correspondence(self.company)["data"]
            self.assertTrue(listing["can_create"])
            self.assertFalse(listing["can_send"])
            draft = correspondence.save_correspondence(self.company, payload, frappe.generate_hash(length=32))["data"]
            self.assertTrue(draft["can_edit"])
            self.assertFalse(draft["can_send"])
            send = dict(payload, id=draft["id"], revision=draft["revision"], send=True)
            with self.assertRaises(frappe.PermissionError):
                correspondence.save_correspondence(self.company, send, frappe.generate_hash(length=32))
            raw = frappe.get_doc(COMMUNICATION, draft["id"])
            raw.status = "Sent"
            with self.assertRaises(frappe.PermissionError):
                raw.save()
            self.assertEqual(frappe.db.get_value(COMMUNICATION, draft["id"], "status"), "Draft")
            frappe.set_user("Administrator")
            access.save_account_access(self.company, employee.name, grants, draft_grant["token"],
                action_permissions=["correspondence.compose", "correspondence.send"])
            frappe.set_user(user)
            sent = correspondence.save_correspondence(self.company, send, frappe.generate_hash(length=32))["data"]
            self.assertEqual(sent["status"], "Sent")
            self.assertFalse(sent["can_reply"])
            self.assertFalse(sent["can_archive"])
            with self.assertRaises(frappe.PermissionError):
                correspondence.archive_correspondence(self.company, sent["id"], sent["revision"])
            with self.assertRaises(frappe.PermissionError):
                correspondence.reply_correspondence(self.company, sent["id"], "Reply", frappe.generate_hash(length=32))
        finally:
            frappe.set_user("Administrator")
