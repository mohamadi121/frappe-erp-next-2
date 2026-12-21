"""The first-office endpoint reports an unexpected, non-Persian server error in Persian.

The reported bug: ``onboarding.create_first_office`` let the English ERPNext text through (a
``LinkValidationError``, HTTP 417); the app replaces an English-only 417 with a generic sentence, so
the owner saw no reason and the diagnosis needed the server logs. Real rows on an installed site;
only ``setup.save_office`` and the "an office exists" check are mocked.

NOT VERIFIED: it needs a bench with ERPNext and HRMS and the worker had no site.
"""

from unittest import mock

import frappe

from asoud_erp.api.v1 import onboarding
from asoud_erp.integration_tests.fixtures import APITestCase, _user
from asoud_erp.services import first_office_errors

ADMIN = "asoud.fo-error-admin@example.com"
ENGLISH_ERROR = "Could not find Warehouse Type: Transit"
PERSIAN_ERROR = "دفتر موجود به سازمان انتخاب‌شده تعلق ندارد."


class TestFirstOfficeError(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _user(ADMIN, ["System Manager"])
        frappe.db.commit()

    def login(self, user):
        frappe.set_user(user)

    def attempt(self, failure):
        """One creation attempt with the office form replaced; no office may exist beforehand."""
        with mock.patch.object(onboarding, "first_office_exists", return_value=False), \
                mock.patch("asoud_erp.api.v1.setup.save_office", side_effect=failure):
            with self.assertRaises(Exception) as raised:
                onboarding.create_first_office(office_type="Legal", company_name="دفتر آزمون خطا")
        return raised.exception

    def logged_rows(self):
        return frappe.get_all("Error Log", filters={"method": "create_first_office"},
                              fields=["name", "error"], order_by="creation desc")

    def test_english_server_error_is_logged_and_answered_with_a_tracking_code(self):
        self.login(ADMIN)
        before = frappe.db.count("Error Log")
        error = self.attempt(frappe.LinkValidationError(ENGLISH_ERROR))
        self.assertIsInstance(error, frappe.ValidationError)
        self.assertNotIn(ENGLISH_ERROR, str(error))
        message = str(error)
        self.assertTrue(message.startswith(first_office_errors.SENTENCE))
        rows = self.logged_rows()
        self.assertTrue(rows, "the failure must be written to the Error Log")
        self.assertIn(ENGLISH_ERROR, rows[0].error)
        # The tracking code the user is given is the name of that Error Log row.
        self.assertIn(message[len(first_office_errors.SENTENCE):], [row.name for row in rows])
        self.assertGreater(frappe.db.count("Error Log"), before)

    def test_a_persian_error_keeps_its_own_message_and_writes_no_log_row(self):
        self.login(ADMIN)
        before = frappe.db.count("Error Log")
        error = self.attempt(frappe.ValidationError(PERSIAN_ERROR))
        self.assertEqual(str(error), PERSIAN_ERROR)
        self.assertEqual(frappe.db.count("Error Log"), before)

    def test_a_permission_error_passes_through_and_writes_no_log_row(self):
        self.login(ADMIN)
        before = frappe.db.count("Error Log")
        error = self.attempt(frappe.PermissionError("denied"))
        self.assertEqual(str(error), "denied")
        self.assertEqual(frappe.db.count("Error Log"), before)
