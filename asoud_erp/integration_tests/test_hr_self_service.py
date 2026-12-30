from datetime import datetime, timedelta, timezone
from uuid import uuid4

import frappe
from frappe.utils import add_days, get_first_day, getdate, nowdate

from asoud_erp.api.v1 import hr_self_service as hr
from asoud_erp.api.v1.sync import execute_mutation
from asoud_erp.integration_tests.fixtures import (
    ACCOUNTANT_USER,
    APPROVER_USER,
    EMPLOYEE_USER,
    EXPENSE_TYPE,
    LEAVE_TYPE,
    APITestCase,
)
from asoud_erp.integration_tests.tenancy import SECOND_COMPANY, setup_tenancy


def next_weekday(days: int) -> str:
    date = add_days(nowdate(), days)
    while frappe.utils.getdate(date).weekday() >= 5:
        date = add_days(date, 1)
    return str(date)


class TestHRSelfService(APITestCase):
    def setUp(self):
        super().setUp()
        frappe.set_user(EMPLOYEE_USER)

    def test_leave_balance_apply_and_approve(self):
        summary = hr.get_my_leave_summary()["data"]
        balance = next(row for row in summary["balances"] if row["leave_type"] == LEAVE_TYPE)
        self.assertEqual(balance["total_leaves"], 10)
        self.assertEqual(summary["leave_approver"], APPROVER_USER)
        day = next_weekday(3)
        self.assertEqual(hr.get_leave_days(LEAVE_TYPE, day, day)["data"]["days"], 1)
        leave = hr.create_leave_application(LEAVE_TYPE, day, day, reason="کار شخصی")["data"]
        self.assertEqual((leave["status"], leave["leave_approver"]), ("Open", APPROVER_USER))
        mine = hr.list_my_leave_applications()["data"]
        self.assertIn(leave["name"], [row.name for row in mine])
        frappe.set_user(APPROVER_USER)
        self.assertIn(leave["name"], [row.name for row in hr.list_leave_approvals()["data"]])
        approved = hr.approve_leave_application(leave["name"])["data"]
        self.assertEqual((approved["status"], approved["docstatus"]), ("Approved", 1))

    def test_employee_cannot_approve_own_leave(self):
        day = next_weekday(10)
        leave = hr.create_leave_application(LEAVE_TYPE, day, day)["data"]
        with self.assertRaises(frappe.PermissionError):
            hr.approve_leave_application(leave["name"])
        self.assertEqual(hr.cancel_leave_application(leave["name"])["data"]["status"], "Cancelled")

    def test_checkin(self):
        entry = hr.create_checkin("IN", latitude=35.7, longitude=51.4)["data"]
        self.assertEqual(entry["log_type"], "IN")
        self.assertEqual(hr.list_my_checkins()["data"][0].name, entry["name"])
        with self.assertRaises(frappe.ValidationError):
            hr.create_checkin("LUNCH")

    def test_out_of_order_offline_checkins_review_and_replay_original_instant(self):
        employee = self.records["employee"]
        moment = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)
        requests = [
            {"log_type": kind, "occurred_at": (moment + timedelta(minutes=offset)).isoformat(),
             "request_id": str(uuid4()), "company": self.company, "employee_id": employee,
             "offline_replay": True}
            for kind, offset in (("OUT", 3), ("IN", 0))
        ]
        native_before = frappe.db.count("Employee Checkin", {"employee": employee})
        submitted = [hr.create_checkin(**payload)["data"] for payload in requests]
        self.assertEqual([row["status"] for row in submitted], ["pending_review", "pending_review"])
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": employee}), native_before)
        self.assertEqual(hr.list_my_checkin_reviews()["data"][0]["review_id"], submitted[-1]["review_id"])
        self.assertEqual(hr.create_checkin(**requests[0])["data"]["review_id"], submitted[0]["review_id"])
        with self.assertRaises(frappe.ValidationError):
            hr.create_checkin(**(requests[0] | {"log_type": "IN"}))
        bad = execute_mutation(str(uuid4()), "asoud_erp.api.v1.hr_self_service.create_checkin", {"log_type": "IN"})
        self.assertEqual(bad["error"]["code"], "CHECKIN_REVIEW_REQUIRED")
        with self.assertRaises(frappe.PermissionError):
            hr.review_checkin(self.company, submitted[0]["review_id"], "approve", "بازبینی دستگاه")
        frappe.set_user("Administrator")
        self.assertIn(submitted[0]["review_id"], [row["name"] for row in hr.list_checkin_reviews(self.company)["data"]])
        approved = [hr.review_checkin(self.company, row["review_id"], "approve", "بازبینی دستگاه")["data"]
                    for row in submitted]
        self.assertEqual([row["status"] for row in approved], ["approved", "approved"])
        self.assertGreater(approved[0]["time"], approved[1]["time"])
        self.assertEqual([row["occurred_at"] for row in approved], [row["occurred_at"] for row in submitted])
        self.assertEqual([row["received_at"] for row in approved], [row["received_at"] for row in submitted])
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(hr.create_checkin(**requests[0])["data"]["name"], approved[0]["name"])
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": employee}), native_before + 2)

    def test_suspicious_offline_checkin_cannot_be_approved(self):
        employee = self.records["employee"]
        payload = {"log_type": "IN", "company": self.company, "employee_id": employee,
                   "request_id": str(uuid4()), "offline_replay": True}
        with self.assertRaises(frappe.ValidationError):
            hr.create_checkin(**payload)
        payload["occurred_at"] = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        pending = hr.create_checkin(**payload)["data"]
        self.assertIn("future_device_time", pending["review_flags"])
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            hr.review_checkin(self.company, pending["review_id"], "approve", "بررسی دستگاه")
        rejected = hr.review_checkin(self.company, pending["review_id"], "reject", "ساعت دستگاه نادرست است")["data"]
        self.assertEqual(rejected["status"], "rejected")
        self.assertIsNone(rejected["name"])
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(hr.create_checkin(**payload)["data"]["status"], "rejected")

    def test_mission_advance_and_expense(self):
        mission = hr.create_travel_request(
            "Domestic", "ASOUD Mission",
            [{"travel_from": "تهران", "travel_to": "مشهد", "departure_date": str(add_days(nowdate(), 5))}],
            description="بازدید شعبه")["data"]
        self.assertEqual(mission["travel_type"], "Domestic")
        advance = hr.create_employee_advance(5_000_000, "مساعده")["data"]
        self.assertEqual(advance["advance_amount"], 5_000_000)
        self.assertEqual(len(hr.list_my_employee_advances()["data"]), 1)
        claim = hr.create_expense_claim([{"expense_type": EXPENSE_TYPE, "amount": 120_000,
                                          "expense_date": str(get_first_day(nowdate()))}])["data"]
        self.assertEqual((claim["total_claimed_amount"], claim["docstatus"]), (120_000, 0))
        self.assertEqual(frappe.db.get_value("Expense Claim", claim["name"], "expense_approver"), APPROVER_USER)

    def test_user_without_employee_is_refused(self):
        frappe.set_user("Administrator")
        frappe.db.set_value("Employee", {"user_id": ACCOUNTANT_USER}, "status", "Left")
        frappe.set_user(ACCOUNTANT_USER)
        with self.assertRaises(frappe.PermissionError):
            hr.get_my_leave_summary()

    def test_self_service_refuses_another_selected_company(self):
        frappe.set_user("Administrator")
        setup_tenancy()
        # Native User Permissions must allow both companies; office selection is
        # the boundary under test, not a denial of the Employee's own company.
        for company in (self.company, SECOND_COMPANY):
            frappe.get_doc({"doctype": "User Permission", "user": EMPLOYEE_USER, "allow": "Company",
                            "for_value": company, "apply_to_all_doctypes": 1}).insert()
        frappe.defaults.set_user_default("company", SECOND_COMPANY, user=EMPLOYEE_USER)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            hr.list_my_checkins()
        frappe.defaults.set_user_default("company", self.company, user=EMPLOYEE_USER)
        self.assertIn("data", hr.list_my_checkins())

    def test_attendance_holidays_and_salary_slips(self):
        me = self.records["employee"]
        day = next_weekday(-30)
        frappe.set_user("Administrator")
        frappe.get_doc({"doctype": "Attendance", "employee": me, "attendance_date": day, "status": "Present",
                        "company": self.company}).submit()
        holiday_date = getdate(next_weekday(20))
        holidays = frappe.get_doc({
            "doctype": "Holiday List", "holiday_list_name": "HR self-service " + frappe.generate_hash(length=8),
            "from_date": nowdate(), "to_date": holiday_date,
            "holidays": [{"holiday_date": holiday_date, "description": "تعطیل آزمایشی"}],
        }).insert()
        frappe.db.set_value("Employee", me, "holiday_list", holidays.name)
        frappe.set_user(EMPLOYEE_USER)
        rows = hr.list_my_attendance(add_days(day, -1), add_days(day, 1))["data"]
        self.assertEqual([(str(row.attendance_date), row.status) for row in rows], [(day, "Present")])
        found = hr.get_my_holidays(nowdate(), add_days(nowdate(), 40))["data"]
        self.assertIn("تعطیل آزمایشی", [row.description for row in found["holidays"]])
        # Payslips come from test_payroll (HRMS commits them); only the caller's own are listed.
        for slip in hr.list_my_salary_slips()["data"]:
            self.assertEqual(frappe.db.get_value("Salary Slip", slip.name, "employee"), me)
        with self.assertRaises(frappe.ValidationError):
            hr.list_my_attendance(nowdate(), add_days(nowdate(), 200))
