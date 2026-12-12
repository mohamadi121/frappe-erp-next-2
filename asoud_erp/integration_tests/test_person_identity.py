from uuid import uuid4

import frappe

from asoud_erp.api.v1 import forms, party, personnel, setup, sync
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    MANAGER_USER,
    SECOND_COMPANY,
    SYSTEM_APPROVER_USER,
    setup_tenancy,
)
from asoud_erp.services import person_identity


class TestPersonIdentity(APITestCase):
    def setUp(self):
        super().setUp()
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, "parent_office", "")
        self.payload = {
            "company": self.company,
            "party_type": "Individual",
            "display_name": f"شخص آزمایشی {uuid4().hex[:8]}",
            "roles": ["Employee"],
            "identity_request_id": str(uuid4()),
        }

    def test_initial_registration_retry_and_completion_keep_the_same_code(self):
        first = party.save_party(**self.payload)["data"]
        second = party.save_party(**self.payload)["data"]
        self.assertEqual(second["name"], first["name"])
        self.assertTrue(first["shared_person_code"].startswith(person_identity.SERIES))
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        self.assertFalse(first.get("employee"))
        with self.assertRaises(frappe.ValidationError):
            party.save_party(**{**self.payload, "display_name": "نام تغییر کرده"})
        updated_payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        completed = party.save_party(
            **updated_payload, name=first["name"], employee_gender="Male",
            birth_date="1990-01-01", date_of_joining="2025-01-01",
        )["data"]
        self.assertTrue(completed["employee"])
        self.assertEqual(completed["shared_person_code"], first["shared_person_code"])
        self.assertEqual(person_identity.employee_code(self.company, completed["employee"]),
                         first["shared_person_code"])
        choices = forms.get_link_options(self.company, "Employee", query=first["shared_person_code"])["data"]
        row = next(choice for choice in choices if choice["name"] == completed["employee"])
        self.assertEqual(row["extra"]["employee_number"], first["shared_person_code"])
        self.assertIn(first["shared_person_code"], row["label"])
        self.assertEqual(frappe.db.get_value(person_identity.IDENTITY, first["shared_person_code"],
                                            "verification_status"), "Pending")
        self.assertEqual(personnel._row(frappe.get_doc(person_identity.PARTY, first["name"]))["shared_person_code"],
                         first["shared_person_code"])

    def test_possible_duplicates_remain_separate_without_identity(self):
        first = party.save_party(**self.payload)["data"]
        second = party.save_party(**{**self.payload, "identity_request_id": str(uuid4())})["data"]
        self.assertNotEqual(second["name"], first["name"])
        self.assertTrue(second["identity_review_required"])
        self.assertIsNone(second["shared_person_code"])
        self.assertNotIn("identity_review_national_id", second)
        self.assertFalse(frappe.db.get_value(person_identity.PARTY, second["name"], "person_identity"))

    def test_registration_without_identity_key_still_issues_a_code(self):
        payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        first = party.save_party(**payload)["data"]
        second = party.save_party(**payload)["data"]
        self.assertTrue(first["shared_person_code"].startswith(person_identity.SERIES))
        self.assertTrue(second["identity_review_required"])
        self.assertIsNone(second["shared_person_code"])

    def test_legacy_personnel_requires_explicit_review_and_keeps_native_link(self):
        employee = frappe.get_doc({
            "doctype": "Employee", "company": self.company, "first_name": self.payload["display_name"],
            "gender": "Male", "date_of_birth": "1990-01-01", "date_of_joining": "2025-01-01",
        }).insert()
        legacy = frappe.get_doc({
            "doctype": person_identity.PARTY, "company": self.company, "party_type": "Individual",
            "display_name": self.payload["display_name"], "roles_text": '["Employee"]',
            "national_id": "1234567891", "employee": employee.name,
        }).insert()
        self.assertFalse(legacy.identity_request_key)
        row = party.list_parties(self.company, search=legacy.display_name)["data"][0]
        self.assertTrue(row["can_review_identity"])
        self.assertIsNone(row["shared_person_code"])
        self.assertTrue(party.get_identity_review_options(self.company, legacy.name)["data"]["can_confirm"])
        approved = party.review_person_identity(legacy.name)["data"]
        self.assertTrue(approved["shared_person_code"].startswith(person_identity.SERIES))
        self.assertEqual(party.review_person_identity(legacy.name)["data"], approved)
        legacy.reload()
        self.assertEqual(legacy.national_id, "1234567891")
        self.assertEqual(legacy.employee, employee.name)
        self.assertFalse(legacy.identity_request_key)
        self.assertEqual(person_identity.employee_code(self.company, employee.name), approved["shared_person_code"])
        count = frappe.db.count(person_identity.IDENTITY, {"organization": self.company})
        for employment_status in ("Left", "Active"):
            frappe.db.set_value("Employee", employee.name, "status", employment_status)
            self.assertEqual(personnel._row(legacy)["shared_person_code"], approved["shared_person_code"])
        self.assertEqual(frappe.db.count(person_identity.IDENTITY, {"organization": self.company}), count)

    def test_explicit_review_can_clear_a_name_only_false_match(self):
        first = party.save_party(**self.payload)["data"]
        second = party.save_party(**{**self.payload, "identity_request_id": str(uuid4())})["data"]
        self.assertTrue(second["identity_review_required"])
        values = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        party.save_party(**values, name=second["name"], national_id="1234567891")
        approved = party.review_person_identity(second["name"])["data"]
        self.assertEqual(approved["verification_status"], "Verified")
        self.assertNotEqual(first["shared_person_code"], approved["shared_person_code"])
        self.assertFalse(frappe.db.get_value(person_identity.PARTY, second["name"], "identity_review_required"))

    def test_rejects_direct_identity_assignment_and_unverified_office(self):
        first = party.save_party(**self.payload)["data"]
        doc = frappe.get_doc(person_identity.PARTY, first["name"])
        doc.person_identity = None
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        frappe.db.set_value("ASOUD Company Setup", self.company, "parent_office", "نام فاقد لینک")
        data = party.save_party(**{**self.payload, "identity_request_id": str(uuid4())})["data"]
        self.assertTrue(data["identity_review_required"])
        self.assertIsNone(data["shared_person_code"])
        self.assertEqual(person_identity.profile_codes(self.company, [
            {"company": self.company, "name": first["name"], "person_identity": first["shared_person_code"]},
        ]), {})

    def test_several_party_roles_keep_one_identity(self):
        first = party.save_party(**self.payload)["data"]
        values = {key: value for key, value in self.payload.items() if key not in {"identity_request_id", "roles"}}
        second = party.save_party(**values, name=first["name"], roles=["Employee", "Other"])["data"]
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        self.assertEqual(second["roles"], ["Employee", "Other"])

    def test_multiple_details_remain_independent_for_a_restricted_actor(self):
        setup_tenancy()
        groups = [str(77000000 + (uuid4().int % 2000000)) for _ in range(2)]
        for group in groups:
            frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": group,
                            "group_name": f"آزمایش هویت {group}"}).insert()
        frappe.set_user(MANAGER_USER)
        values = {**self.payload, "roles": ["Other", "Shareholder"], "detail_groups": groups}
        first = party.save_party(**values)["data"]
        second = party.save_party(**values)["data"]
        self.assertTrue(first["shared_person_code"])
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        details = frappe.get_all("ASOUD Floating Detail", filters={"linked_doctype": person_identity.PARTY,
                                                                 "linked_document": first["name"]},
                                 fields=["detail_group", "detail_code"])
        self.assertEqual({row.detail_group for row in details}, set(groups))
        self.assertEqual(len({row.detail_code for row in details}), 2)
        self.assertNotIn(first["shared_person_code"], {row.detail_code for row in details})
        with self.assertRaises(frappe.PermissionError):
            party.review_person_identity(first["name"])

    def test_explicit_verification_and_same_organization_link_with_office_isolation(self):
        setup_tenancy()
        root = frappe.get_doc({"doctype": "Company", "company_name": "ASOUD Identity Test Root",
                               "abbr": "AIT", "default_currency": "USD", "is_group": 1}).insert().name
        frappe.db.set_value("Company", self.company, "parent_company", root)
        frappe.db.set_value("Company", SECOND_COMPANY, "parent_company", root)
        if not frappe.db.exists("ASOUD Company Setup", SECOND_COMPANY):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": SECOND_COMPANY,
                            "office_type": "Legal"}).insert()
        # A valid, generated checksum, with no operational person involved.
        digits = "123456789"
        remainder = sum(int(value) * (10 - index) for index, value in enumerate(digits)) % 11
        national_id = digits + str(remainder if remainder < 2 else 11 - remainder)
        source = party.save_party(**self.payload, national_id=national_id)["data"]
        with self.assertRaises(frappe.ValidationError):
            party.save_party(**{**self.payload, "company": SECOND_COMPANY}, national_id=national_id)
        second = party.save_party(**{**self.payload, "company": SECOND_COMPANY,
                                      "identity_request_id": str(uuid4())}, national_id=national_id)["data"]
        self.assertTrue(second["identity_review_required"])
        self.assertIsNone(second["shared_person_code"])
        with self.assertRaises(frappe.ValidationError):
            party.review_person_identity(second["name"], source["name"])
        verified = party.review_person_identity(source["name"])["data"]
        self.assertEqual(verified["verification_status"], "Verified")
        options = party.get_identity_review_options(SECOND_COMPANY, second["name"])["data"]
        self.assertFalse(options["can_confirm"])
        self.assertEqual([row["profile"] for row in options["sources"]], [source["name"]])
        frappe.set_user(SYSTEM_APPROVER_USER)
        with self.assertRaises(frappe.PermissionError):
            party.review_person_identity(second["name"], source["name"])
        with self.assertRaises(frappe.PermissionError):
            party.get_identity_review_options(SECOND_COMPANY, second["name"])
        frappe.set_user("Administrator")
        self.assertEqual(party.review_person_identity(second["name"], source["name"])["data"], verified)
        self.assertEqual(frappe.db.get_value(person_identity.PARTY, second["name"], "company"), SECOND_COMPANY)
        result = party.list_parties(SECOND_COMPANY, search=verified["shared_person_code"])["data"]
        self.assertEqual([row["name"] for row in result], [second["name"]])
        doc = frappe.get_doc(person_identity.PARTY, source["name"])
        doc.national_id = None
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        # Detach the second office from the approved hierarchy; don't rewrite
        # either profile and don't show a code from the now-unrelated scope.
        frappe.db.set_value("Company", SECOND_COMPANY, "parent_company", None)
        self.assertEqual(party.list_parties(SECOND_COMPANY, search=verified["shared_person_code"])["data"], [])

    def test_offline_receipt_stores_minimal_result_and_rechecks_access(self):
        method = "asoud_erp.api.v1.party.save_party"
        key = uuid4().hex
        first = sync.execute_mutation(key, method, self.payload)["data"]
        second = sync.execute_mutation(key, method, self.payload)["data"]
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        stored = frappe.db.get_value("ASOUD API Request", key, "response_json")
        self.assertNotIn(first["shared_person_code"], stored)
        self.assertNotIn("national_id", stored)
        self.assertIsNone(party.replay_person_registration(
            {**self.payload, "identity_request_id": str(uuid4())}, {"name": first["name"]},
        ))

    def test_keyless_offline_registration_has_one_code_and_minimal_receipt(self):
        method = "asoud_erp.api.v1.party.save_party"
        payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        key = uuid4().hex
        first = sync.execute_mutation(key, method, payload)["data"]
        second = sync.execute_mutation(key, method, payload)["data"]
        self.assertTrue(first["shared_person_code"].startswith(person_identity.SERIES))
        self.assertEqual((second["name"], second["shared_person_code"]),
                         (first["name"], first["shared_person_code"]))
        stored = frappe.db.get_value("ASOUD API Request", key, "response_json")
        self.assertNotIn(first["shared_person_code"], stored)
        self.assertNotIn("national_id", stored)

    def test_new_office_uses_registered_group_link_not_text(self):
        root = frappe.get_doc({"doctype": "Company", "company_name": "ASOUD Identity Registered Group",
                               "abbr": "AIRG", "default_currency": "IRR", "is_group": 1}).insert().name
        frappe.get_doc({"doctype": "ASOUD Company Setup", "company": root,
                        "office_type": "Legal", "parent_office": "ندارد"}).insert()
        self.assertIn(root, [row["id"] for row in setup.get_office_organization_options()["data"]])
        invalid = "متن گروه نامعتبر"
        with self.assertRaises(frappe.ValidationError):
            setup.save_office("Legal", "دفتر آزمایشی نامعتبر", parent_company=invalid)
        office = setup.save_office("Legal", "دفتر آزمایشی هویت", parent_company=root)["data"]["company"]
        self.assertEqual(frappe.db.get_value("Company", office, "parent_company"), root)
        self.assertEqual(person_identity.organization_for(office, *person_identity._structure()), root)
        with self.assertRaises(frappe.ValidationError):
            setup.save_office("Legal", office, company=office, parent_company=root)
