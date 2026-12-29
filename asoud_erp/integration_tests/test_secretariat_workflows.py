import json
from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import secretariat_workflows as api
from asoud_erp.api.v1 import secretariats, sync, workflow, workflow_runtime
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.services.secretariat_create import secretariat_insert
from asoud_erp.services.secretariat_workflow_guard import KEY


class TestSecretariatWorkflowLinks(APITestCase):
    def setUp(self):
        super().setUp()
        setup = (frappe.get_doc('ASOUD Company Setup', self.company)
                 if frappe.db.exists('ASOUD Company Setup', self.company)
                 else frappe.new_doc('ASOUD Company Setup'))
        setup.company, setup.office_saved = self.company, 1
        setup.save(ignore_permissions=True)
        frappe.defaults.set_user_default('company', self.company)
        with secretariat_insert():
            parent = frappe.get_doc(doctype='ASOUD Secretariat', title='دبیرخانه آزمایشی',
                                    code='WF-' + uuid4().hex[:9], company=self.company, active=0).insert()
        self.scope = dict(company=self.company, secretariat_id=parent.name)
        self.definition, stages = make_definition(self.company, approvals=0, fields=[])
        self.stage = next(s.name for s in stages.values() if s.stage_type == 'User Task')
        # make_definition creates an executable graph fixture; set the fixture to a never-run design.
        frappe.db.set_value('ASOUD Workflow Definition', self.definition,
                            {'status': 'Inactive', 'readiness_status': 'Pending'})
        workflow.save_start_settings(self.definition, 'Manual', ['System Manager'], 'General Subject',
                                     settings={'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        workflow.save_stage_settings(self.definition, self.stage, {
            'title': 'ثبت دبیرخانه', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
        })

    def data(self):
        return api.get_context(**self.scope, definition=self.definition)['data']

    def test_linked_register_cannot_be_disabled_or_change_direction(self):
        from asoud_erp.api.v1 import secretariat_registers as registers

        created = registers.create_secretariat_register(**self.scope, register_name='دفتر آزمون',
            register_code='IN-DEPENDENCY', register_type='Incoming', active=True,
            request_key=uuid4().hex)['data']['register']
        args = self.args() | {'policy': 'Fixed', 'register_id': created['id']}
        api.save_link(**args)
        # Simulate a legacy live dependency without bypassing the runtime guard
        # through a public API or creating any executable workflow instance.
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'status', 'Active')
        current = registers.get_secretariat_register(**self.scope, register_id=created['id'])['data']
        for active, direction in ((False, 'Incoming'), (True, 'Outgoing')):
            with self.assertRaises(frappe.ValidationError):
                registers.update_secretariat_register(**self.scope, register_id=created['id'],
                    revision=current['revision'], register_name='دفتر آزمون', register_code='IN-DEPENDENCY',
                    register_type=direction, active=active)
        self.assertEqual(registers.get_secretariat_register(**self.scope,
            register_id=created['id'])['data']['register']['type'], 'Incoming')
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'status', 'Inactive')
        # Legacy invalid destinations remain listed for correction; the detail
        # counter must count the same configured definitions, not only ready ones.
        frappe.db.set_value('ASOUD Secretariat Register', created['id'], 'is_active', 0)
        self.assertEqual(api.list_links(**self.scope)['data']['total'], 1)
        self.assertEqual(secretariats.get_secretariat(**self.scope)['data']['linked_workflow_count'], 1)

    def args(self):
        ctx = self.data()
        self.assertTrue(ctx['workflow']['selectable'], ctx['workflow'])
        revision = next(row['revision'] for row in ctx['stages'] if row['id'] == self.stage)
        return dict(**self.scope, definition=self.definition, stage=self.stage, revision=revision,
                    direction='Incoming', policy='DuringAction', request_key=uuid4().hex)

    def test_save_replay_history_scope_and_no_execution(self):
        args = self.args()
        before = json.loads(frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json'))
        doctypes = ('ASOUD Workflow Instance', 'ASOUD Workflow Task', 'ASOUD Workflow Activity', 'Notification Log')
        effects = [frappe.db.count(doctype) for doctype in doctypes]
        series = frappe.db.sql('select name,current from `tabSeries` order by name')
        result = api.save_link(**args)
        self.assertEqual(result, api.save_link(**args))
        with self.assertRaises(frappe.ValidationError):
            api.save_link(**(args | {'direction': 'Outgoing'}))
        with self.assertRaises(frappe.ValidationError):
            api.save_link(**(args | {'request_key': uuid4().hex}))
        after = json.loads(frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json'))
        self.assertEqual(after.pop(KEY)['direction'], 'Incoming')
        self.assertEqual(before, after)
        listing = api.list_links(**self.scope, search='ثبت دبيرخانه')['data']
        self.assertEqual(listing['counts'], {'all': 1, 'Incoming': 1, 'Outgoing': 0})
        self.assertEqual(listing['total'], 1)
        self.assertEqual(secretariats.get_secretariat(**self.scope)['data']['linked_workflow_count'], 1)
        self.assertEqual(api.list_links(**self.scope, direction='Outgoing')['data']['total'], 0)
        with secretariat_insert():
            rival_parent = frappe.get_doc(doctype='ASOUD Secretariat', title='دبیرخانه دوم آزمایشی',
                                          code='WF-' + uuid4().hex[:9], company=self.company).insert()
        rival_scope = self.scope | {'secretariat_id': rival_parent.name}
        self.assertEqual(secretariats.get_secretariat(**rival_scope)['data']['linked_workflow_count'], 0)
        rival = api.get_context(**rival_scope, definition=self.definition)['data']
        occupied = next(row for row in rival['stages'] if row['id'] == self.stage)
        self.assertTrue(occupied['occupied'])
        self.assertEqual(occupied['destination_title'], 'دبیرخانه آزمایشی')
        self.assertIsNone(occupied['register'])
        with self.assertRaises(frappe.ValidationError):
            api.save_link(**(args | rival_scope | {'revision': occupied['revision'], 'request_key': uuid4().hex}))
        with self.assertRaises(frappe.ValidationError):
            workflow.set_workflow_status(self.definition, 'Active')
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(self.definition, 'آزمون بدون اجرا', reason='آزمون')
        with self.assertRaisesRegex(frappe.ValidationError, 'غیرعملیاتی'):
            raw = frappe.get_doc(doctype='ASOUD Workflow Instance', workflow_definition=self.definition,
                                 subject='آزمون ایجاد مستقیم', status='Running', current_stage=self.stage)
            raw.validate()
        stage = frappe.get_doc('ASOUD Workflow Stage', self.stage)
        stage.config_json = json.dumps(before)
        with self.assertRaises(frappe.PermissionError):
            stage.save()
        self.assertEqual([frappe.db.count(doctype) for doctype in doctypes], effects)
        self.assertEqual(frappe.db.sql('select name,current from `tabSeries` order by name'), series)
        self.assertFalse(sync.execute_mutation(uuid4().hex, 'asoud_erp.api.v1.secretariat_workflows.save_link', args)['ok'])
        frappe.defaults.set_user_default('company', '')
        with self.assertRaises(frappe.ValidationError):
            api.save_link(**args)

    def test_history_failure_rolls_back_stage_and_version(self):
        args = self.args()
        with patch('asoud_erp.services.secretariat_workflows._verify_version', side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                api.save_link(**args)
        self.assertEqual(self.args()['revision'], args['revision'])
        self.assertEqual(api.list_links(**self.scope)['data']['total'], 0)
        self.assertTrue(api.save_link(**args)['ok'])

    def test_existing_published_or_inactive_ready_has_no_editable_revision(self):
        args = self.args()
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'readiness_status', 'Ready')
        for status in ('Active', 'Inactive'):
            frappe.db.set_value('ASOUD Workflow Definition', self.definition, 'status', status)
            self.assertFalse(self.data()['workflow']['selectable'])
            with self.assertRaises(frappe.ValidationError):
                api.save_link(**args)
