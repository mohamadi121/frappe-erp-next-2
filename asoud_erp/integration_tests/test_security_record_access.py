"""Native permission regressions on synthetic technical records."""

from uuid import uuid4

import frappe
from frappe import client

from asoud_erp.api.v1 import dashboard
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.services import security_audit, system_admin
from asoud_erp.services.security_record_access import AUDIT, RECEIPT


class TestSecurityRecordAccess(APITestCase):
    def setUp(self):
        super().setUp()
        self.manager = f'security-check-{uuid4().hex}@example.invalid'
        frappe.get_doc(doctype='User', email=self.manager, first_name='Synthetic Manager',
                       user_type='System User', send_welcome_email=0,
                       roles=[{'role': 'System Manager'}]).insert(ignore_permissions=True)
        frappe.get_doc(doctype='User Permission', user=self.manager, allow='Company',
                       for_value=self.company, apply_to_all_doctypes=1).insert(ignore_permissions=True)

    def audit(self, action):
        target = uuid4().hex
        security_audit.record(action, company=self.company, target=target,
                              details={'fixture': 'synthetic'}, strict=True)
        return frappe.db.get_value(AUDIT, {'target': target}, 'name')

    def receipt(self, method, *, prefix=''):
        return frappe.get_doc(doctype=RECEIPT, request_key=prefix + uuid4().hex,
                              method=method, status='Completed', response_json='{}').insert(
                                  ignore_permissions=True).name

    def test_native_detail_and_listing_preserve_ordinary_and_admin_access(self):
        technical_audit = self.audit('workflow.recovery_policy_change')
        ordinary_audit = self.audit('synthetic.ordinary')
        technical_receipt = self.receipt('workflow.recover_secretariat_task')
        ordinary_receipt = self.receipt('synthetic.ordinary')
        try:
            for doctype, protected, ordinary in (
                    (AUDIT, technical_audit, ordinary_audit), (RECEIPT, technical_receipt, ordinary_receipt)):
                self.assertEqual(client.get(doctype, protected)['name'], protected)
                frappe.set_user(self.manager)
                self.assertEqual(client.get(doctype, ordinary)['name'], ordinary)
                with self.assertRaises(frappe.PermissionError):
                    client.get(doctype, protected)
                result = frappe.get_list(doctype, filters={'name': ['in', [protected, ordinary]]}, pluck='name')
                self.assertEqual(result, [ordinary])
                frappe.set_user('Administrator')
        finally:
            frappe.set_user('Administrator')

    def test_no_new_native_shares_for_protected_records(self):
        # Explicitly retain service-level Audit and Receipt writes; only the
        # generic sharing operation is denied for these technical categories.
        audit = self.audit('access.action_assignment_change')
        receipt = self.receipt('synthetic.fixture', prefix='secretariat-recovery-')
        for doctype, name in ((AUDIT, audit), (RECEIPT, receipt)):
            with self.assertRaises(frappe.PermissionError):
                frappe.share.add(doctype, name, self.manager, read=1)
            self.assertFalse(frappe.db.exists('DocShare', {'share_doctype': doctype, 'share_name': name}))

    def test_health_projection_does_not_include_sensitive_receipt_for_system_manager(self):
        receipt = self.receipt('secretariat_workflows.save_link')
        sentinel = '2099-01-01 10:00:00'
        frappe.db.set_value(RECEIPT, receipt, 'modified', sentinel, update_modified=False)
        self.assertTrue(dashboard.get_system_summary()['data']['sync']['last_completed_on'].startswith(sentinel))
        try:
            frappe.set_user(self.manager)
            with self.assertRaises(frappe.PermissionError):
                dashboard.get_system_summary()
            frappe.set_user('Administrator')
            system_admin.set_designation(self.manager, True, 'Synthetic dashboard security fixture')
            frappe.set_user(self.manager)
            response = dashboard.get_system_summary()['data']['sync']['last_completed_on']
            self.assertFalse((response or '').startswith(sentinel))
        finally:
            frappe.set_user('Administrator')
