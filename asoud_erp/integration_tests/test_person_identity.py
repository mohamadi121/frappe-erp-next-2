from uuid import uuid4

import frappe

from asoud_erp.api.v1 import account, detail_group, floating_detail, forms, party, personnel, setup, sync
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    MANAGER_USER,
    SECOND_COMPANY,
    SYSTEM_APPROVER_USER,
    setup_tenancy,
)
from asoud_erp.services import person_identity
from asoud_erp.services.personnel_employee import profile_revision


class TestPersonIdentity(APITestCase):
    def setUp(self):
        super().setUp()
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, "parent_office", "")
        self.group = party._default_group_for_role("Employee")
        if not self.group:
            self.group = frappe.get_doc({"doctype": "ASOUD Detail Group",
                "group_code": str(86000000 + uuid4().int % 1000000),
                "group_name": f"تفصیلی آزمایشی {uuid4().hex[:8]}",
                "party_role": "Employee"}).insert().name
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
        code = frappe.db.get_value("ASOUD Floating Detail", {
            "linked_doctype": person_identity.PARTY, "linked_document": first["name"],
        }, "detail_code")
        self.assertEqual(first["shared_person_code"], code)
        self.assertTrue(code.isdigit())
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        self.assertFalse(first.get("employee"))
        with self.assertRaises(frappe.ValidationError):
            party.save_party(**{**self.payload, "display_name": "نام تغییر کرده"})
        updated_payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        completed = party.save_party(
            **updated_payload, name=first["name"], revision=profile_revision(frappe.get_doc(person_identity.PARTY, first["name"])), employee_gender="Male",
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
        identity = frappe.db.get_value(person_identity.PARTY, first["name"], "person_identity")
        self.assertFalse(identity.startswith(person_identity.SERIES))
        self.assertEqual(frappe.db.get_value(person_identity.IDENTITY, identity,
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

    def test_personnel_cursor_returns_complete_office_list(self):
        created = [
            party.save_party(**{
                **self.payload, "display_name": f"پرسنل آزمایشی {uuid4().hex}",
                "identity_request_id": str(uuid4()),
            })["data"]["name"]
            for _ in range(3)
        ]
        expected = [row["id"] for row in personnel.list_personnel(self.company)["data"]["rows"]]
        ids = []
        cursor = None
        for _ in range(len(expected) + 1):
            page = personnel.list_personnel(self.company, limit_page_length=2, after=cursor)["data"]
            self.assertLessEqual(len(page["rows"]), 2)
            ids.extend(row["id"] for row in page["rows"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
            tail = page["rows"][-1]
            partition = "employee" if tail["employee_id"] else "legacy"
            self.assertEqual(cursor, f"{partition}:{tail['employee_id'] or tail['id']}")
        self.assertIsNone(cursor)
        self.assertEqual(ids, expected)
        self.assertTrue(set(created).issubset(ids))

    def test_completing_personnel_copies_personal_fields_and_keeps_code(self):
        created = party.save_party(**self.payload)["data"]
        name = created["name"]
        detail = personnel.get_personnel(name)["data"]
        personal = {"marital_status": "Single", "blood_group": "O+",
                    "emergency_contact_name": "مریم", "emergency_phone": "۰۹۱۲۱۲۳۴۵۶۷",
                    "emergency_relation": "خواهر"}
        personnel.update_personnel(name, personal, detail["revision"], "pending-to-employee-01")
        payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        completed = party.save_party(
            **payload, name=name, revision=profile_revision(frappe.get_doc(person_identity.PARTY, name)), employee_gender="Male", birth_date="1990-01-01",
            date_of_joining="2025-01-01",
        )["data"]
        self.assertTrue(completed["employee"])
        self.assertEqual(completed["shared_person_code"], created["shared_person_code"])
        reloaded = personnel.get_personnel(name)["data"]["profile"]
        personal["emergency_phone"] = "09121234567"
        self.assertEqual({key: reloaded[key] for key in personal}, personal)

    def test_party_edit_round_trips_compound_employee_names(self):
        created = party.save_party(**{
            **self.payload, "display_name": "محمد رضا نوری زاده",
            "first_name": "محمد رضا", "last_name": "نوری زاده",
            "employee_gender": "Male", "birth_date": "1990-01-01",
            "date_of_joining": "2025-01-01",
        })["data"]
        details = personnel.get_personnel(created["name"])["data"]["profile"]
        self.assertEqual((details["first_name"], details["last_name"]), ("محمد رضا", "نوری زاده"))
        row = next(item for item in party.list_parties(self.company, search="نوری زاده")["data"]
                   if item["name"] == created["name"])
        self.assertEqual((row["first_name"], row["last_name"]), ("محمد رضا", "نوری زاده"))
        edited = party.save_party(
            name=created["name"], revision=profile_revision(frappe.get_doc(person_identity.PARTY, created["name"])), company=self.company, party_type="Individual", roles=["Employee"],
            display_name="محمد امین نوری زاده", first_name="محمد امین", last_name="نوری زاده",
            employee_gender="Male", birth_date="1990-01-01", date_of_joining="2025-01-01",
        )["data"]
        self.assertEqual(edited["employee"], created["employee"])
        self.assertEqual(edited["shared_person_code"], created["shared_person_code"])
        self.assertEqual((edited["first_name"], edited["last_name"]), ("محمد امین", "نوری زاده"))

    def test_inventory_flags_legacy_person_without_allocating_or_merging(self):
        from asoud_erp.services.person_identity_audit import mapping_report

        payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        first = party.save_party(**payload)["data"]
        second = party.save_party(**payload)["data"]
        self.assertNotEqual(first["name"], second["name"])
        self.assertIsNone(second["shared_person_code"])
        report = mapping_report()
        self.assertIn(second["name"], report["by_reason"]["no_linked_detail"])
        self.assertIn(second["name"], report["by_reason"]["manual_review"])
        self.assertIn(tuple(sorted((first["name"], second["name"]))),
                      report["possible_duplicate_groups"])
        self.assertFalse(frappe.db.get_value(person_identity.PARTY, second["name"], "person_identity"))
        self.assertFalse(frappe.db.exists("ASOUD Floating Detail", {
            "linked_doctype": person_identity.PARTY, "linked_document": second["name"],
        }))

    def test_registration_without_identity_key_still_issues_a_code(self):
        payload = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        first = party.save_party(**payload)["data"]
        second = party.save_party(**payload)["data"]
        self.assertTrue(first["shared_person_code"].isdigit())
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
        key = {"linked_doctype": person_identity.PARTY, "linked_document": legacy.name}
        saved = party.save_party(company=self.company, name=legacy.name, revision=profile_revision(frappe.get_doc(person_identity.PARTY, legacy.name)), display_name=legacy.display_name,
            party_type="Individual", roles=["Employee"], national_id=legacy.national_id)["data"]
        self.assertIsNone(saved["shared_person_code"])
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", key), 0)
        floating_detail.create_floating_detail(
            legacy.display_name, "Employee", self.group, person_identity.PARTY, legacy.name,
        )
        code = frappe.db.get_value("ASOUD Floating Detail", key, "detail_code")
        self.assertEqual(person_identity.employee_code(self.company, employee.name), code)
        self.assertTrue(party.get_identity_review_options(self.company, legacy.name)["data"]["can_confirm"])
        approved = party.review_person_identity(legacy.name)["data"]
        self.assertEqual(approved["shared_person_code"], code)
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

    def test_editing_a_person_without_a_detail_refuses_a_chosen_group_but_saves(self):
        legacy = frappe.get_doc({
            "doctype": person_identity.PARTY, "company": self.company, "party_type": "Individual",
            "display_name": f"بدون تفصیلی {uuid4().hex[:8]}", "roles_text": '["Other"]',
        }).insert()
        key = {"linked_doctype": person_identity.PARTY, "linked_document": legacy.name}
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", key), 0)
        with self.assertRaises(frappe.ValidationError):
            party.save_party(company=self.company, name=legacy.name, revision=profile_revision(frappe.get_doc(person_identity.PARTY, legacy.name)), display_name=legacy.display_name,
                             party_type="Individual", roles=["Other"], primary_role="Other",
                             detail_group=self.group)
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", key), 0)
        saved = party.save_party(company=self.company, name=legacy.name, revision=profile_revision(frappe.get_doc(person_identity.PARTY, legacy.name)), display_name=legacy.display_name,
                                 party_type="Individual", roles=["Other"])["data"]
        self.assertEqual(saved["name"], legacy.name)
        self.assertIsNone(saved["shared_person_code"])
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", key), 0)

    def test_explicit_review_can_clear_a_name_only_false_match(self):
        first = party.save_party(**self.payload)["data"]
        second = party.save_party(**{**self.payload, "identity_request_id": str(uuid4())})["data"]
        self.assertTrue(second["identity_review_required"])
        values = {key: value for key, value in self.payload.items() if key != "identity_request_id"}
        party.save_party(**values, name=second["name"], revision=profile_revision(frappe.get_doc(person_identity.PARTY, second["name"])), national_id="1234567891")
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
        self.assertEqual(person_identity.profile_identities(self.company, [
            {"company": self.company, "name": first["name"],
             "person_identity": frappe.db.get_value(person_identity.PARTY, first["name"], "person_identity")},
        ]), {})

    def test_several_party_roles_keep_one_identity(self):
        customer_group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
        frappe.db.set_single_value("Selling Settings", "customer_group", customer_group)
        first = party.save_party(**self.payload)["data"]
        values = {key: value for key, value in self.payload.items() if key not in {"identity_request_id", "roles"}}
        second = party.save_party(**values, name=first["name"], revision=profile_revision(frappe.get_doc(person_identity.PARTY, first["name"])), roles=["Employee", "Supplier", "Customer"])["data"]
        self.assertEqual(first["shared_person_code"], second["shared_person_code"])
        self.assertEqual(second["roles"], ["Employee", "Supplier", "Customer"])
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": person_identity.PARTY, "linked_document": first["name"],
        }), 1)
        with self.assertRaises(frappe.ValidationError):
            floating_detail.create_floating_detail(
                "تفصیلی دوم", "Employee", self.group, person_identity.PARTY, first["name"],
            )

    def test_one_detail_is_used_by_two_explicitly_mapped_ledger_accounts(self):
        first = party.save_party(**self.payload)["data"]
        code = first["shared_person_code"]
        accounts = set(frappe.get_all("Account", filters={"company": self.company, "is_group": 0},
                                      pluck="name", limit=2))
        self.assertEqual(len(accounts), 2)
        for ledger in accounts:
            detail_group.save_account_mapping(self.company, ledger, self.group)
        rows = account.list_accounts(self.company)["data"]
        for ledger in accounts:
            self.assertTrue(any(row["name"] == f"DETAIL::{code}::{ledger}" for row in rows))
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {"detail_code": code}), 1)

    def test_overlapping_group_ranges_skip_a_globally_assigned_code(self):
        base = 90000000 + (uuid4().int % 100000 * 3)
        groups = [frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": str(base + i),
                                 "group_name": f"بازهٔ آزمایشی {base + i}"}).insert().name
                  for i in range(2)]
        create = floating_detail.create_floating_detail
        self.assertEqual(create("تفصیلی اول", "Other", groups[0])["data"]["detail_code"], str(base))
        self.assertEqual(create("تفصیلی دوم", "Other", groups[1])["data"]["detail_code"], str(base + 1))
        self.assertEqual(create("تفصیلی سوم", "Other", groups[0])["data"]["detail_code"], str(base + 2))

    def test_registration_assigns_the_selected_chart_id_without_guessing_by_title(self):
        from asoud_erp.api.v1 import organization

        prefix = uuid4().hex[:8]
        department = frappe.get_doc({"doctype": "Department", "company": self.company,
            "department_name": f"واحد آزمون {prefix}", "is_group": 0}).insert().name
        chart = organization.get_chart(self.company)["data"]
        keys = [f"P{prefix}A", f"P{prefix}B"]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"],
            *({"code": key, "title": f"جایگاه آزمون {prefix}", "department_id": department}
              for key in keys),
        ]})
        args = {**self.payload, "department": department, "position_code": keys[1],
                "employee_gender": "Male", "birth_date": "1990-01-01", "date_of_joining": "2025-01-01"}
        first = party.save_party(**args)["data"]
        self.assertEqual(party.save_party(**args)["data"]["name"], first["name"])
        row = next(item for item in personnel.list_personnel(self.company)["data"]["rows"]
                   if item["id"] == first["name"])
        self.assertEqual((row["department"], row["position_id"]), (department, keys[1]))
        detail = personnel.get_personnel(first["name"])["data"]["profile"]
        self.assertEqual(detail["position_id"], row["position_id"])
        self.assertEqual(detail["department_label"], row["department_label"])

    def test_multiple_details_remain_independent_for_a_restricted_actor(self):
        setup_tenancy()
        groups = [str(77000000 + (uuid4().int % 2000000)) for _ in range(2)]
        for group in groups:
            frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": group,
                            "group_name": f"آزمایش هویت {group}"}).insert()
        first = party.save_party(**{**self.payload, "roles": ["Other"], "detail_groups": groups[:1]})["data"]
        # Simulate already-existing historical ambiguity without making a
        # second detail through the production API.
        old = floating_detail.create_floating_detail("تفصیلی تاریخی", "Other", groups[1])["data"]
        frappe.db.set_value("ASOUD Floating Detail", old["name"], {
            "linked_doctype": person_identity.PARTY, "linked_document": first["name"],
        })
        frappe.set_user(MANAGER_USER)
        row = party.list_parties(self.company, search=self.payload["display_name"])["data"][0]
        self.assertIsNone(row["shared_person_code"])
        self.assertTrue(row["code_review_required"])
        details = frappe.get_all("ASOUD Floating Detail", filters={"linked_doctype": person_identity.PARTY,
                                                                 "linked_document": first["name"]},
                                 fields=["detail_group", "detail_code"])
        self.assertEqual({row.detail_group for row in details}, set(groups))
        self.assertEqual(len({row.detail_code for row in details}), 2)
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
        linked = party.review_person_identity(second["name"], source["name"])["data"]
        self.assertEqual(linked["verification_status"], verified["verification_status"])
        self.assertEqual(linked["shared_person_code"], verified["shared_person_code"])
        self.assertEqual(frappe.db.get_value(person_identity.PARTY, second["name"], "person_identity"),
                         frappe.db.get_value(person_identity.PARTY, source["name"], "person_identity"))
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
        self.assertTrue(first["shared_person_code"].isdigit())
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
        same = setup.save_office("Legal", office, company=office, parent_company=root)["data"]
        self.assertEqual(same["parent_company"], root)
        frappe.get_doc({"doctype": "ASOUD Party Profile", "party_type": "Individual",
                        "display_name": "پرونده آزمایشی عضو گروه", "roles_text": "[]",
                        "company": office}).insert()
        with self.assertRaises(frappe.ValidationError):
            setup.save_office("Legal", office, company=office, parent_company="")
        self.assertEqual(frappe.db.get_value("Company", office, "parent_company"), root)
