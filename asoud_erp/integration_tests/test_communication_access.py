"""Isolated DB coverage of ordinary correspondence without dispatch or attachments from real data."""

from uuid import uuid4

import frappe

from asoud_erp.api.v1 import hr
from asoud_erp.integration_tests.fixtures import (
    ACCOUNTANT_USER,
    APPROVER_USER,
    EMPLOYEE_USER,
    APITestCase,
    _employee,
    _user,
)
from asoud_erp.integration_tests.test_secretariat_member_eligibility import _row
from asoud_erp.services import communication_access as access
from asoud_erp.services.office_permission_profiles import normalize
from asoud_erp.services.request_access import file_permission


class TestFormalLetters(APITestCase):
    """Real rows and public services; no mocked authorization or SQL."""

    def setUp(self):
        super().setUp()
        frappe.set_user('Administrator')
        frappe.defaults.set_user_default('company', self.company)
        frappe.cache.hdel('defaults', 'Administrator')
        self.old_zones = frappe.conf.get('asoud_secretariat_numbering_office_timezones')
        frappe.conf.asoud_secretariat_numbering_office_timezones = {self.company: 'Asia/Tehran'}
        if frappe.db.exists('ASOUD Company Setup', self.company):
            frappe.db.set_value('ASOUD Company Setup', self.company, 'office_saved', 1)
        else:
            _row('ASOUD Company Setup', name=self.company, company=self.company, office_saved=1)
        self.parent = _row('ASOUD Secretariat', company=self.company, title='نامه آزمایشی',
                           code=uuid4().hex[:12], active=1, coverage='Company')
        self.register = _row('ASOUD Secretariat Register', secretariat=self.parent.name,
                            register_name='دفتر وارده', register_code=uuid4().hex[:12],
                            register_type='Incoming', is_active=1)
        self.contact = _row('Contact', first_name='مخاطب', full_name='مخاطب آزمایشی')
        from asoud_erp.services.secretariat_numbering import _known_period

        year, _, _ = _known_period(self.company)
        _row('ASOUD Secretariat Numbering Settings', register=self.register.name,
             company=self.company, jalali_year=year, secretariat_abbreviation=uuid4().hex[:8].upper(),
             register_abbreviation='IN', separator='/', digit_width=4, start_number=1)

    def tearDown(self):
        frappe.conf.asoud_secretariat_numbering_office_timezones = self.old_zones
        super().tearDown()
        frappe.cache.hdel('defaults', 'Administrator')

    def _draft(self):
        from asoud_erp.api.v1.secretariat_correspondence import save_letter

        payload = dict(direction='Incoming', secretariat=self.parent.name, register=self.register.name,
            subject='نامه آزمایشی', content='متن بدون اطلاعات واقعی', party_type='Contact',
            party_name=self.contact.name, received_on=str(frappe.utils.now_datetime()),
            recipients=[dict(user=APPROVER_USER, kind='To')])
        return save_letter(self.company, payload, uuid4().hex)['data']

    def test_registration_replay_void_and_archive_keep_the_number(self):
        from asoud_erp.api.v1 import secretariat_correspondence as api

        draft = self._draft()
        self.assertFalse(draft['official_number'])
        key = uuid4().hex
        args = dict(company=self.company, name=draft['id'], revision=draft['revision'], request_key=key)
        registered = api.register_letter(**args)['data']
        replay = api.register_letter(**args)['data']
        self.assertEqual(registered['official_number'], replay['official_number'])
        self.assertEqual(registered['letter_state'], 'Registered')
        with self.assertRaises(frappe.TimestampMismatchError):
            api.void_letter(self.company, draft['id'], draft['revision'], 'اشتباه', uuid4().hex)
        voided = api.void_letter(self.company, draft['id'], registered['revision'], 'اشتباه', uuid4().hex)['data']
        archived = api.archive_letter(self.company, draft['id'], voided['revision'], uuid4().hex)['data']
        self.assertEqual(archived['official_number'], registered['official_number'])
        history = api.get_history(self.company, draft['id'])['data']['items']
        self.assertTrue(any('ابطال' in row['text'] for row in history))
        self.assertEqual(api.list_letters(self.company, {'secretariat': self.parent.name, 'state': 'Archived'})['data']['total'], 1)
        self.assertEqual(api.list_letters(self.company, {'secretariat': self.parent.name, 'view': 'pending_registration'})['data']['total'], 0)

    def test_raw_write_and_foreign_office_do_not_bypass_letter_actions(self):
        from asoud_erp.api.v1 import secretariat_correspondence as api

        draft = self._draft()
        doc = frappe.get_doc(access.COMMUNICATION, draft['id'])
        doc.official_number = 'forged'
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            api.get_letter('different-office', draft['id'])
        frappe.set_user(EMPLOYEE_USER)
        frappe.defaults.set_user_default('company', self.company)
        with self.assertRaises(frappe.PermissionError):
            api.get_letter(self.company, draft['id'])

    def test_confidential_links_are_filtered_from_letter_reads_and_response_counts(self):
        from asoud_erp.api.v1 import secretariat_correspondence as api
        from asoud_erp.services import office_permission_profiles as profiles

        employee = frappe.get_doc(doctype='Employee', first_name='Formal letter reader',
            gender='Male', date_of_birth='1990-01-01', date_of_joining='2020-01-01',
            company=self.company, status='Active', create_user_permission=0).insert(ignore_permissions=True)
        account = profiles.create_account(self.company, employee.name, 'letter.' + uuid4().hex + '@example.com')
        profiles.save_account_access(self.company, employee.name, {access.COMMUNICATION: ['read']},
            account['token'], action_permissions=[
                'secretariat.registration.read', 'secretariat.correspondence.read'])

        def letter(direction, confidential, **fields):
            return _row(access.COMMUNICATION, company=self.company, sender='Administrator',
                communication_type='Internal Letter', subject='نامه آزمایشی', status='Sent',
                letter_direction=direction, letter_state='Registered', secretariat=self.parent.name,
                confidential=confidential, **fields)

        private_original = letter('Incoming', 1)
        linked_reply = letter('Outgoing', 0, reply_to=private_original.name)
        public_original = letter('Incoming', 0, due_date=frappe.utils.nowdate())
        letter('Outgoing', 1, reply_to=public_original.name)

        frappe.set_user(account['user'])
        frappe.defaults.set_user_default('company', self.company)
        self.assertFalse(frappe.get_doc(access.COMMUNICATION, linked_reply.name).has_permission('read'))
        with self.assertRaises(frappe.PermissionError):
            api.get_letter(self.company, linked_reply.name)
        filters = {'secretariat': self.parent.name}
        self.assertEqual(api.list_letters(self.company, filters)['data']['total'], 1)
        self.assertEqual(api.list_letters(self.company, {**filters, 'view': 'awaiting_response'})['data']['total'], 1)

    def _storage_pair(self):
        import base64
        from pathlib import Path

        from asoud_erp.api.v1 import secretariat_correspondence as api
        from asoud_erp.integration_tests.request_helpers import valid_pdf_bytes

        marker = uuid4().hex
        raw = valid_pdf_bytes() + b'\n%' + marker.encode()
        original = frappe.get_doc(dict(doctype='File', file_name=marker + '.pdf',
            content=raw, is_private=1)).insert(ignore_permissions=True)
        alias = frappe.get_doc(dict(doctype='File', file_name='copy.pdf', content=raw,
            is_private=1)).insert(ignore_permissions=True)
        self.assertEqual(original.file_url, alias.file_url)
        ordinary_path = Path(original.get_full_path())
        self.addCleanup(lambda: ordinary_path.unlink(missing_ok=True))
        draft = self._draft()
        detail = api.upload_attachment(self.company, draft['id'], 'protected.pdf',
            base64.b64encode(raw).decode(), uuid4().hex)['data']
        protected = frappe.get_doc('File', detail['attachments'][0]['name'])
        protected_path = Path(protected.get_full_path())
        self.addCleanup(lambda: protected_path.unlink(missing_ok=True))
        self.assertEqual(original.content_hash, protected.content_hash)
        self.assertNotEqual(original.file_url, protected.file_url)
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(dict(doctype='File', file_name='borrow.pdf', file_url=protected.file_url,
                is_private=1)).insert(ignore_permissions=True)
        return original.name, alias.name, protected.name, ordinary_path, protected_path, raw

    def test_privacy_change_updates_only_true_storage_aliases(self):
        from pathlib import Path

        name, alias, protected, ordinary_path, protected_path, raw = self._storage_pair()
        original = frappe.get_doc('File', name)
        letter_url = frappe.db.get_value('File', protected, 'file_url')
        public_path = Path(frappe.get_site_path('public', 'files', ordinary_path.name))
        self.addCleanup(lambda: public_path.unlink(missing_ok=True))
        original.is_private = 0
        original.save(ignore_permissions=True)
        self.assertEqual(frappe.db.get_value('File', alias, 'file_url'), original.file_url)
        self.assertEqual(frappe.db.get_value('File', alias, 'is_private'), 0)
        self.assertEqual(frappe.db.get_value('File', protected, 'file_url'), letter_url)
        self.assertEqual(frappe.db.get_value('File', protected, 'is_private'), 1)
        self.assertFalse(ordinary_path.exists())
        self.assertEqual(public_path.read_bytes(), raw)
        self.assertEqual(protected_path.read_bytes(), raw)

    def test_delete_ordinary_locator_only_after_last_real_alias(self):
        name, alias, protected, ordinary_path, protected_path, raw = self._storage_pair()
        letter_url = frappe.db.get_value('File', protected, 'file_url')
        # A registered letter's attachment cannot be deleted even through
        # the native path before the DocType hook runs.
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc('File', protected, ignore_permissions=True)
        self.assertEqual(protected_path.read_bytes(), raw)
        frappe.delete_doc('File', name, ignore_permissions=True)
        self.assertTrue(ordinary_path.is_file())
        frappe.delete_doc('File', alias, ignore_permissions=True)
        self.assertFalse(ordinary_path.exists())
        self.assertEqual(frappe.db.get_value('File', protected, 'file_url'), letter_url)
        self.assertEqual(protected_path.read_bytes(), raw)

    def test_form_upload_with_identical_bytes_does_not_borrow_letter_locator(self):
        import base64
        from pathlib import Path

        from asoud_erp.api.v1 import forms
        from asoud_erp.api.v1 import secretariat_correspondence as api
        from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
        from asoud_erp.integration_tests.request_fixtures import make_definition
        from asoud_erp.integration_tests.request_helpers import valid_pdf_bytes

        raw = valid_pdf_bytes() + b'\n%' + uuid4().hex.encode()
        encoded = base64.b64encode(raw).decode()
        draft = self._draft()
        detail = api.upload_attachment(self.company, draft['id'], 'protected.pdf', encoded,
                                       uuid4().hex)['data']
        private = frappe.get_doc('File', detail['attachments'][0]['name'])
        private_path = Path(private.get_full_path())
        self.addCleanup(lambda: private_path.unlink(missing_ok=True))

        definition, _ = make_definition(self.company, approvals=0)
        schema = {'kind': 'Request', 'title': 'فرم پیوست مستقل', 'workflow': definition,
                  'sections': [{'id': 'main', 'title': 'اصلی', 'fields': [
                      {'key': 'note', 'label': 'توضیح', 'type': 'LongText', 'workflow_key': 'reason'},
                      {'key': 'doc', 'label': 'مدرک', 'type': 'File', 'workflow_key': 'proof'}]}]}
        form = save_legacy_form(company=self.company, schema=schema, client_id=uuid4().hex)['data']
        forms.transition(name=form['name'], action='publish', expected_version=1)
        frappe.set_user(EMPLOYEE_USER)
        frappe.defaults.set_user_default('company', self.company)
        with self.assertRaises(frappe.PermissionError):
            api.get_letter(self.company, draft['id'])
        uploaded = forms.upload_file(form['name'], 'independent.pdf', encoded)['data']
        ordinary = frappe.get_doc('File', uploaded['name'])
        ordinary_path = Path(ordinary.get_full_path())
        self.addCleanup(lambda: ordinary_path.unlink(missing_ok=True))
        self.assertNotEqual(ordinary.file_url, private.file_url)
        self.assertEqual(ordinary.content_hash, private.content_hash)
        self.assertTrue(ordinary.is_downloadable())
        self.assertEqual(ordinary_path.read_bytes(), raw)
        self.assertEqual(private_path.read_bytes(), raw)
        frappe.set_user('Administrator')


