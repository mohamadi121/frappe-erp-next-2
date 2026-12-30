"""Real connection races for the grant ledger, never for an operational Task."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase

from asoud_erp.integration_tests.fixtures import company
from asoud_erp.services import office_permission_profiles as access
from asoud_erp.services.office_permission_scope import has_action_permission


def _connection(site, sites_path, callback):
    frappe.init(site=site, sites_path=sites_path)
    frappe.connect()
    try:
        frappe.set_user('Administrator')
        answer = callback()
        frappe.db.commit()
        return answer
    except Exception:
        frappe.db.rollback()
        raise
    finally:
        frappe.destroy()


class TestActionPermissionRace(FrappeTestCase):
    def test_two_sessions_and_live_revocation(self):
        # This scenario commits synthetic rows to let independent sessions see
        # them. Never execute on an operational site or a normal developer DB.
        if frappe.local.site != 'form-final-20261120.localhost' or not frappe.conf.allow_tests:
            self.skipTest('requires the explicitly isolated phase 6.5.1 sandbox')
        frappe.set_user('Administrator')
        office = company()
        selected = frappe.defaults.get_user_default('company', user='Administrator')
        office_state = frappe.db.get_value('ASOUD Company Setup', office, 'office_saved')
        site, sites_path = frappe.local.site, frappe.local.sites_path
        tag = 'phase651b-' + uuid4().hex
        user = tag + '@example.invalid'
        employee = 'EMP-' + tag
        role = access.account_role(user, office)
        assignment = 'ASSIGN-' + tag
        # Two individually valid choices. A bare submit now requires read.
        forms = (uuid4().hex, uuid4().hex)
        actions = tuple(f'form.{form}.read' for form in forms)
        made = []

        def row(doctype, name, **values):
            doc = frappe.get_doc(doctype=doctype, name=name, **values)
            doc.set_user_and_timestamp()
            doc.set_docstatus()
            doc.db_insert()
            made.append((doctype, name))
            return doc

        try:
            for index, form in enumerate(forms):
                row('ASOUD Form', form, company=office, kind='Request', title=f'{tag}-{index}',
                    explicit_access=1, active_revision=form + '-revision', disabled=0)
                row('ASOUD Form Revision', form + '-revision', form=form, version=1,
                    schema_json='{}', published_by='Administrator')
            if office_state is None:
                row('ASOUD Company Setup', office, company=office, office_saved=1)
            else:
                frappe.db.set_value('ASOUD Company Setup', office, 'office_saved', 1,
                                    update_modified=False)
            frappe.defaults.set_user_default('company', office, user='Administrator')
            row('User', user, email=user, first_name='Synthetic', enabled=1, user_type='System User')
            row('Employee', employee, employee_name='Synthetic', first_name='Synthetic',
                user_id=user, company=office, status='Active')
            row('Role', role, role_name=role, disabled=0)
            row('Has Role', tag + '-membership', parent=user, parenttype='User', parentfield='roles', role=role)
            grant = row('ASOUD Access Assignment', assignment, user=user, employee=employee,
                        company=office, native_role=role)
            token = str(grant.modified)
            frappe.db.commit()
            barrier = Barrier(2, timeout=12)

            def writer(action):
                barrier.wait()
                try:
                    access.save_account_access(office, employee, {}, token, action_permissions=[action])
                    return 'saved'
                except frappe.TimestampMismatchError:
                    return 'conflict'

            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(_connection, site, sites_path, lambda action=action: writer(action))
                        for action in actions]
                self.assertEqual(sorted(job.result(timeout=25) for job in jobs), ['conflict', 'saved'])
                frappe.db.rollback()  # start a new consistent read after both workers committed
                current = access.get_account(office, employee)
                winner, = current['action_permissions']
                self.assertIn(winner, actions)
                self.assertTrue(has_action_permission(user, office, winner))
                self.assertEqual(frappe.db.count('ASOUD Security Audit', {'target': assignment}), 1)
                access.save_account_access(office, employee, {}, current['token'], action_permissions=[])
                entered = Event()

                def reader():
                    entered.set()
                    return has_action_permission(user, office, winner, lock=True)

                pending = pool.submit(_connection, site, sites_path, reader)
                try:
                    self.assertTrue(entered.wait(timeout=10))
                    self.assertFalse(pending.done())
                finally:
                    frappe.db.commit()
                self.assertFalse(pending.result(timeout=20))
                self.assertEqual(frappe.db.count('ASOUD Security Audit', {'target': assignment}), 2)
        finally:
            frappe.db.rollback()
            frappe.db.delete('ASOUD Security Audit', {'target': assignment})
            frappe.db.delete('Version', {'ref_doctype': 'ASOUD Access Assignment', 'docname': assignment})
            for doctype, name in reversed(made):
                frappe.db.delete(doctype, {'name': name})
            if office_state is not None:
                frappe.db.set_value('ASOUD Company Setup', office, 'office_saved', office_state,
                                    update_modified=False)
            if selected:
                frappe.defaults.set_user_default('company', selected, user='Administrator')
            else:
                frappe.defaults.clear_user_default('company', user='Administrator')
            frappe.db.commit()
