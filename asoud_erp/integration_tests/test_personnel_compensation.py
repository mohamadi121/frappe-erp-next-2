"""Verify compensation draft writes on the installed HRMS controllers."""

import frappe
from frappe.utils import add_days, get_year_start, nowdate

from asoud_erp.api.v1 import payroll, sync
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.test_payroll import STRUCTURE, payroll_employee, setup_payroll


class TestPersonnelCompensation(APITestCase):
    def setUp(self):
        super().setUp()
        setup_payroll(self.company)
        self.user, self.employee, _ = payroll_employee(self.company)
        payroll.create_salary_structure_assignment(self.employee, STRUCTURE,
                                                    str(get_year_start(nowdate())), 1000)

    def test_native_draft_replay_and_effective_component_definitions(self):
        reference = frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": self.employee,
                                    "start_date": nowdate(), "contract_terms": "Test terms"}).insert()
        baseline = {doctype: frappe.db.count(doctype)
                    for doctype in ("Salary Slip", "Payroll Entry", "Journal Entry", "Salary Structure Assignment")}
        report = payroll.get_employee_compensation_records(self.company, self.employee)["data"]
        self.assertIn("ASOUD Basic", [row.name for row in report["components"]])
        self.assertEqual(report["assignment"]["salary_structure"], STRUCTURE)
        self.assertTrue(all(row["amount"] is None and row["variable"]
                            for row in report["structure_components"]))
        self.assertNotIn("formula", report["structure_components"][0])
        request = {
            "company": self.company, "employee": self.employee, "request_id": "compensation-create-test",
            "values": {"salary_component": "ASOUD Basic", "amount": "۱۲.۵",
                       "payroll_date": nowdate(), "ref_doctype": "Contract", "ref_docname": reference.name},
        }
        created = payroll.save_employee_compensation_record(**request)["data"]
        retried = payroll.save_employee_compensation_record(**request)["data"]
        self.assertEqual(retried["name"], created["name"])
        self.assertEqual(created["docstatus"], 0)
        self.assertEqual(created["reference"]["name"], reference.name)
        self.assertEqual(float(created["amount"]), 12.5)
        native = frappe.get_doc("Additional Salary", created["name"])
        self.assertEqual((native.company, native.employee, native.type), (self.company, self.employee, "Earning"))
        with self.assertRaises(frappe.TimestampMismatchError):
            payroll.save_employee_compensation_record(self.company, self.employee, {"amount": "16"},
                "compensation-stale-edit", name=created["name"], revision="stale")
        updated = payroll.save_employee_compensation_record(self.company, self.employee,
            {"amount": "16", "is_recurring": True, "from_date": nowdate(), "to_date": str(add_days(nowdate(), 8))},
            "compensation-fresh-edit", name=created["name"], revision=created["revision"])["data"]
        self.assertIsNone(updated["payroll_date"])
        self.assertEqual(updated["from_date"], nowdate())
        self.assertEqual(float(updated["amount"]), 16)
        listed = payroll.get_employee_compensation_records(self.company, self.employee)["data"]["records"]
        history = next(row["history"] for row in listed if row["name"] == native.name)
        self.assertEqual(len(history), 2)
        self.assertEqual({event["by"] for event in history}, {"Administrator"})
        self.assertTrue(all(set(event) == {"at", "by"} for event in history))
        self.assertEqual(baseline, {doctype: frappe.db.count(doctype) for doctype in baseline})
        denied = sync.execute_mutation("compensation-offline-test",
            "asoud_erp.api.v1.payroll.save_employee_compensation_record", request)
        self.assertFalse(denied["ok"])
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            payroll.get_employee_compensation_records(self.company, self.employee)
