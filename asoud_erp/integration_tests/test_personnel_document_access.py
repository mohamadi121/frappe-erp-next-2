"""The personnel record endpoints keep the financial boundary of the documents tab."""

from uuid import uuid4

import frappe

from asoud_erp.api.v1 import personnel
from asoud_erp.integration_tests import test_personnel_documents as documents_fixtures


class TestPersonnelDocumentAccess(documents_fixtures.PersonnelFixture):
    def payload(self, **extra):
        return {"kind": "document", "title": "فیش", "date": "2026-01-02", "filename": "one.pdf",
                "document_category": "Financial", **extra}

    def test_financial_document_is_closed_on_the_record_endpoints(self):
        name = personnel.add_record(self.person.name, self.payload(
            file=documents_fixtures.pdf("one"), document_type="فیش حقوقی", issue_date="2026-01-01",
        ), str(uuid4()))["data"]["id"]
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        # A metadata edit needs no file, and a replacement keeps the old version.
        opened = personnel.get_record(name)["data"]
        self.assertEqual((opened["document_type"], opened["issue_date"]), ("فیش حقوقی", "2026-01-01"))
        personnel.update_record(self.person.name, name, self.payload(title="فیش تازه"), opened["_revision"],
                                str(uuid4()))
        self.assertEqual(frappe.db.get_value("ASOUD Personnel Record", name, "native_name"), first)
        personnel.update_record(self.person.name, name, self.payload(file=documents_fixtures.pdf("two")),
                                personnel.get_record(name)["data"]["_revision"], str(uuid4()))
        second = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        closed = {name, f"native:File:{first}", f"native:File:{second}"}

        frappe.set_user(self.office_admin("docs.system@example.com"))
        self.assertTrue(personnel.get_record(name)["data"]["file"])
        listed = {row["name"] for row in personnel.get_personnel(self.person.name)["data"]["records"]}
        self.assertEqual(listed & closed, {name})
        frappe.set_user("Administrator")

        for user in (self.user, self.hr_without_grant()):
            frappe.set_user(user)
            for identifier in sorted(closed):
                with self.assertRaises(frappe.PermissionError, msg=(user, identifier)):
                    personnel.get_record(identifier)
            listed = {row["name"] for row in personnel.get_personnel(self.person.name)["data"]["records"]}
            self.assertEqual(listed & closed, set(), user)
            frappe.set_user("Administrator")
