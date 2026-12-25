"""Rehearse the optional Employee pointer backfill on native site records."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import hr_onboarding
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import EMPLOYEE_A_USER, setup_tenancy
from asoud_erp.services.person_identity import IDENTITY, PARTY
from asoud_erp.services.person_identity_audit import mapping_report
from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK
from asoud_erp.services.personnel_migration import backfill_employee_profile_links, migrate_legacy_records


def _synthetic_name(prefix, token):
    # Registration disallows digits in a person's name.
    letters = token.replace("-", "").translate(str.maketrans("0123456789", "ghijklmnop"))
    return f"{prefix} {letters}"


class TestPersonnelLinkMigration(APITestCase):
    def setUp(self):
        super().setUp()
        setup_tenancy()
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()

    def _record(self, verified=True):
        token = str(uuid4())
        result = hr_onboarding.register_personnel(
            self.company, _synthetic_name("Migration", token), gender="Male", birth_date="1990-01-01",
            date_of_joining="2025-01-01", account_mode="none", request_id=token,
        )["data"]
        employee = result["employee_id"]
        profile = result["profile_id"]
        if verified:
            identity = frappe.db.get_value(PARTY, profile, "person_identity")
            frappe.db.set_value(IDENTITY, identity, "verification_status", "Verified")
        frappe.db.set_value("Employee", employee, EMPLOYEE_PROFILE_LINK, None)
        return profile, employee

    def test_inventory_and_verified_backfill_preserve_codes_and_links(self):
        eligible, employee = self._record()
        unresolved, unresolved_emp = self._record(verified=False)
        ambiguous, ambiguous_emp = self._record()
        competing, _ = self._record()
        stale, _ = self._record()
        conflict, conflict_emp = self._record()
        frappe.db.set_value(PARTY, competing, "employee", ambiguous_emp)
        frappe.db.set_value(PARTY, stale, "employee", "ARCH05-MISSING-EMPLOYEE")
        frappe.db.set_value("Employee", conflict_emp, EMPLOYEE_PROFILE_LINK, unresolved)
        contract = frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": employee,
                                  "start_date": "2025-01-01", "contract_terms": "Synthetic QA-502"}).insert()
        detail = frappe.db.get_value("ASOUD Floating Detail", {"linked_doctype": PARTY,
                                      "linked_document": eligible}, ["name", "detail_code"])
        self.assertIsNotNone(detail)
        baseline = {doctype: frappe.db.count(doctype) for doctype in (PARTY, IDENTITY, "Employee", "Contract", "File")}
        number = frappe.db.get_value("Employee", employee, "employee_number")
        inventory = mapping_report()
        preview = backfill_employee_profile_links(self.company, include_ids=True)
        self.assertEqual(preview, backfill_employee_profile_links(self.company, include_ids=True))
        self.assertEqual(inventory, mapping_report())
        self.assertFalse(frappe.db.get_value("Employee", employee, EMPLOYEE_PROFILE_LINK))
        self.assertNotIn("records", backfill_employee_profile_links(self.company))
        outcomes = {row["profile_id"]: row["status"] for row in preview["records"]}
        self.assertEqual([outcomes[row] for row in (eligible, unresolved, ambiguous, competing, stale, conflict)],
                         ["ready", "identity_review_required", "multiple_employee_claims",
                          "multiple_employee_claims", "missing_employee", "native_link_conflict"])

        first = backfill_employee_profile_links(self.company, dry_run=False, include_ids=True)
        self.assertIn({"profile_id": eligible, "employee_id": employee, "status": "linked"}, first["records"])
        repeated = backfill_employee_profile_links(self.company, dry_run=False, include_ids=True)
        self.assertIn({"profile_id": eligible, "employee_id": employee, "status": "already_linked"}, repeated["records"])
        self.assertFalse(repeated["counts"].get("linked"))
        self.assertEqual(frappe.db.get_value("Employee", employee, EMPLOYEE_PROFILE_LINK), eligible)
        self.assertFalse(frappe.db.get_value("Employee", unresolved_emp, EMPLOYEE_PROFILE_LINK))
        self.assertEqual(frappe.db.get_value("Employee", conflict_emp, EMPLOYEE_PROFILE_LINK), unresolved)
        self.assertEqual(frappe.db.get_value("Employee", employee, "employee_number"), number)
        self.assertEqual(frappe.db.get_value("Contract", contract.name, "party_name"), employee)
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", detail[0], "detail_code"), detail[1])
        self.assertEqual(baseline, {doctype: frappe.db.count(doctype) for doctype in baseline})

    def test_rejects_non_administrator_and_non_boolean_parameters(self):
        with self.assertRaises(ValueError):
            backfill_employee_profile_links(self.company, dry_run="false")
        frappe.set_user(EMPLOYEE_A_USER)
        with self.assertRaises(frappe.PermissionError):
            mapping_report()
        with self.assertRaises(frappe.PermissionError):
            backfill_employee_profile_links(self.company, dry_run=False)

    def test_existing_archive_report_flags_stale_reference_without_exposing_payload(self):
        profile, _ = self._record()
        secret = "SYNTHETIC PAYLOAD VALUE"
        record = frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": self.company,
                                 "party": profile, "kind": "attendance", "title": "QA stale link",
                                 "record_date": "2026-01-02", "payload": secret,
                                 "request_id": str(uuid4())}).insert()
        frappe.db.set_value(record.doctype, record.name,
                            {"native_doctype": "Employee Checkin", "native_name": "MISSING-QA-CHECKIN"})
        report = migrate_legacy_records(self.company)
        self.assertIn({"name": record.name, "status": "needs_review", "reason": "invalid_native_reference"},
                      report["records"])
        self.assertNotIn(secret, str(report))
        self.assertEqual(frappe.db.get_value(record.doctype, record.name, "payload"), secret)

    def test_concurrent_personnel_registration_allocates_unique_codes_and_replays(self):
        site = frappe.local.site
        frappe.db.commit()
        tokens = [str(uuid4()) for _ in range(4)]
        titles = {token: _synthetic_name("Allocation", token) for token in tokens}

        def register(token, barrier, number=None):
            frappe.init(site=site)
            try:
                frappe.connect()
                frappe.set_user("Administrator")
                # Pin the ordinary-read snapshot before either worker commits.
                # Receipt and linked-record replay must use current reads.
                frappe.db.count("Employee")
                barrier.wait(timeout=20)
                result = hr_onboarding.register_personnel(
                    self.company, titles[token], gender="Male", birth_date="1990-01-01",
                    date_of_joining="2025-01-01", account_mode="none", request_id=token, personnel_number=number,
                )["data"]
                frappe.db.commit()
                return result
            finally:
                frappe.destroy()

        try:
            barrier = Barrier(3)
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = [pool.submit(register, token, barrier) for token in (tokens[0], tokens[0], tokens[1])]
                first, replay, second = [job.result() for job in jobs]
            self.assertEqual(first["profile_id"], replay["profile_id"])
            self.assertEqual(first["employee_id"], replay["employee_id"])
            self.assertEqual(first["shared_person_code"], replay["shared_person_code"])
            self.assertNotEqual(first["profile_id"], second["profile_id"])
            self.assertNotEqual(first["employee_id"], second["employee_id"])
            self.assertTrue(first["shared_person_code"] and second["shared_person_code"])
            self.assertNotEqual(first["shared_person_code"], second["shared_person_code"])

            number = f"QA-{uuid4().hex[:12]}"
            barrier = Barrier(2)
            accepted = []
            rejected = 0
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(register, token, barrier, number) for token in tokens[2:]]
                for job in jobs:
                    try:
                        accepted.append(job.result())
                    except frappe.ValidationError as exc:
                        self.assertIn("قبلاً استفاده شده است", str(exc))
                        rejected += 1
            self.assertEqual(len(accepted), 1)
            self.assertEqual(rejected, 1)
            self.assertEqual(accepted[0]["personnel_number"], number)
            frappe.db.rollback()
            self.assertEqual(frappe.db.count("Employee", {"company": self.company, "employee_number": number}), 1)
        finally:
            frappe.db.rollback()
            rows = frappe.get_all(PARTY, filters={"company": self.company,
                                  "display_name": ["in", list(titles.values())]},
                                  fields=["name", "employee", "person_identity"])
            for row in rows:
                frappe.db.delete("ASOUD Personnel Operation", {"party": row.name})
                if row.employee:
                    frappe.db.delete("ASOUD Personnel Operation", {"employee": row.employee})
                frappe.db.delete("ASOUD Floating Detail", {"linked_doctype": PARTY, "linked_document": row.name})
                if row.employee:
                    frappe.db.delete("Employee", {"name": row.employee})
                frappe.db.delete(PARTY, {"name": row.name})
                if row.person_identity:
                    frappe.db.delete(IDENTITY, {"name": row.person_identity})
            frappe.db.commit()
