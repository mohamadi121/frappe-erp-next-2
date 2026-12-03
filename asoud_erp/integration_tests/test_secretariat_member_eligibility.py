"""Synthetic instances exercise runtime without bypassing any public start guard."""
import json
import os
import threading
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from asoud_erp.api.v1 import secretariat_workflows, sync, workflow
from asoud_erp.api.v1 import workflow_runtime as runtime
from asoud_erp.integration_tests.fixtures import ACCOUNTANT_USER, APPROVER_USER, EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.test_workflow_phase_b_core import _complete_in_own_connection
from asoud_erp.services import secretariat_routing as routing
from asoud_erp.services import workflow_graph_snapshot, workflow_user_action
from asoud_erp.services import workflow_secretariat_members as eligibility
from asoud_erp.services.secretariat_create import secretariat_insert
from asoud_erp.services.secretariat_workflow_guard import KEY


def _row(doctype, *, name=None, **values):
    # Native DB transactions and real records; no alternate public start API.
    doc = frappe.get_doc(doctype=doctype, name=name or uuid4().hex, **values)
    doc.set_user_and_timestamp()
    doc.set_docstatus()
    doc.db_insert()
    return doc


class TestSecretariatMemberEligibility(APITestCase):
    def setUp(self):
        super().setUp()
        setup = (frappe.get_doc('ASOUD Company Setup', self.company)
                 if frappe.db.exists('ASOUD Company Setup', self.company)
                 else frappe.new_doc('ASOUD Company Setup'))
        setup.company, setup.office_saved = self.company, 1
        setup.save(ignore_permissions=True)
        for user in ('Administrator', APPROVER_USER, EMPLOYEE_USER):
            frappe.defaults.set_user_default('company', self.company, user=user)
        with secretariat_insert():
            self.parent = frappe.get_doc(doctype='ASOUD Secretariat', title='آزمون صلاحیت',
                code='ME-' + uuid4().hex[:9], company=self.company, active=1).insert()
        self.a = _row('ASOUD Secretariat Member', secretariat=self.parent.name,
                      employee=self.records['approver'], status='Active')
        self.b = _row('ASOUD Secretariat Member', secretariat=self.parent.name,
                      employee=self.records['employee'], status='Active')
        _row('ASOUD Secretariat Register', secretariat=self.parent.name, register_name='واردهٔ آزمون',
             register_code=uuid4().hex[:10], register_type='Incoming', is_active=1)
        self.definition, stages = make_definition(self.company, approvals=0, fields=[])
        self.stage = next(s.name for s in stages.values() if s.stage_type == 'User Task')
        frappe.db.set_value('ASOUD Workflow Definition', self.definition,
                            {'status': 'Inactive', 'readiness_status': 'Pending'})
        workflow.save_start_settings(self.definition, 'Manual', ['System Manager'], 'General Subject',
                                     settings={'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        workflow.save_stage_settings(self.definition, self.stage, {
            'title': 'آزمون اقدام', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
        })
        args = dict(company=self.company, secretariat_id=self.parent.name, definition=self.definition)
        ctx = secretariat_workflows.get_context(**args)['data']
        rev = next(row['revision'] for row in ctx['stages'] if row['id'] == self.stage)
        secretariat_workflows.save_link(**args, stage=self.stage, revision=rev, direction='Incoming',
                                       policy='DuringAction', request_key=uuid4().hex)
        self.instance = _row('ASOUD Workflow Instance', workflow_definition=self.definition,
            subject='آزمون ایزوله', status='Running', started_by='Administrator', started_on=now_datetime(),
            current_stage=self.stage, reference_doctype='Employee', reference_name=self.records['approver'],
            graph_snapshot_json=workflow_graph_snapshot.capture(self.definition))
        self.stage_doc = frappe.get_doc('ASOUD Workflow Stage', self.stage)

    def task(self, user):
        return _row('ASOUD Workflow Task', workflow_instance=self.instance.name,
                    workflow_stage=self.stage, assigned_to=user, status='Open', action='Awaiting Claim',
                    assigned_on=now_datetime(), task_title='آزمون ایزوله')

    def test_ended_membership_keeps_task_and_attachment_closed_with_guard_off(self):
        from frappe.client import get as rest_get
        from frappe.utils.response import download_private_file
        from werkzeug.exceptions import Forbidden

        actor = APPROVER_USER
        task = self.task(actor)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        path = '/private/files/phase22-' + uuid4().hex + '.pdf'
        file = _row('File', file_name=path.rsplit('/', 1)[-1], file_url=path,
                    is_private=1, owner=actor, attached_to_doctype=task.doctype, attached_to_name=task.name)
        scope = eligibility.scope_for(self.instance, self.stage)
        snapshot = self.instance.graph_snapshot_json
        fields = ['assigned_to', 'status', 'action', 'modified']
        assignment = frappe.db.get_value(task.doctype, task.name, fields)
        history = frappe.get_all('ASOUD Workflow Activity', filters={'workflow_instance': self.instance.name},
                                 fields=['name', 'actor', 'action'], order_by='name')
        for status in ('Active', 'Ended'):
            frappe.set_user('Administrator')
            if status == 'Ended':
                frappe.db.set_value(self.a.doctype, self.a.name, 'status', status)
            frappe.set_user(actor)
            self.assertEqual(eligibility._members(scope, user=actor), [actor] if status == 'Active' else [])
            with self.assertRaises(frappe.PermissionError):
                runtime.get_workflow_task(task.name)
            for doc in (task, file):
                with self.assertRaises(frappe.PermissionError):
                    rest_get(doc.doctype, doc.name)
            for fid in (None, file.name):
                with patch.object(frappe.local, 'form_dict', frappe._dict(fid=fid)):
                    with self.assertRaises(Forbidden):
                        download_private_file(path)
        self.assertEqual(frappe.db.get_value(self.instance.doctype, self.instance.name, 'graph_snapshot_json'), snapshot)
        self.assertEqual(frappe.db.get_value(task.doctype, task.name, fields), assignment)
        self.assertEqual(frappe.get_all('ASOUD Workflow Activity', filters={'workflow_instance': self.instance.name},
                                        fields=['name', 'actor', 'action'], order_by='name'), history)

    def test_no_operation_permission_and_no_live_fallback(self):
        scope = eligibility.scope_for(self.instance, self.stage)
        self.assertEqual(eligibility._members(scope), [APPROVER_USER, EMPLOYEE_USER])
        with self.assertRaisesRegex(frappe.ValidationError, 'مجری واجد شرایط'):
            workflow_user_action.users_for(self.stage_doc, self.instance)
        invalid_edge = json.loads(self.instance.graph_snapshot_json)
        invalid_edge['transitions'].append({'from_stage': self.stage, 'to_stage': 'missing-in-snapshot'})
        self.instance.graph_snapshot_json = json.dumps(invalid_edge)
        with self.assertRaises(frappe.PermissionError):
            eligibility.scope_for(self.instance, self.stage)
        for corrupt in (None, '{}', '{bad'):
            self.instance.graph_snapshot_json = corrupt
            with self.assertRaises(frappe.PermissionError):
                eligibility.scope_for(self.instance, self.stage)

    def test_recovery_grant_does_not_authorize_existing_task_reassignment(self):
        from asoud_erp.services import office_permission_profiles as access
        from asoud_erp.services.office_permission_scope import has_action_permission

        actor = EMPLOYEE_USER
        owner = APPROVER_USER
        employee = self.records['employee']
        role = access.account_role(actor, self.company)
        _row('Role', name=role, role_name=role, disabled=0)
        record = _row('ASOUD Access Assignment', user=actor, company=self.company, employee=employee,
                      native_role=role)
        access.save_account_access(self.company, employee, {}, str(record.modified),
                                   action_permissions=['secretariat.task.reassign'])
        self.assertTrue(has_action_permission(actor, self.company, 'secretariat.task.reassign'))
        task = self.task(owner)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        snapshot = self.instance.graph_snapshot_json
        counts = [frappe.db.count(doctype, {'workflow_instance': self.instance.name})
                  for doctype in ('ASOUD Workflow Task', 'ASOUD Workflow Activity')]
        try:
            frappe.set_user(actor)
            with self.assertRaises(frappe.PermissionError):
                runtime.get_workflow_task(task.name, candidate_query='')
            with self.assertRaises(frappe.PermissionError):
                runtime.complete_workflow_task(task.name, 'Reassign', assignee=actor, request_id=uuid4().hex)
        finally:
            frappe.set_user('Administrator')
        self.assertEqual(frappe.db.get_value(task.doctype, task.name, ['assigned_to', 'status', 'action']),
                         (owner, 'Open', 'Claimed'))
        self.assertEqual(frappe.db.get_value(self.instance.doctype, self.instance.name, 'graph_snapshot_json'),
                         snapshot)
        self.assertEqual([frappe.db.count(doctype, {'workflow_instance': self.instance.name})
                          for doctype in ('ASOUD Workflow Task', 'ASOUD Workflow Activity')], counts)

    def test_workers_do_not_advance_or_consume_a_attempt(self):
        from asoud_erp.services import automatic_action_runtime, workflow_wait

        blocked = json.dumps({'state': 'Waiting', 'stage': self.stage})
        frappe.db.set_value(self.instance.doctype, self.instance.name, 'wait_snapshot_json', blocked)
        receipt = _row(automatic_action_runtime.RECEIPT, workflow_instance=self.instance.name,
                       workflow_stage=self.stage, status='Pending', attempts=0)
        workflow_wait.run(self.instance.name)
        automatic_action_runtime.run(receipt.name)
        self.assertEqual(frappe.db.get_value(self.instance.doctype, self.instance.name, 'wait_snapshot_json'), blocked)
        self.assertEqual(frappe.db.get_value(receipt.doctype, receipt.name, ['status', 'attempts']), ('Pending', 0))

    def _design_recovery(self, manager, **extra):
        frappe.db.delete(self.instance.doctype, {'name': self.instance.name})
        args = dict(company=self.company, secretariat_id=self.parent.name, definition=self.definition)
        data = secretariat_workflows.get_context(**args)['data']
        revision = next(row['revision'] for row in data['stages'] if row['id'] == self.stage)
        payload = dict(schema_version=1, enabled=True, manager_employees=[manager]) | extra
        secretariat_workflows.save_link(**args, stage=self.stage, revision=revision, direction='Incoming',
                                       policy='DuringAction', request_key=uuid4().hex,
                                       recovery_policy=payload)
        return secretariat_workflows.get_context(**args)['data']

    def _grant_recovery_fixture(self, user, employee, action):
        from asoud_erp.services import office_permission_profiles as access

        role = access.account_role(user, self.company)
        _row('Role', name=role, role_name=role, disabled=0)
        row = _row('ASOUD Access Assignment', user=user, company=self.company, employee=employee, native_role=role)
        result = access.save_account_access(self.company, employee, {}, str(row.modified), action_permissions=[action])
        return result['token']

    def test_recovery_policy_snapshot_keeps_identity_and_does_not_create_grants(self):
        from asoud_erp.services import secretariat_recovery_policy as policy
        from asoud_erp.services import security_audit
        from asoud_erp.services.office_permission_scope import has_action_permission

        manager = self.records['employee']
        with self.assertRaises(frappe.ValidationError):
            self._design_recovery(manager, manager_employees=[manager, manager])
        before = frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json')
        with patch.object(security_audit, 'record', side_effect=RuntimeError('design audit fixture')):
            with self.assertRaises(RuntimeError):
                self._design_recovery(manager)
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json'), before)
        data = self._design_recovery(manager, manager_employees=[manager, self.records['approver']])
        stage = next(row for row in data['stages'] if row['id'] == self.stage)
        self.assertEqual(set(stage['recovery_policy']['manager_employees']), {manager, self.records['approver']})
        args = dict(company=self.company, secretariat_id=self.parent.name, definition=self.definition)
        secretariat_workflows.save_link(**args, stage=self.stage, revision=stage['revision'], direction='Outgoing',
                                       policy='DuringAction', request_key=uuid4().hex)
        after = secretariat_workflows.get_context(**args)['data']
        self.assertEqual(next(row for row in after['stages'] if row['id'] == self.stage)['recovery_policy'],
                         stage['recovery_policy'])
        self.assertFalse(has_action_permission(EMPLOYEE_USER, self.company, 'secretariat.task.reassign'))
        snapshot = json.loads(workflow_graph_snapshot.capture(self.definition))
        pinned = next(row for row in snapshot['stages'] if row['name'] == self.stage)
        self.assertTrue(policy.nominated(snapshot, pinned, self.company, EMPLOYEE_USER))
        old = json.loads(workflow_graph_snapshot.backfill_snapshot(self.definition))
        self.assertFalse(policy.nominated(old, pinned, self.company, EMPLOYEE_USER))
        frappe.db.set_value('Employee', manager, 'user_id', ACCOUNTANT_USER)
        self.assertFalse(policy.nominated(snapshot, pinned, self.company, EMPLOYEE_USER))
        self.assertFalse(policy.nominated(snapshot, pinned, self.company, ACCOUNTANT_USER))

    def test_dormant_recovery_transfers_same_task_only_in_isolated_fixture(self):
        from asoud_erp.services import workflow_task_recovery as recovery

        manager = self.records['employee']
        self._design_recovery(manager)
        self.instance.graph_snapshot_json = workflow_graph_snapshot.capture(self.definition)
        self.instance.db_insert()
        substitute = frappe.db.get_value('Employee', {'company': self.company, 'user_id': ACCOUNTANT_USER})
        _row('ASOUD Secretariat Member', secretariat=self.parent.name, employee=substitute, status='Active')
        self._grant_recovery_fixture(EMPLOYEE_USER, manager, 'secretariat.task.reassign')
        self._grant_recovery_fixture(ACCOUNTANT_USER, substitute, 'secretariat.registration.incoming')
        task = self.task(APPROVER_USER)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        _row('ASOUD Workflow Activity', workflow_task=task.name, workflow_instance=self.instance.name,
             workflow_stage=self.stage, action='Claim', actor=APPROVER_USER, created_on=now_datetime())
        try:
            frappe.set_user(EMPLOYEE_USER)
            with self.assertRaises(frappe.PermissionError):
                recovery.preview(task.name)
            self.assertNotIn(recovery.recover, frappe.whitelisted)
            self.assertEqual(runtime.list_task_recovery(self.company)['data'], {'available': False})
            with self.assertRaises(frappe.PermissionError):
                runtime.recover_secretariat_task(self.company, task.name, ACCOUNTANT_USER, 'fixture',
                                                 'a' * 64, uuid4().hex)
            self.assertFalse(sync.execute_mutation(uuid4().hex,
                'asoud_erp.api.v1.workflow_runtime.recover_secretariat_task', {})['ok'])
            with patch.object(recovery, '_enabled', return_value=True):
                with self.assertRaises(frappe.PermissionError):
                    recovery.preview(task.name)
                self.assertEqual(runtime.list_task_recovery(self.company)['data']['count'], 0)
                frappe.set_user('Administrator')
                # Explicit native ACL on the synthetic source only. Recovery
                # does not create shares; Task remains private to its assignee.
                for user in (EMPLOYEE_USER, ACCOUNTANT_USER):
                    frappe.share.add('Employee', self.records['approver'], user, read=1)
                frappe.set_user(EMPLOYEE_USER)
                with self.assertRaises(frappe.PermissionError):
                    runtime.get_workflow_task(task.name)
                with self.assertRaises(frappe.PermissionError):
                    runtime.get_task_recovery('invalid-office', task.name)
                first = runtime.get_task_recovery(self.company, task.name)['data']
                self.assertEqual([row['user'] for row in first['candidates']], [ACCOUNTANT_USER])
                self.assertNotIn('document', first)
                self.assertEqual(runtime.list_task_recovery(self.company)['data']['count'], 1)
                self.assertEqual(runtime.list_task_recovery(self.company, query='آزمون ایزوله')['data']['items'], [])
                key = uuid4().hex
                request = (task.name, ACCOUNTANT_USER, ' مسئول قبلی فاقد صلاحیت است. ', first['revision'], key)
                with patch.object(runtime, '_record_activity', side_effect=RuntimeError('activity fixture')):
                    with self.assertRaises(RuntimeError):
                        recovery.recover(*request)
                with patch.object(recovery.security_audit, 'record', side_effect=RuntimeError('audit fixture')):
                    with self.assertRaises(RuntimeError):
                        recovery.recover(*request)
                native_set_value = frappe.db.set_value

                def fail_receipt(doctype, key, fields, *args, **kwargs):
                    if doctype == 'ASOUD API Request' and isinstance(fields, dict) and fields.get('status') == 'Completed':
                        raise RuntimeError('receipt fixture')
                    return native_set_value(doctype, key, fields, *args, **kwargs)

                with patch.object(frappe.db, 'set_value', side_effect=fail_receipt):
                    with self.assertRaisesRegex(RuntimeError, 'receipt fixture'):
                        recovery.recover(*request)
                self.assertEqual(frappe.db.get_value(task.doctype, task.name, 'assigned_to'), APPROVER_USER)
                self.assertEqual(frappe.db.count(recovery.ACTIVITY, {'workflow_task': task.name}), 1)
                self.assertFalse(frappe.db.exists('ASOUD Security Audit',
                    {'target': task.name, 'action': 'workflow.secretariat_task_recovery'}))
                self.assertFalse(frappe.db.exists('ASOUD API Request',
                    'secretariat-recovery-' + recovery._digest(EMPLOYEE_USER, key)))
                result = recovery.recover(*request)
                self.assertEqual(recovery.recover(*request), result)
                self.assertEqual(runtime.list_task_recovery(self.company)['data']['count'], 0)
                with self.assertRaises(frappe.TimestampMismatchError):
                    recovery.recover(task.name, ACCOUNTANT_USER, 'توضیح دیگر', first['revision'], key)
                frappe.defaults.set_user_default('company', '', user=EMPLOYEE_USER)
                with self.assertRaises(frappe.PermissionError):
                    recovery.recover(*request)
                frappe.defaults.set_user_default('company', self.company, user=EMPLOYEE_USER)
                frappe.db.set_value('ASOUD Access Assignment',
                    {'user': EMPLOYEE_USER, 'company': self.company}, 'action_permissions_json', None)
                with self.assertRaises(frappe.PermissionError):
                    recovery.recover(*request)
        finally:
            frappe.set_user('Administrator')
        self.assertEqual(frappe.db.get_value(task.doctype, task.name, ['assigned_to', 'action', 'status']),
                         (ACCOUNTANT_USER, 'Claimed', 'Open'))
        self.assertEqual(frappe.db.count(task.doctype, {'workflow_instance': self.instance.name}), 1)
        self.assertEqual(frappe.db.get_value(self.instance.doctype, self.instance.name, 'graph_snapshot_json'),
                         self.instance.graph_snapshot_json)
        events = frappe.get_all(recovery.ACTIVITY, filters={'workflow_task': task.name},
                                fields=['actor', 'action', 'change_json'])
        self.assertEqual({(row.action, row.actor) for row in events},
                         {('Claim', APPROVER_USER), (recovery.ACTION, EMPLOYEE_USER)})
        event = next(row for row in events if row.action == recovery.ACTION)
        self.assertEqual(json.loads(event.change_json)['previous_assignee'], APPROVER_USER)
        forged = frappe.get_doc(doctype=recovery.ACTIVITY, workflow_task=task.name,
            workflow_instance=self.instance.name, workflow_stage=self.stage, action=recovery.ACTION,
            actor=APPROVER_USER, created_on=now_datetime())
        with self.assertRaises(frappe.PermissionError):
            forged.insert(ignore_permissions=True)

    def test_live_member_office_and_source_permission(self):
        with patch.object(eligibility, '_operation_allowed', return_value=True):
            self.assertIn(APPROVER_USER, workflow_user_action.users_for(self.stage_doc, self.instance))
            frappe.defaults.set_user_default('company', '', user=APPROVER_USER)
            self.assertIn(APPROVER_USER, workflow_user_action.users_for(self.stage_doc, self.instance))
            with self.assertRaises(frappe.PermissionError):
                eligibility.check_actor(self.instance, self.stage, 'Claim', user=APPROVER_USER)
            frappe.defaults.set_user_default('company', self.company, user=APPROVER_USER)
            self.assertIsNotNone(eligibility.check_actor(self.instance, self.stage, 'Claim', user=APPROVER_USER))
            for doctype, key, field, denied, restored in (
                ('ASOUD Secretariat Member', self.a.name, 'status', 'Ended', 'Active'),
                ('Employee', self.records['approver'], 'status', 'Inactive', 'Active'),
                ('Employee', self.records['approver'], 'user_id', None, APPROVER_USER),
                ('User', APPROVER_USER, 'enabled', 0, 1),
                ('ASOUD Secretariat', self.parent.name, 'active', 0, 1),
            ):
                frappe.db.set_value(doctype, key, field, denied)
                with self.assertRaises(frappe.PermissionError, msg=doctype):
                    eligibility.check_actor(self.instance, self.stage, 'Complete', user=APPROVER_USER)
                frappe.db.set_value(doctype, key, field, restored)
            self.instance.reference_name = '不存在'
            with self.assertRaises(frappe.PermissionError):
                eligibility.check_actor(self.instance, self.stage, 'Claim', user=APPROVER_USER)

    def test_recovery_list_authorizes_before_count_and_page(self):
        from asoud_erp.services import workflow_task_recovery as recovery

        unpinned = self.instance.graph_snapshot_json
        manager = self.records['employee']
        self._design_recovery(manager)
        pinned = workflow_graph_snapshot.capture(self.definition)
        self._grant_recovery_fixture(EMPLOYEE_USER, manager, 'secretariat.task.reassign')
        frappe.share.add('Employee', self.records['approver'], EMPLOYEE_USER, read=1)
        prefix = f'phase652c-{uuid4().hex[:10]}-'
        allowed = []
        profile = os.getenv('ASOUD_RECOVERY_PROFILE') == '1'
        if profile:
            from asoud_erp.integration_tests import recovery_performance

            recovery_performance.environment()

        def seed(i, tag, eligible, near_miss):
            instance = _row(recovery.INSTANCE, workflow_definition=self.definition,
                status='Running', current_stage=self.stage, subject='محرمانه-آزمون',
                reference_doctype='Employee',
                reference_name=self.records['approver'] if eligible else 'NO-SUCH-EMPLOYEE',
                graph_snapshot_json=pinned if eligible or near_miss else unpinned,
                started_by='Administrator', started_on=now_datetime())
            task = _row(recovery.TASK, name=f'{prefix}{tag}{i:04d}', workflow_instance=instance.name,
                workflow_stage=self.stage, task_title='محرمانه-آزمون', assigned_to=APPROVER_USER,
                status='Open' if eligible or i % 7 else 'Completed', action='Claimed',
                assigned_on=now_datetime())
            if eligible:
                _row(recovery.ACTIVITY, workflow_task=task.name, workflow_instance=instance.name,
                    workflow_stage=self.stage, action='Claim', actor=APPROVER_USER, created_on=now_datetime())
                return task.name
            return None

        frappe.db.savepoint('phase653_fixture')
        try:
            for low, size in ((0, 10), (10, 50), (50, 200), (200, 1000)):
                for i in range(low, size):
                    # Place inaccessible records among the first matches and
                    # keep authorized records beyond the SQL batch boundary.
                    eligible = i % 20 == 0 and len(allowed) < 30
                    if name := seed(i, '', eligible, i % 3 == 1 and i < 640):
                        allowed.append(name)
                frappe.set_user(EMPLOYEE_USER)
                with patch.object(recovery, '_enabled', return_value=True):
                    with patch.object(frappe.db, 'sql', wraps=frappe.db.sql) as sql:
                        started = perf_counter()
                        page = recovery.list_recovery(self.company)
                        elapsed = (perf_counter() - started) * 1000
                    print(f'RECOVERY_LIST size={size} visible={len(allowed)} queries={sql.call_count} ms={elapsed:.1f}')
                    if profile:
                        self.assertEqual(page, recovery_performance.measure(recovery, self.company, size, allowed))
                    self.assertEqual(page['count'], len(allowed))
                    self.assertEqual([r['task'] for r in page['items']], allowed[:25])
                    if len(allowed) > 25:
                        self.assertEqual(page['next_start'], 25)
                        next_page = recovery.list_recovery(self.company, start=25)
                        self.assertEqual([r['task'] for r in next_page['items']], allowed[25:])
                        self.assertIsNone(next_page['next_start'])
                    self.assertEqual(recovery.list_recovery(self.company, query='محرمانه-آزمون')['items'], [])
                    self.assertEqual(recovery.list_recovery(self.company, query='ثبت نامه وارده')['count'], len(allowed))
                    if allowed:
                        detail = recovery.detail(self.company, allowed[0])
                        self.assertEqual(detail['candidates'], [])
                        self.assertNotIn('محرمانه-آزمون', json.dumps(detail, ensure_ascii=False, default=str))
                frappe.set_user('Administrator')
            if profile and os.getenv('ASOUD_RECOVERY_RATIOS') == '1':
                frappe.db.rollback(save_point='phase653_fixture')
                for ratio in (0, 3, 25, 50, 100):
                    frappe.db.savepoint('phase653_ratio')
                    names = [name for i in range(100)
                             if (name := seed(i, f'{ratio}-', i < ratio, i % 3 == 1))]
                    frappe.set_user(EMPLOYEE_USER)
                    with patch.object(recovery, '_enabled', return_value=True):
                        page = recovery_performance.measure(recovery, self.company, 100, names,
                                                           label=f'ratio-{ratio}')
                    self.assertEqual(page['count'], len(names))
                    frappe.set_user('Administrator')
                    frappe.db.rollback(save_point='phase653_ratio')
                if os.getenv('ASOUD_RECOVERY_LARGE') == '1':
                    names = [name for i in range(5000)
                             if (name := seed(i, 'large-', i % 100 < 3, i % 3 == 1))]
                    frappe.set_user(EMPLOYEE_USER)
                    with patch.object(recovery, '_enabled', return_value=True):
                        page = recovery_performance.measure(recovery, self.company, 5000, names, label='large')
                    self.assertEqual(page['count'], 150)
        finally:
            frappe.set_user('Administrator')

    def test_bulk_recovery_matches_point_recovery_after_live_changes(self):
        from asoud_erp.integration_tests import recovery_performance
        from asoud_erp.services import workflow_task_recovery as recovery

        unpinned = self.instance.graph_snapshot_json
        manager = self.records['employee']
        self._design_recovery(manager)
        self.instance.graph_snapshot_json = workflow_graph_snapshot.capture(self.definition)
        self.instance.db_insert()
        self._grant_recovery_fixture(EMPLOYEE_USER, manager, 'secretariat.task.reassign')
        task = self.task(APPROVER_USER)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        claim = _row(recovery.ACTIVITY, workflow_instance=self.instance.name, workflow_task=task.name,
                    workflow_stage=self.stage, action='Claim', actor=APPROVER_USER, created_on=now_datetime())

        def check(label, visible):
            try:
                frappe.set_user(EMPLOYEE_USER)
                page = recovery.list_recovery(self.company)
                self.assertEqual([item['task'] for item in page['items']], [task.name] if visible else [], label)
                self.assertEqual(page['count'], int(visible), label)
                if visible:
                    item = recovery.detail(self.company, task.name)
                    self.assertEqual(page['items'][0], {k: item[k] for k in page['items'][0]})
                    self.assertEqual(item['candidates'], [])
                else:
                    with self.assertRaises(frappe.PermissionError, msg=label):
                        recovery.detail(self.company, task.name)
                recovery_performance.verify_scenario(recovery, self.company, label, page)
            finally:
                frappe.set_user('Administrator')

        with patch.object(recovery, '_enabled', return_value=True):
            check('missing-native-source-acl', False)
            share = frappe.share.add('Employee', self.records['approver'], EMPLOYEE_USER, read=1)
            check('claimed-no-replacement', True)
            register = frappe.db.get_value('ASOUD Secretariat Register',
                {'secretariat': self.parent.name, 'is_active': 1}, 'name')
            for doctype, name, field, value, label in (
                (task.doctype, task.name, 'status', 'Completed', 'completed'),
                (task.doctype, task.name, 'action', 'Awaiting Claim', 'before-claim'),
                (claim.doctype, claim.name, 'actor', EMPLOYEE_USER, 'foreign-claim-actor'),
                (self.instance.doctype, self.instance.name, 'status', 'Completed', 'completed-instance'),
                (self.instance.doctype, self.instance.name, 'graph_snapshot_json', unpinned, 'legacy-unpinned'),
                (self.instance.doctype, self.instance.name, 'graph_snapshot_json', '{}', 'incomplete-snapshot'),
                (self.instance.doctype, self.instance.name, 'graph_snapshot_json', '{bad', 'invalid-snapshot'),
                (self.parent.doctype, self.parent.name, 'active', 0, 'inactive-destination'),
                ('ASOUD Secretariat Register', register, 'is_active', 0, 'inactive-register'),
                (self.instance.doctype, self.instance.name, 'reference_name', 'MISSING', 'deleted-source'),
            ):
                previous = frappe.db.get_value(doctype, name, field)
                frappe.db.set_value(doctype, name, field, value)
                check(label, False)
                frappe.db.set_value(doctype, name, field, previous)
            peer = self.task(ACCOUNTANT_USER)
            check('parallel-open-tasks', False)
            frappe.db.delete(peer.doctype, {'name': peer.name})
            historical = _row(recovery.ACTIVITY, workflow_instance='historical-instance', workflow_task=task.name,
                action=recovery.ACTION, created_on=now_datetime())
            check('prior-recovery-even-with-orphaned-history', False)
            frappe.db.delete(historical.doctype, {'name': historical.name})
            check('scope-restored', True)
            frappe.db.delete(share.doctype, {'name': share.name})
            check('native-acl-revoked-next-request', False)

    def test_claim_membership_loss_reactivation_and_complete_replay(self):
        own, peer = self.task(APPROVER_USER), self.task(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            own.validate()
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc('ASOUD Workflow Instance', self.instance.name).save()
        with patch.object(eligibility, '_operation_allowed', return_value=True):
            frappe.set_user(APPROVER_USER)
            self.assertFalse(sync.execute_mutation(uuid4().hex,
                'asoud_erp.api.v1.workflow_runtime.complete_workflow_task',
                {'task': own.name, 'action': 'Claim'})['ok'])
            self.assertTrue(runtime.complete_workflow_task(own.name, 'Claim')['data']['claimed'])
            self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', peer.name, 'status'), 'Cancelled')
            self.assertNotIn(own.name, {row['name'] for row in runtime.list_my_workflow_tasks()['data']})
            self.assertEqual(runtime.get_workflow_task(own.name)['data']['status'], 'Open')
            with self.assertRaises(frappe.PermissionError):
                runtime.complete_workflow_task(own.name, 'Claim')
            frappe.db.set_value('ASOUD Secretariat Member', self.a.name, 'status', 'Ended')
            with self.assertRaises(frappe.PermissionError):
                runtime.complete_workflow_task(own.name, 'Complete')
            with self.assertRaises(frappe.PermissionError):
                runtime.get_workflow_task(own.name)
            self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', own.name,
                ['status', 'assigned_to', 'action']), ('Open', APPROVER_USER, 'Claimed'))
            frappe.db.set_value('ASOUD Secretariat Member', self.a.name, 'status', 'Active')
            args = dict(task=own.name, action='Complete', response={'action_result': 'done'}, request_id=uuid4().hex)
            result = runtime.complete_workflow_task(**args)
            self.assertEqual(runtime.complete_workflow_task(**args), result)
            self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {'workflow_task': own.name, 'action': 'Complete'}), 1)
            with self.assertRaises(frappe.ValidationError):
                runtime.complete_workflow_task(**(args | {'comment': 'محتوای متفاوت'}))
            frappe.defaults.set_user_default('company', '', user=APPROVER_USER)
            with self.assertRaises(frappe.PermissionError):
                runtime.complete_workflow_task(**args)

    def test_fixed_register_is_bound_to_snapshot_and_checks_live_state(self):
        register = _row('ASOUD Secretariat Register', secretariat=self.parent.name,
                        register_name='آزمون', register_code=uuid4().hex[:10], register_type='Incoming', is_active=1)
        snapshot = json.loads(self.instance.graph_snapshot_json)
        source = next(row for row in snapshot['stages'] if row['name'] == self.stage)
        config = json.loads(source['config_json'])
        config[KEY].update(policy='Fixed', register=register.name)
        source['config_json'] = json.dumps(config)
        self.instance.graph_snapshot_json = json.dumps(snapshot)
        self.assertEqual(eligibility.scope_for(self.instance, self.stage).register, register.name)
        for field, value, restored in (('is_active', 0, 1), ('register_type', 'Outgoing', 'Incoming'),
                                       ('secretariat', uuid4().hex, self.parent.name)):
            frappe.db.set_value('ASOUD Secretariat Register', register.name, field, value)
            with self.assertRaises(frappe.PermissionError):
                eligibility.scope_for(self.instance, self.stage)
            frappe.db.set_value('ASOUD Secretariat Register', register.name, field, restored)

    def test_base_member_batch_size_does_not_increase_query_count(self):
        scope = eligibility.scope_for(self.instance, self.stage)
        for low, size in ((2, 10), (10, 50), (50, 200), (200, 250)):
            for _ in range(low, size):
                email = f'phase63-{uuid4().hex}@example.invalid'
                _row('User', name=email, email=email, first_name='Synthetic', user_type='System User', enabled=1)
                employee = _row('Employee', first_name='Synthetic', company=self.company, status='Active',
                                user_id=email)
                _row('ASOUD Secretariat Member', secretariat=self.parent.name, employee=employee.name, status='Active')
            with patch.object(frappe.db, 'sql', wraps=frappe.db.sql) as sql:
                started = perf_counter()
                result = eligibility._members(scope)
                elapsed = (perf_counter() - started) * 1000
                self.assertEqual(sql.call_count, 1)
            self.assertEqual(len(set(result)), size)
            print(f'SECRETARIAT_BASE_MEMBERS size={size}, queries=1, elapsed_ms={elapsed:.2f}')


