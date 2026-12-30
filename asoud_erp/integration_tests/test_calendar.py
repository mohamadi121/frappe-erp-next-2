"""Calendar personal scope and organization holiday integration tests."""

import frappe

from asoud_erp.api.v1 import calendar
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.tenancy import HR_MANAGER_USER, MANAGER_USER, setup_tenancy


def grant_personal_calendar(company, user):
    """Provision the calendar action for tests that exercise the shared API."""
    from asoud_erp.services.action_permissions import assignment_json
    from asoud_erp.services.office_permission_profiles import account_role

    def insert_fixture(doctype, **values):
        doc = frappe.get_doc(dict(doctype=doctype, **values))
        doc.set_user_and_timestamp()
        doc.set_docstatus()
        doc.db_insert()

    setup = 'ASOUD Company Setup'
    if frappe.db.exists(setup, company):
        frappe.db.set_value(setup, company, 'office_saved', 1)
    else:
        insert_fixture(setup, name=company, company=company, office_saved=1)

    role = account_role(user, company)
    if not frappe.db.exists('Role', role):
        insert_fixture('Role', name=role, role_name=role, disabled=0)
    if not frappe.db.exists('Has Role', {'parenttype': 'User', 'parent': user, 'role': role}):
        insert_fixture('Has Role', name=frappe.generate_hash(), parent=user,
                       parenttype='User', parentfield='roles', role=role)

    doctype = 'ASOUD Access Assignment'
    employee = frappe.db.get_value('Employee', {'user_id': user, 'company': company}, 'name')
    values = dict(employee=employee, native_role=role,
                  action_permissions_json=assignment_json(['calendar.personal.read']))
    name = frappe.db.get_value(doctype, {'user': user, 'company': company}, 'name')
    if name:
        frappe.db.set_value(doctype, name, values)
    else:
        insert_fixture(doctype, name=frappe.generate_hash(), user=user, company=company, **values)
    frappe.clear_cache(user=user)



