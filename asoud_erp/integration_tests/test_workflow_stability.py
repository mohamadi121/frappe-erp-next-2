"""Native transactions, concurrent retries and frozen background destinations."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase

from asoud_erp.api.v1 import workflow, workflow_operations, workflow_runtime
from asoud_erp.integration_tests.fixtures import _user
from asoud_erp.integration_tests.request_fixtures import make_definition


class TestWorkflowStability(FrappeTestCase):
    def setUp(self):
        super().setUp()
        frappe.set_user('Administrator')
        self.company = frappe.get_all('Company', pluck='name', limit=1)[0]
        self.user = _user(f'stability-{uuid4().hex[:12]}@example.com', ['System Manager'])
        frappe.permissions.add_user_permission('Company', self.company, self.user, ignore_permissions=True)
        self.definition, self.stages = make_definition(self.company, approvals=0, fields=[])
        self.stage = next(row for row in self.stages.values() if row.stage_type == 'User Task')
        self.end = next(row for row in self.stages.values() if row.stage_type == 'End')
        workflow.save_start_settings(self.definition, 'Manual', ['System Manager'], 'General Subject',
            settings={'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        frappe.db.commit()
        frappe.set_user(self.user)

    def tearDown(self):
        frappe.db.rollback()
        frappe.set_user('Administrator')
        instances = frappe.get_all('ASOUD Workflow Instance', filters={'workflow_definition': self.definition}, pluck='name')
        for doctype in ('ASOUD Workflow Activity', 'ASOUD Workflow Task', 'ASOUD Action Execution'):
            frappe.db.delete(doctype, {'workflow_instance': ['in', instances or ['']]})
        for doctype in ('ASOUD Workflow Instance', 'ASOUD Workflow Transition', 'ASOUD Workflow Stage'):
            frappe.db.delete(doctype, {'workflow_definition': self.definition})
        frappe.db.delete('ASOUD Workflow Definition', self.definition)
        frappe.db.delete('User Permission', {'user': self.user})
        frappe.delete_doc('User', self.user, ignore_permissions=True, force=True)
        frappe.db.commit()
        super().tearDown()

    def start(self):
        result = workflow_runtime.start_workflow_instance(self.definition, 'آزمون پایداری',
            reason='بررسی اجرا', request_id=uuid4().hex)['data']
        return frappe.get_doc('ASOUD Workflow Instance', result['name'])

    def parallel(self, method, kwargs, *, second=None):
        site, sites_path, user = frappe.local.site, frappe.local.sites_path, self.user
        barrier = Barrier(2)

        def call(values):
            frappe.init(site=site, sites_path=sites_path)
            frappe.connect()
            try:
                frappe.flags.in_test = True
                frappe.set_user(user)
                barrier.wait(timeout=20)
                result = method(**values)
                frappe.db.commit()
                return result
            finally:
                frappe.db.rollback()
                frappe.destroy()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(call, values) for values in (kwargs, second or kwargs)]
            return [future.result(timeout=60) for future in futures]

    def test_concurrent_start_and_completion_replay_exact_results(self):
        request_id = uuid4().hex
        args = dict(definition=self.definition, subject='آزمون هم‌زمان', reason='بررسی', request_id=request_id)
        results = self.parallel(workflow_runtime.start_workflow_instance, args)
        self.assertEqual(results[0], results[1])
        frappe.db.rollback()
        name = results[0]['data']['name']
        self.assertEqual(frappe.db.count('ASOUD Workflow Instance', {'workflow_definition': self.definition}), 1)
        task = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': name}, 'name')
        task_request = uuid4().hex
        done = self.parallel(workflow_runtime.complete_workflow_task,
            dict(task=task, action='Complete', response={}, request_id=task_request))
        self.assertEqual(done[0], done[1])
        self.assertEqual(done[0]['data']['instance_status'], 'Completed')
        frappe.db.rollback()
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {'workflow_task': task, 'action': 'Complete'}), 1)
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(**{**args, 'subject': 'محتوای تغییرکرده'})
        receipt = workflow_operations.get_receipt(self.company, 'start', request_id, self.definition)['data']
        self.assertEqual(receipt, {'state': 'completed', 'result': results[0]['data']})
        receipt = workflow_operations.get_receipt(self.company, 'task', task_request, task)['data']
        self.assertEqual(receipt, {'state': 'completed', 'result': done[0]['data']})
        frappe.set_user('Administrator')
        frappe.db.delete('User Permission', {'user': self.user, 'allow': 'Company', 'for_value': self.company})
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            workflow_operations.get_receipt(self.company, 'start', request_id, self.definition)

    def test_parallel_user_tasks_advance_once_and_create_one_output(self):
        instance = self.start()
        original = frappe.get_doc('ASOUD Workflow Task', {'workflow_instance': instance.name, 'status': 'Open'})
        frappe.set_user('Administrator')
        sibling = frappe.copy_doc(original).insert(ignore_permissions=True)
        graph = json.loads(instance.graph_snapshot_json)
        stage = next(row for row in graph['stages'] if row['name'] == original.workflow_stage)
        config = json.loads(stage['config_json'])
        config['task_purpose'] = 'Create Document'
        stage['config_json'] = json.dumps(config)
        frappe.db.set_value(instance.doctype, instance.name, 'graph_snapshot_json', json.dumps(graph))
        frappe.db.commit()
        frappe.set_user(self.user)
        with patch('asoud_erp.services.user_task_output.create_output',
                   return_value={'doctype': 'Company', 'name': self.company}) as create_output:
            results = self.parallel(workflow_runtime.complete_workflow_task,
                dict(task=original.name, action='Complete', response={}),
                second=dict(task=sibling.name, action='Complete', response={}))
        self.assertEqual(sorted(row['data']['instance_status'] for row in results), ['Completed', 'Running'])
        self.assertEqual(create_output.call_count, 1)
        frappe.db.rollback()
        self.assertEqual(frappe.db.get_value(instance.doctype, instance.name, 'status'), 'Completed')
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {
            'workflow_instance': instance.name, 'action': 'Created Output'}), 1)

    def test_automatic_destination_uses_snapshot(self):
        from asoud_erp.services.automatic_action_runtime import _finish

        instance = self.start()
        frappe.db.set_value('ASOUD Workflow Stage', self.end.name, 'config_json', '{"outcome":"Failed"}')
        _finish(SimpleNamespace(routes_json=json.dumps({'Success': self.end.name}), trigger_id='test'), instance, True)
        self.assertEqual(instance.status, 'Completed')

    def test_wait_resume_uses_snapshot_and_runs_once(self):
        from asoud_erp.services.workflow_wait import run

        instance = self.start()
        now = datetime.now(timezone.utc)
        snapshot = {'state': 'Waiting', 'stage': instance.current_stage, 'target': self.end.name,
            'config': {'wait_type': 'Duration'}, 'entered_utc': (now-timedelta(minutes=2)).isoformat(),
            'due_utc': (now-timedelta(minutes=1)).isoformat()}
        instance.wait_snapshot_json = json.dumps(snapshot)
        instance.save(ignore_permissions=True)
        frappe.db.set_value('ASOUD Workflow Stage', self.end.name, 'config_json', '{"outcome":"Failed"}')
        run(instance.name)
        run(instance.name)
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', instance.name, 'status'), 'Completed')
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity',
            {'workflow_instance': instance.name, 'action': 'Wait Completed'}), 1)

    def test_status_retry_and_minute_deadline(self):
        frappe.set_user('Administrator')
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'status', 'Inactive')
        workflow.save_stage_settings(self.definition, self.stage.name, {
            'title': 'اقدام', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
            'deadline_value': 5, 'deadline_unit': 'Minute', 'reminder_before_minutes': 1})
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'status', 'Active')
        frappe.set_user(self.user)
        instance = self.start()
        task = frappe.get_doc('ASOUD Workflow Task', {'workflow_instance': instance.name})
        for action, result in [('Follow Up', 'follow_up'), ('Blocked', 'blocked')]:
            args = dict(task=task.name, action=action, response={'action_result': result, 'action_note': 'علت'}, request_id=uuid4().hex)
            first = workflow_runtime.complete_workflow_task(**args)
            self.assertEqual(first, workflow_runtime.complete_workflow_task(**args))
            self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {'workflow_task': task.name, 'action': action}), 1)
        from frappe.utils import now_datetime

        now = now_datetime()
        frappe.db.set_value('ASOUD Workflow Task', task.name, {'reminder_on': now-timedelta(seconds=1),
            'due_on': now+timedelta(minutes=1)})
        workflow_runtime.process_workflow_deadlines()
        sent = frappe.db.get_value('ASOUD Workflow Task', task.name, 'reminder_sent_on')
        self.assertIsNotNone(sent)
        workflow_runtime.process_workflow_deadlines()
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task.name, 'reminder_sent_on'), sent)

    def test_cartable_search_and_counts_use_authorized_scope(self):
        names = []
        for subject in ['needle-one', 'other-two', 'other-three']:
            names.append(workflow_runtime.start_workflow_instance(self.definition, subject,
                reason='integration', request_id=uuid4().hex)['data']['name'])
        page = workflow_runtime.list_my_workflow_tasks(company=self.company, paged=True,
            query='needle-one', cartable_counts=True)
        self.assertEqual(page['data']['total'], 1)
        self.assertEqual(page['meta']['total'], 1)
        self.assertEqual([row['workflow_instance'] for row in page['data']['items']], names[:1])
        self.assertEqual(page['data']['cartable_counts']['action'], 3)
        sent = workflow_runtime.list_my_workflow_instances(company=self.company, paged=True, query='needle-one')
        self.assertEqual(sent['data']['total'], 1)
        self.assertEqual([row['name'] for row in sent['data']['items']], names[:1])
        legacy = workflow_runtime.list_my_workflow_instances(company=self.company, query='needle-one')
        self.assertIsInstance(legacy['data'], list)
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.list_my_workflow_tasks(query='x' * 201)
