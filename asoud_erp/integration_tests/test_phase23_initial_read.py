"""Phase 2.3 precondition check: stop at a denied first read, never open the guard."""

import frappe

from asoud_erp.api.v1 import workflow_runtime
from asoud_erp.integration_tests.fixtures import APPROVER_USER
from asoud_erp.integration_tests.test_secretariat_member_eligibility import (
    TestSecretariatMemberEligibility as _Fixture,
)
from asoud_erp.services import workflow_secretariat_members as members
from asoud_erp.services.secretariat_routing import office_matches


class TestPhase23InitialRead(_Fixture):
    def test_initial_read_precondition(self):
        actor = APPROVER_USER
        task = self.task(actor)
        scope = members.scope_for(self.instance, self.stage)
        self.assertEqual(scope.company, self.company)
        self.assertEqual(members._members(scope, user=actor), [actor])
        self.assertTrue(office_matches(self.company, actor))
        self.assertTrue(frappe.db.get_value('User', actor, 'enabled'))
        self.assertTrue(frappe.db.exists('Employee', {
            'user_id': actor, 'company': self.company, 'status': 'Active',
        }))

        frappe.set_user(actor)
        try:
            workflow_runtime.get_workflow_task(task.name)
        except frappe.PermissionError:
            self.assertFalse(members._operation_allowed(scope, actor, 'Read'))
            self.assertEqual(frappe.db.get_value(self.a.doctype, self.a.name, 'status'), 'Active')
            print('PHASE23 BLOCKED: live membership, valid snapshot, office, user and employee; initial Task read denied.')
            self.skipTest('Guard prevents the initial read; revocation was not exercised.')
        self.fail('Initial read succeeded unexpectedly; this precondition-only test cannot certify revocation.')
