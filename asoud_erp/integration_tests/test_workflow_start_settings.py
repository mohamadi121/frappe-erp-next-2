"""Real Start config, routing, authorization and runtime audit; no production calls."""
import json
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import forms, workflow, workflow_runtime
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase, _user
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.tenancy import MANAGER_USER, setup_tenancy


def configure(definition, settings):
    return workflow.save_start_settings(definition, settings['trigger_type'], settings.get('initiator_roles', []),
        'General Subject' if settings['trigger_type'] == 'Manual' else 'Referenced Document', settings=settings)['data']


class TestWorkflowStartSettings(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.second = setup_tenancy()['second']
        cls.initiator = _user('asoud.start-manager@example.com', ['System Manager'])
        # System Manager alone no longer implies access to an office: grant it explicitly.
        frappe.permissions.add_user_permission('Company', cls.company, cls.initiator, ignore_permissions=True)
        frappe.db.commit()

    def test_selected_employee_role_can_start_only_within_its_company(self):
        definition, _ = make_definition(self.company, approvals=0, fields=[])
        configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['Employee']})
        frappe.set_user(EMPLOYEE_USER)
        result = workflow_runtime.start_workflow_instance(definition, 'بررسی روزانه', reason='آغاز توسط کاربر مجاز')['data']
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', result['name'], 'started_by'), EMPLOYEE_USER)
        frappe.set_user('Administrator')
        other, _ = make_definition(self.second, approvals=0, fields=[])
        configure(other, {'trigger_type': 'Manual', 'initiator_roles': ['Employee']})
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.start_workflow_instance(other, 'بررسی دفتر دیگر', reason='علت')

    def test_manual_start_without_employee_requires_role_reason_and_records_actual_actor(self):
        definition, _ = make_definition(self.company, approvals=0, fields=[])
        saved = configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        self.assertEqual(saved['config']['start_settings_version'], 1)
        listed = workflow.list_workflows(company=self.company)['data']
        self.assertTrue(next(row for row in listed if row['name'] == definition)['can_start_manual'])
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(definition, 'شروع امروز')
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.start_workflow_instance(definition, 'شروع امروز', reason='بررسی')
        frappe.set_user(self.initiator)
        self.assertFalse(frappe.db.exists('Employee', {'user_id': self.initiator}))
        result = workflow_runtime.start_workflow_instance(definition, 'شروع امروز', reason='بررسی اطلاعات')['data']
        instance = frappe.get_doc('ASOUD Workflow Instance', result['name'])
        self.assertEqual(instance.started_by, self.initiator)
        activity = frappe.get_doc('ASOUD Workflow Activity', {'workflow_instance': instance.name, 'action': 'Workflow Started'})
        self.assertEqual(activity.comment, 'بررسی اطلاعات')
        self.assertEqual(activity.actor, self.initiator)
        # PA-026: the manager-restart flag is metadata, so it may change while an
        # instance runs (only the trigger, form and route stay locked).
        configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['System Manager'], 'allow_manager_restart': True})
        start = frappe.get_doc('ASOUD Workflow Stage', {'workflow_definition': definition, 'stage_type': 'Start'})
        self.assertTrue(json.loads(start.config_json)['allow_manager_restart'])
        self.assertEqual(configure(definition, {'trigger_type': 'Manual',
            'initiator_roles': ['System Manager']})['name'], saved['name'])

    def test_form_binding_moves_only_source_metadata_and_replays_without_duplicate(self):
        definition, stages = make_definition(self.company, approvals=0, fields=[])
        task = next(stage for stage in stages.values() if stage.stage_type == 'User Task')
        saved = save_legacy_form(self.company, {'kind': 'Request', 'title': 'فرم آزمون شروع', 'sections': [
            {'id': 'main', 'title': 'اطلاعات', 'fields': [{'key': 'note', 'label': 'توضیح', 'type': 'Text'}]}]},
            client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        form = forms.get_form(saved['name'])['data']
        source = {'form': form['name'], 'revision': form['revision']}
        before = json.loads(task.config_json)
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Inactive')
        workflow.save_stage_settings(definition, task.name, {**before, 'submission_source': source})
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Active')
        start_id = frappe.db.get_value('ASOUD Workflow Stage', {'workflow_definition': definition, 'stage_type': 'Start'}, 'name')
        configured = configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': True})
        self.assertEqual(configured['name'], start_id)
        self.assertNotIn('submission_source', json.loads(frappe.db.get_value('ASOUD Workflow Stage', task.name, 'config_json')))
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(definition, 'ارسال نامعتبر', reason='علت')
        frappe.set_user(self.initiator)
        entry = forms.submit_form(form['name'], form['revision'], 'درخواست اصلی', {'note': 'اطلاعات'}, uuid4().hex)['data']
        first = entry['workflow_instance']
        self.assertFalse(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        self.assertEqual(workflow_runtime.start_workflow_instance(definition, 'بازپخش', 'ASOUD Form Entry', entry['name'])['data']['name'], first)
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(definition, 'تکرار', 'ASOUD Form Entry', entry['name'], reason='علت', restart=1)
        task_id = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': first}, 'name')
        workflow_runtime.complete_workflow_task(task_id, 'Complete', response={})
        self.assertTrue(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        second = workflow_runtime.start_workflow_instance(definition, 'بازبینی', 'ASOUD Form Entry', entry['name'],
            reason='بازبینی مدیریتی', restart=1)['data']['name']
        self.assertNotEqual(second, first)
        self.assertFalse(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', first, 'status'), 'Completed')
        self.assertEqual(frappe.db.count('ASOUD Workflow Activity', {'workflow_instance': second, 'action': 'Workflow Started'}), 1)

    def test_metadata_only_start_change_allowed_while_instance_running(self):
        # PA-026: adding an initiator role (metadata) must not be blocked by a
        # Running instance; only structural changes (trigger/source/route) are.
        definition, stages = make_definition(self.company, approvals=0, fields=[])
        task = next(stage for stage in stages.values() if stage.stage_type == 'User Task')
        saved = save_legacy_form(self.company, {'kind': 'Request', 'title': 'فرم آزمون شروع', 'sections': [
            {'id': 'main', 'title': 'اطلاعات', 'fields': [{'key': 'note', 'label': 'توضیح', 'type': 'Text'}]}]},
            client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        form = forms.get_form(saved['name'])['data']
        source = {'form': form['name'], 'revision': form['revision']}
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Inactive')
        workflow.save_stage_settings(definition, task.name, {**json.loads(task.config_json), 'submission_source': source})
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Active')
        configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': True})
        frappe.set_user(self.initiator)
        entry = forms.submit_form(form['name'], form['revision'], 'درخواست اصلی', {'note': 'اطلاعات'}, uuid4().hex)['data']
        instance = entry['workflow_instance']
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', instance, 'status'), 'Running')
        # Metadata-only change (add an initiator role) succeeds while Running.
        frappe.set_user('Administrator')
        updated = configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': True, 'initiator_roles': ['System Manager']})
        stored = json.loads(frappe.db.get_value('ASOUD Workflow Stage', updated['name'], 'config_json'))
        self.assertEqual(stored['initiator_roles'], ['System Manager'])
        # Structural change (routing mode) is still blocked while Running.
        with self.assertRaises(frappe.ValidationError):
            configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
                'allow_manager_restart': True, 'initiator_roles': ['System Manager'], 'source_route': 'Available'})

    def test_active_workflow_cannot_switch_to_conditional_without_gate(self):
        # PA-020: an already-Active workflow must not be switched to a Conditional
        # start route without a Condition gate immediately after Start, or every
        # submission would fail at runtime. make_definition is Active/Ready with
        # Start -> User Task (no Condition), so the save must be refused.
        definition, _ = make_definition(self.company, approvals=0, fields=[])
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Definition', definition, 'status'), 'Active')
        saved = save_legacy_form(self.company, {'kind': 'Request', 'title': 'فرم آزمون مشروط', 'sections': [
            {'id': 'main', 'title': 'اطلاعات', 'fields': [{'key': 'note', 'label': 'توضیح', 'type': 'Text'}]}]},
            client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        form = forms.get_form(saved['name'])['data']
        source = {'form': form['name'], 'revision': form['revision']}
        with self.assertRaises(frappe.ValidationError) as ctx:
            configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
                'source_route': 'Conditional'})
        self.assertIn('شرط و مسیر', str(ctx.exception))

    def test_other_company_and_non_manager_cannot_change_start(self):
        definition, _ = make_definition(self.second, approvals=0, fields=[])
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['Employee']})

    def test_manager_restart_by_different_user_and_rejections(self):
        definition, stages = make_definition(self.company, approvals=0, fields=[])
        saved = save_legacy_form(self.company, {'kind': 'Request', 'title': 'فرم تست مدیر', 'sections': [
            {'id': 'main', 'title': 'اطلاعات', 'fields': [{'key': 'note', 'label': 'توضیح', 'type': 'Text'}]}]},
            client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        form = forms.get_form(saved['name'])['data']
        source = {'form': form['name'], 'revision': form['revision']}
        configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': True})

        # 1. Employee submits entry
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(form['name'], form['revision'], 'درخواست کارمند', {'note': 'متن'}, uuid4().hex)['data']
        first = entry['workflow_instance']

        # Complete task to close instance
        task_id = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': first}, 'name')
        assignee = frappe.db.get_value('ASOUD Workflow Task', task_id, 'assigned_to')
        frappe.set_user(assignee)
        workflow_runtime.complete_workflow_task(task_id, 'Complete', response={})

        # 2. Plain employee cannot restart
        frappe.set_user(EMPLOYEE_USER)
        self.assertFalse(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            workflow_runtime.start_workflow_instance(definition, 'شروع مجدد توسط کارمند', 'ASOUD Form Entry', entry['name'], reason='تست', restart=1)

        # 4. When allow_manager_restart is false, manager cannot restart (and can_restart is False)
        frappe.set_user('Administrator')
        configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': False})
        frappe.set_user(self.initiator)
        self.assertFalse(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            workflow_runtime.start_workflow_instance(definition, 'بدون اجازه مدیر', 'ASOUD Form Entry', entry['name'], reason='تست', restart=1)

        # 5. Allowed manager (self.initiator, allow_manager_restart=True, submitter != manager) can restart
        frappe.set_user('Administrator')
        configure(definition, {'trigger_type': 'Document Event', 'submission_source': source,
            'allow_manager_restart': True})
        frappe.set_user(self.initiator)
        self.assertTrue(workflow_runtime.get_workflow_instance(first)['data']['can_restart'])
        second = workflow_runtime.start_workflow_instance(definition, 'شروع مجدد توسط مدیر مجاز', 'ASOUD Form Entry', entry['name'],
            reason='بازبینی مدیریتی ثبت‌شده توسط غیر', restart=1)['data']['name']
        self.assertNotEqual(second, first)
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', second, 'started_by'), self.initiator)

    def test_idempotent_manual_start_with_request_id(self):
        definition, _ = make_definition(self.company, approvals=0, fields=[])
        configure(definition, {'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        frappe.set_user(self.initiator)
        req_id = 'test-request-id-01'
        res1 = workflow_runtime.start_workflow_instance(definition, 'شروع ۱', reason='علت اول', request_id=req_id)['data']
        res2 = workflow_runtime.start_workflow_instance(definition, 'شروع ۱', reason='علت اول', request_id=req_id)['data']
        self.assertEqual(res1, res2)
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(definition, 'شروع ۲', reason='علت دوم', request_id=req_id)

        res3 = workflow_runtime.start_workflow_instance(definition, 'شروع ۳', reason='علت سوم', request_id='test-request-id-02')['data']
        self.assertNotEqual(res1['name'], res3['name'])

        manager2 = _user('asoud.start-manager2@example.com', ['System Manager'])
        frappe.permissions.add_user_permission('Company', self.company, manager2, ignore_permissions=True)
        frappe.set_user(manager2)
        res4 = workflow_runtime.start_workflow_instance(definition, 'شروع مدیر دیگر', reason='علت مدیر', request_id=req_id)['data']
        self.assertNotEqual(res1['name'], res4['name'])

        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.start_workflow_instance(definition, 'نامعتبر', reason='علت', request_id='bad id!')

    def test_available_binding_survives_unrelated_task_save_and_version_copy(self):
        from asoud_erp.api.v1 import workflow_versions

        saved = save_legacy_form(self.company, {'kind': 'Request', 'title': 'فرم مسیر اختیاری', 'sections': [
            {'id': 'main', 'title': 'اطلاعات', 'fields': [{'key': 'note', 'label': 'توضیح', 'type': 'Text'}]}]},
            client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        form = forms.get_form(saved['name'])['data']
        source = {'form': form['name'], 'revision': form['revision']}
        default, _ = make_definition(self.company, approvals=0, fields=[])
        available, stages = make_definition(self.company, approvals=0, fields=[])
        for definition, route in ((default, 'Default'), (available, 'Available')):
            frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Inactive')
            configure(definition, {'trigger_type': 'Document Event', 'submission_source': source, 'source_route': route})
        task = next(stage for stage in stages.values() if stage.stage_type == 'User Task')
        workflow.save_stage_settings(available, task.name, json.loads(task.config_json))
        stored = json.loads(frappe.db.get_value('ASOUD Workflow Stage', task.name, 'config_json'))
        self.assertNotIn('source_route', stored)
        draft = workflow_versions.create_draft(available, str(frappe.db.get_value(
            'ASOUD Workflow Definition', available, 'modified')), uuid4().hex)['data']
        copied = frappe.get_doc('ASOUD Workflow Definition', draft['name'])
        self.assertEqual((copied.source_form, copied.source_revision), (source['form'], source['revision']))
        start = frappe.get_doc('ASOUD Workflow Stage', {'workflow_definition': copied.name, 'stage_type': 'Start'})
        self.assertEqual(json.loads(start.config_json)['source_route'], 'Available')