class TestSecretariatClaimRace(FrappeTestCase):
    def test_two_managers_race_to_recover_same_task(self):
        from asoud_erp.services import workflow_task_recovery as recovery
        from asoud_erp.services.action_permissions import assignment_json
        from asoud_erp.services.office_permission_profiles import account_role

        self.assertTrue(frappe.conf.allow_tests)
        self.assertTrue(frappe.local.site.endswith('.localhost'))
        company = frappe.db.get_value('ASOUD Company Setup', {'office_saved': 1}, 'company')
        self.assertTrue(company, 'A disposable test office is required.')
        made, users, threads, receipts, output = [], [], [], [], []
        task = None

        def create(doctype, **values):
            doc = _row(doctype, **values)
            made.append((doctype, doc.name))
            return doc

        def account(action=None):
            email = f'phase652c-{uuid4().hex}@example.invalid'
            create('User', name=email, email=email, first_name='Synthetic',
                   user_type='System User', enabled=1)
            users.append(email)
            employee = create('Employee', first_name='Synthetic', company=company, status='Active', user_id=email)
            frappe.defaults.set_user_default('company', company, user=email)
            if action:
                role = account_role(email, company)
                create('Role', name=role, role_name=role, disabled=0)
                create('ASOUD Access Assignment', user=email, company=company, employee=employee.name,
                       native_role=role, action_permissions_json=assignment_json([action]))
            return email, employee.name

        try:
            frappe.set_user('Administrator')
            title = f'Synthetic {uuid4().hex}'
            parent = create('ASOUD Secretariat', title=title, company=company, code=uuid4().hex,
                            active=1, coverage='Company')
            create('ASOUD Secretariat Register', secretariat=parent.name, register_name=title,
                   register_code=uuid4().hex[:10], register_type='Incoming', is_active=1)
            managers = [account('secretariat.task.reassign') for _ in range(2)]
            replacements = [account('secretariat.registration.incoming') for _ in range(2)]
            owner, _ = account()
            for _, employee in replacements:
                create('ASOUD Secretariat Member', secretariat=parent.name, employee=employee, status='Active')
            source = create('Department', company=company, department_name=title, disabled=0)
            for email, _ in managers + replacements:
                share = frappe.share.add('Department', source.name, email, read=1)
                made.append(('DocShare', share.name))
            definition = create('ASOUD Workflow Definition', workflow_title=title, company=company,
                                status='Inactive', readiness_status='Pending')
            config = {'action_contract_version': 1, 'task_purpose': 'Existing', 'result_mode': 'Simple',
                      KEY: {'schema_version': 1, 'secretariat': parent.name, 'direction': 'Incoming',
                            'policy': 'DuringAction', 'register': None, 'assignee_source': 'SecretariatMembers',
                            'recovery_policy': {'schema_version': 1, 'enabled': True,
                                                'manager_employees': [p for _, p in managers]}}}
            stage = create('ASOUD Workflow Stage', workflow_definition=definition.name, stage_type='User Task',
                           stage_title=title, config_json=json.dumps(config))
            instance = create(recovery.INSTANCE, workflow_definition=definition.name, subject=title, status='Running',
                current_stage=stage.name, started_by='Administrator', started_on=now_datetime(),
                reference_doctype=source.doctype, reference_name=source.name,
                graph_snapshot_json=workflow_graph_snapshot.capture(definition.name))
            task = create(recovery.TASK, workflow_instance=instance.name, workflow_stage=stage.name,
                          task_title=title, assigned_to=owner, status='Open', action='Claimed',
                          assigned_on=now_datetime(), due_on=now_datetime())
            create(recovery.ACTIVITY, workflow_task=task.name, workflow_instance=instance.name,
                   workflow_stage=stage.name, action='Claim', actor=owner, created_on=now_datetime())
            revision = recovery._revision(task, instance)
            site, sites_path = frappe.local.site, frappe.local.sites_path
            barrier = threading.Barrier(2, timeout=12)
            frappe.db.commit()

            def transfer(actor, replacement, key, *, force_timeout=False):
                frappe.init(site=site, sites_path=sites_path)
                frappe.connect()
                try:
                    frappe.set_user(actor)
                    # Synchronize just before the real locking path.
                    if force_timeout:
                        frappe.db.sql('set session innodb_lock_wait_timeout = 1')
                    else:
                        barrier.wait()
                    recovery.recover(task.name, replacement, 'synthetic race', revision, key, company=company)
                    frappe.db.commit()
                    output.append(('success', replacement))
                except Exception as error:
                    frappe.db.rollback()
                    output.append((type(error).__name__, str(error)))
                finally:
                    frappe.destroy()

            with patch.object(recovery, '_enabled', return_value=True):
                # Hold the existing Task lock from the coordinator while a
                # second connection attempts the real recovery command.
                frappe.get_doc(recovery.TASK, task.name, for_update=True)
                actor, replacement = managers[0][0], replacements[0][0]
                key = uuid4().hex
                receipts.append('secretariat-recovery-' + recovery._digest(actor, key))
                thread = threading.Thread(target=transfer, args=(actor, replacement, key),
                                          kwargs={'force_timeout': True})
                threads.append(thread)
                thread.start()
                thread.join(timeout=10)
                frappe.db.rollback()
                self.assertFalse(thread.is_alive())
                self.assertEqual([kind for kind, _ in output], ['QueryTimeoutError'], output)
                self.assertEqual(frappe.db.get_value(recovery.TASK, task.name, 'assigned_to'), owner)
                self.assertFalse(frappe.db.exists('ASOUD API Request', receipts[-1]))
                output.clear()
                frappe.db.rollback()
                for (actor, _), (replacement, _) in zip(managers, replacements):
                    key = uuid4().hex
                    receipts.append('secretariat-recovery-' + recovery._digest(actor, key))
                    thread = threading.Thread(target=transfer, args=(actor, replacement, key))
                    threads.append(thread)
                    thread.start()
                for thread in threads:
                    thread.join(timeout=25)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(sorted(kind for kind, _ in output), ['TimestampMismatchError', 'success'], output)
            frappe.db.rollback()
            winner = next(replacement for kind, replacement in output if kind == 'success')
            stored = frappe.get_doc(task.doctype, task.name)
            self.assertEqual((stored.assigned_to, stored.action, stored.status, stored.due_on, stored.workflow_stage),
                             (winner, 'Claimed', 'Open', task.due_on, stage.name))
            self.assertEqual(frappe.db.count(recovery.ACTIVITY, {'workflow_task': task.name}), 2)
            self.assertEqual(frappe.db.count('ASOUD Security Audit', {'target': task.name}), 1)
            self.assertEqual(frappe.db.count('ASOUD API Request', {'name': ['in', receipts], 'status': 'Completed'}), 1)
        finally:
            if all(not thread.is_alive() for thread in threads):
                frappe.db.rollback()
                if task:
                    frappe.db.delete(recovery.ACTIVITY, {'workflow_task': task.name})
                    frappe.db.delete('ASOUD Security Audit', {'target': task.name})
                if receipts:
                    frappe.db.delete('ASOUD API Request', {'name': ['in', receipts]})
                for user in users:
                    frappe.defaults.clear_user_default('company', user=user)
                for doctype, name in reversed(made):
                    frappe.db.delete(doctype, {'name': name})
                frappe.db.commit()

    def test_two_connections_claim_one_obligation_and_end_membership_blocks_completion(self):
        self.assertTrue(frappe.conf.allow_tests)
        self.assertTrue(frappe.local.site.endswith('.localhost'))
        frappe.set_user('Administrator')
        company = frappe.db.get_value('ASOUD Company Setup', {'office_saved': 1}, 'company')
        if not company:
            company = next((name for name in frappe.get_all('Company', pluck='name')
                            if not frappe.db.exists('ASOUD Company Setup', {'company': name})), None)
        self.assertTrue(company, 'The concurrency fixture needs a test office.')
        made, users, threads = [], [], []
        instance = None

        def create(doctype, **values):
            doc = _row(doctype, **values)
            made.append((doctype, doc.name))
            return doc

        try:
            if not frappe.db.exists('ASOUD Company Setup', {'company': company, 'office_saved': 1}):
                # Keep any identically scoped setup row intact; only insert a disposable fixture.
                create('ASOUD Company Setup', company=company, office_saved=1)
            title = f'Synthetic {uuid4().hex}'
            parent = create('ASOUD Secretariat', title=title, company=company, code=uuid4().hex, active=1,
                            coverage='Company')
            register = create('ASOUD Secretariat Register', secretariat=parent.name, register_name=title,
                              register_code=uuid4().hex[:10], register_type='Incoming', is_active=1)
            definition = create('ASOUD Workflow Definition', workflow_title=title, company=company,
                                status='Inactive', readiness_status='Pending')
            config = json.dumps({'action_contract_version': 1, 'task_purpose': 'Existing',
                'result_mode': 'Simple', 'allow_add_attachments': False,
                KEY: {'schema_version': 1, 'secretariat': parent.name, 'direction': 'Incoming',
                      'policy': 'DuringAction', 'register': None, 'assignee_source': 'SecretariatMembers'}})
            stage = create('ASOUD Workflow Stage', workflow_definition=definition.name,
                           stage_type='User Task', stage_title=title, config_json=config)
            source = create('Department', company=company, department_name=title, disabled=0)
            instance = create('ASOUD Workflow Instance', workflow_definition=definition.name, subject=title,
                status='Running', current_stage=stage.name, started_by='Administrator', started_on=now_datetime(),
                reference_doctype='Department', reference_name=source.name,
                graph_snapshot_json=workflow_graph_snapshot.capture(definition.name))
            jobs, members = [], {}
            for _ in range(2):
                email = f'phase63-race-{uuid4().hex}@example.invalid'
                create('User', name=email, email=email, first_name='Synthetic', user_type='System User', enabled=1)
                users.append(email)
                frappe.defaults.set_user_default('company', company, user=email)
                employee = create('Employee', first_name='Synthetic', company=company, status='Active', user_id=email)
                members[email] = create('ASOUD Secretariat Member', secretariat=parent.name,
                                        employee=employee.name, status='Active').name
                task = create('ASOUD Workflow Task', workflow_instance=instance.name, workflow_stage=stage.name,
                              task_title=title, assigned_to=email, status='Open', action='Awaiting Claim',
                              assigned_on=now_datetime())
                jobs.append((email, task.name))
            frappe.db.commit()

            allowed = frappe.has_permission

            def read(doctype, ptype='read', doc=None, *args, **kwargs):
                name = doc if isinstance(doc, str) else getattr(doc, 'name', None)
                if (doctype, ptype, name) == ('Department', 'read', source.name) and kwargs.get('user') in users:
                    return True  # independent permission fixture only for the disposable source.
                return allowed(doctype, ptype, doc, *args, **kwargs)

            site, sites_path = frappe.local.site, frappe.local.sites_path
            first_user, first_task = jobs[0]
            frappe.db.set_value('ASOUD Secretariat Member', members[first_user], 'status', 'Ended')
            waiting_claim, preclaim = threading.Event(), []
            original_members = eligibility._members

            def before_claim_members(*args, **kwargs):
                if kwargs.get('lock'):
                    waiting_claim.set()
                return original_members(*args, **kwargs)

            with (patch.object(eligibility, '_operation_allowed', return_value=True),
                  patch.object(eligibility, '_members', side_effect=before_claim_members),
                  patch.object(frappe, 'has_permission', read)):
                thread = threading.Thread(target=_complete_in_own_connection,
                    args=(site, sites_path, first_user, first_task, 'Claim', threading.Barrier(1), preclaim))
                threads.append(thread)
                thread.start()
                reached = waiting_claim.wait(timeout=10)
                frappe.db.commit()
                thread.join(timeout=12)
            self.assertTrue(reached, preclaim)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(preclaim), 1)
            self.assertIn('PermissionError', preclaim[0][1])
            self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', first_task, 'action'), 'Awaiting Claim')
            self.assertFalse(frappe.db.exists('ASOUD Workflow Activity',
                {'workflow_instance': instance.name, 'action': 'Claim'}))
            frappe.db.set_value('ASOUD Secretariat Member', members[first_user], 'status', 'Active')
            frappe.db.commit()

            barrier, out = threading.Barrier(2, timeout=15), []
            with patch.object(eligibility, '_operation_allowed', return_value=True), patch.object(frappe, 'has_permission', read):
                for user, task in jobs:
                    thread = threading.Thread(target=_complete_in_own_connection,
                        args=(site, sites_path, user, task, 'Claim', barrier, out))
                    threads.append(thread)
                    thread.start()
                for thread in threads:
                    thread.join(timeout=20)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            frappe.db.rollback()
            self.assertEqual(sorted(kind for kind, _ in out), ['error', 'ok'], out)
            self.assertEqual(frappe.db.count('ASOUD Workflow Activity',
                {'workflow_instance': instance.name, 'action': 'Claim'}), 1)
            self.assertEqual(sorted(frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': instance.name},
                                                    pluck='action')), ['Claimed', 'Claimed Elsewhere'])
            # A second connection reaches the fresh membership lock while the first
            # holds an uncommitted End. Its earlier unlocked read saw Active.
            winner, owned = frappe.db.get_value('ASOUD Workflow Task',
                {'workflow_instance': instance.name, 'action': 'Claimed'}, ['assigned_to', 'name'])
            frappe.db.set_value('ASOUD Secretariat Member', members[winner], 'status', 'Ended')
            checked = threading.Event()
            real_members = eligibility._members

            def members_read(*args, **kwargs):
                if kwargs.get('lock'):
                    checked.set()
                return real_members(*args, **kwargs)

            completion = []
            with (patch.object(eligibility, '_operation_allowed', return_value=True),
                  patch.object(eligibility, '_members', side_effect=members_read),
                  patch.object(frappe, 'has_permission', read)):
                thread = threading.Thread(target=_complete_in_own_connection,
                    args=(site, sites_path, winner, owned, 'Complete', threading.Barrier(1), completion))
                threads.append(thread)
                thread.start()
                reached_lock = checked.wait(timeout=10)
                frappe.db.commit()
                thread.join(timeout=12)
            self.assertTrue(reached_lock, completion)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(completion), 1)
            self.assertEqual(completion[0][0], 'error')
            self.assertIn('PermissionError', completion[0][1])
            self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', owned, ['status', 'assigned_to']),
                             ('Open', winner))
            self.assertFalse(frappe.db.exists('ASOUD Workflow Activity',
                {'workflow_instance': instance.name, 'action': 'Complete'}))

            # Actual concurrent locking reads of live route validation. No
            # destination or content is saved in the reader's transaction.
            for doctype, name, field, disabled, restored in (
                (parent.doctype, parent.name, 'coverage', 'Selected', 'Company'),
                (parent.doctype, parent.name, 'active', 0, 1),
                (register.doctype, register.name, 'is_active', 0, 1),
            ):
                frappe.get_doc(parent.doctype, parent.name, for_update=True)
                frappe.db.set_value(doctype, name, field, disabled)
                reached_route, outcome = threading.Event(), []
                validate_destination = routing._validate_destination

                def reached(*args, **kwargs):
                    reached_route.set()
                    return validate_destination(*args, **kwargs)

                def validate_in_connection():
                    frappe.init(site=site, sites_path=sites_path)
                    frappe.connect()
                    try:
                        frappe.set_user('Administrator')
                        eligibility.scope_for(instance, stage.name, lock=True)
                        outcome.append('allowed')
                    except frappe.PermissionError:
                        outcome.append('denied')
                    finally:
                        frappe.db.rollback()
                        frappe.destroy()

                with patch.object(routing, '_validate_destination', side_effect=reached):
                    thread = threading.Thread(target=validate_in_connection)
                    threads.append(thread)
                    thread.start()
                    reached_reader = reached_route.wait(timeout=10)
                    frappe.db.commit()
                    thread.join(timeout=12)
                self.assertTrue(reached_reader, field)
                self.assertFalse(thread.is_alive())
                self.assertEqual(outcome, ['denied'], field)
                frappe.db.set_value(doctype, name, field, restored)
                frappe.db.commit()
            self.assertEqual(frappe.db.get_value(instance.doctype, instance.name, 'graph_snapshot_json'),
                             instance.graph_snapshot_json)
        finally:
            if all(not thread.is_alive() for thread in threads):
                frappe.db.rollback()
                if instance:
                    frappe.db.delete('ASOUD Workflow Activity', {'workflow_instance': instance.name})
                for user in users:
                    frappe.defaults.clear_user_default('company', user=user)
                for doctype, name in reversed(made):
                    frappe.db.delete(doctype, {'name': name})
                frappe.db.commit()
