"""The office cards use the same authorised scope and selection as login."""
from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import session, setup
from asoud_erp.integration_tests.fixtures import APITestCase, _employee, _user
from asoud_erp.integration_tests.tenancy import setup_tenancy
from asoud_erp.services import security_audit


class TestOfficeNavigation(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.second = setup_tenancy()['second']

    def setUp(self):
        super().setUp()
        for company in (self.company, self.second):
            doc = (frappe.get_doc('ASOUD Company Setup', company)
                   if frappe.db.exists('ASOUD Company Setup', company)
                   else frappe.get_doc({'doctype': 'ASOUD Company Setup', 'company': company}))
            doc.office_saved = 1
            doc.save(ignore_permissions=True)

    def _account(self, *, employee=False, roles=("Employee",)):
        user = _user(f"office-navigation-{uuid4().hex}@example.com", list(roles))
        if employee:
            _employee(user, "Office Navigation")
        return user

    def _grant(self, user, company):
        return frappe.get_doc({"doctype": "User Permission", "user": user, "allow": "Company",
                               "for_value": company, "apply_to_all_doctypes": 1}).insert()

    def test_employee_lists_and_selects_only_own_office(self):
        frappe.set_user(self._account(employee=True))
        rows = setup.list_offices()['data']['offices']
        self.assertEqual([row['company'] for row in rows], [self.company])
        self.assertNotIn('national_id', next(row for row in rows if row['company'] == self.company))
        selected = setup.set_default_office(self.company)['data']
        self.assertEqual(selected['company'], self.company)
        audit = security_audit.record
        with patch.object(security_audit, "record",
                          side_effect=lambda *args, **kw: audit(*args, **{**kw, "commit": False})):
            with self.assertRaises(frappe.PermissionError):
                setup.set_default_office(self.second)
        self.assertEqual(frappe.defaults.get_user_default('company'), self.company)
        self.assertEqual(session.login_state()['data']['selected_office'], self.company)

    def test_permission_only_and_revocation_to_no_office(self):
        user = self._account()
        grant = self._grant(user, self.second)
        frappe.set_user(user)
        state = session.select_office(self.second)['data']
        self.assertEqual([office['id'] for office in state['offices']], [self.second])
        self.assertEqual(state['selected_office'], self.second)
        frappe.set_user('Administrator')
        grant.delete()
        frappe.set_user(user)
        state = session.login_state()['data']
        self.assertEqual(state['offices'], [])
        self.assertIsNone(state['selected_office'])
        self.assertEqual(state['next']['route'], 'no-office')
        self.assertEqual(state['next']['message'], 'هنوز دسترسی به دفتر کاری برای شما تعیین نشده است.')
        self.assertIsNone(setup.list_offices()['data']['selected_office'])

    def test_mixed_selection_is_preserved_in_login_and_office_cards(self):
        user = self._account(employee=True, roles=("Employee", "HR Manager"))
        self._grant(user, self.second)
        frappe.set_user(user)
        self.assertEqual(session.select_office(self.second)['data']['selected_office'], self.second)
        self.assertEqual(session.select_office(self.company)['data']['selected_office'], self.company)
        self.assertEqual(session.login_state()['data']['selected_office'], self.company)
        self.assertEqual(setup.list_offices()['data']['selected_office'], self.company)
        # Selecting A must not grant native Company/setup read access, or silently
        # substitute the setup of B when A is not permitted for this operation.
        with self.assertRaises(frappe.PermissionError):
            setup.get_setup_status(company=self.company)
        with self.assertRaises(frappe.PermissionError):
            setup.get_setup_status()
        self.assertEqual(0, frappe.db.count('User Permission',
                         {'user': user, 'allow': 'Company', 'for_value': self.company}))

    def test_two_access_sources_do_not_duplicate_an_office(self):
        user = self._account(employee=True)
        self._grant(user, self.company)
        self._grant(user, self.second)
        frappe.set_user(user)
        self.assertCountEqual([row['id'] for row in session.login_state()['data']['offices']],
                              [self.company, self.second])
        self.assertCountEqual([row['company'] for row in setup.list_offices()['data']['offices']],
                              [self.company, self.second])

    def test_admin_selected_second_office_is_not_replaced_by_first(self):
        setup.set_default_office(self.second)
        self.assertEqual(setup.get_setup_status()['data']['company'], self.second)
        self.assertEqual(setup.list_offices()['data']['selected_office'], self.second)

    def test_guest_cannot_list_offices(self):
        frappe.set_user('Guest')
        with self.assertRaises(frappe.AuthenticationError):
            setup.list_offices()

    def test_create_additional_office_does_not_edit_selected_office(self):
        setup.set_default_office(self.second)
        old = frappe.db.get_value('Company', self.second, 'company_name')
        name = 'Office Navigation ' + frappe.generate_hash(length=10)
        created = setup.save_office(office_type='Personal', company_name=name,
            phone='09123456789', landline='02112345678')['data']
        self.assertEqual(created['company'], name)
        self.assertEqual(created['landline'], '02112345678')
        self.assertEqual(frappe.db.get_value('Company', self.second, 'company_name'), old)
        setup.set_default_office(name)
        self.assertEqual(setup.get_setup_status()['data']['company'], name)
