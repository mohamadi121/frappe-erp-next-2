import base64
import json
from io import BytesIO
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from pypdf import PdfWriter

from asoud_erp.api.v1 import personnel, personnel_file, sync
from asoud_erp.services.personnel_migration import migrate_legacy_records


class TestASOUDPersonnelNative(FrappeTestCase):
    def setUp(self):
        self.addCleanup(self.rollback_test)
        frappe.set_user("Administrator")
        if not frappe.db.exists("Gender", "Male"):
            frappe.get_doc({"doctype": "Gender", "gender": "Male"}).insert()
        if not frappe.db.exists("Warehouse Type", "Transit"):
            frappe.get_doc({"doctype": "Warehouse Type", "name": "Transit"}).insert()
        self.company = "ASOUD Native HR Test"
        if not frappe.db.exists("Company", self.company):
            frappe.get_doc({"doctype": "Company", "company_name": self.company,
                "abbr": "ANHT", "default_currency": "USD", "country": "United States",
                "chart_of_accounts": "Standard"}).insert()
        self.employee = frappe.get_doc({"doctype": "Employee", "first_name": "Native HR",
            "company": self.company, "gender": "Male", "date_of_birth": "1990-01-01",
            "date_of_joining": "2020-01-01", "status": "Active"}).insert()
        self.person = frappe.get_doc({"doctype": "ASOUD Party Profile", "party_type": "Individual",
            "display_name": "Old cached name", "company": self.company, "roles_text": '["Employee"]',
            "employee": self.employee.name}).insert()

    def rollback_test(self):
        frappe.db.rollback()
        frappe.db.value_cache = {}
        frappe.clear_cache()

    def add(self, payload, request="native-test-request"):
        return personnel.add_record(self.person.name, payload, request)["data"]["id"]

    def attendance(self):
        return {"kind": "attendance", "title": "Work day", "date": "2026-01-02",
                "start": "08:00", "end": "16:00"}

    def test_portrait_removal_keeps_private_file_history_and_rechecks_permissions(self):
        png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgAB"
               "SK+kcQAAAABJRU5ErkJggg==")
        record = self.add({"kind": "photo", "title": "Portrait", "date": "2026-01-02",
                           "filename": "portrait.png", "file": png}, "portrait-image-001")
        file = frappe.db.get_value("ASOUD Personnel Record", record, "native_name")
        expected = f"native:File:{file}"
        self.assertEqual(personnel.photo_record(self.person.name), expected)
        with self.assertRaises(frappe.ValidationError):
            personnel.remove_personnel_portrait(self.person.name, "stale", "portrait-clear-stale")
        account = frappe.get_doc({"doctype": "User", "email": "portrait-employee@example.invalid",
            "first_name": "Portrait", "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert()
        self.employee.reload()
        self.employee.user_id = account.name
        self.employee.save()
        frappe.set_user(account.name)
        try:
            with self.assertRaises(frappe.PermissionError):
                personnel.remove_personnel_portrait(self.person.name, expected, "portrait-clear-denied")
        finally:
            frappe.set_user("Administrator")
        for _ in range(2):
            result = personnel.remove_personnel_portrait(self.person.name, expected, "portrait-clear-valid")
            self.assertTrue(result["data"]["removed"])
        self.assertFalse(frappe.db.get_value("Employee", self.employee.name, "image"))
        self.assertIsNone(personnel.photo_record(self.person.name))
        self.assertTrue(frappe.db.exists("File", {"name": file, "is_private": 1}))
        self.assertTrue(frappe.db.exists("ASOUD Personnel Record", record))
        self.assertEqual(base64.b64decode(personnel.get_record(record)["data"]["file"]), base64.b64decode(png))
        self.assertEqual(frappe.db.count("ASOUD Personnel Operation", {"request_id": "portrait-clear-valid"}), 1)

    def test_update_personnel_normalises_persian_digits(self):
        from asoud_erp.services.personnel_employee import profile_revision

        revision = profile_revision(self.person)
        personnel.update_personnel(
            self.person.name,
            {"mobile": "۰۹۱۲۳۴۵۶۷۸۹", "phone": "۰۲۱۸۸۸۸۸۸۸۸", "postal_code": "۹۸۷۷۶۶۶۶۶۶"},
            revision,
            "digits-profile-request",
        )
        self.person.reload()
        self.assertEqual(
            (self.person.mobile, self.person.phone, self.person.postal_code),
            ("09123456789", "02188888888", "9877666666"),
        )
        self.assertEqual(
            frappe.db.get_value("Employee", self.employee.name, "cell_number"), "09123456789"
        )

    def test_attendance_uses_checkins_and_retries_once(self):
        payload = self.attendance()
        name = self.add(payload)
        self.assertEqual(self.add(payload), name)
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee.name}), 2)
        link = frappe.get_doc("ASOUD Personnel Record", name)
        self.assertEqual(link.payload, "{}")
        self.assertEqual(link.native_doctype, "Employee Checkin")
        value = personnel.get_record(name)["data"]
        self.assertEqual(value["start"], "08:00")
        edited = personnel.update_record(self.person.name, name, {**payload, "end": "17:00"},
                                        value["_revision"], "native-edit-request")["data"]
        self.assertEqual(edited["end"], "17:00")
        personnel.update_record(self.person.name, name, {**payload, "end": "17:00"},
                                value["_revision"], "native-edit-request")
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee.name}), 2)
        self.assertEqual(frappe.db.count("ASOUD Personnel Operation", {"party": self.person.name}), 1)

    def test_external_checkin_edit_invalidates_mobile_revision(self):
        payload = self.attendance()
        name = self.add(payload)
        value = personnel.get_record(name)["data"]
        link = frappe.get_doc("ASOUD Personnel Record", name)
        checkin = frappe.get_doc("Employee Checkin", link.native_secondary)
        checkin.time = "2026-01-02 18:00:00"
        checkin.save()
        with self.assertRaises(frappe.TimestampMismatchError):
            personnel.update_record(self.person.name, name, {**payload, "end": "17:00"},
                                    value["_revision"], "native-stale-request")
        self.assertEqual(personnel.get_record(name)["data"]["end"], "18:00")

    def test_processed_checkins_are_not_editable(self):
        name = self.add(self.attendance())
        link = frappe.get_doc("ASOUD Personnel Record", name)
        attendance = frappe.get_doc({"doctype": "Attendance", "employee": self.employee.name,
            "company": self.company, "attendance_date": "2026-01-02", "status": "Present"}).insert()
        attendance.submit()
        frappe.db.set_value("Employee Checkin", link.native_name, "attendance", attendance.name)
        self.assertFalse(personnel.get_record(name)["data"]["_can_edit"])

    def test_employee_is_authoritative_and_external_edits_conflict(self):
        before = personnel.get_personnel(self.person.name)["data"]
        self.assertEqual(before["profile"]["display_name"], "Native HR")
        self.employee.cell_number = "09121234567"
        self.employee.save()
        after = personnel.get_personnel(self.person.name)["data"]
        self.assertEqual(after["profile"]["mobile"], "09121234567")
        self.assertNotEqual(after["revision"], before["revision"])
        with self.assertRaises(frappe.TimestampMismatchError):
            personnel.update_personnel(self.person.name, {"mobile": "09121111111"},
                                       before["revision"], "profile-stale-request")

    def test_insurance_uses_native_fields_revision_idempotency_and_online_scope(self):
        provider_id = personnel_file.save_personnel_catalog(
            self.company, "insurance_provider", f"ARCH03 {frappe.generate_hash(length=8)}",
        )["data"]["id"]
        initial = personnel_file.get_insurance(self.person.name)["data"]
        values = {"provider_id": provider_id, "insurance_number": "۰۰۰۷۹"}
        saved = personnel_file.save_insurance(self.person.name, values,
                                               initial["revision"], "phase-three-insurance")
        self.assertEqual(saved["data"]["insurance_number"], "00079")
        self.assertEqual(saved["data"]["provider_id"], provider_id)
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "health_insurance_no"), "00079")
        self.assertEqual(personnel_file.save_insurance(self.person.name, values,
                         initial["revision"], "phase-three-insurance"), saved)
        self.assertFalse(sync.execute_mutation("insurance-queue-key",
            "asoud_erp.api.v1.personnel_file.save_insurance", values)["ok"])
        self.employee.reload()
        self.employee.health_insurance_no = "00089"
        self.employee.save()
        with self.assertRaises(frappe.TimestampMismatchError):
            personnel_file.save_insurance(self.person.name, {"insurance_number": None},
                                          saved["data"]["revision"], "phase-three-conflict")
        user = frappe.get_doc({"doctype": "User", "email": "phase-three-insurance@example.invalid",
            "first_name": "Insurance", "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert()
        self.employee.user_id = user.name
        self.employee.save()
        frappe.set_user(user.name)
        try:
            own = personnel_file.get_insurance(self.person.name)["data"]
            self.assertEqual(own["insurance_number"], "00089")
            self.assertFalse(own["can_edit"])
            self.assertEqual(own["providers"], [])
            with self.assertRaises(frappe.PermissionError):
                personnel_file.save_insurance(self.person.name, {"insurance_number": None},
                                              own["revision"], "phase-three-denied")
        finally:
            frappe.set_user("Administrator")

    def test_directory_pages_native_and_incomplete_rows_and_filters_before_paging(self):
        from asoud_erp.api.v1 import personnel_file

        native = frappe.get_doc({"doctype": "Employee", "first_name": "Native directory search",
            "employee_number": "778934", "company": self.company, "gender": "Male",
            "date_of_birth": "1992-01-01", "date_of_joining": "2023-01-01", "status": "Active"}).insert()
        legacy = frappe.get_doc({"doctype": "ASOUD Party Profile", "party_type": "Individual",
            "display_name": "Incomplete directory search", "company": self.company,
            "roles_text": '["Employee"]'}).insert()
        ids = []
        cursor = None
        while True:
            page = personnel.list_personnel(self.company, limit_page_length=1, after=cursor)["data"]
            ids.extend(row["id"] for row in page["rows"])
            cursor = page["next_cursor"]
            if not cursor:
                break
            self.assertLess(len(ids), 10)
        self.assertIn(self.person.name, ids)
        self.assertIn(native.name, ids)
        self.assertEqual(ids[-1], legacy.name)
        self.assertEqual(len(ids), len(set(ids)))
        page = personnel.list_personnel(self.company, limit_page_length=1, search="۷۷۸۹۳۴",
                                       status="Active")["data"]
        row, = page["rows"]
        self.assertEqual(row["employee_id"], native.name)
        self.assertEqual(row["personnel_number"], "778934")
        self.assertEqual(row["record_state"], "employee")
        self.assertIsNone(row["profile_id"])
        self.assertIsNone(row["user_id"])
        self.assertIsNone(page["next_cursor"])
        file = personnel_file.get_personnel_file(native.name)["data"]
        self.assertEqual(file["employee_id"], native.name)
        self.assertEqual(file["organization"]["employee_number"], "778934")
        self.assertIsNone(file["profile_id"])
        self.assertEqual(personnel.get_personnel(legacy.name)["data"]["record_state"], "legacy_incomplete")
        results = personnel.update_personnel(native.name, {"mobile": "09121114567"},
                                             file["revision"], "native-standard-write")
        self.assertEqual(results["data"]["profile"]["mobile"], "09121114567")
        self.assertEqual(frappe.db.get_value("Employee", native.name, "employee_number"), "778934")

    def test_omission_and_clear_do_not_restore_old_profile_contact(self):
        self.employee.cell_number = "09121234567"
        self.employee.personal_email = "phase-two-native@example.invalid"
        self.employee.save()
        frappe.db.set_value("ASOUD Party Profile", self.person.name, {"mobile": "09129876543"})
        opened = personnel.get_personnel(self.person.name)["data"]
        updated = personnel.update_personnel(self.person.name, {"father_name": "Personal extension"},
                                              opened["revision"], "keep-native-contact")["data"]
        self.assertEqual(updated["profile"]["mobile"], "09121234567")
        self.assertEqual(updated["profile"]["email"], "phase-two-native@example.invalid")
        cleared = personnel.update_personnel(self.person.name, {"mobile": None, "email": ""},
                                              updated["revision"], "clear-native-contact")["data"]
        self.assertEqual(cleared["profile"]["mobile"], "")
        self.assertEqual(cleared["profile"]["email"], "")
        self.assertFalse(frappe.db.get_value("Employee", self.employee.name, "cell_number"))
        self.assertFalse(frappe.db.get_value("ASOUD Party Profile", self.person.name, "mobile"))

    def test_secondary_employment_does_not_read_primary_records(self):
        from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

        primary_record = self.add(self.attendance(), "primary-only-attendance")
        secondary = frappe.get_doc({"doctype": "Employee", "first_name": "Secondary employment",
            "company": self.company, "gender": "Male", "date_of_birth": "1990-01-01",
            "date_of_joining": "2024-01-01", "status": "Active"}).insert()
        frappe.db.set_value("Employee", secondary.name, EMPLOYEE_PROFILE_LINK, self.person.name)
        native_checkin = frappe.get_doc({"doctype": "Employee Checkin", "employee": secondary.name,
            "time": "2026-01-03 08:00", "log_type": "IN"}).insert()
        values = personnel.get_personnel(secondary.name)["data"]
        self.assertEqual(values["profile_id"], self.person.name)
        self.assertEqual(values["profile"]["id"], secondary.name)
        self.assertIn(f"native:Employee Checkin:{native_checkin.name}",
                      {row["name"] for row in values["records"]})
        self.assertNotIn(primary_record, {row["name"] for row in values["records"]})
        self.assertIn("mobile", values["editable_fields"])
        self.assertNotIn("national_id", values["editable_fields"])
        self.assertFalse(values["can_add_portrait"])
        self.assertTrue(personnel.get_personnel(self.person.name)["data"]["can_add_portrait"])

    def test_private_file_owns_bytes_and_standard_records_are_listed(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buffer = BytesIO()
        writer.write(buffer)
        raw = buffer.getvalue()
        name = self.add({"kind": "document", "title": "Contract", "date": "2026-01-02",
                         "filename": "contract.pdf", "file": base64.b64encode(raw).decode()})
        link = frappe.get_doc("ASOUD Personnel Record", name)
        file = frappe.get_doc("File", link.native_name)
        self.assertEqual(file.attached_to_name, self.employee.name)
        self.assertTrue(file.is_private)
        self.assertEqual(file.get_content(), raw)
        self.assertEqual(link.payload, "{}")
        self.assertEqual(base64.b64decode(personnel.get_record(name)["data"]["file"]), raw)
        checkin = frappe.get_doc({"doctype": "Employee Checkin", "employee": self.employee.name,
                                  "time": "2026-01-03 08:00", "log_type": "IN"}).insert()
        ids = [r["name"] for r in personnel.get_personnel(self.person.name)["data"]["records"]]
        self.assertIn(f"native:Employee Checkin:{checkin.name}", ids)

    def test_profile_write_updates_employee_and_retry_has_one_receipt(self):
        revision = personnel.get_personnel(self.person.name)["data"]["revision"]
        values = {"display_name": "Updated full name", "mobile": "09121234567"}
        result = personnel.update_personnel(self.person.name, values, revision, "profile-write-request")
        self.employee.reload()
        self.assertEqual(self.employee.employee_name, "Updated full name")
        self.assertEqual(result["data"]["profile"]["mobile"], self.employee.cell_number)
        personnel.update_personnel(self.person.name, values, revision, "profile-write-request")
        self.assertEqual(frappe.db.count("ASOUD Personnel Operation", {"party": self.person.name}), 1)
        self.assertFalse(frappe.db.count("ASOUD Personnel Record", {"party": self.person.name}))

    def test_tampered_link_cannot_read_another_employee_record(self):
        name = self.add(self.attendance())
        other = frappe.get_doc({"doctype": "Employee", "first_name": "Other employee",
            "company": self.company, "gender": "Male", "date_of_birth": "1991-01-01",
            "date_of_joining": "2020-01-01", "status": "Active"}).insert()
        checkin = frappe.get_doc({"doctype": "Employee Checkin", "employee": other.name,
                                  "time": "2026-01-02 08:00", "log_type": "IN"}).insert()
        frappe.db.set_value("ASOUD Personnel Record", name, "native_name", checkin.name)
        with self.assertRaises(frappe.PermissionError):
            personnel.get_record(name)

    def make_cycle(self):
        if not frappe.db.exists("KRA", "Overall performance"):
            frappe.get_doc({"doctype": "KRA", "title": "Overall performance"}).insert()
        template = frappe.get_doc({"doctype": "Appraisal Template", "template_title": frappe.generate_hash(),
            "goals": [{"key_result_area": "Overall performance", "per_weightage": 100}]}).insert()
        cycle = frappe.get_doc({"doctype": "Appraisal Cycle", "cycle_name": frappe.generate_hash(),
            "company": self.company, "start_date": "2026-01-01", "end_date": "2026-12-31",
            "kra_evaluation_method": "Manual Rating", "status": "In Progress",
            "appraisees": [{"employee": self.employee.name, "appraisal_template": template.name}]}).insert()
        return cycle

    def test_appraisal_uses_assigned_cycle_and_native_score_calculation(self):
        cycle = self.make_cycle()
        options = personnel.get_record_options(self.person.name)["data"]["appraisal_cycles"]
        self.assertIn(cycle.name, [row["name"] for row in options])
        name = self.add({"kind": "evaluation", "title": "Review", "date": "2026-06-01",
                         "score": 80, "appraisal_cycle": cycle.name})
        link = frappe.get_doc("ASOUD Personnel Record", name)
        appraisal = frappe.get_doc("Appraisal", link.native_name)
        self.assertEqual(appraisal.employee, self.employee.name)
        self.assertEqual(appraisal.docstatus, 0)
        self.assertEqual(appraisal.total_score, 4)
        self.assertNotEqual(appraisal.final_score, 80)
        self.assertEqual(personnel.get_record(name)["data"]["score"], 80)

    def test_legacy_migration_preserves_original_and_is_resumable(self):
        payload = json.dumps(self.attendance())
        legacy = frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": self.company,
            "party": self.person.name, "kind": "attendance", "title": "Old day",
            "record_date": "2026-01-02", "payload": payload, "request_id": "old-attendance-request"}).insert()
        dry = migrate_legacy_records(self.company)
        self.assertEqual(dry["records"][0]["status"], "ready_for_validation")
        self.assertFalse(frappe.db.count("Employee Checkin", {"employee": self.employee.name}))
        with patch.object(frappe.db, "commit"):
            result = migrate_legacy_records(self.company, dry_run=False)
            again = migrate_legacy_records(self.company, dry_run=False)
        self.assertEqual(result["records"][0]["status"], "migrated")
        self.assertEqual(again["records"][0]["status"], "already_linked")
        self.assertEqual(frappe.db.count("Employee Checkin", {"employee": self.employee.name}), 2)
        legacy.reload()
        self.assertEqual(legacy.payload, payload)
        self.assertEqual(self.add(self.attendance(), "old-attendance-request"), legacy.name)
