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
