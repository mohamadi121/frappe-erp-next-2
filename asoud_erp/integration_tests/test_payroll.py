import frappe
from frappe.utils import get_first_day, get_last_day, get_year_start, nowdate

from asoud_erp.api.v1 import hr_self_service, payroll
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase, abbr

STRUCTURE = "ASOUD Test Structure"


def _account(root_type: str, name_like: str) -> str:
    rows = frappe.get_all("Account", filters={"company": frappe.defaults.get_global_default("company"),
                                              "root_type": root_type, "is_group": 0,
                                              "account_name": ["like", name_like]}, pluck="name", limit=1)
    return rows[0] if rows else frappe.get_all("Account", filters={"root_type": root_type, "is_group": 0},
                                               pluck="name", limit=1)[0]


def setup_payroll(company: str) -> None:
    payable = f"Payroll Payable - {abbr()}"
    if frappe.db.exists("Account", payable):
        frappe.db.set_value("Company", company, "default_payroll_payable_account", payable)
    for name, component_abbr, kind, account in (
            ("ASOUD Basic", "AB", "Earning", _account("Expense", "%Salary%")),
            ("ASOUD Insurance", "AI", "Deduction", _account("Liability", "%Payroll%"))):
        if not frappe.db.exists("Salary Component", name):
            frappe.get_doc({"doctype": "Salary Component", "salary_component": name,
                            "salary_component_abbr": component_abbr, "type": kind,
                            "accounts": [{"company": company, "account": account}]}).insert()
    if not frappe.db.exists("Salary Structure", STRUCTURE):
        structure = frappe.get_doc({
            "doctype": "Salary Structure", "company": company,
            "payroll_frequency": "Monthly", "is_active": "Yes",
            "currency": frappe.get_cached_value("Company", company, "default_currency"),
            "earnings": [{"salary_component": "ASOUD Basic", "abbr": "AB", "amount_based_on_formula": 1,
                          "formula": "base"}],
            "deductions": [{"salary_component": "ASOUD Insurance", "abbr": "AI", "amount_based_on_formula": 1,
                            "formula": "base * 0.07"}],
        })
        structure.insert(set_name=STRUCTURE)
        structure.submit()


