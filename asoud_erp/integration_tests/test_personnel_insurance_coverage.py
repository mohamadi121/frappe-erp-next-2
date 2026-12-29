from datetime import datetime
from unittest.mock import patch

import frappe

from asoud_erp.api.v1 import personnel_file
from asoud_erp.integration_tests import test_personnel_documents as fixtures
from asoud_erp.services.insurance_metadata import COVERAGE_FIELDS, PROVIDER_RESTRICTED, WORKPLACE_FIELDS
from asoud_erp.services.personnel_insurer_scope import OFFICE_PROVIDER, PROVIDER


class TestPersonnelInsuranceCoverage(fixtures.PersonnelFixture):
    def read(self):
        return personnel_file.get_insurance(self.person.name)["data"]

    def save(self, values, revision=None):
        return personnel_file.save_insurance(self.person.name, values,
            revision or self.read()["revision"], frappe.generate_hash(length=24))["data"]

    def workplace(self, scope, values):
        state = next(row for row in self.read()["workplace"]["settings"] if row["scope"] == scope)
        return personnel_file.save_insurance_workplace(self.person.name, scope, values,
            state["revision"], frappe.generate_hash(length=24))["data"]

    def test_provider_scope_defaults_and_historical_insurance(self):
        # Emulate an existing office that had no allowlist before migration.
        frappe.db.set_value("Company", self.company, PROVIDER_RESTRICTED, 0)
        label = f"بیمه مشترک {frappe.generate_hash(length=6)}"
        shared = frappe.get_doc({"doctype": PROVIDER, "health_insurance_name": label}).insert()
        category = "insurance_provider"
        search = frappe.generate_hash(length=6)
        private_label = f"بیمه دفتر {search}"
        scope_user = self.office_admin("insurance.office.scope@example.com")
        foreign = self.foreign_hr()
        foreign_company = "ASOUD Other Office Test"
        frappe.set_user(scope_user)
        self.assertIn(shared.name, {row["id"] for row in self.read()["providers"]})
        with self.assertRaises(frappe.PermissionError):
            personnel_file.save_personnel_catalog(self.company, category, label, name=shared.name, active=False)

        def policy(**kwargs):
            return personnel_file.save_personnel_catalog(self.company, category, action="office_scope", **kwargs)["data"]

        policy(restricted=True)
        empty = self.read()
        self.assertEqual(empty["provider_access"], "empty")
        with self.assertRaises(frappe.PermissionError):
            self.save({"provider_id": shared.name})
        policy(name=shared.name, allowed=True)
        row = personnel_file.save_personnel_catalog(self.company, category, private_label)["data"]
        private = row["id"]
        opened = self.save({"provider_id": private, "insurance_number": "۰۰۴۲"})
        self.assertTrue(opened["provider_active"])
        self.assertEqual(opened["insurance_number"], "0042")
        personnel_file.save_personnel_catalog(self.company, category, private_label, name=private, active=False)
        after = self.save({"insurance_number": "۰۰۴۳"})
        self.assertEqual((after["provider_label"], after["provider_active"]), (private_label, False))
        self.assertNotIn(private, {option["id"] for option in after["providers"]})
        self.save({"provider_id": shared.name})
        with self.assertRaises(frappe.PermissionError):
            self.save({"provider_id": private})
        self.assertEqual(frappe.db.count(OFFICE_PROVIDER, {"company": self.company, "provider": shared.name}), 1)

        frappe.set_user(foreign)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_personnel_catalog(self.company, category)
        self.assertFalse(personnel_file.get_personnel_catalog(foreign_company, category,
            search, manage=True)["data"]["rows"])
        self.assertFalse(frappe.get_list(PROVIDER, filters={"name": private}, pluck="name"))
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(PROVIDER, private).check_permission("read")

        frappe.set_user("Administrator")
        versions = frappe.get_all("Version", filters={"ref_doctype": PROVIDER, "docname": private}, pluck="name")
        self.assertTrue(versions)
        outside_system = fixtures.account("outside.insurance.version@example.com", "System Manager", "HR Manager")
        frappe.get_doc({"doctype": "User Permission", "user": outside_system, "allow": "Company",
                        "for_value": foreign_company, "apply_to_all_doctypes": 1}).insert()
        frappe.set_user(outside_system)
        self.assertFalse(frappe.get_list("Version", filters={"name": ["in", versions]}, pluck="name"))
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc("Version", versions[0]).check_permission("read")

    def test_coverage_has_native_history_and_rejects_stale_or_inverted_dates(self):
        initial = self.read()
        started = self.save({"coverage_type": "تأمین اجتماعی", "coverage_status": "Active",
                             "coverage_start": "2026-01-01", "insurance_number": "۰۰۵۷"}, initial["revision"])
        self.assertEqual(started["insurance_number"], "0057")
        with self.assertRaises(frappe.TimestampMismatchError):
            self.save({"coverage_status": "Suspended"}, initial["revision"])
        with self.assertRaises(frappe.ValidationError):
            self.save({"coverage_end": "2025-12-31"})
        ended = self.save({"coverage_status": "Ended", "coverage_end": "2026-02-01"})
        self.assertEqual(ended["coverage"]["coverage_end"], "2026-02-01")
        self.assertTrue(any(row["from_status"] == "Active" and row["to_status"] == "Ended"
                            for row in ended["coverage_history"]))
        # A timestamp's microseconds can contain the insurance number by chance.
        # Check the complete public shape and status values instead of substrings.
        for row in ended["coverage_history"]:
            self.assertEqual(set(row), {"date", "from_status", "to_status"})
            datetime.fromisoformat(row["date"])
            self.assertIn(row["from_status"], (None, "Active", "Suspended", "Ended"))
            self.assertIn(row["to_status"], (None, "Active", "Suspended", "Ended"))

    def test_shared_workplace_precedence_never_copies_codes_to_employee(self):
        branch = frappe.get_doc({"doctype": "Branch", "branch": frappe.generate_hash(length=14),
                                "company": self.company}).insert()
        employee = frappe.get_doc("Employee", self.employee.name)
        employee.branch = branch.name
        employee.save()
        company_revision = next(row["revision"] for row in self.read()["workplace"]["settings"]
                                if row["scope"] == "company")
        company = self.workplace("company", {"workshop_code": "۰۰۴۲", "insurance_branch_code": "۰۱"})
        self.assertEqual(company["workplace"]["effective"]["workshop_code"], "0042")
        with self.assertRaises(frappe.TimestampMismatchError):
            personnel_file.save_insurance_workplace(self.person.name, "company", {"workshop_code": "999"},
                company_revision, frappe.generate_hash(length=24))
        custom = self.workplace("branch", {"workshop_code": "۰۰۵۰"})
        self.assertEqual(custom["workplace"]["effective"]["scope"], "branch")
        self.assertIsNone(custom["workplace"]["effective"]["insurance_branch_code"])
        fallback = self.workplace("branch", {"workshop_code": None})
        self.assertEqual(fallback["workplace"]["effective"]["insurance_branch_code"], "01")
        self.assertEqual(frappe.db.get_value("Company", self.company, WORKPLACE_FIELDS["workshop_code"]), "0042")
        self.assertFalse(frappe.get_meta("Employee").has_field(WORKPLACE_FIELDS["workshop_code"]))
        foreign = self.foreign_hr()
        frappe.set_user(foreign)
        with self.assertRaises(frappe.PermissionError):
            self.read()

    def test_missing_coverage_schema_keeps_native_read_and_edit(self):
        meta_type = type(frappe.get_meta("Employee"))
        has_field = meta_type.has_field

        def pre_coverage_schema(meta, field):
            if meta.name == "Employee" and field in COVERAGE_FIELDS.values():
                return False
            return has_field(meta, field)

        with patch.object(meta_type, "has_field", new=pre_coverage_schema):
            result = self.save({"insurance_number": "۰۰۲۷"})
            self.assertEqual(result["insurance_number"], "0027")
            self.assertIsNone(result["coverage"])
            with self.assertRaises(frappe.ValidationError):
                self.save({"coverage_status": "Active"})
