"""The first-office endpoint reports an unexpected, non-Persian server error in Persian.

The reported bug: ``onboarding.create_first_office`` let the English ERPNext text through (a
``LinkValidationError``, HTTP 417); the app replaces an English-only 417 with a generic sentence, so
the owner saw no reason and the diagnosis needed the server logs. Real rows on an installed site;
only the office form itself is mocked. NOT VERIFIED: it needs a bench with ERPNext and HRMS and the
worker had no site.
"""

from unittest import mock

import frappe

from asoud_erp.api.v1 import onboarding
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.services import first_office_errors

ENGLISH_ERROR = "Could not find Warehouse Type: Transit"
PERSIAN_ERROR = "دفتر موجود به سازمان انتخاب‌شده تعلق ندارد."


class TestFirstOfficeError(APITestCase):
    def test_english_server_error_is_logged_and_answered_with_a_tracking_code(self):
        before = frappe.db.count("Error Log")
        with mock.patch("asoud_erp.api.v1.setup.save_office",
                        side_effect=frappe.LinkValidationError(ENGLISH_ERROR)):
            with self.assertRaises(frappe.ValidationError) as raised:
                onboarding.create_first_office(office_type="Legal", company_name="دفتر آزمون خطا")
        message = str(raised.exception)
        code = message.rsplit(": ", 1)[-1]
        self.assertTrue(message.startswith(first_office_errors.SENTENCE))
        logged = frappe.get_all("Error Log", filters={"method": "create_first_office"},
                                fields=["name", "error"], order_by="creation desc")
        self.assertTrue(logged, "the failure must be written to the Error Log")
        self.assertGreater(frappe.db.count("Error Log"), before)
        self.assertIn(ENGLISH_ERROR, logged[0].error)
        self.assertIn(code, [row.name for row in logged])

    def test_idempotent_path_still_returns_the_existing_office(self):
        with mock.patch("asoud_erp.api.v1.setup.save_office",
                        side_effect=frappe.LinkValidationError(ENGLISH_ERROR)):
            with self.assertRaises(frappe.ValidationError):
                onboarding.create_first_office(office_type="Legal", company_name="دفتر آزمون خطا")
        office = frappe.get_all("ASOUD Company Setup", filters={"office_saved": 1}, pluck="company",
                                order_by="creation asc")[0]
        again = onboarding.create_first_office(office_type="Legal", company_name="نام دیگری کاملاً")["data"]
        self.assertFalse(again["created"])
        self.assertTrue(again["already_exists"])
        self.assertEqual(again["office"]["company"], office)

    def test_a_persian_error_keeps_its_own_message_and_writes_no_log_row(self):
        before = frappe.db.count("Error Log")
        with mock.patch("asoud_erp.api.v1.setup.save_office", side_effect=frappe.ValidationError(PERSIAN_ERROR)):
            with self.assertRaises(frappe.ValidationError) as raised:
                onboarding.create_first_office(office_type="Legal", company_name="دفتر آزمون خطا")
        self.assertEqual(str(raised.exception), PERSIAN_ERROR)
        self.assertEqual(frappe.db.count("Error Log"), before)