"""Routing proposals and snapshot validation on an isolated Frappe site."""

import json
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import workflow
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.test_secretariat_member_eligibility import _row
from asoud_erp.services import secretariat_routing as routing
from asoud_erp.services import workflow_secretariat_members as eligibility
from asoud_erp.services.secretariat_workflow_guard import KEY


class TestSecretariatRouting(APITestCase):
    def setUp(self):
        super().setUp()
        label = 'Routing fixture ' + uuid4().hex[:10]
        self.company = _row('Company', name=label, company_name=label, abbr=uuid4().hex[:5], country='Iran',
                            default_currency='IRR').name
        _row('ASOUD Company Setup', company=self.company, office_saved=1)
        frappe.defaults.set_user_default('company', self.company)
        self.definition, stages = make_definition(self.company, approvals=0, fields=[])
        self.stage = next(stage.name for stage in stages.values() if stage.stage_type == 'User Task')
        frappe.db.set_value('ASOUD Workflow Definition', self.definition, {'status': 'Inactive', 'readiness_status': 'Pending'})
        workflow.save_start_settings(self.definition, 'Manual', ['System Manager'], 'General Subject',
                                     settings={'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        workflow.save_stage_settings(self.definition, self.stage, {
            'title': 'آزمون مسیر', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
        })
        self.sales = self.unit()
        self.child = self.unit(parent_department=self.sales)
        self.other = self.unit(company='foreign-' + uuid4().hex)
        self.central = self.parent('Company')
        self.commerce = self.parent('Selected', self.sales)
        self.historic = self.parent('Selected', self.sales, branch='legacy')
        self.incoming = self.register(self.commerce, 'Incoming')
        self.outgoing = self.register(self.commerce, 'Outgoing')
        self.context = routing.Context(self.company, 'Incoming', True, (self.sales,))

    def unit(self, **extra):
        return _row('Department', department_name=uuid4().hex, disabled=0, **({'company': self.company} | extra)).name

    def parent(self, coverage, department=None, branch=None):
        doc = _row('ASOUD Secretariat', title='آزمون', code=uuid4().hex[:10], company=self.company,
                   active=1, coverage=coverage)
        if department:
            _row('ASOUD Secretariat Coverage', parent=doc.name, parenttype=doc.doctype,
                 parentfield='coverage_items', department=department, branch=branch)
        return doc.name

    def register(self, parent, direction):
        return _row('ASOUD Secretariat Register', secretariat=parent, register_name='آزمون',
                    register_code=uuid4().hex[:10], register_type=direction, is_active=1).name

    def plan(self, **changes):
        return routing.design_route(self.definition, replace(self.context, **changes))

    def select(self, choice, **kwargs):
        return routing.design_route(self.definition, self.context, stage_name=self.stage, choice=choice,
                                    **({'policy': 'Fixed', 'register': self.incoming} | kwargs))

    def test_options_without_auto_selection_and_exact_department(self):
        result = self.plan()
        self.assertEqual(result.code, 'MANY_OPTIONS')
        self.assertEqual(set(result.options), {self.central, self.commerce})
        self.assertIsNone(result.destination)
        for units in ((), (self.child,)):
            result = self.plan(units=units)
            self.assertEqual((result.code, result.options, result.destination), ('ONE_OPTION', (self.central,), None))
        self.assertEqual(self.plan(units=(self.sales, self.child)).code, 'AMBIGUOUS_UNIT')
        self.assertEqual(self.plan(units=(self.sales, self.child), primary=self.sales).code, 'MANY_OPTIONS')
        for units in ((self.other,), ('missing',)):
            self.assertEqual(self.plan(units=units).code, 'INVALID_CONTEXT')
        frappe.db.set_value('Department', self.child, 'disabled', 1)
        self.assertEqual(self.plan(units=(self.child,)).code, 'INVALID_CONTEXT')
        frappe.db.set_value(routing.PARENT, self.central, 'active', 0)
        self.assertEqual(self.plan(units=()).code, 'NO_DESTINATION')
        self.assertEqual(self.plan(required=False).code, 'NOT_REQUIRED')
        self.assertEqual(frappe.db.count('ASOUD Secretariat Coverage', {'parent': self.historic, 'branch': 'legacy'}), 1)

    def test_authorized_design_proposal_never_persists(self):
        stage_before = frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json')
        tables = ('ASOUD Workflow Instance', 'ASOUD Workflow Task', 'ASOUD Workflow Activity', 'Notification Log')
        counts = [frappe.db.count(table) for table in tables]
        series = frappe.db.sql('select name,current from `tabSeries` order by name')
        self.assertEqual(self.select(self.commerce).code, 'SELECTED_VALID')
        with patch('asoud_erp.services.secretariat_workflows._may_edit', return_value=False):
            self.assertEqual(self.select(self.commerce).code, 'NOT_AUTHORIZED')
        self.assertEqual(self.select(self.commerce, register=self.outgoing).code, 'INVALID_REGISTER')
        other = self.register(self.central, 'Incoming')
        self.assertEqual(self.select(self.commerce, register=other).code, 'INVALID_REGISTER')
        second = self.register(self.commerce, 'Incoming')
        proposed = self.select(self.commerce, policy='DuringAction', register=None)
        self.assertEqual(set(proposed.registers), {self.incoming, second})
        for reg in (self.incoming, second):
            frappe.db.set_value(routing.REGISTER, reg, 'is_active', 0)
        self.assertEqual(self.select(self.commerce).code, 'INVALID_REGISTER')
        self.assertEqual(self.select(self.commerce, policy='DuringAction', register=None).code, 'NO_REGISTER')
        frappe.defaults.set_user_default('company', '')
        self.assertEqual(self.select(self.commerce).code, 'NOT_AUTHORIZED')
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(self.plan().options, ())
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Stage', self.stage, 'config_json'), stage_before)
        self.assertEqual([frappe.db.count(table) for table in tables], counts)
        self.assertEqual(frappe.db.sql('select name,current from `tabSeries` order by name'), series)

    def test_snapshot_before_resolver_and_no_fallback_after_live_changes(self):
        stage = frappe.get_doc('ASOUD Workflow Stage', self.stage)
        raw = json.loads(stage.config_json)
        raw[KEY] = dict(schema_version=1, secretariat=self.commerce, direction='Outgoing', policy='Fixed',
                        register=self.outgoing, assignee_source='SecretariatMembers')
        snapshot = json.dumps(dict(stages=[dict(name=self.stage, workflow_definition=self.definition,
            stage_type='User Task', config_json=json.dumps(raw))], transitions=[]))
        instance = frappe._dict(workflow_definition=self.definition, graph_snapshot_json=snapshot,
                                reference_doctype='Department', reference_name=self.sales)
        live = raw | {KEY: raw[KEY] | {'secretariat': self.central}}
        frappe.db.set_value('ASOUD Workflow Stage', self.stage, 'config_json', json.dumps(live))
        from asoud_erp.services.workflow_user_action import users_for

        with patch.object(eligibility, '_operation_allowed', return_value=True), patch.object(eligibility, '_members',
                                                                                             return_value=[]) as members:
            self.assertEqual(eligibility.scope_for(instance, self.stage).secretariat, self.commerce)
            with self.assertRaisesRegex(frappe.ValidationError, 'مجری واجد شرایط'):
                users_for(stage, instance)
            members.reset_mock()
            coverage = frappe.db.get_value('ASOUD Secretariat Coverage', {'parent': self.commerce}, 'name')
            frappe.db.set_value('ASOUD Secretariat Coverage', coverage, 'department', self.child)
            with self.assertRaises(frappe.PermissionError):
                users_for(stage, instance)
            members.assert_not_called()
            self.assertEqual(instance.graph_snapshot_json, snapshot)
            frappe.db.set_value('ASOUD Secretariat Coverage', coverage, 'department', self.sales)
            for change in ({'reference_name': self.other}, {'graph_snapshot_json': None}):
                with self.assertRaises(frappe.PermissionError):
                    eligibility.scope_for(frappe._dict(dict(instance) | change), self.stage, stage=stage)
            frappe.db.set_value(routing.PARENT, self.commerce, 'active', 0)
            with self.assertRaises(frappe.PermissionError):
                eligibility.scope_for(instance, self.stage)

    def test_numbering_metadata_never_guesses_period(self):
        with patch('asoud_erp.services.secretariat_numbering._period', return_value=(None, None, None)):
            self.assertEqual(routing.numbering_readiness(self.company, self.incoming), 'TIMEZONE_UNVERIFIED')
        with patch('asoud_erp.services.secretariat_numbering._period', return_value=(1405, 'Asia/Tehran', 'office_policy')):
            self.assertEqual(routing.numbering_readiness(self.company, self.incoming), 'PERIOD_MISSING')
