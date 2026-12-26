import frappe
from frappe.tests.utils import FrappeTestCase

from asoud_erp.api.v1.setup import (
    get_setup_status,
    save_office,
    set_default_office,
    update_company_settings,
    update_enabled_roles,
)


class TestASOUDCompanySetup(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        if not frappe.db.exists("Warehouse Type", "Transit"):
            frappe.get_doc({"doctype": "Warehouse Type", "name": "Transit"}).insert(
                ignore_permissions=True
            )
        self.company_name = f"ASOUD Setup Test {frappe.generate_hash(length=6)}"

    def test_complete_personal_office_flow_is_persistent(self):
        office = save_office("Personal", self.company_name)
        company = office["data"]["company"]
        self.assertTrue(frappe.db.exists("Company", company))
        self.assertFalse(office["data"]["complete"])

        settings = update_company_settings(company, "Toman", 1, "Iran Standard", 1)
        self.assertTrue(settings["data"]["accounting_saved"])

        completed = update_enabled_roles(company, ["Accounts Manager"])
        self.assertTrue(completed["data"]["complete"])
        self.assertIn("System Manager", completed["data"]["enabled_roles"])

        restored = get_setup_status(company)
        self.assertTrue(restored["data"]["complete"])

    def test_duplicate_retry_returns_the_existing_setup(self):
        first = save_office("Personal", self.company_name)
        second = save_office("Personal", self.company_name)
        self.assertEqual(first["data"]["company"], second["data"]["company"])

    def test_company_tree_and_workshop_branch_settings_round_trip(self):
        independent = save_office("Personal", self.company_name)["data"]
        holding = save_office("Legal", f"{self.company_name} Holding", is_group=True)["data"]
        branch_label = f"{self.company_name} Branch"
        branch = {"label": branch_label, "workshop_code": "۱۲۳", "insurance_branch_code": "۴۵"}
        member = save_office("Legal", f"{self.company_name} Member", parent_company=holding["company"],
                             workshop_code="۹۸۷", new_branches=[branch])["data"]
        self.assertEqual(independent["structure"], "independent")
        self.assertEqual(holding["structure"], "group")
        self.assertEqual(member["structure"], "member")
        self.assertEqual(member["parent_company"], holding["company"])
        self.assertEqual(member["workshop_code"], "987")
        self.assertEqual(member["branches"], [branch_label])
        self.assertEqual(member["branch_settings"][0]["workshop_code"], "123")
        self.assertEqual(member["branch_settings"][0]["insurance_branch_code"], "45")
        self.assertEqual(frappe.db.get_value("Branch", branch_label, "company"), member["company"])

    def test_user_can_select_default_office(self):
        office = save_office("Personal", self.company_name)
        company = office["data"]["company"]

        selected = set_default_office(company)

        self.assertEqual(selected["data"]["company"], company)
        self.assertEqual(frappe.defaults.get_user_default("Company"), company)

    def test_invalid_legal_id_is_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            save_office("Legal", self.company_name, national_id="11111111111")

    def test_persian_digits_in_office_fields_are_stored_as_ascii(self):
        office = save_office(
            "Personal",
            self.company_name,
            postal_code="۹۸۷۷۶۶۶۶۶۶",
            phone="۰۹۱۲۱۲۳۴۵۶۷",
            fiscal_year="۱۴۰۵",
        )
        stored = frappe.db.get_value(
            "ASOUD Company Setup",
            office["data"]["company"],
            ["postal_code", "phone", "fiscal_year"],
            as_dict=True,
        )
        self.assertEqual(
            (stored.postal_code, stored.phone, stored.fiscal_year),
            ("9877666666", "09121234567", "1405"),
        )
        self.assertEqual(office["data"]["fiscal_year"], 1405)
