"""Native permission boundaries and explicit-copy templates on an isolated test site."""
from unittest import mock

import frappe
from frappe.utils import add_to_date, now_datetime

from asoud_erp.api.v1 import access_profiles, account_security
from asoud_erp.integration_tests import fixtures, legacy_access_fixture
from asoud_erp.integration_tests.tenancy import setup_tenancy
from asoud_erp.services import access_catalog_layout, account_recovery, office_account_invitation
from asoud_erp.services import office_permission_profiles as access
from asoud_erp.services import office_permission_scope as scope


class TestOfficePermissionProfiles(fixtures.APITestCase):
    def setUp(self):
        super().setUp()
        self.second = setup_tenancy()['second']

    def employee(self, company):
        return frappe.get_doc({'doctype': 'Employee', 'first_name': 'Office Access',
            'gender': 'Male', 'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': company, 'status': 'Active', 'create_user_permission': 0}).insert(ignore_permissions=True)

    def account(self, company=None):
        employee = self.employee(company or self.company)
        login = 'office.' + frappe.generate_hash(length=12) + '@example.com'
        return employee, access.create_account(employee.company, employee.name, login)

    def profile(self, company=None, grants=None):
        return access.save_profile(company or self.company, 'Profile ' + frappe.generate_hash(length=12),
            grants=grants or {'Journal Entry': ['read', 'create', 'write']})

    def apply_profile(self, employee, account, profile):
        preview = access.get_account(self.company, employee.name, 'apply', profile['name'])
        return access.save_account_access(self.company, employee.name, preview['proposed_grants'], account['token'],
            profile['name'], profile_operation='apply', profile_revision=preview['profile_revision'])

    def test_profile_account_reads_and_preview_do_not_repair_admin_permissions(self):
        profile = self.profile(grants={'Journal Entry': ['read']})
        with mock.patch('asoud_erp.services.site_operational_grants.ensure_user_grants') as repair:
            access.list_profiles(self.company)
            access.get_account(self.company, user='Administrator')
            access.get_profile(self.company, profile['name'], preview=True,
                title=profile['title'], grants=profile['grants'])
        repair.assert_not_called()

    def test_account_creation_uses_explicit_live_link_policy(self):
        employee = self.employee(self.company)
        profile = self.profile(grants={'Journal Entry': ['read']})
        result = access.create_account(self.company, employee.name,
            username='live_' + frappe.generate_hash(length=12).lower(), channels=['manual'],
            profile=profile['name'], profile_revision=profile['modified'], grants=profile['grants'],
            profile_operation='link')
        self.assertEqual(result['permission_sources']['link_mode'], 'live')
        self.assertEqual(result['permission_sources']['profile'], profile['name'])

    def test_readless_native_combination_requires_supported_entry(self):
        self.assertEqual(access.normalize({'Account': ['create']}), {'Account': ['create']})
        for document, operation in [('Account', 'write'), ('Account', 'delete'), ('Employee', 'create')]:
            with self.assertRaises(frappe.ValidationError):
                access.normalize({document: [operation]})

    def test_explicit_live_link_updates_only_profile_share_and_requires_current_review(self):
        employee, account = self.account()
        profile = self.profile(grants={'Journal Entry': ['read', 'write']})
        personal = access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, account['token'])
        preview = access.get_account(self.company, employee.name, 'link', profile['name'])
        linked = access.save_account_access(self.company, employee.name, preview['proposed_grants'], personal['token'],
            profile['name'], profile_operation='link', profile_revision=preview['profile_revision'])
        self.assertEqual(linked['permission_sources']['link_mode'], 'live')
        access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, linked['token'], profile['name'])
        wanted = {'Journal Entry': ['read', 'write', 'create']}
        review = access.get_profile(self.company, profile['name'], preview=True, title=profile['title'], grants=wanted)['preview']
        self.assertEqual(review['affected_count'], 1)
        with self.assertRaises(frappe.TimestampMismatchError):
            access.save_profile(self.company, profile['title'], grants=wanted,
                name=profile['name'], modified=profile['modified'])
        saved = access.save_profile(self.company, profile['title'], grants=wanted,
            name=profile['name'], modified=profile['modified'], preview_confirmation=review['confirmation'])
        updated = access.get_account(self.company, employee.name)
        self.assertEqual(set(updated['grants']['Journal Entry']), {'read', 'create'})
        self.assertEqual(updated['permission_sources']['denied']['Journal Entry'], ['write'])
        review = access.get_profile(self.company, profile['name'], preview=True,
            title=profile['title'], grants=wanted, enabled=0)['preview']
        access.save_profile(self.company, profile['title'], grants=wanted, enabled=0,
            name=profile['name'], modified=saved['modified'], preview_confirmation=review['confirmation'])
        self.assertEqual(access.get_account(self.company, employee.name)['grants']['Journal Entry'], ['read'])

    def test_live_profile_audit_failure_rolls_back_template_and_account_together(self):
        employee, account = self.account()
        profile = self.profile(grants={'Journal Entry': ['read']})
        preview = access.get_account(self.company, employee.name, 'link', profile['name'])
        linked = access.save_account_access(self.company, employee.name, preview['proposed_grants'], account['token'],
            profile['name'], profile_operation='link', profile_revision=preview['profile_revision'])
        wanted = {'Journal Entry': ['read', 'create']}
        review = access.get_profile(self.company, profile['name'], preview=True, title=profile['title'], grants=wanted)['preview']
        real_audit = access.security_audit.record

        def audit(action, **kwargs):
            if action == 'access.profile_propagate':
                raise frappe.ValidationError('audit rollback scenario')
            return real_audit(action, **kwargs)

        with mock.patch.object(access.security_audit, 'record', side_effect=audit), self.assertRaises(frappe.ValidationError):
            access.save_profile(self.company, profile['title'], grants=wanted,
                name=profile['name'], modified=profile['modified'], preview_confirmation=review['confirmation'])
        self.assertEqual(access.get_profile(self.company, profile['name'])['modified'], profile['modified'])
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], linked['grants'])

    def test_site_administrator_is_generated_locked_and_excluded_from_assignable_profiles(self):
        from asoud_erp.services import business_permissions

        self.select_action_office()
        read, submit = self.form_actions()
        listing = access.list_profiles(self.company)
        admin = listing['admin_profile']
        self.assertTrue(admin['protected'] and admin['readonly'] and admin['site_admin'])
        self.assertNotIn(admin['name'], [p['name'] for p in listing['profiles']])
        self.assertTrue({read, submit}.issubset(admin['action_permissions']))
        site_keys = {key for group in business_permissions.site_groups() for row in group['permissions']
                     if row['operational'] for key in row['action_keys']}
        self.assertTrue(site_keys and site_keys.issubset(admin['action_permissions']))
        self.assertFalse(site_keys.intersection(business_permissions.KEYS))
        with self.assertRaises(frappe.ValidationError):
            access.save_profile(self.company, 'Site rights', grants={}, action_permissions=sorted(site_keys))
        for item in listing['catalog']:
            if item.get('inactive'):
                self.assertNotIn(item['doctype'], admin['grants'])
                with self.assertRaises(frappe.PermissionError):
                    self.profile(grants={item['doctype']: ['read']})
            else:
                self.assertCountEqual(admin['grants'][item['doctype']], item['actions'])
        with self.assertRaises(frappe.PermissionError):
            access.save_profile(self.company, admin['title'], grants={}, name=admin['name'], enabled=0)
        with self.assertRaises(frappe.PermissionError):
            access.delete_profile(self.company, admin['name'], None)
        with self.assertRaises(frappe.PermissionError):
            access.import_profiles(self.company, [{'title': admin['title']}])
        employee, account = self.account()
        with self.assertRaises(frappe.PermissionError):
            access.get_account(self.company, employee.name, 'apply', admin['name'])
        self.assertEqual(access.get_account(self.company, employee.name)['token'], account['token'])

    def test_explicitly_designated_account_is_protected_even_with_an_old_assignment(self):
        from asoud_erp.services import system_admin

        self.select_action_office()
        employee, account = self.account()
        frappe.get_doc('User', account['user']).add_roles('System Manager')
        self.assertFalse(access.get_account(self.company, employee.name)['site_admin'])
        system_admin.set_designation(account['user'], 1, 'تعیین صریح مدیر کل برای آزمون')
        info = access.get_account(self.company, employee.name)
        self.assertTrue(info['site_admin'] and info['protected'] and info['readonly'])
        self.assertIsNone(info['token'])
        self.assertFalse(info['can_manage_state'] or info['can_adopt'] or info['can_edit_actions'])
        self.assertEqual(info['profile'], access.ADMIN_PROFILE)
        self.assertEqual(info['grants'], access.list_profiles(self.company)['admin_profile']['grants'])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, account['token'])
        with self.assertRaises(frappe.PermissionError):
            access.invite_account(self.company, employee.name, delivery='manual_code')
        assignment = frappe.get_doc('ASOUD Access Assignment', {'user': account['user'], 'company': self.company})
        with self.assertRaises(frappe.PermissionError):
            assignment.save(ignore_permissions=True)

    def test_named_admin_without_employee_has_measured_advanced_rights_and_repairs_drift(self):
        from asoud_erp.services import system_admin, site_operational_grants

        self.select_action_office()
        user = frappe.get_doc(dict(doctype='User', email='site.admin.' + frappe.generate_hash(length=12) + '@example.com',
            first_name='Site owner without Employee', user_type='System User', send_welcome_email=0)).insert(ignore_permissions=True)
        system_admin.set_designation(user.name, 1, 'تعیین رسمی مدیر برای بررسی مجوز مؤثر')
        self.assertFalse(frappe.db.exists('Employee', {'user_id': user.name}))
        detail = access.get_account(self.company, user=user.name)
        self.assertEqual(detail['user'], user.name)
        self.assertIsNone(detail['employee'])
        self.assertTrue(detail['protected'] and detail['readonly'])
        self.assertIn('submit', detail['grants']['Journal Entry'])
        self.assertEqual(detail['grants'], detail['effective_grants'])
        self.assertTrue(frappe.has_permission('Journal Entry', 'submit', user=user.name))
        from asoud_erp.api.v1 import forms
        previous = frappe.session.user
        try:
            frappe.set_user(user.name)
            self.assertTrue(forms.allowed({'access': {'mode': 'departments', 'departments': ['unrelated-unit']}}, self.company))
            self.assertFalse(forms.matches_access({'access': {'mode': 'departments', 'departments': ['unrelated-unit']}},
                                                 frappe.get_roles(), None))
        finally:
            frappe.set_user(previous)
        frappe.db.set_value('Custom DocPerm', {'parent': 'Journal Entry', 'role': site_operational_grants.ROLE,
            'permlevel': 0}, 'submit', 0)
        frappe.clear_cache(doctype='Journal Entry')
        repaired = access.get_account(self.company, user=user.name)
        self.assertIn('submit', repaired['effective_grants']['Journal Entry'])
        self.assertEqual(frappe.db.get_value('Custom DocPerm', {'parent': 'Journal Entry',
            'role': site_operational_grants.ROLE, 'permlevel': 0}, 'submit'), 1)
        with self.assertRaises(frappe.PermissionError):
            access.get_account(self.company, user=user.name, profile_operation='apply', profile=access.ADMIN_PROFILE)

    def test_scoped_access_manager_has_no_site_or_specialist_authority(self):
        self.select_action_office()
        employee, delegate = self.account()
        subject, other = self.account()
        current = access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']},
            delegate['token'], action_permissions=['access.manage'])
        previous = frappe.session.user
        try:
            frappe.set_user(delegate['user'])
            frappe.defaults.set_user_default('company', self.company)
            listing = access.list_profiles(self.company)
            self.assertIsNone(listing['admin_profile'])
            self.assertFalse(listing['can_edit_actions'])
            with self.assertRaises(frappe.PermissionError):
                access.save_account_access(self.company, employee.name, {}, current['token'])
            with self.assertRaises(frappe.PermissionError):
                access.save_account_access(self.company, subject.name, {}, other['token'],
                    action_permissions=['access.manage'])
            with self.assertRaises(frappe.PermissionError):
                access.save_account_access(self.company, subject.name, {'Journal Entry': ['read', 'write']},
                    other['token'])
            changed = access.save_account_access(self.company, subject.name, {'Journal Entry': ['read']},
                other['token'])
            self.assertEqual(changed['grants']['Journal Entry'], ['read'])
        finally:
            frappe.set_user(previous)

    def test_relabel_only_is_rejected_and_inconsistent_links_are_separate(self):
        employee, account = self.account()
        profile = self.profile()
        with self.assertRaises(frappe.ValidationError):
            access.save_account_access(self.company, employee.name, {}, account['token'], profile['name'])
        saved = self.apply_profile(employee, account, profile)
        with self.assertRaises(frappe.ValidationError):
            access.save_account_access(self.company, employee.name, saved['grants'], saved['token'], None)
        other = self.profile()
        _, row = access.assignment(self.company, employee.name)
        frappe.db.set_value('ASOUD Access Assignment', row.name, 'managed_role', other['name'])
        self.assertTrue(access.get_account(self.company, employee.name)['profile_mismatch'])
        self.assertEqual(access.list_accounts(self.company, profile=other['name']), [])
        self.assertIn(employee.name, [p.name for p in access.list_accounts(self.company, status='review')])
        counts = next(p for p in access.list_profiles(self.company)['profiles'] if p['name'] == other['name'])
        self.assertEqual((counts['user_count'], counts['review_count']), (0, 1))

    def test_disabled_profile_preserves_copies_and_rejects_new_assignment(self):
        employee, account = self.account()
        profile = self.profile()
        saved = self.apply_profile(employee, account, profile)
        disabled = access.save_profile(self.company, profile['title'], grants=profile['grants'],
            name=profile['name'], modified=profile['modified'], enabled=0)
        self.assertFalse(disabled['enabled'])
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], saved['grants'])
        listed = next(p for p in access.list_profiles(self.company)['profiles'] if p['name'] == profile['name'])
        self.assertEqual(listed['user_count'], 1)
        another, other_account = self.account()
        with self.assertRaises(frappe.ValidationError):
            self.apply_profile(another, other_account, profile)

    def test_unit_filter_counts_and_rejects_a_foreign_office_before_pagination(self):
        employee = self.employee(self.company)
        unit = frappe.get_doc({'doctype': 'Department', 'department_name': 'Unit ' + frappe.generate_hash(length=10),
            'company': self.company}).insert(ignore_permissions=True)
        frappe.db.set_value('Employee', employee.name, 'department', unit.name)
        listing = next(d for d in access.list_profiles(self.company)['departments'] if d['name'] == unit.name)
        self.assertEqual(listing['count'], 1)
        self.assertEqual(access.list_accounts(self.company, page_length=1, department=unit.name)[0].name, employee.name)
        with self.assertRaises(frappe.PermissionError):
            access.list_accounts(self.second, department=unit.name)

    def test_directory_filters_before_pagination_and_includes_inactive(self):
        first = self.employee(self.company)
        second = self.employee(self.company)
        marker = 'Directory ' + frappe.generate_hash(length=12)
        frappe.db.set_value('Employee', first.name, {'employee_name': marker + ' A', 'status': 'Inactive'})
        frappe.db.set_value('Employee', second.name, 'employee_name', marker + ' B')
        rows = access.list_accounts(self.company, search=marker, page_length=1)
        self.assertEqual([r.name for r in rows], [first.name])
        rows = access.list_accounts(self.company, start=1, search=marker, page_length=1)
        self.assertEqual([r.name for r in rows], [second.name])
        rows = access.list_accounts(self.company, search=marker, status='inactive_personnel')
        self.assertEqual([r.name for r in rows], [first.name])
        self.assertIsNone(access.get_account(self.company, first.name)['token'])
        with self.assertRaises(frappe.ValidationError):
            access.list_accounts(self.company, page_length=101)

    def test_native_permission_save_rolls_back_if_audit_fails(self):
        employee, account = self.account()
        with mock.patch('asoud_erp.services.security_audit.record', side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, account['token'])
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], account['grants'])

    def test_profile_import_previews_duplicates_and_never_grants_accounts(self):
        employee, account = self.account()
        rows = [{'title': 'Imported ' + frappe.generate_hash(length=12), 'grants': {'Journal Entry': ['read']}}]
        preview = access.import_profiles(self.company, rows)
        self.assertEqual(preview['created'], [])
        self.assertEqual(preview['duplicates'], [])
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], account['grants'])
        saved = access.import_profiles(self.company, rows, preview['confirmation'])
        self.assertEqual(len(saved['created']), 1)
        duplicate = access.import_profiles(self.company, rows)
        self.assertEqual(duplicate['duplicates'], [rows[0]['title']])
        with self.assertRaises(frappe.ValidationError):
            access.import_profiles(self.company, rows, duplicate['confirmation'])

    def test_profile_copy_revoke_and_stale_preview(self):
        employee, account = self.account()
        personal = access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, account['token'])
        profile = self.profile()
        preview = access.get_account(self.company, employee.name, 'apply', profile['name'])
        copied = access.save_account_access(self.company, employee.name, preview['proposed_grants'], personal['token'],
            profile['name'], profile_operation='apply', profile_revision=preview['profile_revision'])
        self.assertEqual(copied['permission_sources']['personal'], {'Journal Entry': ['read']})
        revoke = access.get_account(self.company, employee.name, 'revoke')
        saved = access.save_account_access(self.company, employee.name, revoke['proposed_grants'], copied['token'],
            profile_operation='revoke')
        self.assertEqual(saved['grants']['Journal Entry'], ['read'])
        with self.assertRaises(frappe.TimestampMismatchError):
            access.save_account_access(self.company, employee.name, preview['proposed_grants'], personal['token'],
                profile['name'], profile_operation='apply', profile_revision=preview['profile_revision'])

    def test_existing_link_preserves_native_permissions_and_rejects_duplicate(self):
        employee = self.employee(self.company)
        user = frappe.get_doc({'doctype': 'User', 'email': 'linked.' + frappe.generate_hash(length=12) + '@example.com',
            'first_name': 'Linked', 'send_welcome_email': 0, 'user_type': 'System User',
            'roles': [{'role': 'Employee'}]}).insert(ignore_permissions=True)
        from frappe.permissions import add_user_permission

        add_user_permission('Company', self.company, user.name, ignore_permissions=True)
        before_roles = set(frappe.get_roles(user.name))
        before_permissions = frappe.get_all('User Permission', filters={'user': user.name}, pluck='name')
        linked = access.link_account(self.company, employee.name, user.name)
        self.assertEqual(linked['user'], user.name)
        self.assertTrue(linked['legacy'])  # Linking identity is not silent grant migration.
        # Frappe automatically supplies Employee after identity linking. No
        # other role or office permission may change.
        self.assertEqual(set(frappe.get_roles(user.name)) - {'Employee'}, before_roles - {'Employee'})
        self.assertIn('Employee', frappe.get_roles(user.name))
        self.assertEqual(frappe.get_all('User Permission', filters={'user': user.name}, pluck='name'), before_permissions)
        with self.assertRaises(frappe.ValidationError):
            access.link_account(self.company, self.employee(self.company).name, user.name)
        with self.assertRaises(frappe.PermissionError):
            access.link_account(self.second, self.employee(self.second).name, user.name)
        self.assertTrue(linked['can_adopt'])
        with self.assertRaises(frappe.TimestampMismatchError):
            access.adopt_account(self.company, employee.name, 'stale')
        adopted = access.adopt_account(self.company, employee.name, linked['adoption_token'])
        self.assertFalse(adopted['legacy'])
        self.assertTrue(adopted['token'])
        self.assertEqual(adopted['grants'], {})
        self.assertFalse(adopted['action_permissions'])
        self.assertEqual(frappe.get_all('User Permission', filters={'user': user.name}, pluck='name'), before_permissions)

    def test_disabled_account_keeps_stored_grants_without_executable_permissions(self):
        employee, account = self.account()
        saved = access.save_account_access(self.company, employee.name,
            {'Journal Entry': ['read']}, account['token'])
        frappe.db.set_value('User', account['user'], 'enabled', 0)
        details = access.get_account(self.company, employee.name)
        self.assertEqual(details['grants'], saved['grants'])
        self.assertEqual(details['effective_grants'], {})
        self.assertIsNone(details['token'])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, saved['token'])

    def test_retired_public_writes_never_modify_even_for_administrator(self):
        from asoud_erp.api.v1 import role_access, role_management, user_access

        count = frappe.db.count('ASOUD Access Assignment')
        for call in (lambda: role_management.save_role({}), lambda: role_management.create_category({}),
                     lambda: role_management.apply_templates([]), lambda: user_access.update_user({}),
                     lambda: role_access.assign_role('Administrator', 'Employee'),
                     lambda: role_access.unassign_role('Administrator', 'Employee')):
            with self.assertRaises(frappe.PermissionError):
                call()
        self.assertEqual(frappe.db.count('ASOUD Access Assignment'), count)

    def test_migration_preserves_ambiguous_roles_and_is_retryable(self):
        code = 'MIG_' + frappe.generate_hash(length=10).upper()
        self.profile()  # Ensures the shared category exists.
        legacy_access_fixture.save_role({'code': code, 'title': 'Unscoped',
            'category': 'ACCESS_PROFILES', 'base_roles': ['Employee']})
        report = access.migrate_legacy_profiles()
        entry = next(row for row in report if row['definition'] == code)
        self.assertFalse(entry['adopted'])
        self.assertFalse(frappe.db.get_value('ASOUD Role Definition', code, 'template_key'))
        self.assertFalse(any(row['definition'] == code for row in access.migrate_legacy_profiles()))
        self.assertTrue(frappe.db.exists('Has Role', {'parent': 'ASOUD:' + code, 'role': 'Employee'}))

    def test_new_office_account_username_and_manual_activation_without_contact(self):
        employee = self.employee(self.company)
        username = 'manual_' + frappe.generate_hash(length=12).lower()
        with self.assertRaises(frappe.ValidationError):
            access.create_account(self.company, employee.name, username=username, channels=['email'])
        self.assertFalse(frappe.db.get_value('Employee', employee.name, 'user_id'))
        account = access.create_account(self.company, employee.name, username=username.upper(), channels=['manual'])
        self.assertEqual(account['username'], username)
        self.assertEqual(account['login'], account['user'])
        self.assertEqual(account['grants'], {})
        self.assertEqual(account['account_status'], 'pending')
        other = self.employee(self.company)
        with self.assertRaises(frappe.ValidationError):
            access.create_account(self.company, other.name, username=username, channels=['manual'])
        with self.assertRaises(frappe.PermissionError):
            office_account_invitation.issue(self.second, employee.name, ['manual'])
        with mock.patch.object(office_account_invitation, '_send_email') as email, \
                mock.patch.object(office_account_invitation, '_send_sms') as sms:
            first = office_account_invitation.issue(self.company, employee.name, ['manual'])
            second = office_account_invitation.issue(self.company, employee.name, ['manual'])
        email.assert_not_called()
        sms.assert_not_called()
        token = frappe.db.get_value('ASOUD Account Token',
            {'user': account['user'], 'purpose': 'activation', 'consumed_on': ['is', 'not set']},
            ['token_hash', 'company'], as_dict=True)
        self.assertEqual(token.company, self.company)
        self.assertNotEqual(second['code'], token.token_hash)
        password = 'Avocado-Fog-Trade-9463!'
        with self.assertRaises(frappe.ValidationError):
            account_security.activate_account(first['login'], first['code'], password, password)
        self.assertTrue(account_security.activate_account(second['login'], second['code'], password, password)['data']['changed'])
        with self.assertRaises(frappe.ValidationError):
            account_security.activate_account(second['login'], second['code'], password, password)
        with self.assertRaises(frappe.PermissionError):
            office_account_invitation.issue(self.company, employee.name, ['manual'])

    def test_new_office_account_selected_channels_share_code_and_report_provider_failure(self):
        employee, account = self.account()
        frappe.db.set_value('Employee', employee.name, {'cell_number': '09120000000',
                                                        'personal_email': 'hr-contact@example.com'})
        with mock.patch.object(office_account_invitation, '_send_sms', return_value=True) as sms, \
                mock.patch.object(office_account_invitation, '_send_email', return_value=False) as email:
            result = office_account_invitation.issue(self.company, employee.name, ['mobile', 'email', 'manual'])
        self.assertEqual(result['delivery_outcomes'], {'mobile': 'accepted', 'email': 'failed', 'manual': 'issued'})
        self.assertEqual(sms.call_args.args[0], '09120000000')
        self.assertEqual(email.call_args.args[0], 'hr-contact@example.com')
        self.assertEqual(sms.call_args.args[1], email.call_args.args[1])
        self.assertIn(result['code'], sms.call_args.args[1])
        audit = frappe.db.get_value('ASOUD Security Audit',
            {'action': 'account.office_invitation_attempt', 'company': self.company, 'target': account['user']}, 'details')
        self.assertNotIn(result['code'], audit)
        self.assertIn('failed', audit)

    def test_create_account_validates_profile_revision_and_saves_native_grants(self):
        employee = self.employee(self.company)
        username = 'grants_' + frappe.generate_hash(length=12).lower()
        profile = self.profile()
        other = self.profile(self.second)
        for selected, revision in ((profile, 'old'), (other, other['modified'])):
            with self.assertRaises(frappe.TimestampMismatchError):
                access.create_account(self.company, employee.name, username=username, channels=['manual'],
                    profile=selected['name'], profile_revision=revision, grants={})
        self.assertFalse(frappe.db.get_value('Employee', employee.name, 'user_id'))
        with self.assertRaises(frappe.ValidationError):
            access.create_account(self.company, employee.name, username=username, channels=['manual'],
                profile=profile['name'], profile_revision=profile['modified'], grants={'Journal Entry': ['read']})
        saved = access.create_account(self.company, employee.name, username=username, channels=['manual'],
            profile=profile['name'], profile_revision=profile['modified'], grants=profile['grants'])
        self.assertEqual(saved['profile'], profile['name'])
        self.assertCountEqual(saved['grants']['Journal Entry'], profile['grants']['Journal Entry'])
        self.assertEqual(access.get_profile(self.company, profile['name'])['grants'], profile['grants'])

    def test_create_and_excel_reject_partial_form_grants_and_apply_the_same_snapshot(self):
        self.select_action_office()
        read, submit = self.form_actions()
        rows = [{'title': 'Form ' + frappe.generate_hash(length=10), 'grants': {}, 'action_permissions': [submit]}]
        with self.assertRaises(frappe.ValidationError):
            access.import_profiles(self.company, rows)
        rows[0]['action_permissions'] = [read, submit]
        preview = access.import_profiles(self.company, rows)
        profile = access.import_profiles(self.company, rows, preview['confirmation'])['created'][0]
        employee = self.employee(self.company)
        args = dict(username='full_' + frappe.generate_hash(length=10), channels=['manual'],
            profile=profile['name'], profile_revision=profile['modified'], grants={})
        with self.assertRaises(frappe.ValidationError):
            access.create_account(self.company, employee.name, **args)
        self.assertFalse(frappe.db.get_value('Employee', employee.name, 'user_id'))
        result = access.create_account(self.company, employee.name, **args, action_permissions=[read, submit])
        self.assertEqual(result['action_permissions'], [read, submit])
        self.assertEqual(result['permission_sources']['copied_actions'], [read, submit])
        self.assertTrue(scope.has_action_permission(result['user'], self.company, submit))

    def test_account_lifecycle_preserves_employee_and_revokes_invitation(self):
        employee, account = self.account()
        user = account['user']
        self.assertEqual(account['account_status'], 'pending')
        self.assertTrue(account['can_manage_state'])
        self.assertFalse(account['mobile'])
        access.invite_account(self.company, employee.name, delivery='manual_code')
        token = frappe.db.get_value('ASOUD Account Token', {'user': user, 'purpose': 'activation'}, 'name')
        self.assertTrue(token)
        frappe.set_user(fixtures.EMPLOYEE_USER)
        try:
            with self.assertRaises(frappe.PermissionError):
                access_profiles.change_account_state(self.company, employee.name, 'disable', 'بررسی')
        finally:
            frappe.set_user('Administrator')
        access_profiles.change_account_state(self.company, employee.name, 'cancel_invitation', 'لغو به درخواست کاربر')
        self.assertTrue(frappe.db.get_value('ASOUD Account Token', token, 'consumed_on'))
        self.assertEqual(access.get_account(self.company, employee.name)['account_status'], 'pending')
        access.invite_account(self.company, employee.name, delivery='manual_code')
        access_profiles.change_account_state(self.company, employee.name, 'disable', 'پایان دسترسی موقت')
        self.assertFalse(frappe.db.get_value('User', user, 'enabled'))
        self.assertEqual(access.get_account(self.company, employee.name)['account_status'], 'disabled')
        self.assertEqual(frappe.db.get_value('Employee', employee.name, 'user_id'), user)
        self.assertFalse(frappe.db.exists('ASOUD Account Token', {'user': user, 'consumed_on': ['is', 'not set']}))
        access_profiles.change_account_state(self.company, employee.name, 'enable', 'بازگشایی حساب')
        after = access.get_account(self.company, employee.name)
        self.assertEqual(after['account_status'], 'pending')
        self.assertIn('account.office_enable', {row.action for row in after['account_history']})

    def test_shared_catalog_layout_is_not_a_permission_source(self):
        profile = self.profile()
        baseline = access.list_profiles(self.company)['catalog_layout']
        tree = baseline['modules']
        native_id = 'native:Journal Entry'
        self.assertTrue(any(row['id'] == native_id for group in tree for row in group['children']))
        for group in tree:
            group['children'] = [row for row in group['children'] if row['id'] != native_id]
        detail = {'id': 'custom-' + 'c' * 32, 'title': 'جزئیات آزمایشی', 'children': []}
        doc = {'id': 'custom-' + 'b' * 32, 'title': 'سند آزمایشی', 'children': [detail]}
        tree.append({'id': 'custom-' + 'a' * 32, 'title': 'ماژول آزمایشی', 'children': [doc]})
        saved = access_catalog_layout.save(self.company, tree, baseline['version'])
        self.assertEqual(access.list_profiles(self.second)['catalog_layout']['modules'], saved['modules'])
        self.assertEqual(access.get_profile(self.company, profile['name'])['grants'], profile['grants'])
        self.assertIn('Journal Entry', access.normalize({'Journal Entry': ['read']}))
        with self.assertRaises(frappe.ValidationError):
            access.normalize({doc['id']: ['read']})
        with self.assertRaises(frappe.TimestampMismatchError):
            access_catalog_layout.save(self.company, tree, baseline['version'])
        with mock.patch.object(access, 'gate'):
            old_user = frappe.session.user
            try:
                frappe.set_user(fixtures.EMPLOYEE_USER)
                with self.assertRaises(frappe.PermissionError):
                    access_catalog_layout.save(self.company, [], saved['version'])
            finally:
                frappe.set_user(old_user)

    def test_profile_title_unique_per_office_and_legacy_readonly(self):
        profile = self.profile()
        with self.assertRaises(frappe.ValidationError):
            access.save_profile(self.company, profile['title'], grants={})
        other = access.save_profile(self.second, profile['title'], grants={})
        self.assertNotEqual(profile['name'], other['name'])
        with self.assertRaises(frappe.PermissionError):
            access.get_profile(self.second, profile['name'])
        frappe.db.set_value('ASOUD Role Definition', profile['name'], 'company', None)
        legacy = access.get_profile(self.company, profile['name'])
        self.assertTrue(legacy['readonly'])
        with self.assertRaises(frappe.ValidationError):
            access.save_profile(self.company, legacy['title'], grants={}, name=legacy['name'], modified=legacy['modified'])

    def test_secretariat_descriptors_cannot_be_saved_as_native_grants(self):
        profile = self.profile()
        groups = access.list_profiles(self.company)['secretariat_permissions']
        secretariat = [group for group in groups if group['key'] in {
            'management', 'access', 'operations', 'oversight',
        }]
        self.assertEqual([group['key'] for group in secretariat],
                         ['management', 'access', 'operations', 'oversight'])
        self.assertEqual([len(group['permissions']) for group in secretariat], [8, 5, 5, 7])
        grants = profile['grants'] | {'secretariat.task.reassign': ['write']}
        with self.assertRaises(frappe.ValidationError):
            access.save_profile(self.company, profile['title'], name=profile['name'],
                modified=profile['modified'], grants=grants)
        self.assertEqual(access.get_profile(self.company, profile['name']), profile)

    def select_action_office(self):
        office = frappe.get_doc('ASOUD Company Setup', self.company) if frappe.db.exists(
            'ASOUD Company Setup', self.company) else frappe.new_doc('ASOUD Company Setup')
        office.company, office.office_saved = self.company, 1
        office.save(ignore_permissions=True)
        frappe.defaults.set_user_default('company', self.company)

    def form_actions(self):
        from asoud_erp.api.v1 import forms
        from asoud_erp.integration_tests.test_forms import schema

        form = forms.save_form(self.company, schema(), client_id=frappe.generate_hash(length=32))['data']
        forms.transition(form['name'], 'publish', form['draft_version'])
        return [f"form.{form['name']}.read", f"form.{form['name']}.submit"]

    def test_current_user_preserves_managed_scope_without_a_selected_office(self):
        from asoud_erp.api.v1 import auth

        self.select_action_office()
        _, account = self.account()
        previous = frappe.session.user
        try:
            frappe.set_user(account['user'])
            with mock.patch.object(frappe.defaults, 'get_user_default', return_value=None):
                current = auth.current_user()['data']
            self.assertIsNone(current['permission_company'])
            self.assertIn('business.assigned', current['permissions'])
            self.assertNotIn('workflow.design', current['permissions'])
        finally:
            frappe.set_user(previous)

    def test_dormant_action_cannot_be_added_but_legacy_storage_is_preserved(self):
        from asoud_erp.services.action_permissions import assignment_json

        self.select_action_office()
        employee, account = self.account()
        key = 'secretariat.task.reassign'
        with self.assertRaises(frappe.PermissionError):
            access.save_profile(self.company, 'Dormant', grants={}, action_permissions=[key])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, account['token'], action_permissions=[key])
        _, row = access.assignment(self.company, employee.name)
        # Historical persisted data, not a new grant through the public service.
        frappe.db.set_value('ASOUD Access Assignment', row.name, 'action_permissions_json', assignment_json([key]))
        current = access.get_account(self.company, employee.name)
        saved = access.save_account_access(self.company, employee.name, {}, current['token'])
        self.assertEqual(saved['action_permissions'], [key])
        self.assertFalse(scope.has_action_permission(account['user'], self.company, key))

    def test_new_form_requires_explicit_grants_and_disable_revokes_live_use(self):
        from asoud_erp.api.v1 import forms

        self.select_action_office()
        employee, account = self.account()
        read, submit = self.form_actions()
        name = read.split('.')[1]
        frappe.set_user(account['user'])
        with self.assertRaises(frappe.PermissionError):
            forms.get_form(name)
        frappe.set_user('Administrator')
        granted = access.save_account_access(self.company, employee.name, {}, account['token'], action_permissions=[read])
        frappe.set_user(account['user'])
        self.assertEqual(forms.get_form(name)['data']['name'], name)
        self.assertFalse(scope.has_action_permission(account['user'], self.company, submit))
        self.assertFalse(scope.has_action_permission(account['user'], self.second, read))
        frappe.set_user('Administrator')
        before = forms.get_form(name, manage=1)['data']
        forms.transition(name, 'disable', before['draft_version'])
        self.assertFalse(scope.has_action_permission(account['user'], self.company, read))
        self.assertEqual(access.get_account(self.company, employee.name)['action_permissions'], granted['action_permissions'])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, granted['token'], action_permissions=[read, submit])

    def test_explicit_form_submit_is_enforced_by_runtime_and_survives_revision(self):
        from asoud_erp.api.v1 import forms
        from asoud_erp.integration_tests.test_forms import schema

        self.select_action_office()
        employee, account = self.account()
        read, submit = self.form_actions()
        with self.assertRaises(frappe.PermissionError):
            access.save_profile(self.company, 'Submit without read', grants={}, action_permissions=[submit])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, account['token'], action_permissions=[submit])
        name = read.split('.')[1]
        form = forms.get_form(name)['data']
        self.assertTrue(form['explicit_access'])
        values = {'amount': '10', 'priority': 'normal'}
        key = frappe.generate_hash(length=24)
        frappe.set_user(account['user'])
        with self.assertRaises(frappe.PermissionError):
            forms.submit_form(name, form['revision'], 'ثبت آزمون', values, key)
        frappe.set_user('Administrator')
        granted = access.save_account_access(self.company, employee.name, {}, account['token'],
            action_permissions=[read])
        frappe.set_user(account['user'])
        self.assertFalse(forms.get_form(name)['data']['can_submit'])
        with self.assertRaises(frappe.PermissionError):
            forms.submit_form(name, form['revision'], 'ثبت آزمون', values, key)
        frappe.set_user('Administrator')
        granted = access.save_account_access(self.company, employee.name, {}, granted['token'],
            action_permissions=[read, submit])
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, granted['token'], action_permissions=[submit])
        draft = forms.get_form(name, manage=1)['data']
        changed = forms.save_form(self.company, schema('فرم بازبینی شده'), name, draft['draft_version'])['data']
        forms.transition(name, 'publish', changed['draft_version'])
        frappe.set_user(account['user'])
        current = forms.get_form(name)['data']
        self.assertTrue(current['can_submit'])
        self.assertNotEqual(current['revision'], form['revision'])
        entry = forms.submit_form(name, current['revision'], 'ثبت آزمون', values, key)['data']
        self.assertEqual(forms.get_entry(entry['name'])['data']['values']['amount'], '10')

    def test_removed_native_membership_invalidates_native_and_form_grants(self):
        self.select_action_office()
        employee, account = self.account()
        read, _ = self.form_actions()
        access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']},
            account['token'], action_permissions=[read])
        self.assertTrue(scope.has_action_permission(account['user'], self.company, read))
        user = frappe.get_doc('User', account['user'])
        native = access.account_role(user.name, self.company)
        self.assertIn(native, scope.native_roles(user.name, self.company))
        self.assertTrue(scope.has_grant(user.name, self.company, 'Journal Entry', 'read'))
        # Simulate the missing native membership itself; a normal User save
        # can restore the managed role from the linked role profile.
        frappe.db.delete('Has Role', {'parent': user.name, 'parenttype': 'User', 'role': native})
        frappe.clear_cache(user=user.name)
        self.assertFalse(frappe.db.exists('Has Role', {'parent': user.name, 'parenttype': 'User', 'role': native}))
        self.assertFalse(scope.has_action_permission(account['user'], self.company, read))
        self.assertNotIn(native, scope.native_roles(user.name, self.company))
        self.assertFalse(scope.has_grant(user.name, self.company, 'Journal Entry', 'read'))
        self.assertIsNone(access.get_account(self.company, employee.name)['token'])

    def test_action_template_and_assignment_copy_revoke_and_preserve(self):
        from asoud_erp.services import workflow_secretariat_members as resolver

        self.select_action_office()
        employee, account = self.account()
        grant, reassign = self.form_actions()
        profile = access.save_profile(self.company, 'Action template ' + frappe.generate_hash(length=8),
            grants={'Journal Entry': ['read']}, action_permissions=[grant, reassign])
        self.assertFalse(scope.has_action_permission(account['user'], self.company, grant))
        saved = access.save_account_access(self.company, employee.name, profile['grants'], account['token'],
            profile['name'], [grant, reassign], profile['modified'])
        self.assertEqual(saved['action_permissions'], [grant, reassign])
        with self.assertRaises(frappe.TimestampMismatchError):
            access.save_account_access(self.company, employee.name, {}, account['token'], action_permissions=[])
        for key in (grant, reassign):
            self.assertTrue(scope.has_action_permission(account['user'], self.company, key))
            self.assertFalse(scope.has_action_permission(account['user'], self.second, key))
        self.assertFalse(scope.has_action_permission(account['user'], self.company, 'secretariat.registration.outgoing'))
        context = resolver.Scope(self.company, '', 'Incoming', None, None, {})
        self.assertFalse(resolver.assigned_operation_permission(context, account['user'], 'Claim'))
        self.assertFalse(resolver._operation_allowed(context, account['user'], 'Claim'))
        native_only = access.save_profile(self.company, profile['title'], name=profile['name'],
            modified=profile['modified'], grants={'Journal Entry': ['read', 'write']})
        self.assertEqual(native_only['action_permissions'], [grant, reassign])
        access.save_profile(self.company, native_only['title'], name=profile['name'],
            modified=native_only['modified'], grants={}, action_permissions=[])
        with self.assertRaises(frappe.TimestampMismatchError):
            access.save_account_access(self.company, employee.name, {}, saved['token'],
                profile['name'], [grant, reassign], profile['modified'])
        self.assertTrue(scope.has_action_permission(account['user'], self.company, grant))
        native_save = access.save_account_access(self.company, employee.name, {}, saved['token'], profile['name'])
        self.assertEqual(native_save['action_permissions'], [grant, reassign])
        revoked = access.save_account_access(self.company, employee.name, {}, native_save['token'],
            action_permissions=[], profile_operation='revoke')
        self.assertFalse(scope.has_action_permission(account['user'], self.company, grant))
        unchanged = access.save_account_access(self.company, employee.name, {}, revoked['token'], action_permissions=[])
        self.assertEqual(revoked['token'], unchanged['token'])
        _, row = access.assignment(self.company, employee.name)
        audit = frappe.get_all('ASOUD Security Audit', filters={
            'action': 'access.action_assignment_change', 'target': row.name,
        }, fields=['actor', 'company', 'details'], order_by='creation asc')
        self.assertEqual(len(audit), 2)
        self.assertEqual([event.actor for event in audit], ['Administrator'] * 2)
        self.assertEqual([event.company for event in audit], [self.company] * 2)
        self.assertEqual(frappe.parse_json(audit[0].details)['added'], [grant, reassign])
        self.assertEqual(frappe.parse_json(audit[1].details)['removed'], [grant, reassign])

    def test_action_audit_failure_rolls_back_native_and_specialized(self):
        self.select_action_office()
        employee, account = self.account()
        grant, _ = self.form_actions()
        with mock.patch.object(access.security_audit, 'record', side_effect=RuntimeError('synthetic audit failure')):
            with self.assertRaises(RuntimeError):
                access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']},
                    account['token'], action_permissions=[grant])
        current = access.get_account(self.company, employee.name)
        self.assertEqual(current['grants'], account['grants'])
        self.assertEqual(current['action_permissions'], [])
        self.assertEqual(current['token'], account['token'])

    def test_action_storage_rejects_direct_write_wrong_office_and_nonadministrator(self):
        from asoud_erp.services.action_permissions import assignment_json

        self.select_action_office()
        employee, account = self.account()
        _, row = access.assignment(self.company, employee.name)
        doc = frappe.get_doc('ASOUD Access Assignment', row.name)
        doc.action_permissions_json = assignment_json(['secretariat.task.reassign'])
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        previous = frappe.session.user
        try:
            frappe.set_user(account['user'])
            with mock.patch.object(access, 'gate'), self.assertRaises(frappe.PermissionError):
                access.save_profile(self.company, 'Cannot grant', grants={}, action_permissions=[])
        finally:
            frappe.set_user(previous)
        frappe.defaults.set_user_default('company', self.second)
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, account['token'], action_permissions=[])
        self.assertEqual(access.get_account(self.company, employee.name)['action_permissions'], [])

    def test_action_online_request_replay_checks_current_state_and_payload(self):
        from asoud_erp.api.v1 import access_profiles

        self.select_action_office()
        employee, account = self.account()
        grant, _ = self.form_actions()
        request = dict(company=self.company, employee=employee.name, grants={}, token=account['token'],
                       action_permissions=[grant], action_request_key=frappe.generate_hash(length=20))
        first = access_profiles.save_account_access(**request)['data']
        retry = access_profiles.save_account_access(**request)['data']
        self.assertEqual(first['token'], retry['token'])
        _, assignment = access.assignment(self.company, employee.name)
        audit = frappe.db.get_value('ASOUD Security Audit', {
            'target': assignment.name, 'action': 'access.action_assignment_change',
        }, 'details')
        self.assertTrue(frappe.parse_json(audit)['request_ref'].startswith('action-permissions-'))
        with self.assertRaises(frappe.TimestampMismatchError):
            access_profiles.save_account_access(**(request | {'action_permissions': []}))
        access.save_account_access(self.company, employee.name, {}, first['token'], action_permissions=[])
        with self.assertRaises(frappe.TimestampMismatchError):
            access_profiles.save_account_access(**request)
        frappe.defaults.set_user_default('company', self.second)
        with self.assertRaises(frappe.PermissionError):
            access_profiles.save_account_access(**request)

    def test_corrupt_action_assignment_fails_closed_and_is_not_overwritten(self):
        self.select_action_office()
        employee, account = self.account()
        _, row = access.assignment(self.company, employee.name)
        raw = '{"schema_version":99,"action_permissions":["secretariat.task.reassign"]}'
        frappe.db.set_value('ASOUD Access Assignment', row.name, 'action_permissions_json', raw)
        self.assertFalse(scope.has_action_permission(account['user'], self.company, 'secretariat.task.reassign'))
        self.assertTrue(access.get_account(self.company, employee.name)['action_permissions_invalid'])
        native = access.get_account(self.company, employee.name)
        access.save_account_access(self.company, employee.name, {}, native['token'])
        self.assertEqual(frappe.db.get_value('ASOUD Access Assignment', row.name, 'action_permissions_json'), raw)

    def test_delete_only_unlinked_profile_in_own_office(self):
        profile = self.profile()
        with self.assertRaises(frappe.PermissionError):
            access.delete_profile(self.second, profile['name'], profile['modified'])
        with self.assertRaises(frappe.TimestampMismatchError):
            access.delete_profile(self.company, profile['name'], 'stale')
        employee, account = self.account()
        personal = access.save_account_access(self.company, employee.name, profile['grants'], account['token'])
        updated = self.apply_profile(employee, personal, profile)
        with self.assertRaises(frappe.ValidationError):
            access.delete_profile(self.company, profile['name'], profile['modified'])
        access.save_account_access(self.company, employee.name, updated['grants'], updated['token'],
            profile_operation='revoke')
        access.delete_profile(self.company, profile['name'], profile['modified'])
        self.assertFalse(frappe.db.exists('ASOUD Role Definition', profile['name']))
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], updated['grants'])

    def test_account_uses_registered_contact_when_contact_omitted(self):
        employee = self.employee(self.company)
        login = 'office.' + frappe.generate_hash(length=12) + '@example.com'
        frappe.db.set_value('Employee', employee.name, 'personal_email', login)
        account = access.create_account(self.company, employee.name, method='email')
        self.assertEqual(account['login'], login)
        self.assertTrue(account['registered_delivery'])

    def test_native_default_company_is_not_legacy_profile_ownership(self):

        frappe.defaults.set_user_default('company', self.company)
        code = 'LEGACY_' + frappe.generate_hash(length=12).upper()
        category = 'ACCESS_PROFILES'
        self.profile()  # ensure the shared classification exists
        legacy_access_fixture.save_role({'code': code, 'title': 'Legacy default',
            'category': category, 'base_roles': ['Employee']})
        self.assertFalse(frappe.db.get_value('ASOUD Role Definition', code, 'company'))
        self.assertTrue(access.get_profile(self.company, code)['readonly'])

    def test_office_template_cannot_be_used_as_a_technical_role(self):
        from asoud_erp.api.v1 import role_management, user_access
        from asoud_erp.services.role_assignment_service import definition_info

        profile = self.profile()
        roles = role_management.catalog()['data']['roles']
        self.assertNotIn(profile['name'], [row['code'] for row in roles])
        with self.assertRaises(frappe.ValidationError):
            definition_info(profile['name'])
        with self.assertRaises(frappe.PermissionError):
            user_access.editor(profile['name'])
        doc = frappe.get_doc('ASOUD Role Definition', profile['name'])
        doc.template_key = None
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)

    def test_account_no_profile_no_specialist_role_no_new_employee(self):
        count = frappe.db.count('Employee')
        employee, account = self.account()
        self.assertEqual(frappe.db.count('Employee'), count + 1)
        self.assertEqual(frappe.db.get_value('Employee', employee.name, 'user_id'), account['user'])
        self.assertFalse(account['profile'])
        self.assertEqual(account['grants'], {})
        self.assertFalse({'HR Manager', 'Accounts User', 'System Manager'} & set(frappe.get_roles(account['user'])))
        self.assertIn('Employee', frappe.get_roles(account['user']))
        self.assertTrue(frappe.db.get_value('ASOUD Account State', account['user'], 'activation_pending'))

    def test_copy_is_explicit_and_profile_edit_does_not_change_user(self):
        employee, account = self.account()
        profile = self.profile()
        self.assertEqual(access.get_account(self.company, employee.name)['grants'], {})
        def listed_profile():
            return next(row['profile'] for row in access.list_accounts(self.company) if row.name == employee.name)

        self.assertIsNone(listed_profile())
        saved = self.apply_profile(employee, account, profile)
        self.assertEqual(set(saved['grants']['Journal Entry']), {'read', 'create', 'write'})
        self.assertEqual(listed_profile(), profile['name'])
        access.save_profile(self.company, profile['title'], grants={'Journal Entry': ['read']},
            name=profile['name'], modified=profile['modified'])
        self.assertIn('write', access.get_account(self.company, employee.name)['grants']['Journal Entry'])
        revoked = access.save_account_access(self.company, employee.name, {}, saved['token'], profile_operation='revoke')
        manual = access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, revoked['token'])
        self.assertFalse(manual['profile'])
        self.assertIsNone(listed_profile())
        self.assertEqual(manual['grants']['Journal Entry'], ['read'])

    def test_foreign_doc_denied_and_own_grant_kept(self):
        employee, account = self.account()
        access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, account['token'])
        user = account['user']
        own = frappe.get_doc({'doctype': 'Journal Entry', 'company': self.company})
        foreign = frappe.get_doc({'doctype': 'Journal Entry', 'company': self.second})
        self.assertTrue(scope.has_grant(user, self.company, 'Journal Entry', 'read'))
        self.assertIsNot(scope.permission(own, user, ptype='read'), False)
        self.assertTrue(frappe.has_permission('Journal Entry', 'read', doc=own, user=user))
        self.assertFalse(scope.permission(foreign, user, ptype='read'))
        self.assertFalse(frappe.has_permission('Journal Entry', 'read', doc=foreign, user=user))
        self.assertIn('company', scope.query(user, 'Journal Entry'))
        frappe.set_user(user)
        with self.assertRaises(frappe.PermissionError):
            access.list_profiles(self.company)

    def test_native_attendance_submission_is_not_implied_by_create(self):
        employee, account = self.account()
        wanted = {'Attendance': ['read', 'create']}
        saved = access.save_account_access(self.company, employee.name, wanted, account['token'])
        self.assertTrue(scope.has_grant(account['user'], self.company, 'Attendance', 'create'))
        self.assertFalse(scope.has_grant(account['user'], self.company, 'Attendance', 'submit'))
        saved = access.save_account_access(self.company, employee.name,
            {'Attendance': ['read', 'create', 'submit']}, saved['token'])
        self.assertIn('submit', saved['grants']['Attendance'])
        self.assertTrue(scope.has_grant(account['user'], self.company, 'Attendance', 'submit'))
        self.assertFalse(scope.has_grant(account['user'], self.second, 'Attendance', 'submit'))
        self.assertFalse(scope.has_grant(account['user'], self.company, 'Attendance', 'cancel'))
        with self.assertRaises(frappe.ValidationError):
            access.save_account_access(self.company, employee.name,
                {'Attendance': ['read', 'delete']}, saved['token'])

    def test_submitted_company_cannot_disguise_a_foreign_document(self):
        employee, account = self.account()
        access.save_account_access(self.company, employee.name,
            {'Journal Entry': ['read', 'write']}, account['token'])
        foreign = frappe.get_doc({'doctype': 'Journal Entry', 'company': self.second})
        foreign.set_new_name()
        foreign.db_insert()  # isolated, unposted draft; no ledger side effects
        foreign.company = self.company
        self.assertFalse(scope.permission(foreign, account['user'], ptype='write'))

    def test_terminated_employee_loses_profile_grant_without_losing_independent_office_access(self):
        from asoud_erp.services.request_access import company_access

        employee, account = self.account()
        user = account['user']
        access.save_account_access(self.company, employee.name, {'Journal Entry': ['read']}, account['token'])
        independent = {'user': user, 'allow': 'Company', 'for_value': self.company, 'apply_to_all_doctypes': 1}
        if not frappe.db.exists('User Permission', independent):
            frappe.get_doc({'doctype': 'User Permission', **independent}).insert(ignore_permissions=True)
        role = access.account_role(user, self.company)
        self.assertIn(role, scope.native_roles(user, self.company))
        self.assertTrue(scope.has_grant(user, self.company, 'Journal Entry', 'read'))

        # A planned exit date on its own does not terminate employment.
        frappe.db.set_value('Employee', employee.name, 'relieving_date', now_datetime().date())
        self.assertTrue(scope.has_grant(user, self.company, 'Journal Entry', 'read'))

        # Represent an authoritative HR status change, without submitting any financial document.
        frappe.db.set_value('Employee', employee.name, 'status', 'Left')
        self.assertTrue(company_access(self.company, user))
        self.assertNotIn(role, scope.native_roles(user, self.company))
        self.assertFalse(scope.has_grant(user, self.company, 'Journal Entry', 'read'))
        own = frappe.get_doc({'doctype': 'Journal Entry', 'company': self.company})
        self.assertFalse(frappe.has_permission('Journal Entry', 'read', doc=own, user=user))
        self.assertEqual(scope.query(user, 'Journal Entry'), '1=0')
        self.assertTrue(frappe.db.exists('ASOUD Access Assignment', {'user': user, 'employee': employee.name}))
        self.assertEqual(frappe.db.get_value('Employee', employee.name, 'user_id'), user)

    def test_system_manager_is_not_global_office_owner(self):
        from asoud_erp.services.request_access import company_access
        user = fixtures._user('scoped.manager.' + frappe.generate_hash(length=10) + '@example.com', ['System Manager'])
        self.assertFalse(company_access(self.company, user))
        self.assertTrue(company_access(self.company, 'Administrator'))

    def test_independent_accounts_for_same_person_in_two_offices(self):
        person_a, account_a = self.account()
        person_b, account_b = self.account(self.second)
        # Native Employee forbids linking two active files to one login. The same
        # person's independent office files use independent accounts, not a bypass.
        self.assertEqual(person_a.first_name, person_b.first_name)
        access.save_account_access(self.company, person_a.name, {'Journal Entry': ['read']}, account_a['token'])
        access.save_account_access(self.second, person_b.name, {'Journal Entry': ['read', 'create', 'write']}, account_b['token'])
        self.assertFalse(scope.has_grant(account_a['user'], self.company, 'Journal Entry', 'write'))
        self.assertTrue(scope.has_grant(account_b['user'], self.second, 'Journal Entry', 'write'))
        self.assertFalse(scope.has_grant(account_b['user'], self.company, 'Journal Entry', 'read'))

    def test_temporary_invitation_preserves_existing_activation_contract(self):
        employee = self.employee(self.company)
        account = access.create_account(self.company, employee.name, '09123456789', method='mobile')
        activation = access.invite_account(self.company, employee.name)
        self.assertEqual(activation['method'], 'temporary_password')
        self.assertTrue(activation['must_change_on_first_login'])
        self.assertGreaterEqual(len(activation['temporary_password']), 12)
        self.assertTrue(frappe.db.get_value('ASOUD Account State', account['user'], 'activation_pending'))

    def test_manual_invitation_uses_existing_activation_without_delivery(self):
        employee = self.employee(self.company)
        login = 'office.' + frappe.generate_hash(length=12) + '@example.com'
        frappe.db.set_value('Employee', employee.name, 'personal_email', login)
        with mock.patch.object(account_recovery, 'recovery_available', return_value=False), \
                mock.patch('frappe.sendmail') as send:
            account = access.create_account(self.company, employee.name, method='email',
                                            invite=True, delivery='manual_code')
        send.assert_not_called()
        first = account['activation']
        self.assertEqual(first['login'], login)
        self.assertEqual(first['method'], 'manual_code')
        self.assertTrue(account['activation_pending'])
        self.assertEqual(account['grants'], {})
        token = frappe.db.get_value('ASOUD Account Token', {'user': login, 'purpose': 'activation'},
            ['name', 'token_hash', 'company'], as_dict=True)
        self.assertNotEqual(token.token_hash, first['code'])
        self.assertEqual(token.company, self.company)
        self.assertNotIn('activation', access.get_account(self.company, employee.name))
        with self.assertRaises(frappe.PermissionError):
            access.invite_account(self.second, employee.name, delivery='manual_code')
        second = access.invite_account(self.company, employee.name, delivery='manual_code')
        self.assertTrue(frappe.db.get_value('ASOUD Account Token', token.name, 'consumed_on'))
        self.assertNotEqual(first['code'], second['code'])
        password = 'Avocado-Fog-Trade-9463!'
        with self.assertRaises(frappe.ValidationError):
            account_security.activate_account(login, first['code'], password, password)
        result = account_security.activate_account(login, second['code'], password, password)['data']
        self.assertTrue(result['changed'])
        self.assertFalse(access.get_account(self.company, employee.name)['activation_pending'])
        with self.assertRaises(frappe.ValidationError):
            account_security.activate_account(login, second['code'], password, password)
        with self.assertRaises(frappe.ValidationError):
            access.invite_account(self.company, employee.name, delivery='manual_code')

    def test_manual_invitation_rejects_foreign_scope_expiry_and_exhausted_attempts(self):
        employee, account = self.account()
        code = access.invite_account(self.company, employee.name, delivery='manual_code')['code']
        user = account['user']
        filters = {'user': user, 'purpose': 'activation'}
        token = frappe.db.get_value('ASOUD Account Token', filters, 'name')
        frappe.db.set_value('ASOUD Account Token', token, 'company', self.second)
        with self.assertRaises(frappe.ValidationError):
            account_recovery.consume(user, 'activation', code)
        frappe.db.set_value('ASOUD Account Token', token, {
            'company': self.company, 'expires_on': add_to_date(now_datetime(), minutes=-1)})
        with self.assertRaises(frappe.ValidationError):
            account_recovery.consume(user, 'activation', code)
        frappe.db.set_value('ASOUD Account Token', token, 'expires_on', add_to_date(now_datetime(), minutes=15))
        for _ in range(5):
            with self.assertRaises(frappe.ValidationError):
                account_recovery.consume(user, 'activation', 'WRONG-CODE-0')
        with self.assertRaises(frappe.ValidationError):
            account_recovery.consume(user, 'activation', code)

    def test_existing_email_and_sms_delivery_are_unchanged(self):
        employee, account = self.account()
        frappe.db.set_value('Employee', employee.name, 'personal_email', account['login'])
        with mock.patch.object(account_recovery, 'recovery_available', return_value=True), \
                mock.patch('frappe.sendmail') as mail:
            email = access.invite_account(self.company, employee.name, registered=True)
        self.assertEqual(email['method'], 'invite')
        self.assertEqual(mail.call_args.kwargs['recipients'], [account['login']])
        self.assertNotIn('code', email)

        mobile_employee = self.employee(self.company)
        mobile = '09123456789'
        frappe.db.set_value('Employee', mobile_employee.name, 'cell_number', mobile)
        mobile_account = access.create_account(self.company, mobile_employee.name, method='mobile')
        sms_settings = frappe._dict(sms_gateway_url='https://sms.example.invalid', use_post=True,
            receiver_parameter='recipient', message_parameter='message', parameters=[])
        get_single = frappe.get_single
        with mock.patch('frappe.get_single',
                side_effect=lambda doctype: sms_settings if doctype == 'SMS Settings' else get_single(doctype)), \
                mock.patch('frappe.core.doctype.sms_settings.sms_settings.send_request', return_value=200) as sms:
            delivery = access.invite_account(self.company, mobile_employee.name, registered=True)
        self.assertEqual(delivery['method'], 'sms')
        self.assertEqual(sms.call_args.args[1]['recipient'], mobile)
        self.assertNotIn('temporary_password', delivery)
        self.assertTrue(frappe.db.get_value('ASOUD Account State', mobile_account['user'], 'must_change_password'))

    def test_unsupported_actions_and_foreign_profile_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            self.profile(grants={'Journal Entry': ['submit']})
        employee, account = self.account()
        foreign = self.profile(self.second)
        with self.assertRaises(frappe.PermissionError):
            access.save_account_access(self.company, employee.name, {}, account['token'], foreign['name'])
