"""Integration tests for Employment Contracts API (template builder and issuance)."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import employment_contracts as api
from asoud_erp.integration_tests.fixtures import APITestCase, company, publish_test_contract_template
from asoud_erp.integration_tests.tenancy import (
    EMPLOYEE_A_USER,
    EMPLOYEE_B_USER,
    HR_MANAGER_USER,
    setup_tenancy,
)
from asoud_erp.services.employment_contract import DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS


class TestEmploymentContracts(APITestCase):
    def test_issuance_requires_valid_published_revisions_and_does_not_create_templates(self):
        office = company()
        employee = frappe.db.get_value("Employee", {"company": office, "status": "Active"}, "name")
        form_name = api._template_name(office)
        frappe.db.savepoint("unpublished_contract")
        try:
            if frappe.db.exists("ASOUD Form", form_name):
                frappe.db.set_value("ASOUD Form", form_name, "active_revision", None)
            before = frappe.db.count("ASOUD Form", {"name": form_name})
            state = api.get_contract_template(office, published_only=1)["data"]
            self.assertEqual((state["is_published"], state["can_edit_template"], state["clauses"]), (False, True, []))
            with self.assertRaisesRegex(frappe.ValidationError, "قالب معتبر"):
                api.prepare_contract(office, employee)
            with self.assertRaisesRegex(frappe.ValidationError, "قالب معتبر"):
                api.save_contract_draft(office, employee, nowdate())
            self.assertEqual(frappe.db.count("ASOUD Form", {"name": form_name}), before)

            api.save_contract_template(office, DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS)
            with self.assertRaisesRegex(frappe.ValidationError, "قالب معتبر"):
                api.save_contract_draft(office, employee, nowdate())
            published = api.publish_contract_template(office)["data"]
            draft = api.save_contract_draft(office, employee, nowdate(),
                                            template_version=published["version"])["data"]
            self.assertTrue(draft["published_revision"])
            other_clauses = [{"id": "second", "title": "عنوان پیش‌نویس", "body": "متن پیش‌نویس"}]
            api.save_contract_template(office, other_clauses, [])
            active = api.get_contract_template(office, published_only=1)["data"]
            self.assertEqual(active["published_revision"], draft["published_revision"])
            self.assertEqual(len(active["clauses"]), len(DEFAULT_CLAUSES))
            api.publish_contract_template(office)
            revised = api.save_contract_draft(office, employee, nowdate(), contract_id=draft["contract_id"],
                                               revision=draft["revision"], template_version=published["version"])["data"]
            self.assertEqual(revised["published_revision"], draft["published_revision"])
            current = frappe.db.get_value("ASOUD Form", form_name, "active_revision")
            frappe.db.set_value("ASOUD Form Revision", current, "schema_json", '{"clauses":[]}')
            with self.assertRaisesRegex(frappe.ValidationError, "قالب معتبر"):
                api.prepare_contract(office, employee)
        finally:
            frappe.db.rollback(save_point="unpublished_contract")

    def test_issued_contract_overlap_confirmation_and_duplicate_are_employee_scoped(self):
        tenant = setup_tenancy()
        office, employee = tenant["first"], tenant["employee_a"]
        publish_test_contract_template(office)
        before = frappe.db.count("Contract", {"party_type": "Employee", "party_name": employee})
        days = nowdate()
        first = api.save_contract_draft(office, employee, days, add_days(days, 14),
                                        client_id=uuid4().hex)["data"]["contract_id"]
        request = dict(company=office, employee=employee, start_date=add_days(days, 7),
                       end_date=add_days(days, 21), client_id=uuid4().hex)
        warning = api.save_contract_draft(**request)["data"]
        self.assertTrue(warning["requires_overlap_confirmation"])
        self.assertEqual([row["name"] for row in warning["overlapping_contracts"]], [first])
        self.assertEqual(frappe.db.count("Contract", {"party_type": "Employee", "party_name": employee}), before + 1)
        changed = api.save_contract_draft(**(request | {"end_date": add_days(days, 22)}),
                                          overlap_confirmation=warning["overlap_token"])["data"]
        self.assertNotEqual(changed["overlap_token"], warning["overlap_token"])
        confirmed = api.save_contract_draft(**request, overlap_confirmation=warning["overlap_token"])["data"]
        self.assertEqual(api.save_contract_draft(**request)["data"]["contract_id"], confirmed["contract_id"])
        with self.assertRaisesRegex(frappe.ValidationError, "همین تاریخ"):
            api.save_contract_draft(**(request | {"client_id": uuid4().hex}))
        rows = api.list_contracts(office, employee=employee)["data"]
        self.assertTrue(all(row["employee"] == employee for row in rows))
        with self.assertRaises(frappe.PermissionError):
            api.list_contracts(office, employee=tenant["employee_b"])

    def test_personal_documents_use_beneficiary_and_existing_contract_access(self):
        from frappe.utils.file_manager import save_file

        from asoud_erp.api.v1 import personnel_file, workflow_request

        tenant = setup_tenancy()
        office, employee = tenant["first"], tenant["employee_a"]
        today = nowdate()
        frappe.set_user("Administrator")
        publish_test_contract_template(office)

        def personal(**kwargs):
            return workflow_request.list_my_requests(company=office, workspace=2, **kwargs)

        frappe.set_user(HR_MANAGER_USER)
        contract = api.save_contract_draft(office, employee, today, add_days(today, 30),
                                          client_id=uuid4().hex)["data"]["contract_id"]
        draft = api.save_contract_draft(office, employee, add_days(today, 31), add_days(today, 90),
                                       client_id=uuid4().hex)["data"]["contract_id"]
        number = api.finalize_contract(contract)["data"]["contract_number"]
        # The operational API still resolves the same record for its issuer.
        self.assertEqual(api.get_contract(contract)["data"]["contract_number"], number)
        private_file = save_file(f"{uuid4().hex}.txt", b"synthetic contract",
                                 "Contract", contract, is_private=1)
        self.addCleanup(private_file.delete, ignore_permissions=True)
        doc_id = f"contract:{contract}"
        self.assertNotIn(doc_id, {item["name"] for item in personal()["data"]})
        with self.assertRaises(frappe.PermissionError):
            personal(document_id=doc_id)

        frappe.set_user(EMPLOYEE_A_USER)
        matching = personal(search=number, type_key="contract", date_from=today, date_to=today,
                            valid_on=today, limit_page_length=1)
        self.assertEqual(matching["meta"]["total"], 1)
        self.assertEqual(matching["data"][0]["name"], doc_id)
        self.assertGreaterEqual(matching["meta"]["counts"]["resolved"], 1)
        self.assertEqual(personal(search=number, limit_start=1, limit_page_length=1)["data"], [])
        self.assertEqual(personal(document_id=doc_id)["data"][0]["filename"], private_file.file_name)
        self.assertEqual(personnel_file.get_contract_file(contract)["data"]["filename"], private_file.file_name)
        with self.assertRaises(frappe.PermissionError):
            personal(document_id=f"contract:{draft}")
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_contract_file(draft)

        frappe.set_user(EMPLOYEE_B_USER)
        with self.assertRaises(frappe.PermissionError):
            personal(document_id=doc_id)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_contract_file(contract)

    def test_addendum_uses_effective_clause_overlay_and_rejects_same_day_conflict(self):
        from frappe.utils import getdate

        from asoud_erp.api.v1.personnel_file import _contracts
        from asoud_erp.services.employment_contract import contract_terms_at

        tenancy = setup_tenancy()
        frappe.set_user("Administrator")
        comp = company()
        employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        start, end = add_days(nowdate(), -10), add_days(nowdate(), 30)
        past, today, future = add_days(nowdate(), -2), nowdate(), add_days(nowdate(), 3)
        publish_test_contract_template(comp)
        parent = api.save_contract_draft(comp, employee, start, end, work_location="دفتر مبنا",
                                         client_id=uuid4().hex)["data"]["contract_id"]
        api.finalize_contract(parent)
        original = api.get_contract_print(parent)["data"]["html"]

        def draft(date, changes, key=None, **extra):
            return api.save_contract_draft(comp, employee, date, client_id=key or uuid4().hex,
                addendum={"parent": parent, "reason": "توافق آزمایشی", "changes": changes}, **extra)["data"]["contract_id"]

        def values():
            return {row["key"]: row["value"] for row in api.get_contract(parent)["data"]["addendum_fields"]}

        with self.assertRaises(frappe.ValidationError):
            draft(add_days(end, 1), {"work_hours": 35})
        with self.assertRaises(frappe.ValidationError):
            draft(today, {"work_hours": 35}, end_date=end)
        with self.assertRaises(frappe.PermissionError):
            api.save_contract_draft(tenancy["second"], tenancy["employee_b"], today, client_id=uuid4().hex,
                addendum={"parent": parent, "reason": "آزمون جداسازی دفاتر", "changes": {"work_hours": 40}})
        key = uuid4().hex
        first = draft(past, {"work_location": "دفتر اول", "work_hours": "۳۵"}, key)
        self.assertEqual(draft(past, {"work_location": "دفتر اول", "work_hours": 35}, key), first)
        self.assertEqual(draft(past, {"work_location": "دفتر اول", "work_hours": 35}), first)
        self.assertEqual(values()["work_location"], "دفتر مبنا")
        api.finalize_contract(first)
        self.assertEqual(values()["work_location"], "دفتر اول")
        changes = api.get_contract(first)["data"]["addendum"]["changes"]
        self.assertEqual(changes["work_location"], {"old": "دفتر مبنا", "new": "دفتر اول"})

        second = draft(today, {"work_hours": 30, "payroll.base_salary": 86420975})
        api.finalize_contract(second)
        self.assertEqual(values()["work_hours"], 30)
        self.assertEqual(values()["work_location"], "دفتر اول")
        self.assertEqual(api.get_contract(second)["data"]["addendum"]["changes"]["work_hours"]["old"], 35)
        same_day_other = draft(today, {"work_conditions": "دورکاری"})
        api.finalize_contract(same_day_other)
        clash = draft(today, {"work_hours": 22})
        with self.assertRaisesRegex(frappe.ValidationError, "همین تاریخ اثر"):
            api.finalize_contract(clash)
        self.assertEqual(frappe.db.get_value("Contract", clash, "docstatus"), 0)
        pending_future = draft(future, {"work_hours": 28})
        api.finalize_contract(pending_future)
        self.assertEqual(values()["work_hours"], 30)
        effective = contract_terms_at({}, api._contract_addenda(comp, employee, parent), str(future))
        self.assertEqual((effective["work_hours"], effective["work_location"]), (28, "دفتر اول"))
        self.assertEqual(api.get_contract_print(parent)["data"]["html"], original)
        self.assertEqual(str(frappe.db.get_value("Employee", employee, "contract_end_date")), str(end))
        rows = {r["name"]: r for r in _contracts(frappe.get_doc("Employee", employee), getdate())}
        self.assertEqual((rows[second]["state"], rows[second]["addendum_of"], rows[parent]["state"]),
                         ("addendum", parent, "active"))
        self.assertIn("86420975", api.get_contract_print(second)["data"]["html"])
        financial_draft = draft(future, {"payroll.base_salary": 2000})
        frappe.set_user(HR_MANAGER_USER)
        self.assertNotIn("86420975", api.get_contract_print(second)["data"]["html"])
        self.assertNotIn("payroll.base_salary", values())
        with self.assertRaises(frappe.PermissionError):
            draft(today, {"payroll.base_salary": 1000})
        with self.assertRaises(frappe.PermissionError):
            api.finalize_contract(financial_draft)

    def test_renewal_uses_existing_issuance_without_rewriting_the_parent(self):
        from uuid import uuid4

        from frappe.utils import add_days, getdate

        from asoud_erp.api.v1.personnel_file import _contracts

        foreign = setup_tenancy()["employee_b"]
        frappe.set_user("Administrator")
        comp = company()
        employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        start, end = add_days(nowdate(), -2), add_days(nowdate(), 10)
        publish_test_contract_template(comp)
        parent = api.save_contract_draft(comp, employee, start, end, client_id=uuid4().hex)["data"]["contract_id"]
        with self.assertRaises(frappe.ValidationError):
            api.save_contract_draft(comp, employee, add_days(end, 1), add_days(end, 10),
                                    client_id=uuid4().hex, renewed_from=parent)
        number = api.finalize_contract(parent)["data"]["contract_number"]
        before = api.get_contract_print(parent)["data"]["html"]
        options = dict(company=comp, employee=employee, renewed_from=parent, client_id=uuid4().hex,
                       start_date=add_days(end, 1), end_date=add_days(end, 10))
        with self.assertRaises(frappe.ValidationError):
            api.save_contract_draft(**(options | {"start_date": end}))
        child = api.save_contract_draft(**options)["data"]["contract_id"]
        self.assertEqual(api.save_contract_draft(**options)["data"]["contract_id"], child)
        with self.assertRaises(frappe.ValidationError):
            api.save_contract_draft(**(options | {"client_id": uuid4().hex}))
        with self.assertRaises(frappe.PermissionError):
            api.save_contract_draft(**(options | {"employee": foreign}))
        rows = {row["name"]: row for row in _contracts(frappe.get_doc("Employee", employee), getdate())}
        self.assertEqual((rows[child]["renewed_from"], rows[child]["state"], rows[parent]["state"]),
                         (parent, "draft", "active"))
        issued = api.finalize_contract(child)["data"]["contract_number"]
        self.assertIn(number, api.get_contract_print(child)["data"]["html"])
        self.assertEqual(api.get_contract_print(parent)["data"]["html"], before)
        rows = {row["name"]: row for row in _contracts(frappe.get_doc("Employee", employee), getdate())}
        self.assertEqual((rows[child]["state"], rows[child]["number"]), ("upcoming", issued))
        effective = {row["name"]: row for row in _contracts(
            frappe.get_doc("Employee", employee), getdate(add_days(end, 1)))}
        self.assertEqual((effective[parent]["state"], effective[child]["state"]), ("expired", "active"))
        self.assertEqual(str(frappe.db.get_value("Employee", employee, "contract_end_date")), str(end))
        next_draft = api.save_contract_draft(comp, employee, add_days(end, 11), add_days(end, 20),
                                             client_id=uuid4().hex, renewed_from=child)["data"]
        self.assertEqual(next_draft["renewed_from"], child)

    def test_final_print_preserves_letterhead_snapshot(self):
        from uuid import uuid4

        frappe.set_user("Administrator")
        comp = company()
        previous = frappe.db.get_value("Company", comp, "default_letter_head")
        head = frappe.get_doc({"doctype": "Letter Head", "letter_head_name": uuid4().hex,
                               "source": "HTML", "content": "<p>ORIGINAL-LETTERHEAD</p>"}).insert()
        try:
            frappe.db.set_value("Company", comp, "default_letter_head", head.name)
            publish_test_contract_template(comp)
            employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
            draft = api.save_contract_draft(comp, employee, nowdate(), client_id=uuid4().hex)["data"]
            api.finalize_contract(draft["contract_id"])
            before = api.get_contract_print(draft["contract_id"])["data"]
            frappe.db.set_value("Letter Head", head.name, "content", "<p>CHANGED-LETTERHEAD</p>")
            after = api.get_contract_print(draft["contract_id"])["data"]
            self.assertEqual(before, after)
            self.assertIn("ORIGINAL-LETTERHEAD", after["html"])
            self.assertNotIn("CHANGED-LETTERHEAD", after["html"])
        finally:
            frappe.db.set_value("Company", comp, "default_letter_head", previous)
            frappe.delete_doc("Letter Head", head.name, ignore_permissions=True)

    def test_client_salary_tampering_is_ignored(self):
        import json
        from uuid import uuid4

        frappe.set_user(HR_MANAGER_USER)
        comp = company()
        employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        publish_test_contract_template(comp)
        draft = api.save_contract_draft(comp, employee, "2020-01-01",
                                        salary_values={"payroll.base_salary": 999999999999,
                                                       "payroll.housing": 888888888888},
                                        client_id=uuid4().hex)["data"]
        encoded = frappe.db.get_value("ASOUD Form Entry", {"reference_name": draft["contract_id"]}, "values_json")
        values = json.loads(encoded)["salary_values"]
        self.assertNotIn(999999999999, values.values())
        self.assertNotIn("payroll.housing", values)
        assignments = frappe.get_all("Salary Structure Assignment",
                                      filters={"employee": employee, "company": comp, "docstatus": 1,
                                               "from_date": ["<=", "2020-01-01"]},
                                      fields=["base"], order_by="from_date desc, creation desc", limit_page_length=1)
        self.assertEqual(values, {"payroll.base_salary": assignments[0].base} if assignments else {})

    def test_salary_is_masked_in_detail_and_print(self):
        import json
        from uuid import uuid4

        frappe.set_user("Administrator")
        comp = company()
        employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        publish_test_contract_template(comp)
        draft = api.save_contract_draft(comp, employee, nowdate(), client_id=uuid4().hex)["data"]
        entry = frappe.db.get_value("ASOUD Form Entry", {"reference_name": draft["contract_id"]}, "name")
        snapshot = json.loads(frappe.db.get_value("ASOUD Form Entry", entry, "values_json"))
        snapshot.update(salary_table=[{"name": "حقوق", "formatted_amount": "SECRET-SALARY"}],
                        total_monthly=987654321, formatted_total_monthly="SECRET-SALARY")
        frappe.db.set_value("ASOUD Form Entry", entry, "values_json", json.dumps(snapshot))
        frappe.set_user(HR_MANAGER_USER)
        detail = api.get_contract(draft["contract_id"])["data"]
        self.assertEqual(detail["salary_table"], [])
        self.assertEqual(detail["total_monthly"], 0)
        self.assertNotIn("SECRET-SALARY", json.dumps(detail))
        self.assertNotIn("SECRET-SALARY", json.dumps(api.get_contract_print(draft["contract_id"])))
        self.assertNotIn("SECRET-SALARY", json.dumps(api.list_contracts(comp)))

    def test_contract_identity_and_salary_preview_at_the_effective_date(self):
        from uuid import uuid4

        from asoud_erp.services.person_identity import MISSING_CODE, employee_code

        frappe.set_user("Administrator")
        comp = company()
        employee = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        effective = "2040-01-03"
        for starts, amount in (("2040-01-01", 1234567), ("2040-01-04", 7654321)):
            # Synthetic historical projection: no payroll operation is performed.
            frappe.get_doc({"doctype": "Salary Structure Assignment", "name": uuid4().hex,
                            "employee": employee, "company": comp, "from_date": starts,
                            "base": amount, "docstatus": 1}).db_insert()
        publish_test_contract_template(comp)
        preview = api.prepare_contract(comp, employee, start_date=effective)["data"]
        saved = api.save_contract_draft(comp, employee, effective, client_id=uuid4().hex)["data"]
        draft = api.get_contract(saved["contract_id"])["data"]
        def amount(data):
            return next(row["amount"] for row in data["salary_table"] if row["fieldRef"] == "payroll.base_salary")

        self.assertEqual(amount(preview), 1234567)
        self.assertEqual(amount(draft), 1234567)
        expected = employee_code(comp, employee) or MISSING_CODE
        self.assertEqual(draft["employee_code"], expected)
        row = next(row for row in api.list_contracts(comp)["data"] if row["contract_id"] == draft["contract_id"])
        self.assertEqual((row["employee"], row["employee_code"]), (employee, expected))

        # A conflicting start date must not guess which amount to show.
        frappe.get_doc({"doctype": "Salary Structure Assignment", "name": uuid4().hex,
                        "employee": employee, "company": comp, "from_date": "2040-01-01",
                        "base": 2345678, "docstatus": 1}).db_insert()
        ambiguous = api.prepare_contract(comp, employee, start_date=effective)["data"]
        self.assertIsNone(amount(ambiguous))
        self.assertEqual(amount(api.get_contract(saved["contract_id"])["data"]), 1234567)

    def test_hr_manager_has_no_implicit_payroll_permission(self):
        frappe.set_user(HR_MANAGER_USER)
        self.assertFalse(api._has_payroll_permission(company()))
        catalog = api.get_contract_field_catalog(company())["data"]
        payroll = next(row for row in catalog["categories"] if row["key"] == "payroll")
        self.assertFalse(payroll["authorized"])

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_tenancy()

        # Ensure an active HR User exists
        if not frappe.db.exists("User", "asoud.test-hr-user@example.com"):
            user = frappe.get_doc({
                "doctype": "User",
                "email": "asoud.test-hr-user@example.com",
                "first_name": "کارشناس",
                "last_name": "منابع انسانی",
                "send_welcome_email": 0,
                "roles": [{"role": "HR User"}],
            })
            user.flags.ignore_permissions = True
            user.insert()

            perm = frappe.get_doc({
                "doctype": "User Permission",
                "user": "asoud.test-hr-user@example.com",
                "allow": "Company",
                "for_value": company(),
                "apply_to_all_doctypes": 1,
            })
            perm.flags.ignore_permissions = True
            perm.insert()

        if not frappe.db.exists("Employee", {"user_id": "asoud.test-hr-user@example.com"}):
            emp = frappe.get_doc({
                "doctype": "Employee",
                "first_name": "کارشناس",
                "last_name": "منابع انسانی",
                "user_id": "asoud.test-hr-user@example.com",
                "company": company(),
                "status": "Active",
                "gender": "Male",
                "date_of_birth": "1990-01-01",
                "date_of_joining": nowdate(),
            })
            emp.flags.ignore_permissions = True
            emp.insert()

        frappe.db.commit()

    def test_unauthorized_user_is_denied(self):
        frappe.set_user(EMPLOYEE_A_USER)
        with self.assertRaises(frappe.PermissionError):
            api.get_contract_template(company())

        with self.assertRaises(frappe.PermissionError):
            api.list_contracts(company())

    def test_hr_user_can_operate_but_cannot_edit_template(self):
        frappe.set_user("asoud.test-hr-user@example.com")

        # Operational HR user CAN view template and field catalog
        res = api.get_contract_template(company())
        self.assertTrue(res["ok"])
        self.assertFalse(res["data"]["can_edit_template"])

        catalog = api.get_contract_field_catalog(company())
        self.assertTrue(catalog["ok"])

        # Operational HR user CANNOT save or publish template!
        with self.assertRaises(frappe.PermissionError):
            api.save_contract_template(company(), DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS)

        with self.assertRaises(frappe.PermissionError):
            api.publish_contract_template(company())

    def test_cross_office_leak_is_prevented(self):
        # User restricted to Company B cannot access Company A's contracts
        frappe.set_user(EMPLOYEE_B_USER)
        with self.assertRaises(frappe.PermissionError):
            api.list_contracts(company())

        with self.assertRaises(frappe.PermissionError):
            api.get_contract_template(company())

    def test_template_versioning_and_snapshot_preservation(self):
        frappe.set_user(HR_MANAGER_USER)
        comp = company()

        # Isolate the template's name, not the shared site's records; real versions,
        # approvals and invoices use the normal Frappe/database paths below.
        template_name = patch.object(api, "_template_name", return_value=uuid4().hex)
        template_name.start()
        self.addCleanup(template_name.stop)

        # 1. Designer saves template draft and publishes revision 1
        save_res = api.save_contract_template(comp, DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS)
        self.assertTrue(save_res["ok"])
        template_id = save_res["data"]["template_id"]

        pub1 = api.publish_contract_template(comp, template_id=template_id, change_note="نسخه اول")
        self.assertTrue(pub1["ok"])
        self.assertEqual(pub1["data"]["version"], 1)

        # Find or create an employee in Company A
        emp_name = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        if not emp_name:
            emp = frappe.get_doc({
                "doctype": "Employee",
                "first_name": "تست",
                "last_name": "قرارداد",
                "company": comp,
                "status": "Active",
                "gender": "Male",
                "date_of_birth": "1990-01-01",
                "date_of_joining": nowdate(),
            })
            emp.flags.ignore_permissions = True
            emp.insert()
            emp_name = emp.name

        # 2. Issue a draft contract for this employee
        draft_res = api.save_contract_draft(
            company=comp,
            employee=emp_name,
            start_date=nowdate(),
            contract_type="مدت‌معین",
            salary_values={"payroll.base_salary": 200000000},
            client_id="test-client-draft-1",
        )
        self.assertTrue(draft_res["ok"])
        contract_id = draft_res["data"]["contract_id"]

        # Finalize the contract
        fin_res = api.finalize_contract(contract_id)
        self.assertTrue(fin_res["ok"])
        self.assertEqual(fin_res["data"]["status"], "نهایی")
        official_number = fin_res["data"]["contract_number"]
        self.assertTrue(official_number.startswith("CNT-"))

        # Verify contract snapshot under revision 1
        contract_doc = api.get_contract(contract_id)["data"]
        self.assertEqual(contract_doc["template_version"], 1)
        self.assertEqual(len(contract_doc["rendered_clauses"]), len(DEFAULT_CLAUSES))
        original_clause_text = contract_doc["rendered_clauses"][0]["body"]

        # 3. Designer updates template with new clause and publishes revision 2
        updated_clauses = list(DEFAULT_CLAUSES) + [
            {"id": "clause_new", "title": "ماده جدید آزمایشی", "body": "متن ماده جدید", "order": len(DEFAULT_CLAUSES) + 1}
        ]
        api.save_contract_template(comp, updated_clauses, DEFAULT_SALARY_ROWS)
        pub2 = api.publish_contract_template(comp, template_id=template_id, change_note="نسخه دوم با ماده جدید")
        self.assertEqual(pub2["data"]["version"], 2)

        # 4. HARD RULE: Previously issued contract MUST NOT change!
        contract_after = api.get_contract(contract_id)["data"]
        self.assertEqual(contract_after["template_version"], 1)
        self.assertEqual(len(contract_after["rendered_clauses"]), len(DEFAULT_CLAUSES))
        self.assertEqual(contract_after["rendered_clauses"][0]["body"], original_clause_text)

    def test_list_and_search_contracts(self):
        frappe.set_user(HR_MANAGER_USER)
        comp = company()

        emp_name = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        emp_full_name = frappe.db.get_value("Employee", emp_name, "employee_name")
        publish_test_contract_template(comp)

        draft = api.save_contract_draft(
            company=comp,
            employee=emp_name,
            start_date=nowdate(),
            client_id="test-search-draft",
        )
        self.assertTrue(draft["ok"])

        # List all
        lst = api.list_contracts(comp, status="all")
        self.assertTrue(lst["ok"])
        self.assertGreaterEqual(lst["meta"]["total"], 1)

        # Search by employee name with Arabic characters normalization
        search_query = emp_full_name.replace("ی", "ي").replace("ک", "ك")
        searched = api.list_contracts(comp, search=search_query)
        self.assertTrue(searched["ok"])
        self.assertGreaterEqual(len(searched["data"]), 1)

    def test_print_payload_draft_vs_final(self):
        frappe.set_user(HR_MANAGER_USER)
        comp = company()
        publish_test_contract_template(comp)

        emp_name = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")
        draft = api.save_contract_draft(
            company=comp,
            employee=emp_name,
            start_date=nowdate(),
            client_id="test-print-draft",
        )
        contract_id = draft["data"]["contract_id"]

        print_res = api.get_contract_print(contract_id)
        self.assertTrue(print_res["ok"])
        self.assertTrue(print_res["data"]["is_draft"])
        self.assertEqual(print_res["data"]["draft_banner"], "«پیش‌نویس ـ فاقد اعتبار نهایی»")
        html = print_res["data"]["html"]
        self.assertIn(frappe.db.get_value("Employee", emp_name, "employee_name"), html)
        self.assertIn(comp, html)
        self.assertNotIn("{{company.company_name}}", html)
        self.assertNotIn("{{personnel.employee_name}}", html)

        # After finalization
        api.finalize_contract(contract_id)
        final_print = api.get_contract_print(contract_id)
        self.assertFalse(final_print["data"]["is_draft"])
        self.assertIsNone(final_print["data"]["draft_banner"])
        self.assertTrue(final_print["data"]["contract_number"].startswith("CNT-"))

    def test_finalize_replay_and_double_finalize_rejected(self):
        from uuid import uuid4

        frappe.set_user(HR_MANAGER_USER)
        comp = company()
        emp_name = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")

        key = uuid4().hex
        publish_test_contract_template(comp)
        draft = api.save_contract_draft(
            company=comp,
            employee=emp_name,
            start_date=nowdate(),
            client_id=f"draft-{key}",
        )["data"]
        contract_id = draft["contract_id"]

        # Finalize with request_id
        final = api.finalize_contract(contract_id, request_id=key)["data"]
        self.assertEqual(final["status"], "نهایی")
        self.assertTrue(final["contract_number"].startswith("CNT-"))
        self.assertEqual(final["docstatus"], 1)

        # Replay with same request_id succeeds idempotently
        replay = api.finalize_contract(contract_id, request_id=key)["data"]
        self.assertEqual(replay["contract_number"], final["contract_number"])
        self.assertEqual(replay["status"], final["status"])

        # Double finalize with another key or without key must be rejected
        with self.assertRaises(frappe.ValidationError):
            api.finalize_contract(contract_id, request_id=uuid4().hex)

        with self.assertRaises(frappe.ValidationError):
            api.finalize_contract(contract_id)

    def test_real_workflow_approval_finalizes_and_rejection_gets_no_number(self):
        import json
        from uuid import uuid4

        from asoud_erp.api.v1.workflow_runtime import complete_workflow_task
        from asoud_erp.integration_tests.request_fixtures import make_definition

        comp = company()
        frappe.set_user("Administrator")
        definition, stages = make_definition(comp, approvals=1, fields=[])
        approval = next(stage for stage in stages.values() if stage.stage_type == "Approval")
        config = json.loads(approval.config_json)
        config.update(assignment_type="Role", approver_roles=["System Manager"])
        frappe.db.set_value("ASOUD Workflow Stage", approval.name, "config_json", json.dumps(config))

        frappe.set_user(HR_MANAGER_USER)
        api.save_contract_template(comp, DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS, workflow=definition)
        api.publish_contract_template(comp)

        emp_name = frappe.db.get_value("Employee", {"company": comp, "status": "Active"}, "name")

        for action, expected_status in [("Reject", "ردشده"), ("Approve", "نهایی")]:
            frappe.set_user(HR_MANAGER_USER)
            key = uuid4().hex
            draft = api.save_contract_draft(
                company=comp,
                employee=emp_name,
                start_date=nowdate(),
                client_id=f"wf-draft-{key}",
            )["data"]
            contract_id = draft["contract_id"]

            pending = api.finalize_contract(contract_id, revision=draft["revision"], request_id=key)["data"]
            self.assertEqual(pending["status"], "در جریان")
            self.assertTrue(pending["is_draft"])
            self.assertEqual(pending["contract_number"], "—")

            # Workflow replay while pending
            replay_pending = api.finalize_contract(contract_id, revision=draft["revision"], request_id=key)["data"]
            self.assertEqual(replay_pending["status"], "در جریان")
            self.assertEqual(replay_pending["workflow_instance"], pending["workflow_instance"])

            # Complete workflow task
            instance = pending["workflow_instance"]
            task = frappe.db.get_value(
                "ASOUD Workflow Task",
                {"workflow_instance": instance, "status": "Open"},
                ["name", "assigned_to"],
                as_dict=True,
            )
            self.assertTrue(task)
            frappe.set_user(task.assigned_to or "Administrator")
            complete_workflow_task(task.name, action, comment="بررسی قرارداد")

            res = api.get_contract(contract_id)["data"]
            self.assertEqual(res["status"], expected_status)
            if action == "Approve":
                self.assertTrue(res["contract_number"].startswith("CNT-"))
                self.assertEqual(res["docstatus"], 1)
            else:
                self.assertEqual(res["contract_number"], "پیش‌نویس")
                self.assertEqual(res["docstatus"], 0)

        # Send two related addenda through the real approval path before either
        # is issued. Approval of the second must not issue its conflicting document.
        parent = contract_id
        pending_addenda = []
        for hours in (36, 38):
            frappe.set_user(HR_MANAGER_USER)
            draft = api.save_contract_draft(comp, emp_name, nowdate(), client_id=uuid4().hex,
                addendum={"parent": parent, "reason": "آزمون تأیید الحاقیه", "changes": {"work_hours": hours}})["data"]
            pending = api.finalize_contract(draft["contract_id"], request_id=uuid4().hex)["data"]
            self.assertEqual(pending["status"], "در جریان")
            pending_addenda.append(pending)
        self.assertIsNone(next(row["value"] for row in api.get_contract(parent)["data"]["addendum_fields"]
                               if row["key"] == "work_hours"))
        for pending, expected in zip(pending_addenda, ("نهایی", "ناموفق"), strict=True):
            task = frappe.db.get_value("ASOUD Workflow Task",
                {"workflow_instance": pending["workflow_instance"], "status": "Open"}, ["name", "assigned_to"], as_dict=True)
            frappe.set_user(task.assigned_to or "Administrator")
            complete_workflow_task(task.name, "Approve", comment="آزمون تأیید الحاقیه")
            result = api.get_contract(pending["contract_id"])["data"]
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["docstatus"], int(expected == "نهایی"))

        # Reset template back to no workflow for subsequent tests
        frappe.set_user(HR_MANAGER_USER)
        api.save_contract_template(comp, DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS, workflow="")
        api.publish_contract_template(comp)