class TestCommunicationAccess(APITestCase):
    def setUp(self):
        super().setUp()
        for user in (APPROVER_USER, EMPLOYEE_USER, ACCOUNTANT_USER):
            frappe.defaults.set_user_default('company', self.company, user=user)
        self.marker = uuid4().hex
        frappe.set_user(APPROVER_USER)
        self.name = hr.create_communication({'company': self.company, 'subject': self.marker,
            'content': self.marker, 'recipients': [EMPLOYEE_USER], 'confidential': 1})['data']['name']

    def test_participant_read_and_case_scope_before_paging_and_count(self):
        frappe.set_user(EMPLOYEE_USER)
        doc = frappe.get_doc(access.COMMUNICATION, self.name)
        self.assertTrue(access.participant(doc, EMPLOYEE_USER))
        self.assertTrue(doc.has_permission('read'))
        self.assertFalse(doc.has_permission('write'))
        self.assertIn(self.name, [x.name for x in hr.list_communications()['data']])
        self.assertEqual(hr.get_navigation_access(company=self.company)['data'],
                         {'company': self.company, 'allowed': True})
        self.assertGreaterEqual(hr.get_dashboard()['data']['unread_communications'], 1)
        frappe.defaults.set_user_default('company', 'another-office')
        self.assertFalse(doc.has_permission('read'))
        self.assertNotIn(self.name, [x.name for x in hr.list_communications()['data']])
        with self.assertRaises(frappe.PermissionError):
            hr.get_dashboard()
        frappe.set_user(ACCOUNTANT_USER)
        self.assertFalse(doc.has_permission('read'))

    def test_dashboard_counts_only_valid_current_office_and_personal_unread(self):
        frappe.set_user('Administrator')
        label = 'Phase22-' + uuid4().hex
        actor = label + '@example.invalid'
        other = 'other-' + actor
        office_b = _row('Company', name=label, company_name=label, abbr=label[-7:]).name
        for user in (actor, other):
            _user(user, ['Employee'])
            _employee(user, 'Communication Reader')
        for company in (self.company, office_b):
            frappe.get_doc(doctype='User Permission', user=actor, allow='Company',
                           for_value=company, apply_to_all_doctypes=1).insert()

        def directive(recipient, read_at=None):
            parent = _row(access.COMMUNICATION, company=self.company, sender=APPROVER_USER,
                          communication_type='Directive', status='Sent', subject=label)
            return _row('ASOUD Communication Recipient', parent=parent.name, parenttype=access.COMMUNICATION,
                        parentfield='recipients', user=recipient, read_at=read_at)

        entries = [directive(actor) for _ in range(9)]
        read = directive(actor, frappe.utils.now_datetime())
        directive(other)
        for company, expected in ((self.company, 9), (office_b, 0), ('unregistered-office', 0), (self.company, 9)):
            frappe.defaults.set_user_default('company', company, user=actor)
            frappe.set_user(actor)
            # An arbitrary RPC company parameter cannot override the validated server selection.
            self.assertEqual(hr.get_dashboard(company=self.company)['data']['unread_communications'], expected)
        frappe.set_user(other)
        frappe.defaults.set_user_default('company', self.company, user=other)
        self.assertEqual(hr.get_dashboard()['data']['unread_communications'], 1)
        self.assertTrue(all(not frappe.db.get_value(row.doctype, row.name, 'read_at') for row in entries))
        self.assertTrue(frappe.db.get_value(read.doctype, read.name, 'read_at'))

    def test_independent_file_permission_and_old_notice_projection(self):
        frappe.set_user(APPROVER_USER)
        file = _row('File', file_name=self.marker + '.pdf', file_url='/private/files/' + self.marker + '.pdf',
                    attached_to_doctype=access.COMMUNICATION, attached_to_name=self.name, is_private=1)
        alias = _row('File', file_name='Alias.pdf', file_url=file.file_url, is_private=1)
        notice = _row('Notification Log', subject=self.marker, email_content=self.marker, for_user=EMPLOYEE_USER,
                      document_type=access.COMMUNICATION, document_name=self.name)
        self.assertTrue(file.is_downloadable())
        file.is_private = 0
        with self.assertRaises(frappe.PermissionError):
            access.guard_file(file)
        frappe.set_user(EMPLOYEE_USER)
        self.assertFalse(frappe.get_doc('File', file.name).is_downloadable())
        self.assertFalse(frappe.get_doc('File', alias.name).is_downloadable())
        share = _row('DocShare', share_doctype='File', share_name=file.name, user=EMPLOYEE_USER, read=1, everyone=0)
        self.assertTrue(file_permission(frappe.get_doc('File', file.name), permission_type='read'))
        rows = {row.name: row for row in hr.list_notifications()['data']}
        self.assertIsNone(rows[notice.name].document_name)
        self.assertNotIn(self.marker, rows[notice.name].subject)
        self.assertIsNone(rows[notice.name].email_content)
        frappe.db.delete('DocShare', {'name': share.name})
        self.assertFalse(frappe.get_doc('File', file.name).is_downloadable())
        frappe.defaults.set_user_default('company', 'another-office')
        self.assertNotIn(notice.name, {row.name for row in hr.list_notifications()['data']})

    def test_same_private_locator_obeys_each_parent_office(self):
        label = 'SameContent-' + uuid4().hex
        other = _row('Company', name=label, company_name=label, abbr=label[-7:]).name
        actor = APPROVER_USER
        _row('User Permission', user=actor, allow='Company', for_value=other, apply_to_all_doctypes=1)
        # The HTTP test proves storage deduplication. Reuse its resulting URL shape here
        # to isolate office checks without updating or moving a physical file.
        path = '/private/files/' + label + '.pdf'
        files = {}
        for company in (self.company, other):
            parent = _row(access.COMMUNICATION, company=company, sender=actor,
                          communication_type='Internal Letter', status='Sent', subject=label)
            files[company] = _row('File', file_url=path, file_name=label + '.pdf', is_private=1,
                                  owner=actor, attached_to_doctype=parent.doctype, attached_to_name=parent.name)
        frappe.set_user(actor)
        for selected in (self.company, other, self.company):
            frappe.defaults.set_user_default('company', selected, user=actor)
            for company, file in files.items():
                self.assertEqual(file_permission(file, permission_type='read'), company == selected)

    def test_protect_sender_recipient_and_native_share_writes(self):
        frappe.set_user(APPROVER_USER)
        doc = frappe.get_doc(access.COMMUNICATION, self.name)
        doc.confidential = 0
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        doc = frappe.get_doc(access.COMMUNICATION, self.name)
        doc.append('recipients', {'user': ACCOUNTANT_USER})
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        share = frappe.get_doc(doctype='DocShare', share_doctype=access.COMMUNICATION, share_name=self.name,
                               user=ACCOUNTANT_USER, read=1)
        with self.assertRaises(frappe.PermissionError):
            access.guard_share(share)
        with self.assertRaises(frappe.ValidationError):
            normalize({'secretariat.register_incoming': ['read']})

    def test_sent_content_cannot_be_rewritten_or_returned_to_draft(self):
        frappe.set_user(APPROVER_USER)
        for field, value in (('subject', 'changed'), ('content', 'changed'),
                             ('priority', 'Urgent'), ('status', 'Draft')):
            doc = frappe.get_doc(access.COMMUNICATION, self.name)
            setattr(doc, field, value)
            with self.assertRaises(frappe.PermissionError):
                doc.save()
        doc = frappe.get_doc(access.COMMUNICATION, self.name)
        doc.recipients[0].recipient_type = 'CC'
        with self.assertRaises(frappe.PermissionError):
            doc.save()

    def test_sent_correspondence_cannot_be_deleted(self):
        frappe.set_user(APPROVER_USER)
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(access.COMMUNICATION, self.name, ignore_permissions=True)

    def test_correspondence_count_and_pages_exclude_other_audiences_and_drafts(self):
        from asoud_erp.services import correspondence

        label = self.marker + '-pages'
        for index in range(34):
            parent = _row(access.COMMUNICATION, company=self.company, sender=APPROVER_USER,
                communication_type='Internal Letter', status='Draft' if index == 33 else 'Sent',
                subject=label)
            _row('ASOUD Communication Recipient', parent=parent.name, parenttype=parent.doctype,
                parentfield='recipients', user=ACCOUNTANT_USER if index == 32 else EMPLOYEE_USER,
                recipient_type='To')
        frappe.set_user(EMPLOYEE_USER)
        first = correspondence.listing(self.company, search=label)
        second = correspondence.listing(self.company, search=label, start=first['next_start'])
        self.assertEqual(first['total'], 32)
        self.assertEqual(second['total'], 32)
        self.assertEqual(len(first['items']), 30)
        self.assertEqual(len(second['items']), 2)
        self.assertIsNone(second['next_start'])
        self.assertFalse({row.id for row in first['items']} & {row.id for row in second['items']})

    def test_recipient_read_timestamp_cannot_be_forged_in_native_write(self):
        frappe.set_user(APPROVER_USER)
        doc = frappe.get_doc(access.COMMUNICATION, self.name)
        doc.recipients[0].read_at = frappe.utils.now_datetime()
        with self.assertRaises(frappe.PermissionError):
            doc.save()

    def test_draft_send_retry_and_recipient_read_are_separate(self):
        from asoud_erp.services import correspondence

        frappe.set_user(APPROVER_USER)
        payload = dict(subject=self.marker, content='draft body', recipients=[
            {'user': EMPLOYEE_USER, 'kind': 'To'}, {'user': ACCOUNTANT_USER, 'kind': 'CC'}])
        key = uuid4().hex
        draft = correspondence.save(self.company, payload, key)
        self.assertEqual(draft['status'], 'Draft')
        self.assertEqual(draft['id'], correspondence.save(self.company, payload, key)['id'])
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            correspondence.detail(self.company, draft['id'])
        frappe.set_user(APPROVER_USER)
        send_key = uuid4().hex
        payload.update(id=draft['id'], revision=draft['revision'], send=True)
        sent = correspondence.save(self.company, payload, send_key)
        self.assertEqual(sent['status'], 'Sent')
        self.assertEqual(sent['id'], correspondence.save(self.company, payload, send_key)['id'])
        frappe.set_user(EMPLOYEE_USER)
        correspondence.mark_read(self.company, sent['id'])
        current = frappe.get_doc(access.COMMUNICATION, sent['id'])
        self.assertTrue(next(row.read_at for row in current.recipients if row.user == EMPLOYEE_USER))
        self.assertFalse(next(row.read_at for row in current.recipients if row.user == ACCOUNTANT_USER))
        frappe.defaults.set_user_default('company', 'another-office')
        with self.assertRaises(frappe.PermissionError):
            correspondence.detail(self.company, sent['id'])