class TestCalendar(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

    def setUp(self):
        super().setUp()
        # Existing scenarios now provision explicit central grants; role names
        # alone intentionally no longer grant calendar capabilities.
        from asoud_erp.integration_tests.fixtures import _employee
        from asoud_erp.services.action_permissions import assignment_json
        from asoud_erp.services.office_permission_profiles import account_role
        def fixture(doctype, **values):
            doc = frappe.get_doc(dict(doctype=doctype, **values))
            doc.set_user_and_timestamp()
            doc.set_docstatus()
            doc.db_insert()
            return doc
        if not frappe.db.exists('ASOUD Company Setup', self.company):
            fixture('ASOUD Company Setup', name=self.company, company=self.company, office_saved=1)
        else:
            frappe.db.set_value('ASOUD Company Setup', self.company, 'office_saved', 1)
        for user in (MANAGER_USER, HR_MANAGER_USER, EMPLOYEE_USER):
            employee = _employee(user, 'Calendar Fixture')
            role = account_role(user, self.company)
            if not frappe.db.exists('Role', role):
                fixture('Role', name=role, role_name=role, disabled=0)
            if not frappe.db.exists('Has Role', {'parent': user, 'role': role}):
                fixture('Has Role', name=frappe.generate_hash(), parent=user, parenttype='User', parentfield='roles', role=role)
            grants = ['calendar.personal.read', 'calendar.organization.read']
            if user == HR_MANAGER_USER:
                grants += ['calendar.organization.manage', 'calendar.working.read', 'calendar.working.manage']
                if not frappe.db.exists('Custom DocPerm', {'parent': 'Holiday List', 'role': role}):
                    fixture('Custom DocPerm', name=frappe.generate_hash(), parent='Holiday List', parenttype='DocType',
                        parentfield='permissions', role=role, permlevel=0, read=1, write=1, create=1)
                    frappe.clear_cache(doctype='Holiday List')
            assignment = frappe.db.get_value('ASOUD Access Assignment', {'user': user, 'company': self.company}, 'name')
            if assignment:
                frappe.db.set_value('ASOUD Access Assignment', assignment, dict(employee=employee, native_role=role, action_permissions_json=assignment_json(grants)))
            else:
                fixture('ASOUD Access Assignment', name=frappe.generate_hash(), user=user, company=self.company,
                    employee=employee, native_role=role, action_permissions_json=assignment_json(grants))
            frappe.clear_cache(user=user)
        for user in (MANAGER_USER, HR_MANAGER_USER, EMPLOYEE_USER, 'Administrator'):
            frappe.defaults.set_user_default('company', self.company, user=user)

    def test_conflict_lookup_finds_moved_record_and_does_not_expose_another_owner(self):
        from frappe.utils import add_days, nowdate

        frappe.set_user(MANAGER_USER)
        payload = dict(id='5' * 24, mutation_id='6' * 24, kind='Reminder', title='یادآور جابه‌جاشده',
                       date=add_days(nowdate(), 10), time='09:00')
        original = calendar.save_personal(self.company, payload)['data']['item']
        moved = calendar.save_personal(self.company, {**payload, 'date': add_days(nowdate(), 80),
            'version': original['version'], 'mutation_id': '7' * 24})['data']['item']
        self.assertEqual(calendar.get_personal(self.company, payload['id'])['data']['item'], moved)
        frappe.set_user(EMPLOYEE_USER)
        self.assertTrue(calendar.get_personal(self.company, payload['id'])['data']['deleted'])
        with self.assertRaises(frappe.PermissionError):
            calendar.get_personal(self.second, payload['id'])

    def test_overlapping_holiday_requires_current_explicit_confirmation(self):
        from frappe.utils import add_days, nowdate

        frappe.set_user('Administrator')
        value = add_days(nowdate(), 200)
        first = dict(id='8' * 24, title='تعطیلی اول آزمون', date=value, end_date=value)
        revision = calendar.save_holiday(self.company, {**first, 'preview': True})['data']['revision']
        calendar.save_holiday(self.company, {**first, 'revision': revision})
        second = {**first, 'id': '9' * 24, 'title': 'تعطیلی همزمان آزمون'}
        preview = calendar.save_holiday(self.company, {**second, 'preview': True})['data']
        self.assertEqual(len(preview['overlaps']), 1)
        self.assertFalse(frappe.db.exists(calendar.HOLIDAY, second['id']))
        with self.assertRaises(frappe.ValidationError):
            calendar.save_holiday(self.company, second)
        calendar.save_holiday(self.company, {**second, 'revision': preview['revision'], 'confirm_overlap': True})
        self.assertTrue(frappe.db.exists(calendar.HOLIDAY, second['id']))

    def test_advance_and_due_notifications_are_each_sent_once_across_offices(self):
        from datetime import timedelta

        from frappe.utils import now_datetime

        clock = now_datetime().replace(second=0, microsecond=0)
        due = clock + timedelta(minutes=10)
        frappe.set_user(MANAGER_USER)
        payload = dict(id='a1' * 12, mutation_id='b1' * 12, kind='Reminder', title='یادآور آزمون',
                       date=str(due.date()), time=due.strftime('%H:%M'), server_reminder_minutes=15)
        calendar.save_personal(self.company, payload)
        name = frappe.db.get_value(calendar.SCOPE, {'client_id': payload['id'], 'company': self.company,
                                                   'user': MANAGER_USER}, 'name')
        frappe.defaults.set_user_default('company', self.second, user=MANAGER_USER)
        frappe.set_user('Administrator')
        self.assertTrue(calendar._dispatch_reminder(name, clock))
        self.assertFalse(calendar._dispatch_reminder(name, clock))
        self.assertTrue(calendar._dispatch_reminder(name, due))
        self.assertFalse(calendar._dispatch_reminder(name, due))
        event = frappe.db.get_value(calendar.SCOPE, name, 'event')
        self.assertEqual(frappe.db.count('Notification Log', {'document_type': 'Event',
            'document_name': event, 'for_user': MANAGER_USER}), 2)

    def test_working_calendar_preview_is_bound_to_revision_and_native_paths_guard_history(self):
        from frappe.utils import add_days, getdate, nowdate

        frappe.set_user('Administrator')
        first, last = add_days(nowdate(), 120), add_days(nowdate(), 150)
        name = 'Calendar test ' + frappe.generate_hash(length=10)
        doc = frappe.get_doc(dict(doctype='Holiday List', holiday_list_name=name,
                                 from_date=first, to_date=last)).insert()
        frappe.db.set_value('Company', self.company, 'default_holiday_list', doc.name)
        payload = dict(company=self.company, holiday_list=doc.name, date=first,
                       expected_version=str(doc.modified), description='تعطیلی آزمون')
        preview = calendar.save_work_holiday(**payload, preview=1)['data']
        self.assertFalse(frappe.db.exists('Holiday', {'parent': doc.name, 'holiday_date': first}))
        self.assertFalse(preview['was_holiday'])
        self.assertTrue(preview['is_holiday'])
        with self.assertRaises(frappe.TimestampMismatchError):
            calendar.save_work_holiday(**payload)
        calendar.save_work_holiday(**payload, revision=preview['revision'])
        with self.assertRaises(frappe.ValidationError):
            calendar.save_work_holiday(**payload, revision=preview['revision'])
        # A direct native save cannot rewrite the bound list's historical period.
        changed = frappe.get_doc('Holiday List', doc.name)
        changed.from_date = getdate(nowdate())
        with self.assertRaises(frappe.ValidationError):
            changed.save()
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            calendar.save_work_holiday(**payload, preview=1)

    def test_personal_scope_lifecycle_and_company_isolation(self):
        # 1. Manager saves a personal reminder
        frappe.set_user(MANAGER_USER)
        client_id = "a" * 24
        mutation_id = "b" * 24
        calendar.save_personal(
            company=self.company,
            payload={
                "id": client_id,
                "mutation_id": mutation_id,
                "kind": "Reminder",
                "title": "جلسه برنامه‌ریزی فصلی",
                "date": "2026-10-25",
                "time": "10:30",
            },
        )

        # 2. Verify reminder is present in calendar items
        items = calendar.get_calendar(company=self.company, start="2026-10-25", end="2026-10-25")["data"]["items"]
        matched = [it for it in items if it["id"] == client_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["title"], "جلسه برنامه‌ریزی فصلی")
        self.assertEqual(matched[0]["time"], "10:30")
        self.assertFalse(matched[0]["done"])

        # 3. Update reminder to completed
        calendar.save_personal(
            company=self.company,
            payload={
                "id": client_id,
                "mutation_id": "c" * 24,
                "kind": "Reminder",
                "title": "جلسه برنامه‌ریزی فصلی",
                "date": "2026-10-25",
                "time": "10:30",
                "done": True,
                "version": matched[0]["version"],
            },
        )
        updated_items = calendar.get_calendar(company=self.company, start="2026-10-25", end="2026-10-25")["data"]["items"]
        updated_matched = [it for it in updated_items if it["id"] == client_id]
        self.assertTrue(updated_matched[0]["done"])

        # 4. Cross-company access is refused
        with self.assertRaises(frappe.PermissionError):
            calendar.get_calendar(company=self.second, start="2026-10-25", end="2026-10-25")
        with self.assertRaises(frappe.PermissionError):
            calendar.save_personal(
                company=self.second,
                payload={"id": "d" * 24, "mutation_id": "e" * 24, "kind": "Reminder", "title": "تست", "date": "2026-10-25"},
            )

    def test_holiday_management_and_role_permissions(self):
        # 1. HR Manager saves an organization holiday
        frappe.set_user(HR_MANAGER_USER)
        holiday_id = "f" * 24
        payload = {
            "id": holiday_id, "title": "تعطیلی سالگرد تأسیس سازمان",
            "date": "2026-11-01", "end_date": "2026-11-01",
        }
        revision = calendar.save_holiday(self.company, {**payload, 'preview': True})['data']['revision']
        calendar.save_holiday(self.company, {**payload, 'revision': revision})

        # 2. Holiday appears in calendar response
        frappe.set_user(MANAGER_USER)
        data = calendar.get_calendar(company=self.company, start="2026-11-01", end="2026-11-01")["data"]
        holiday_titles = [h["title"] for h in data["items"] if h.get("kind") == "Organization"]
        self.assertIn("تعطیلی سالگرد تأسیس سازمان", holiday_titles)

        # 3. Non-manager employee cannot save holiday
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            calendar.save_holiday(
                company=self.company,
                payload={
                    "id": "1" * 24,
                    "title": "تعطیلی غیرمجاز",
                    "date": "2026-11-02",
                    "end_date": "2026-11-02",
                },
            )

    def test_receipt_survives_a_later_edit_and_native_event_write_is_denied(self):
        frappe.set_user(MANAGER_USER)
        original = dict(id='2' * 24, mutation_id='3' * 24, kind='Reminder', title='یادآور',
                        date='2026-10-25', time='10:00')
        first = calendar.save_personal(self.company, original)['data']['item']
        updated = calendar.save_personal(self.company, {
            **original, 'mutation_id': '4' * 24, 'title': 'یادآور اصلاح‌شده', 'version': first['version'],
        })['data']['item']
        retried = calendar.save_personal(self.company, original)['data']['item']
        self.assertEqual(retried['version'], updated['version'])
        self.assertEqual(retried['title'], 'یادآور اصلاح‌شده')
        name = frappe.db.get_value(calendar.SCOPE, {'client_id': original['id'], 'user': MANAGER_USER,
                                                   'company': self.company}, 'event')
        event = frappe.get_doc('Event', name)
        event.subject = 'تغییر مستقیم'
        with self.assertRaises(frappe.PermissionError):
            event.save(ignore_permissions=True)

    def test_selected_office_is_required_even_for_an_accessible_company(self):
        frappe.set_user(MANAGER_USER)
        frappe.defaults.set_user_default('company', self.second, user=MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            calendar.get_calendar(self.company, '2026-10-25', '2026-10-25')
        from asoud_erp.api.v1.hr_operations import get_management_reports

        with self.assertRaises(frappe.PermissionError):
            get_management_reports(self.company)

    def test_official_preview_is_read_only_and_removal_requires_confirmation(self):
        frappe.set_user('Administrator')
        payload = dict(source_url='https://calendar.ut.ac.ir/', reviewed=True,
                       start='2099-01-01', end='2099-01-03',
                       days=[{'date': '2099-01-01', 'title': 'داده آزمون'}])
        with self.assertRaises(frappe.TimestampMismatchError):
            calendar.import_official(payload)
        first_preview = calendar.import_official({**payload, 'preview': True})['data']
        calendar.import_official({**payload, 'revision': first_preview['revision']})
        revised = {**payload, 'days': [{'date': '2099-01-02', 'title': 'داده آزمون دوم'}]}
        preview = calendar.import_official({**revised, 'preview': True})['data']
        self.assertEqual(preview['removed'], 1)
        self.assertTrue(frappe.db.exists(calendar.HOLIDAY, {'kind': 'Official',
                            'start_date': '2099-01-01', 'active': 1}))
        with self.assertRaises(frappe.ValidationError):
            calendar.import_official(revised)
        calendar.import_official({**revised, 'revision': preview['revision'], 'confirm_removals': True})
        self.assertFalse(frappe.db.exists(calendar.HOLIDAY, {'kind': 'Official',
                             'start_date': '2099-01-01', 'active': 1}))


    def test_partial_source_does_not_claim_other_sources_and_revocation_denies_personal(self):
        frappe.set_user(MANAGER_USER)
        result = calendar.get_calendar(self.company, '2099-01-01', '2099-01-02', source='Reminder')['data']
        self.assertTrue(result['partial'])
        self.assertEqual(set(result['source_status']), {'Reminder'})
        assignment = frappe.db.get_value('ASOUD Access Assignment', {'user': MANAGER_USER, 'company': self.company})
        frappe.db.set_value('ASOUD Access Assignment', assignment, 'action_permissions_json', None)
        result = calendar.get_calendar(self.company, '2099-01-01', '2099-01-02', source='Reminder')['data']
        self.assertEqual(result['source_status']['Reminder'], 'denied')
        self.assertEqual(result['items'], [])

    def test_meeting_uses_native_event_and_exact_retry_does_not_duplicate(self):
        frappe.set_user('Administrator')
        payload = dict(action='create', mutation_id='c5' * 12, title='جلسه بومی آزمون', description='شرح',
            date='2099-04-04', end_date='2099-04-04', time='10:00', end_time='11:00',
            all_day=False, participants=[], repeat_on='', weekdays=[])
        result = calendar.save_meeting(self.company, payload)['data']
        calendar.save_meeting(self.company, payload)
        self.assertEqual(frappe.db.count('Event', {'subject': payload['title'], 'reference_docname': self.company}), 1)
        detail = calendar.get_meeting(self.company, result['id'])['data']
        self.assertIn('cancel', detail['allowed_actions'])
        calendar.save_meeting(self.company, dict(action='cancel', id=result['id'], version=detail['version'], mutation_id='d5' * 12))
        detail = calendar.get_meeting(self.company, result['id'])['data']
        self.assertEqual(detail['status'], 'Cancelled')
        self.assertEqual(detail['allowed_actions'], [])

    def test_empty_official_range_has_audited_full_coverage(self):
        frappe.set_user('Administrator')
        payload = dict(source_url='https://calendar.ut.ac.ir/', reviewed=True, coverage_confirmed=True,
            start='2098-12-01', end='2098-12-03', days=[])
        preview = calendar.import_official({**payload, 'preview': True})['data']
        calendar.import_official({**payload, 'revision': preview['revision'], 'confirm_removals': True})
        data = calendar.get_calendar(self.company, payload['start'], payload['end'], source='Official')['data']
        self.assertEqual(data['official_metadata']['status'], 'complete')
        self.assertEqual(data['official_metadata']['reviewed_days'], 3)
