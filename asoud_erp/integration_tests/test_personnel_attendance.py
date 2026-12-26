from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import personnel_file
from asoud_erp.integration_tests.fixtures import APITestCase


class TestPersonnelAttendance(APITestCase):
    def setUp(self):
        super().setUp()
        self.employee = frappe.get_doc({
            "doctype": "Employee", "first_name": "Synthetic Attendance", "gender": "Male",
            "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01", "company": self.company,
        }).insert()

    def record(self, day, **values):
        return personnel_file.create_manual_checkins(
            self.employee.name, {"date": day, "reason": "forgotten", **values}, str(uuid4()),
        )["data"]

    def test_multiple_and_overnight_checkins_keep_native_audit(self):
        day = add_days(nowdate(), -7)
        overnight = add_days(day, 1)
        next_day = add_days(day, 2)
        request = str(uuid4())
        values = {"date": day, "direction": "both", "in_time": "08:00", "out_time": "11:30",
                  "reason": "device", "notes": "Synthetic clock fault"}
        first = personnel_file.create_manual_checkins(self.employee.name, values, request)["data"]
        replay = personnel_file.create_manual_checkins(self.employee.name, values, request)["data"]
        self.assertEqual(first, {"saved": True, "replayed": False})
        self.assertEqual(replay, {"saved": True, "replayed": True})
        self.record(day, direction="in", in_time="13:00")
        self.record(day, direction="out", out_time="15:30")
        self.record(overnight, direction="both", in_time="22:00", out_time="06:00", next_day=True)
        result = personnel_file.get_attendance(self.employee.name, day, next_day)["data"]
        days = {row["date"]: row["checkins"] for row in result["rows"]}
        self.assertEqual([row["log_type"] for row in days[day]], ["IN", "OUT", "IN", "OUT"])
        self.assertEqual([row["log_type"] for row in days[overnight]], ["IN"])
        self.assertEqual([row["log_type"] for row in days[next_day]], ["OUT"])
        self.assertEqual(days[day][0]["source"], "ثبت دستی")
        self.assertEqual(days[day][0]["notes"], values["notes"])
        self.assertEqual(days[day][0]["actor"], "Administrator")

    def test_existing_attendance_and_duplicate_checkins_are_preserved(self):
        day = add_days(nowdate(), -6)
        self.record(day, direction="in", in_time="08:00")
        with self.assertRaises(frappe.ValidationError):
            self.record(day, direction="out", out_time="08:00")
        native = frappe.get_doc({
            "doctype": "Attendance", "employee": self.employee.name, "company": self.company,
            "attendance_date": add_days(day, 1), "status": "Absent",
        }).insert()
        native.submit()
        with self.assertRaises(frappe.ValidationError):
            self.record(str(native.attendance_date), direction="in", in_time="08:00")
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee.name}), 1)
        self.assertEqual(frappe.db.get_value("Attendance", native.name, "status"), "Absent")
