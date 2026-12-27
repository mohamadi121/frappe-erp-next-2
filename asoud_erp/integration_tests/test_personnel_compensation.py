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


    def test_fixed_pay_is_private_native_draft_and_keeps_original_and_zero(self):
        component = frappe.get_doc({'doctype': 'Salary Component', 'salary_component': 'ثابت آزمون ' + frappe.generate_hash(length=6),
            'salary_component_abbr': frappe.generate_hash(length=5), 'type': 'Earning',
            'depends_on_payment_days': 0}).insert()
        original = frappe.get_doc('Salary Structure', STRUCTURE).as_dict()
        before = {dt: frappe.db.count(dt) for dt in ('Additional Salary', 'Salary Slip', 'Payroll Entry', 'Journal Entry')}
        request = dict(company=self.company, employee=self.employee, request_id='fixed-compensation-test',
            reason='اصلاح مبلغ ثابت', values={'record_type': 'fixed', 'from_date': str(add_days(nowdate(), 1)),
                'base': '۱۲۰۰', 'variable': '0', 'components': [{'salary_component': component.name, 'amount': '0'}]})
        created = payroll.save_employee_compensation_record(**request)['data']
        self.assertEqual(payroll.save_employee_compensation_record(**request)['data'], created)
        assignment = frappe.get_doc('Salary Structure Assignment', created['name'])
        self.assertEqual((assignment.company, assignment.employee, assignment.docstatus, assignment.base),
                         (self.company, self.employee, 0, 1200))
        self.assertNotEqual(assignment.salary_structure, STRUCTURE)
        structure = frappe.get_doc('Salary Structure', assignment.salary_structure)
        self.assertEqual(structure.docstatus, 0)
        self.assertEqual(next(row.amount for row in structure.earnings if row.salary_component == component.name), 0)
        self.assertEqual(frappe.get_doc('Salary Structure', STRUCTURE).as_dict(), original)
        self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})
        report = payroll.get_employee_compensation_records(self.company, self.employee)['data']
        draft = next(row for row in report['fixed_drafts'] if row['name'] == created['name'])
        self.assertEqual(float(next(row['amount'] for row in draft['components'] if row['salary_component'] == component.name)), 0)
        updated = payroll.save_employee_compensation_record(**{**request,
            'request_id': 'fixed-edit-test', 'name': created['name'], 'revision': draft['revision'],
            'values': {**request['values'], 'base': '1300'}})['data']
        self.assertEqual(updated['name'], created['name'])
        self.assertEqual(frappe.db.get_value('Salary Structure Assignment', created['name'], 'base'), 1300)
        self.assertEqual(frappe.db.get_value('Salary Structure Assignment', created['name'], 'salary_structure'), structure.name)
        _, other_employee, _ = payroll_employee(self.company)
        with self.assertRaises(frappe.PermissionError):
            payroll.save_employee_compensation_record(**{**request, 'employee': other_employee,
                'request_id': 'fixed-wrong-owner', 'name': created['name'], 'revision': draft['revision']})
        with self.assertRaises(frappe.TimestampMismatchError):
            payroll.save_employee_compensation_record(**{**request, 'request_id': 'fixed-stale-test',
                'name': created['name'], 'revision': 'stale'})
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            payroll.save_employee_compensation_record(**{**request, 'request_id': 'fixed-denied-test'})

    def test_fixed_change_uses_effective_assignment_and_preserves_omitted_values(self):
        effective = str(add_days(nowdate(), 2))
        report = payroll.get_employee_compensation_records(self.company, self.employee,
            effective_date=effective)['data']
        original = frappe.get_doc('Salary Structure', STRUCTURE).as_dict()
        created = payroll.save_employee_compensation_record(self.company, self.employee,
            {'record_type': 'fixed', 'from_date': effective, 'variable': '0',
             'source_revision': report['fixed_source_revision']},
            'fixed-partial-values', reason='حفظ مقادیر تغییرنیافته')['data']
        draft = frappe.get_doc('Salary Structure Assignment', created['name'])
        self.assertEqual(draft.base, 1000)
        self.assertEqual(draft.variable, 0)
        self.assertEqual(draft.docstatus, 0)
        copied = frappe.get_doc('Salary Structure', draft.salary_structure)
        self.assertEqual([(r.salary_component, r.formula, r.amount) for r in copied.earnings],
            [(r.salary_component, r.formula, r.amount) for r in original.earnings])
        self.assertEqual(frappe.get_doc('Salary Structure', STRUCTURE).as_dict(), original)
        with self.assertRaises(frappe.ValidationError):
            payroll.save_employee_compensation_record(self.company, self.employee,
                {'record_type': 'fixed', 'from_date': effective}, 'fixed-date-conflict', reason='تعارض تاریخ')
        with self.assertRaises(frappe.TimestampMismatchError):
            payroll.save_employee_compensation_record(self.company, self.employee,
                {'record_type': 'fixed', 'from_date': str(add_days(nowdate(), 3)),
                 'source_revision': 'stale'}, 'fixed-source-stale', reason='نسخه قدیمی')
        initial = payroll.get_employee_compensation_records(self.company, self.employee,
            effective_date=str(add_days(get_year_start(nowdate()), -1)))['data']
        self.assertIsNone(initial['assignment'])
        self.assertFalse(initial['can_edit_fixed'])