def payroll_employee(company: str) -> tuple[str, str, str]:
    """A fresh user, employee and department per run.

    HRMS commits salary slips while it creates and submits them, so they survive the
    test rollback; a new employee in its own department keeps every run independent.
    """
    token = frappe.generate_hash(length=8)
    department = frappe.get_doc({"doctype": "Department", "department_name": f"ASOUD Payroll {token}",
                                 "company": company}).insert().name
    user = frappe.get_doc({"doctype": "User", "email": f"payroll-{token}@example.com", "first_name": "Payroll",
                           "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert().name
    employee = frappe.get_doc({
        "doctype": "Employee", "first_name": "Payroll", "last_name": token, "gender": "Male",
        "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01", "company": company, "status": "Active",
        "user_id": user, "department": department, "create_user_permission": 0,
        "holiday_list": frappe.get_cached_value("Company", company, "default_holiday_list"),
    }).insert().name
    return user, employee, department


class TestPayroll(APITestCase):
    def setUp(self):
        super().setUp()
        setup_payroll(self.company)
        self.user, self.employee, self.department = payroll_employee(self.company)

    def test_initial_assignment_creates_only_one_native_draft(self):
        opts = payroll.payroll_options(self.company, initial_employee=self.employee)["data"]
        self.assertIn(STRUCTURE, [row.name for row in opts["salary_structures"]])
        self.assertEqual(opts["minimum_date"], "2020-01-01")
        with self.assertRaises(frappe.PermissionError):
            payroll.payroll_options(self.company, initial_employee="not-in-this-office")
        with self.assertRaises(frappe.ValidationError):
            payroll.create_salary_structure_assignment(self.employee, STRUCTURE, "2019-12-31", 100,
                                                       initial_only=1)
        draft = payroll.create_salary_structure_assignment(
            self.employee, STRUCTURE, "2040-01-01", 100, submit=1, initial_only=1,
        )["data"]
        self.assertEqual(draft["docstatus"], 0)
        self.assertEqual(frappe.db.get_value(payroll.ASSIGNMENT, draft["name"], "currency"), opts["currency"])
        with self.assertRaises(frappe.ValidationError):
            payroll.create_salary_structure_assignment(self.employee, STRUCTURE, "2040-01-01", 100,
                                                       initial_only=1)
        self.assertEqual(frappe.db.count("Salary Structure Assignment", {"employee": self.employee}), 1)
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            payroll.payroll_options(self.company, initial_employee=self.employee)

    def test_assign_run_and_submit_payroll(self):
        options = payroll.payroll_options(self.company)["data"]
        self.assertIn(STRUCTURE, [row.name for row in options["salary_structures"]])
        assignment = payroll.create_salary_structure_assignment(self.employee, STRUCTURE,
                                                                str(get_year_start(nowdate())), 30_000_000)["data"]
        self.assertEqual((assignment["docstatus"], assignment["base"]), (1, 30_000_000))
        entry = payroll.create_payroll_entry(self.company, str(get_first_day(nowdate())),
                                             str(get_last_day(nowdate())), department=self.department)["data"]
        self.assertEqual(entry["number_of_employees"], 1)
        slip = entry["salary_slips"][0]
        self.assertEqual((slip.gross_pay, slip.total_deduction, slip.net_pay),
                         (30_000_000, 2_100_000, 27_900_000))
        self.assertEqual(slip.docstatus, 0)
        submitted = payroll.submit_payroll_salary_slips(entry["name"])["data"]
        self.assertTrue(all(row.docstatus == 1 for row in submitted["salary_slips"]))
        self.assertEqual(len(submitted["salary_slips"]), 1)
        self.assertEqual(submitted["salary_slips"][0].name, slip.name)
        self.assertEqual(frappe.db.get_value("Salary Slip", slip.name, "docstatus"), 1)
        frappe.set_user(self.user)
        mine = hr_self_service.list_my_salary_slips()["data"]
        self.assertEqual([row.name for row in mine], [slip.name])
        self.assertEqual(mine[0].status, "Submitted")
        self.assertEqual((mine[0].gross_pay, mine[0].net_pay), (30_000_000, 27_900_000))
        detail = hr_self_service.get_my_salary_slip(mine[0].name)["data"]
        self.assertEqual([row["component"] for row in detail["deductions"]], ["ASOUD Insurance"])

    def test_payroll_is_for_hr_managers(self):
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            payroll.create_payroll_entry(self.company, str(get_first_day(nowdate())),
                                         str(get_last_day(nowdate())))
        # Native read-only access to shared components is not payroll authority.
        from asoud_erp.services.salary_setup_templates import permitted

        if permitted(self.company, "Salary Component", "read"):
            options = payroll.payroll_options(self.company)["data"]
            self.assertFalse(options["can_manage_structures"])
            self.assertFalse(options["can_create_salary_preset"])
            self.assertNotIn("assignment_draft", options)
        else:
            with self.assertRaises(frappe.PermissionError):
                payroll.payroll_options(self.company)


    def test_settings_drafts_survive_reload_and_native_lifecycle(self):
        from asoud_erp.services.salary_setup_templates import PRESET

        name = 'تنظیمات آزمون ' + frappe.generate_hash(length=8)
        created = payroll.create_salary_setup_draft(self.company, name, PRESET)['data']
        listing = payroll.get_salary_setup(self.company, state='draft', search=name)['data']
        self.assertEqual([r['name'] for r in listing['rows']], [created['name']])
        detail = payroll.get_salary_setup(self.company, name=name)['data']['record']
        self.assertEqual(detail['docstatus'], 0)
        approved = payroll.change_salary_record_state(self.company, 'structure', name,
            detail['revision'], 'submit', 'تأیید ساختار')['data']['record']
        self.assertEqual(approved['docstatus'], 1)
        self.assertEqual(approved['is_active'], 'Yes')
        with self.assertRaises(frappe.TimestampMismatchError):
            payroll.change_salary_record_state(self.company, 'structure', name,
                detail['revision'], 'disable', 'نسخه قدیمی')
        inactive = payroll.change_salary_record_state(self.company, 'structure', name,
            approved['revision'], 'disable', 'غیرفعال‌سازی')['data']['record']
        self.assertEqual(inactive['is_active'], 'No')
        self.assertTrue(payroll.get_salary_setup(self.company, state='inactive', search=name)['data']['rows'])

    def test_initial_fixed_values_create_private_structure_and_resume(self):
        component = frappe.get_doc({'doctype': 'Salary Component', 'salary_component': 'مبلغ ثابت ' + frappe.generate_hash(length=8),
            'salary_component_abbr': frappe.generate_hash(length=8), 'type': 'Earning', 'depends_on_payment_days': 0}).insert()
        original = frappe.get_doc('Salary Structure', STRUCTURE)
        result = payroll.create_salary_structure_assignment(self.employee, STRUCTURE, nowdate(), 100,
            initial_only=1, structure_revision=str(original.modified), currency=original.currency,
            components=[{'salary_component': component.name, 'amount': '0'}])['data']
        self.assertNotEqual(result['salary_structure'], STRUCTURE)
        resumed = payroll.payroll_options(self.company, initial_employee=self.employee, resume_draft=1)['data']
        self.assertEqual(resumed['assignment_draft']['name'], result['name'])
        definition = resumed['structure_definitions'][result['salary_structure']]
        self.assertEqual(float(next(r['amount'] for r in definition['components'] if r['salary_component'] == component.name)), 0)
        self.assertEqual(frappe.get_doc('Salary Structure', STRUCTURE).as_dict(), original.as_dict())
