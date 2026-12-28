import json
from unittest.mock import patch

import frappe

from asoud_erp.api.v1 import sync
from asoud_erp.integration_tests.fixtures import ACCOUNTANT_USER, EMPLOYEE_USER, APITestCase
from asoud_erp.services import sync_replay_pilot as pilot

RECEIPT = "ASOUD API Request"
DRAFT = "asoud_erp.api.v1.workflow.create_workflow_draft"
NOTIFICATION = "asoud_erp.api.v1.workflow_runtime.mark_workflow_notification_read"
TASK = "asoud_erp.api.v1.workflow_runtime.save_workflow_task_draft"


class TestSyncReplayPilot(APITestCase):
    def setUp(self):
        super().setUp()
        self.key = 'pilot-' + frappe.generate_hash(length=24)
        self.policies = pilot.registry()

    def run_pilot(self, method, values):
        return sync._execute_mutation(self.key, method, values, pilot=self.policies)

    def snapshot(self):
        return frappe.db.get_value(RECEIPT, self.key,
            ['status', 'response_json', 'owner', 'method', 'payload_hash', 'modified'])

    def prepare_draft(self):
        from asoud_erp.api.v1.setup import set_default_office

        if frappe.db.exists('ASOUD Company Setup', self.company):
            frappe.db.set_value('ASOUD Company Setup', self.company, 'office_saved', 1)
        else:
            frappe.get_doc({'doctype': 'ASOUD Company Setup', 'company': self.company,
                            'office_type': 'Legal', 'office_saved': 1}).insert()
        frappe.get_doc('User', ACCOUNTANT_USER).add_roles('Accounts Manager')
        frappe.set_user(ACCOUNTANT_USER)
        set_default_office(self.company)
        values = {'workflow_title': self.key, 'company': self.company, 'module_key': 'Support',
                  'target_doctype': 'ASOUD Workflow Request'}
        first = self.run_pilot(DRAFT, values)
        self.assertTrue(first['ok'], first)
        return values, first['data']['name']

    def test_exact_registry_and_production_route_remains_separate(self):
        self.assertEqual({name: row.policy for name, row in self.policies.items()},
                         {DRAFT: 'C', NOTIFICATION: 'B', TASK: 'D'})
        method = 'asoud_erp.api.v1.support.create_issue'
        values = {'subject': self.key}
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(self.run_pilot(method, values)['error']['code'], 'METHOD_NOT_ALLOWED')
        self.assertFalse(frappe.db.exists(RECEIPT, self.key))
        first = sync.execute_mutation(self.key, method, values)
        self.assertTrue(first['ok'])
        self.assertEqual(sync.execute_mutation(self.key, method, values), first)

    def test_draft_reads_current_record_and_denies_loss_of_current_role(self):
        values, name = self.prepare_draft()
        before = self.snapshot()
        updated = self.key + '-edited'
        frappe.db.set_value(pilot.DEFINITION, name, 'workflow_title', updated)
        actual = self.run_pilot(DRAFT, values)
        self.assertEqual(actual['meta']['replay'], 'current')
        self.assertEqual(actual['data']['workflow_title'], updated)
        self.assertNotIn('owner', actual['data'])
        self.assertEqual(self.run_pilot(DRAFT, {**values, 'workflow_title': 'اختلاف'})['error']['code'],
                         'REQUEST_KEY_CONFLICT')
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(self.run_pilot(DRAFT, values)['error']['code'], 'INVALID_REQUEST_KEY')
        frappe.set_user('Administrator')
        user = frappe.get_doc('User', ACCOUNTANT_USER)
        user.remove_roles('Accounts Manager', 'Accounts User', 'System Manager', 'HR Manager')
        frappe.clear_cache(user=ACCOUNTANT_USER)
        frappe.set_user(ACCOUNTANT_USER)
        denied = self.run_pilot(DRAFT, values)
        self.assertEqual(denied['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        self.assertNotIn('data', denied)
        self.assertEqual(frappe.db.count(pilot.DEFINITION, {'name': name}), 1)
        self.assertFalse(frappe.db.exists(pilot.DEFINITION, {'workflow_title': self.key}))
        self.assertEqual(self.snapshot(), before)

    def test_draft_denies_missing_scope_unverified_history_and_invalid_envelope(self):
        values, _ = self.prepare_draft()
        response = self.snapshot()[1]
        for raw, code in (
            ('{', 'INVALID_RESPONSE'),
            (json.dumps({'ok': False, 'error': {'message': 'historical private detail'}}), 'INVALID_RESPONSE'),
            (json.dumps({'ok': True, 'data': {'name': 'missing historical reference'}}),
             'REPLAY_RESULT_UNAVAILABLE'),
        ):
            frappe.db.set_value(RECEIPT, self.key, 'response_json', raw)
            before = self.snapshot()
            actual = self.run_pilot(DRAFT, values)
            self.assertEqual(actual['error']['code'], code)
            self.assertNotIn('data', actual)
            self.assertNotIn('historical private detail', json.dumps(actual))
            self.assertEqual(self.snapshot(), before)
        frappe.db.set_value(RECEIPT, self.key, 'response_json', response)
        frappe.db.set_value(RECEIPT, self.key, 'status', 'Processing')
        self.assertEqual(self.run_pilot(DRAFT, values)['error']['code'], 'REQUEST_IN_PROGRESS')
        frappe.db.set_value(RECEIPT, self.key, 'status', 'Completed')
        payload_hash = self.snapshot()[4]
        frappe.db.set_value(RECEIPT, self.key, 'payload_hash', None)
        self.assertEqual(self.run_pilot(DRAFT, values)['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        frappe.db.set_value(RECEIPT, self.key, 'payload_hash', payload_hash)
        frappe.defaults.set_user_default('company', None, user=ACCOUNTANT_USER)
        self.assertEqual(self.run_pilot(DRAFT, values)['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        self.assertEqual(frappe.db.count(pilot.DEFINITION, {'workflow_title': self.key}), 1)

    def test_notification_acknowledgement_is_small_and_respects_recipient(self):
        task = self.prepare_action()
        instance = frappe.db.get_value('ASOUD Workflow Task', task, 'workflow_instance')
        frappe.set_user('Administrator')
        note = frappe.get_doc({
            'doctype': 'Notification Log', 'subject': self.key, 'for_user': EMPLOYEE_USER,
            'document_type': 'ASOUD Workflow Instance', 'document_name': instance, 'type': 'Alert',
        }).insert(ignore_permissions=True)
        values = {'notification': note.name}
        frappe.set_user(EMPLOYEE_USER)
        self.assertTrue(self.run_pilot(NOTIFICATION, values)['ok'])
        before = self.snapshot()
        frappe.db.set_value('Notification Log', note.name, 'read', 0)
        again = self.run_pilot(NOTIFICATION, values)
        self.assertEqual(again['data'], {'read': True})
        self.assertEqual(again['meta']['replay'], 'acknowledgement')
        self.assertEqual(frappe.db.get_value('Notification Log', note.name, 'read'), 0)
        frappe.db.set_value('Notification Log', note.name, 'document_name', None)
        self.assertEqual(self.run_pilot(NOTIFICATION, values)['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        frappe.db.set_value('Notification Log', note.name, {
            'for_user': ACCOUNTANT_USER, 'document_name': instance,
        })
        self.assertEqual(self.run_pilot(NOTIFICATION, values)['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        self.assertEqual(self.snapshot(), before)

    def test_task_history_has_no_disclosure_even_without_a_current_source(self):
        values = {'task': 'synthetic-missing-task', 'response': {}}
        frappe.get_doc({
            'doctype': RECEIPT, 'request_key': self.key, 'method': TASK, 'status': 'Completed',
            'payload_hash': sync._fingerprint(TASK, values),
            'response_json': json.dumps({'ok': True, 'data': {'task': values['task'], 'saved': True}}),
        }).insert(ignore_permissions=True)
        before = self.snapshot()
        result = self.run_pilot(TASK, values)
        self.assertEqual(result['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        self.assertNotIn('data', result)
        self.assertEqual(self.snapshot(), before)

    def prepare_action(self):
        from asoud_erp.api.v1 import workflow, workflow_runtime
        from asoud_erp.integration_tests.request_fixtures import make_definition

        definition, stages = make_definition(self.company, approvals=0, fields=[])
        stage = next(item for item in stages.values() if item.stage_type == 'User Task')
        frappe.db.set_value(pilot.DEFINITION, definition, 'status', 'Inactive')
        workflow.save_stage_settings(definition, stage.name, {
            'title': 'اقدام آزمایشی', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'allow_draft': True, 'allow_add_attachments': False,
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
        })
        workflow.save_start_settings(definition, 'Manual', ['Employee'], 'General Subject',
            settings={'trigger_type': 'Manual', 'initiator_roles': ['Employee']})
        frappe.db.set_value(pilot.DEFINITION, definition, 'status', 'Active')
        frappe.set_user(EMPLOYEE_USER)
        instance = workflow_runtime.start_workflow_instance(definition, self.key, reason='آزمون')['data']['name']
        task = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': instance, 'assigned_to': EMPLOYEE_USER})
        return task

    def test_existing_task_draft_is_saved_once_but_receipt_not_disclosed(self):
        task = self.prepare_action()
        values = {'task': task, 'response': {'action_note': 'پیش‌نویس آزمایشی'}}
        self.assertTrue(self.run_pilot(TASK, values)['ok'])
        before = self.snapshot()
        stored = frappe.db.get_value('ASOUD Workflow Task', task, ['draft_json', 'modified'])
        count = frappe.db.count('ASOUD Workflow Activity', {'workflow_task': task})
        self.assertEqual(self.run_pilot(TASK, values)['error']['code'], 'REPLAY_RESULT_UNAVAILABLE')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task, ['draft_json', 'modified']), stored)
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {'workflow_task': task}), count)

    def test_failure_writing_draft_activity_rolls_back_draft_and_processing_receipt(self):
        from asoud_erp.api.v1 import workflow_runtime

        task = self.prepare_action()
        fields = ['draft_json', 'modified']
        stored = frappe.db.get_value('ASOUD Workflow Task', task, fields)
        activity_filter = {'workflow_task': task, 'action': 'Draft Saved'}
        count = frappe.db.count('ASOUD Workflow Activity', activity_filter)
        frappe.db.savepoint('pilot_before_action')
        with patch.object(workflow_runtime, '_record_activity', side_effect=RuntimeError('test activity failure')):
            with self.assertRaisesRegex(RuntimeError, 'test activity failure'):
                self.run_pilot(TASK, {'task': task, 'response': {'action_note': 'پیش‌نویس آزمایشی'}})
            self.assertEqual(self.snapshot()[0], 'Processing')
        frappe.db.rollback(save_point='pilot_before_action')
        self.assertIsNone(self.snapshot())
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task, fields), stored)
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity', activity_filter), count)
