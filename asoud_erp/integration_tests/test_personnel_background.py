import frappe

from asoud_erp.api.v1 import personnel, personnel_file
from asoud_erp.integration_tests import test_personnel_documents as fixtures


class TestPersonnelBackground(fixtures.PersonnelFixture):
    def read(self, section):
        return personnel_file.get_background(self.person.name, section)["data"]

    def write(self, section, change, revision=None, request_id=None):
        return personnel_file.save_background(self.person.name, section, change,
            revision or self.read(section)["revision"], request_id or frappe.generate_hash(length=24))["data"]

    def test_completed_education_highest_and_native_level_are_canonical(self):
        def add(option, status, **values):
            return self.write("education", {"operation": "create", "values": {
                "school": "دانشگاه نمونه", "qualification_option": option, "study_status": status,
                "year_of_passing": 1399, "passing_year_basis": "Solar Hijri", **values,
            }})

        with self.assertRaises(frappe.ValidationError):
            add("preset:6", "Completed", level="Post Graduate")
        with self.assertRaises(frappe.ValidationError):
            add("preset:6", "Completed", start_year=1400)
        with self.assertRaises(frappe.ValidationError):
            add("preset:6", "Completed", grade="۲۱", grade_scale="20")
        add("preset:10", "Completed")
        add("preset:9", "In Progress")
        best = add("preset:8", "Completed")
        row = best["highest"]
        self.assertEqual((row["qualification"], row["level"]), ("دکتری حرفه‌ای", "Post Graduate"))
        with self.assertRaises(frappe.ValidationError):
            self.write("education", {"operation": "update", "id": row["id"], "values": {"level": "Graduate"}})
        edited = self.write("education", {"operation": "update", "id": row["id"], "values": {"major": "پزشکی"}})
        self.assertEqual(edited["highest"]["id"], row["id"])
        self.assertEqual(edited["highest"]["major"], "پزشکی")

    def test_native_rows_can_be_created_edited_replayed_and_removed_individually(self):
        initial = self.read("education")
        request = frappe.generate_hash(length=24)
        change = {"operation": "create", "values": {"school": "دانشگاه نمونه", "year_of_passing": "۱۴۰۱"}}
        opened = self.write("education", change, initial["revision"], request)
        replay = self.write("education", change, initial["revision"], request)
        row = opened["rows"][-1]
        self.assertEqual(opened["rows"], replay["rows"])
        self.assertEqual(row["year_of_passing"], 1401)
        updated = self.write("education", {"operation": "update", "id": row["id"],
            "values": {"major": "مدیریت"}}, opened["revision"])
        self.assertEqual(updated["rows"][-1]["id"], row["id"])
        with self.assertRaises(frappe.TimestampMismatchError):
            self.write("education", {"operation": "delete", "id": row["id"]}, opened["revision"])
        removed = self.write("education", {"operation": "delete", "id": row["id"]}, updated["revision"])
        self.assertEqual(removed["rows"], initial["rows"])

    def test_previous_salary_unexposed_and_unchanged_on_partial_edit(self):
        employee = frappe.get_doc("Employee", self.employee.name)
        first = employee.append("external_work_history", {"company_name": "شرکت ۱", "salary": 4500})
        second = employee.append("external_work_history", {"company_name": "شرکت ۲", "contact": "021000"})
        employee.save()
        edited = self.write("previous_work", {"operation": "update", "id": first.name,
            "values": {"designation": "کارشناس"}})
        self.assertEqual([row["id"] for row in edited["rows"]], [first.name, second.name])
        self.assertNotIn("salary", edited["rows"][0])
        self.assertEqual(frappe.db.get_value("Employee External Work History", first.name, "salary"), 4500)
        self.assertEqual(edited["rows"][1]["contact"], "021000")

    def test_owner_can_read_while_foreign_office_cannot_access_and_writes_are_scoped(self):
        foreign = self.foreign_hr()
        own_data = self.read("previous_work")
        frappe.set_user(self.user)
        self.assertFalse(self.read("previous_work")["can_edit"])
        with self.assertRaises(frappe.PermissionError):
            self.write("previous_work", {"operation": "create", "values": {"company": "نمونه"}}, own_data["revision"])
        frappe.set_user(foreign)
        with self.assertRaises(frappe.PermissionError):
            self.read("previous_work")

    def test_native_family_and_employment_dates_update_without_replacing_education(self):
        employee = frappe.get_doc("Employee", self.employee.name)
        row = employee.append("education", {"school_univ": "دانشگاه"})
        employee.save()
        result = personnel.update_personnel(self.person.name, {"family_background": "توضیح ثبت‌شده",
            "scheduled_confirmation_date": "2020-03-01", "relieving_date": "2021-01-01"},
            self.read("education")["revision"], frappe.generate_hash(length=24))["data"]
        self.assertEqual(result["profile"]["family_background"], "توضیح ثبت‌شده")
        self.assertEqual(result["profile"]["scheduled_confirmation_date"], "2020-03-01")
        self.assertEqual(result["profile"]["relieving_date"], "2021-01-01")
        self.assertIn(row.name, [item["id"] for item in self.read("education")["rows"]])
