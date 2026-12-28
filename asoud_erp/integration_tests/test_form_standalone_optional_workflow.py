"""A RecordOnly form is usable without a workflow, and a workflow can be connected later.

Item 2: a standalone (RecordOnly) entry never triggers an executor or any native
document, Employee Checkin or pay record — even when the form carries an ``execution``
block. Item 3: the same form can be switched from RecordOnly to Fixed through the
existing save/publish API; a new submission then runs the workflow to its final result
while the old standalone entry is left unchanged.

Runs on an installed site (CI only); the local machine has no bench.
"""
from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import forms
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.services.form_execution import employee_advance


def note_schema(**extra):
    return {'kind': 'Request', 'title': 'فرم مستقل', 'sections': [
        {'id': 'main', 'title': 'اطلاعات', 'fields': [
            {'key': 'note', 'label': 'توضیح', 'type': 'Text', 'required': True, **extra}]}]}


class TestRecordOnlyNeverExecutes(APITestCase):
    def test_record_only_entry_never_runs_the_executor_or_creates_a_pay_record(self):
        # A sensitive executor (employee advance = a pay record) is declared on the form,
        # but a RecordOnly submission must not run it: no native document, no instance,
        # no request. ``apply`` is the executor's write path; it must never be reached.
        schema = note_schema()
        schema['workflow_mode'] = 'RecordOnly'
        schema['execution'] = {'kind': 'employee_advance'}
        schema['sections'][0]['fields'][0]['execution_key'] = 'purpose'
        # employee_advance also requires an amount; map it so the form is a valid design.
        schema['sections'][0]['fields'].append(
            {'key': 'amount', 'label': 'مبلغ', 'type': 'Money', 'execution_key': 'amount'})
        saved = save_legacy_form(self.company, schema, client_id=uuid4().hex)['data']
        forms.transition(saved['name'], 'publish', saved['draft_version'])
        published = forms.get_form(saved['name'])['data']

        before = {dt: frappe.db.count(dt) for dt in
                  ('Employee Advance', 'ASOUD Workflow Instance',
                   'ASOUD Workflow Task', 'ASOUD Workflow Request')}
        frappe.set_user(EMPLOYEE_USER)
        with patch.object(employee_advance, 'apply',
                          side_effect=AssertionError('executor apply must never run for a RecordOnly entry')):
            result = forms.submit_form(published['name'], published['revision'], 'ثبت مستقل',
                                       {'note': 'بدون گردش‌کار', 'amount': 100}, uuid4().hex)['data']
        frappe.set_user('Administrator')
        entry = frappe.get_doc('ASOUD Form Entry', result['name'])
        self.assertFalse(entry.reference_doctype)
        self.assertFalse(entry.reference_name)
        self.assertIsNone(result['workflow_instance'])
        for dt, count in before.items():
            self.assertEqual(frappe.db.count(dt), count)


class TestOptionalWorkflowConnection(APITestCase):
    def setUp(self):
        super().setUp()
        self.definition, _ = make_definition(self.company, approvals=0, fields=[
            {'key': 'note', 'label': 'توضیح', 'type': 'Text', 'required': True}])

    def publish(self, mode, workflow=None):
        current = forms.get_form(self.form, manage=1)['data']
        schema = note_schema()
        schema['workflow_mode'] = mode
        if workflow is not None:
            schema['workflow'] = workflow
            schema['sections'][0]['fields'][0]['workflow_key'] = 'note'
        saved = forms.save_form(self.company, schema, self.form, current['draft_version'])['data']
        forms.transition(self.form, 'publish', saved['draft_version'])
        return forms.get_form(self.form)['data']

    def test_same_form_switches_from_record_only_to_fixed_and_old_entry_is_unchanged(self):
        self.form = save_legacy_form(self.company, note_schema(), client_id=uuid4().hex)['data']['name']
        record_only = self.publish('RecordOnly')
        frappe.set_user(EMPLOYEE_USER)
        old = forms.submit_form(record_only['name'], record_only['revision'], 'ثبت مستقل',
                                {'note': 'اولین'}, uuid4().hex)['data']
        frappe.set_user('Administrator')
        old_entry = frappe.get_doc('ASOUD Form Entry', old['name'])
        self.assertFalse(old_entry.reference_doctype)
        self.assertIsNone(old['workflow_instance'])

        # The same form is connected to an existing workflow through the existing API.
        fixed = self.publish('Fixed', self.definition)
        self.assertEqual(fixed['revision'], fixed['active_revision'])
        frappe.set_user(EMPLOYEE_USER)
        new = forms.submit_form(fixed['name'], fixed['revision'], 'ثبت با گردش',
                                {'note': 'دوم'}, uuid4().hex)['data']
        frappe.set_user('Administrator')
        self.assertEqual(new['reference_doctype'], 'ASOUD Workflow Request')
        self.assertTrue(new['workflow_instance'])
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Instance', new['workflow_instance'], 'status'),
                         'Completed')
        # The old standalone entry is untouched by the new revision or submission.
        reloaded = frappe.get_doc('ASOUD Form Entry', old['name'])
        self.assertEqual(reloaded.revision, record_only['revision'])
        self.assertFalse(reloaded.reference_doctype)
        self.assertFalse(reloaded.reference_name)
        self.assertEqual(frappe.db.count('ASOUD Workflow Instance', {
            'reference_doctype': 'ASOUD Form Entry', 'reference_name': old['name']}), 0)
