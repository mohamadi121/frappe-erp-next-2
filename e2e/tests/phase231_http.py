"""Loopback HTTP on the isolated Frappe site; no product routes or ACL mocks."""

import json
import os
from pathlib import Path
from threading import Thread
from urllib.parse import quote
from uuid import uuid4

import frappe
import requests
from frappe.app import application
from frappe.share import add as share
from frappe.utils.password import set_encrypted_password
from werkzeug.serving import make_server

from asoud_erp.integration_tests.request_fixtures import NATIVE_WORKFLOW
from asoud_erp.integration_tests.test_phase23_initial_read import TestPhase23InitialRead
from asoud_erp.services.secretariat_workflows import _digest


class Fixture(TestPhase23InitialRead):
    def configure_office(self):
        # Refuse to alter standing company records or the Administrator's default.
        assert frappe.db.exists('ASOUD Company Setup', {'company': self.company, 'office_saved': 1})
        for user in self.member_users:
            frappe.defaults.set_user_default('company', self.company, user=user)


def resource(doctype, name=None):
    path = '/api/resource/' + quote(doctype, safe='')
    return path if name is None else path + '/' + quote(name, safe='')


def run():
    bench = Path(os.environ['E2E_BENCH_PATH'])
    site = 'form-final-20261120.localhost'
    config = json.loads((bench / 'sites' / site / 'site_config.json').read_text())
    assert config['db_name'] == 'asoud_form_final_20261120' and config['allow_tests']
    assert config.get('db_host') in (None, 'localhost', '127.0.0.1')
    os.chdir(bench / 'sites')
    frappe.init(site=site)
    frappe.connect()
    fixture = Fixture()
    server = None
    committed = False
    files = []
    native = [('Workflow', NATIVE_WORKFLOW), ('Workflow State', 'ASOUD Request Test Draft')]
    new_native = [(dt, name) for dt, name in native if not frappe.db.exists(dt, name)]
    try:
        fixture.setUp()
        task, file = fixture._attachment_fixture()
        files.append(file)
        todo = frappe.get_doc(doctype='ToDo', description='Phase 2.3.1 HTTP ' + fixture.marker).insert()
        for parent, suffix, content in ((todo, 'alias', fixture.marker), (todo, 'ordinary', fixture.marker + '-safe')):
            files.append(frappe.get_doc(doctype='File', file_name=f'{fixture.marker}-{suffix}.txt',
                content=content, is_private=1, attached_to_doctype=parent.doctype, attached_to_name=parent.name).insert())
        _, alias, ordinary = files
        assert file.file_url == alias.file_url
        actor = fixture.actor
        for record in (task, *files, todo):
            share(record.doctype, record.name, user=actor, read=1, notify=0)
        auth = []
        for user in fixture.member_users:
            key, secret = uuid4().hex, uuid4().hex
            frappe.db.set_value('User', user, 'api_key', key)
            set_encrypted_password('User', user, secret, 'api_secret')
            auth.append({'Authorization': f'token {key}:{secret}', 'Host': site})
        frappe.db.commit()
        committed = True

        server = make_server('127.0.0.1', 0, application)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{server.server_port}'
        desk = '/api/method/frappe.desk.form.load.'
        protected = (file.name, file.file_url, file.file_name, alias.name, alias.file_name)

        def verify(path, headers, expected, *, params=None, redact=True):
            response = requests.get(base + path, params=params, headers=headers, timeout=15)
            assert response.status_code in expected, (path.split('?')[0], response.status_code, expected)
            if redact:
                assert all(value not in response.text for value in protected), path.split('?')[0]
            return response

        other_office = frappe.db.get_value('ASOUD Company Setup', {
            'company': ['!=', fixture.company], 'office_saved': 1,
        }, 'company')
        cases = [('Active', auth[0]), ('No share', auth[1])]
        if other_office:
            cases.append(('Other office', auth[0]))
        else:
            print('BLOCKED: other office: no second configured test office', flush=True)
        cases.append(('Ended', auth[0]))
        for label, headers in cases:
            if label == 'Other office':
                frappe.defaults.set_user_default('company', other_office, user=actor)
                frappe.db.commit()
            if label == 'Ended':
                frappe.defaults.set_user_default('company', fixture.company, user=actor)
                frappe.db.set_value(fixture.a.doctype, fixture.a.name, 'status', 'Ended')
                frappe.db.commit()
            for record in (task, file, alias):
                verify(resource(record.doctype, record.name), headers, (403,))
                listed = verify(resource(record.doctype), headers, (200, 403),
                                params={'filters': json.dumps({'name': record.name})})
                if listed.status_code == 200:
                    assert listed.json()['data'] == []
            for endpoint in ('getdoc', 'get_docinfo'):
                verify(desk + endpoint, headers, (403,), params={'doctype': task.doctype, 'name': task.name})
                if label != 'No share':
                    info = verify(desk + endpoint, headers, (200,), params={'doctype': todo.doctype, 'name': todo.name})
                    assert ordinary.name in {r['name'] for r in info.json()['docinfo']['attachments']}
            verify(file.file_url, headers, (403,))
            for record in (file, alias):
                verify(file.file_url, {**headers, 'Accept': 'text/plain'}, (403,), params={'fid': record.name})
            print(f'PASS: {label}: REST, list, Desk, direct download and scoped preview', flush=True)
        verify(resource(todo.doctype, todo.name), auth[0], (200,))
        verify(resource('File', ordinary.name), auth[0], (200,))
        verify(ordinary.file_url, auth[0], (200,))
        print('PASS: independent native DocShare and unrelated private file', flush=True)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        frappe.set_user('Administrator')
        if committed:
            parents = (task, todo)
            for record in (*files, *parents):
                frappe.db.delete('DocShare', {'share_doctype': record.doctype, 'share_name': record.name})
            for record in files:
                frappe.delete_doc('File', record.name, force=True, ignore_permissions=True)
            for record in parents:
                for kind in ('Comment', 'View Log'):
                    frappe.db.delete(kind, {'reference_doctype': record.doctype, 'reference_name': record.name})
                frappe.db.delete(record.doctype, {'name': record.name})
            for kind in ('ASOUD Workflow Transition', 'ASOUD Workflow Stage', 'ASOUD Workflow Instance'):
                frappe.db.delete(kind, {'workflow_definition': fixture.definition})
            for kind in ('ASOUD Secretariat Register', 'ASOUD Secretariat Member'):
                frappe.db.delete(kind, {'secretariat': fixture.parent.name})
            frappe.db.delete('ASOUD Workflow Definition', {'name': fixture.definition})
            frappe.db.delete('ASOUD Secretariat', {'name': fixture.parent.name})
            frappe.db.delete('ASOUD API Request', {'name': 'secretariat-wf-' + _digest('Administrator', fixture.link_request_key)})
            for name in fixture.records.values():
                frappe.db.delete('Employee', {'name': name})
            for user in fixture.member_users:
                frappe.delete_doc('User', user, force=True, ignore_permissions=True)
            for kind, name in new_native:
                frappe.delete_doc(kind, name, force=True, ignore_permissions=True)
            frappe.db.commit()
        else:
            frappe.db.rollback()
        frappe.destroy()


if __name__ == '__main__':
    run()
