"""Calendar personal scope and organization holiday integration tests."""

import frappe

from asoud_erp.api.v1 import calendar
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase
from asoud_erp.integration_tests.tenancy import HR_MANAGER_USER, MANAGER_USER, setup_tenancy


class TestCalendar(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

    def setUp(self):
        super().setUp()
        for user in (MANAGER_USER, HR_MANAGER_USER, EMPLOYEE_USER, 'Administrator'):
            frappe.defaults.set_user_default('company', self.company, user=user)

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
        calendar.save_holiday(
            company=self.company,
            payload={
                "id": holiday_id,
                "title": "تعطیلی سالگرد تأسیس سازمان",
                "date": "2026-11-01",
                "end_date": "2026-11-01",
            },
        )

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
        calendar.import_official(payload)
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
