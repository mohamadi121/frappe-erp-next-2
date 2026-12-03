"""Phase 2.3 policy checks against real Frappe records with the runtime guard closed."""

import json
from contextlib import contextmanager
from uuid import uuid4

import frappe
from frappe.client import get as rest_get
from frappe.share import add as share
from frappe.tests import utils as frappe_test
from frappe.utils import now_datetime
from frappe.utils.response import download_private_file
from werkzeug.exceptions import Forbidden

from asoud_erp.api.v1 import sync, workflow_runtime
from asoud_erp.integration_tests import fixtures
from asoud_erp.integration_tests.test_secretariat_member_eligibility import (
    SecretariatMemberFixture,
    _row,
)
from asoud_erp.services import desk_attachment_access as desk
from asoud_erp.services import workflow_secretariat_members as members
from asoud_erp.services.secretariat_routing import office_matches


@contextmanager
def _request_context(**form):
    form_before = getattr(frappe.local, 'form_dict', None)
    response_before = getattr(frappe.local, 'response', None)
    frappe.local.form_dict = frappe._dict(form)
    frappe.local.response = frappe._dict()
    try:
        yield frappe.local.response
    finally:
        frappe.local.form_dict = form_before
        frappe.local.response = response_before


class TestPhase23InitialRead(SecretariatMemberFixture, frappe_test.FrappeTestCase):
    def setUp(self):
        self.addCleanup(frappe.set_user, 'Administrator')
        frappe.set_user('Administrator')
        self.company = fixtures.company()
        self.marker = 'phase23-' + uuid4().hex
        self.records = {}
        self.member_users = tuple(f'{self.marker}-{kind}@example.invalid' for kind in ('approver', 'employee'))
        for kind, user in zip(('approver', 'employee'), self.member_users):
            frappe.get_doc(doctype='User', email=user, first_name='Phase23', enabled=1,
                           user_type='System User', send_welcome_email=0, roles=[{'role': 'Employee'}]).insert()
            self.records[kind] = _row('Employee', company=self.company, user_id=user, status='Active',
                                      first_name='Phase23').name
        self.actor = self.member_users[0]
        super().setUp()

    def _attachment_fixture(self):
        task = self.task(self.actor)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        file = frappe.get_doc(doctype='File', file_name=self.marker + '.txt', content=self.marker,
                              is_private=1, attached_to_doctype=task.doctype, attached_to_name=task.name).insert()
        return task, file

    def _membership(self, status):
        frappe.set_user('Administrator')
        if status == 'Ended':
            frappe.db.set_value(self.a.doctype, self.a.name, 'status', status, update_modified=False)
        frappe.set_user(self.actor)
        scope = members.scope_for(self.instance, self.stage)
        self.assertEqual(frappe.db.get_value(self.a.doctype, self.a.name, 'status'), status)
        self.assertEqual(members._members(scope, user=self.actor), [self.actor] if status == 'Active' else [])
        self.assertTrue(office_matches(self.company, self.actor))

    def _workflow_state(self, task):
        return {
            'instance': frappe.db.get_value(self.instance.doctype, self.instance.name, '*', as_dict=True),
            # Includes assignee, action/claim state, status, completed_on and both payloads.
            'tasks': frappe.get_all(task.doctype, filters={'workflow_instance': self.instance.name},
                                    fields=['*'], order_by='name'),
            'history': frappe.get_all('ASOUD Workflow Activity', filters={'workflow_instance': self.instance.name},
                                      fields=['*'], order_by='name'),
        }

    def test_initial_read_precondition(self):
        actor = self.actor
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
            self.skipTest('Guard prevents the initial read; revocation was not exercised.')
        self.fail('Initial read succeeded unexpectedly; this precondition-only test cannot certify revocation.')

    def test_ended_membership_keeps_task_and_attachment_closed_with_guard_off(self):
        task, file = self._attachment_fixture()
        _row('ASOUD Access Assignment', user=self.actor, company=self.company, employee=self.records['approver'],
             native_role='phase23-assignment-' + uuid4().hex, action_permissions_json='[]')
        _row('ASOUD Workflow Activity', workflow_instance=self.instance.name, workflow_task=task.name,
             workflow_stage=self.stage, actor=self.actor, action='Claim', comment=self.marker,
             created_on=now_datetime())

        def state():
            return {
                'workflow': self._workflow_state(task),
                'user': frappe.db.get_value('User', self.actor, ['enabled', 'user_type'], as_dict=True),
                'employee': frappe.db.get_value('Employee', self.records['approver'],
                                                ['company', 'status', 'user_id'], as_dict=True),
                'assignments': frappe.get_all('ASOUD Access Assignment', filters={'user': self.actor},
                                              fields=['*'], order_by='name'),
                'memberships': frappe.get_all(self.a.doctype, filters={'secretariat': self.parent.name},
                                              fields=['*'], order_by='name'),
            }

        expected = state()
        self.assertEqual(len(expected['assignments']), 1)
        self.assertEqual(expected['assignments'][0].action_permissions_json, '[]')
        for status in ('Active', 'Ended'):
            self._membership(status)
            with self.assertRaises(frappe.PermissionError):
                workflow_runtime.get_workflow_task(task.name)
            for record in (task, file):
                with self.assertRaises(frappe.PermissionError):
                    rest_get(record.doctype, record.name)
            for fid in (None, file.name):
                with _request_context(fid=fid), self.assertRaises(Forbidden):
                    download_private_file(file.file_url)
            if status == 'Ended':
                next(row for row in expected['memberships'] if row.name == self.a.name).status = 'Ended'
            self.assertEqual(state(), expected)

    def test_docshare_does_not_replace_task_or_file_policy(self):
        task, file = self._attachment_fixture()
        for record in (task, file):
            share(record.doctype, record.name, user=self.actor, read=1, notify=0)
            self.assertTrue(frappe.db.exists('DocShare', dict(share_doctype=record.doctype, share_name=record.name,
                                                           user=self.actor, read=1, everyone=0)))
        for status in ('Active', 'Ended'):
            self._membership(status)
            for action, call in (
                ('task API', lambda: workflow_runtime.get_workflow_task(task.name)),
                ('task REST', lambda: rest_get(task.doctype, task.name)),
                ('file REST', lambda: rest_get(file.doctype, file.name)),
            ):
                with self.subTest(status=status, action=action), self.assertRaises(frappe.PermissionError):
                    call()
            with self.subTest(status=status, action='private URL'), _request_context(fid=file.name):
                with self.assertRaises(Forbidden):
                    download_private_file(file.file_url)

    def test_desk_does_not_expose_task_or_private_attachment(self):
        task, file = self._attachment_fixture()
        for record in (task, file):
            share(record.doctype, record.name, user=self.actor, read=1, notify=0)
        for status in ('Active', 'Ended'):
            self._membership(status)
            for endpoint in (desk.getdoc, desk.get_docinfo):
                with self.subTest(status=status, endpoint=endpoint.__name__), _request_context() as response:
                    denied = False
                    result = None
                    try:
                        result = endpoint(doctype=task.doctype, name=task.name)
                    except frappe.PermissionError:
                        denied = True
                    payload = json.dumps([result, response], default=str)
                    exposed = [label for label, value in (('id', file.name), ('URL', file.file_url),
                                                          ('filename', file.file_name)) if value in payload]
                    self.assertTrue(denied and not exposed,
                                    f'Desk denied={denied}; exposed private fields: {exposed}')

    def test_native_lists_do_not_or_protected_shares_into_results(self):
        task, file = self._attachment_fixture()
        frappe.set_user(self.actor)
        for record in (task, file):
            try:
                names = frappe.get_list(record.doctype, filters={'name': record.name}, pluck='name')
            except frappe.PermissionError:
                continue  # This role can have no native list access at all.
            self.assertNotIn(record.name, names)
        frappe.set_user('Administrator')
        for record in (task, file):
            share(record.doctype, record.name, user=self.actor, read=1, notify=0)
        for status in ('Active', 'Ended'):
            self._membership(status)
            for record in (task, file):
                with self.subTest(status=status, doctype=record.doctype), self.assertRaises(frappe.PermissionError):
                    frappe.get_list(record.doctype, filters={'name': record.name}, pluck='name')

    def test_shared_storage_alias_cannot_expose_metadata_or_bytes(self):
        task, file = self._attachment_fixture()
        todo = frappe.get_doc(doctype='ToDo', description='Phase 2.3.1 ordinary parent').insert()
        share(todo.doctype, todo.name, user=self.actor, read=1, notify=0)
        alias = frappe.get_doc(doctype='File', file_name=self.marker + '-alias.txt', content=self.marker,
                               is_private=1, attached_to_doctype=todo.doctype, attached_to_name=todo.name).insert()
        self.assertNotEqual(file.name, alias.name)
        self.assertEqual(file.file_url, alias.file_url)
        share('File', alias.name, user=self.actor, read=1, notify=0)

        for status in ('Active', 'Ended'):
            self._membership(status)
            with self.subTest(status=status):
                self.assertEqual(rest_get(todo.doctype, todo.name).name, todo.name)
                with self.assertRaises(frappe.PermissionError):
                    rest_get('File', alias.name)
                with _request_context(fid=alias.name), self.assertRaises(Forbidden):
                    download_private_file(alias.file_url)
                for endpoint in (desk.getdoc, desk.get_docinfo):
                    with _request_context() as response:
                        endpoint(doctype=todo.doctype, name=todo.name)
                        payload = json.dumps(response.get('docinfo'), default=str)
                        self.assertNotIn(alias.name, payload)
                        self.assertNotIn(alias.file_url, payload)
                        self.assertNotIn(alias.file_name, payload)

    def test_completed_replay_keeps_secret_and_receipt_closed(self):
        task = self.task(self.actor)
        frappe.db.set_value(task.doctype, task.name, 'action', 'Claimed')
        method = 'asoud_erp.api.v1.workflow_runtime.save_workflow_task_draft'
        payload = {'task': task.name, 'response': {'report': 'synthetic replay'}}
        key = self.marker + '-receipt'
        secret = self.marker + '-confidential-value'
        frappe.set_user(self.actor)
        receipt = _row('ASOUD API Request', name=key, request_key=key,
                       method=method, payload_hash=sync._fingerprint(method, payload), status='Completed',
                       response_json=json.dumps({'ok': True, 'data': {'private_id': secret}}))
        expected = frappe.db.get_value(receipt.doctype, receipt.name, '*', as_dict=True)
        self.assertEqual(expected.owner, self.actor)
        workflow = self._workflow_state(task)
        for status in ('Active', 'Ended'):
            self._membership(status)
            with self.subTest(status=status):
                result = sync.execute_mutation(key, method, payload)
                self.assertNotIn(secret, json.dumps(result))
                self.assertFalse(result['ok'])
                self.assertEqual(result['error']['code'], 'METHOD_NOT_ALLOWED')
                self.assertEqual(frappe.db.get_value(receipt.doctype, receipt.name, '*', as_dict=True), expected)
                self.assertEqual(self._workflow_state(task), workflow)
