from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import employment_contracts, organization, personnel, personnel_file
from asoud_erp.asoud_erp.doctype.asoud_personnel_record import test_asoud_personnel_record as fixtures
from asoud_erp.services import personnel_native


class TestPersonnelFileSections(FrappeTestCase):
    rollback_test = fixtures.TestASOUDPersonnelNative.rollback_test

    def setUp(self):
        fixtures.TestASOUDPersonnelNative.setUp(self)
        suffix = frappe.generate_hash(length=8)
        self.user = f"sections.{suffix}@example.com"
        frappe.get_doc({"doctype": "User", "email": self.user, "first_name": "Sections",
                        "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert()
        self.units = [frappe.get_doc({"doctype": "Department", "department_name": f"{title} {suffix}",
                                      "company": self.company}).insert().name for title in ("فروش", "مالی")]
        self.manager = frappe.get_doc({"doctype": "Employee", "first_name": "مدیر", "company": self.company,
                                       "gender": "Male", "date_of_birth": "1985-01-01",
                                       "date_of_joining": "2018-01-01"}).insert()
        self.employee.reload()
        self.employee.update({"user_id": self.user, "department": self.units[0], "create_user_permission": 0})
        self.employee.save()

    def file(self):
        return personnel_file.get_personnel_file(self.person.name)["data"]

    def change(self, **values):
        self.employee.reload()
        self.employee.update(values)
        # Frappe skips change records in tests unless asked.
        self.employee.save(ignore_version=False)

    def test_overview_cards_say_why_there_is_no_value(self):
        data = self.file()
        cards = data["cards"]
        self.assertEqual(set(cards), {"tenure", "contract_end", "attendance", "leave", "open_requests",
                                      "documents_followup", "activity"})
        self.assertEqual(cards["tenure"]["state"], "ok")
        self.assertEqual(cards["contract_end"]["state"], "not_recorded")
        self.assertEqual(cards["attendance"]["state"], "not_recorded")
        self.assertIsNone(cards["attendance"]["absent"])
        self.assertIn(cards["leave"]["state"], {"not_recorded", "not_configured"})
        self.assertEqual(cards["open_requests"]["state"], "zero")
        self.assertEqual(cards["documents_followup"]["state"], "not_recorded")
        self.assertEqual(data["header"]["collaboration_status"]["code"], "active")
        self.assertEqual(data["header"]["service_length"], data["employment"]["service_length"])
        self.assertEqual(data["header"]["service_length"], cards["tenure"]["value"])

    def test_unlinked_profile_is_not_an_empty_employment(self):
        frappe.db.set_value("ASOUD Party Profile", self.person.name,
                            {"employee": None, "date_of_joining": "2020-01-01", "employee_gender": None})
        data = self.file()
        self.assertEqual(data["header"]["collaboration_status"]["code"], "unlinked")
        self.assertIsNone(data["header"]["service_length"])
        for card in ("tenure", "attendance", "leave"):
            self.assertEqual((data["cards"][card]["state"], data["cards"][card]["reason"]),
                             ("unavailable", "not_linked"), card)
        missing = {row["field"]: row for row in data["employment"]["missing_fields"]}
        self.assertEqual(missing["employee_link"]["section"], "employment")
        self.assertEqual(missing["employee_gender"]["section"], "personal")

    def test_a_failed_section_is_reported_and_the_rest_still_loads(self):
        private_detail = "synthetic private data in an exception message"
        with patch.object(personnel_file, "_contracts", side_effect=RuntimeError(private_detail)), \
                patch.object(personnel_file, "_attendance", side_effect=RuntimeError("boom")), \
                patch.object(personnel_file, "_documents", side_effect=frappe.PermissionError), \
                patch.object(frappe, "logger") as logger:
            data = self.file()
        logger.return_value.warning.assert_any_call("Could not read the personnel %s section (%s)",
                                                    "contracts", "RuntimeError")
        self.assertNotIn(private_detail, str(logger.mock_calls))
        self.assertEqual(data["section_states"]["contracts"], "error")
        self.assertEqual(data["cards"]["contract_end"], {"state": "unavailable", "reason": "error"})
        self.assertEqual(data["cards"]["attendance"]["state"], "unavailable")
        self.assertEqual(data["cards"]["documents_followup"]["state"], "not_permitted")
        self.assertEqual(data["section_states"]["documents"], "forbidden")
        self.assertEqual(data["cards"]["tenure"]["state"], "ok")

    def test_a_grant_limited_account_gets_not_permitted_and_no_protected_history(self):
        from asoud_erp.services import office_permission_profiles as access

        self.change(bank_ac_no="1234567890")
        operator = access.create_account(self.company, self.manager.name,
                                         f"sections.op.{frappe.generate_hash(length=8)}@example.com")
        frappe.get_doc("User", operator["user"]).add_roles("HR Manager")
        access.save_account_access(self.company, self.manager.name, {"ASOUD Party Profile": ["read"]},
                                   operator["token"])
        frappe.set_user(operator["user"])
        data = self.file()
        for card in ("contract_end", "attendance", "leave", "documents_followup"):
            self.assertEqual(data["cards"][card]["state"], "not_permitted", card)
        self.assertEqual(data["salary"]["state"], "not_permitted")
        self.assertFalse([e for e in data["history"] if e["kind"] in {"bank", "salary", "contract", "core"}])
        records = personnel_file.get_attendance(self.person.name)["data"]
        self.assertEqual((records["state"], records["rows"]), ("not_permitted", []))

    def test_bank_changes_show_without_numbers_and_only_to_the_financial_grant(self):
        self.change(bank_ac_no="1234567890")
        self.change(bank_ac_no="9876543210")
        data = self.file()
        events = [e for e in data["history"] if e["kind"] == "bank"]
        self.assertTrue(events)
        self.assertEqual([(c["label"], c["old"], c["new"]) for c in events[0]["changes"]],
                         [("شماره حساب", None, None)])
        self.assertNotIn("9876543210", frappe.as_json(data))
        self.assertNotIn("1234567890", frappe.as_json(data))
        frappe.set_user(self.user)
        self.assertFalse([e for e in self.file()["history"] if e["kind"] == "bank"])

    def test_history_has_old_and_new_values_in_persian(self):
        kind = f"نوع {frappe.generate_hash(length=8)}"
        frappe.get_doc({"doctype": "Employment Type", "employee_type_name": kind}).insert()
        self.change(department=self.units[1], reports_to=self.manager.name, employment_type=kind)
        self.change(status="Inactive")
        data = self.file()
        changes = {c["field"]: c for e in data["history"] for c in e.get("changes", [])}
        unit_names = [frappe.db.get_value("Department", unit, "department_name") for unit in self.units]
        self.assertEqual([changes["department"]["old"], changes["department"]["new"]], unit_names)
        self.assertEqual(changes["department"]["label"], "واحد سازمانی")
        self.assertEqual(changes["reports_to"]["new"], self.manager.employee_name)
        self.assertEqual(changes["employment_type"]["new"], kind)
        self.assertEqual((changes["status"]["old"], changes["status"]["new"]), ("در حال همکاری", "غیرفعال"))
        self.assertEqual(data["employment"]["last_status_change"]["date"], nowdate())
        self.assertEqual(data["employment"]["last_status_change"]["to"], "غیرفعال")
        self.assertLessEqual(len(data["history"]), 100)
        self.assertFalse(data["history_truncated"])

    def test_party_only_changes_are_in_the_history(self):
        self.person.reload()
        self.person.father_name = "رضا"
        self.person.save(ignore_permissions=True, ignore_version=False)
        changes = [c for e in self.file()["history"] if e["kind"] == "core" for c in e["changes"]]
        self.assertIn(("father_name", "رضا"), [(c["field"], c["new"]) for c in changes])

    def test_a_country_in_the_history_has_its_persian_name(self):
        self.person.reload()
        self.person.residence_country = "Iran"
        self.person.save(ignore_permissions=True, ignore_version=False)
        changes = [c for e in self.file()["history"] for c in e.get("changes", [])]
        self.assertIn(("residence_country", "ایران"), [(c["field"], c["new"]) for c in changes])

    def test_manager_source_date_and_history_are_never_guessed(self):
        frappe.db.set_value("Employee", self.employee.name, "reports_to", self.manager.name)
        organisation = self.file()["organization"]
        self.assertEqual((organisation["manager_source"], organisation["manager_editable"]), ("manual", True))
        self.assertIsNone(organisation["manager_assigned_on"])
        self.assertEqual(organisation["manager_history"], [])
        frappe.db.set_value("Employee", self.employee.name, "reports_to", None)
        self.change(reports_to=self.manager.name)
        organisation = self.file()["organization"]
        self.assertEqual(organisation["manager_assigned_on"], nowdate())
        self.assertEqual(organisation["manager_history"][0]["manager_name"], self.manager.employee_name)

    def test_chart_managed_manager_is_read_only(self):
        chart = organization.get_chart(self.company)["data"]
        prefix = frappe.generate_hash(length=8)
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"],
            {"code": prefix + "M", "title": "مدیر جایگاه", "occupants": ["employee:" + self.manager.name]},
            {"code": prefix + "A", "title": "جایگاه الف", "parent": prefix + "M",
             "occupants": ["employee:" + self.employee.name]},
        ]})
        organisation = self.file()["organization"]
        self.assertEqual((organisation["manager_source"], organisation["manager_editable"]), ("chart", False))
        self.assertEqual(organisation["manager_assigned_on"], nowdate())
        self.assertEqual(self.file()["header"]["position_label"], "جایگاه الف")
        self.assertIn("جایگاه الف", [c["new"] for e in self.file()["history"] for c in e.get("changes", [])])

    def test_duplicate_contract_is_rejected_and_overlap_needs_confirmation(self):
        from asoud_erp.integration_tests.fixtures import publish_test_contract_template

        first = personnel_file.save_contract(self.person.name, "2026-01-01", "متن", end_date="2026-06-30")
        self.assertNotIn("warnings", first["meta"])
        with self.assertRaisesRegex(frappe.ValidationError, "همین تاریخ"):
            personnel_file.save_contract(self.person.name, "2026-01-01", "متن دیگر", end_date="2026-06-30")
        publish_test_contract_template(self.company)
        with self.assertRaisesRegex(frappe.ValidationError, "همین تاریخ"):
            employment_contracts.save_contract_draft(self.company, self.employee.name, "2026-01-01",
                                                    end_date="2026-06-30")
        name = first["data"][0]["name"]
        personnel_file.save_contract(self.person.name, "2026-01-01", "اصلاح متن", end_date="2026-06-30",
                                     contract=name)
        warning = personnel_file.save_contract(self.person.name, "2026-03-01", "متن")["data"]
        self.assertTrue(warning["requires_overlap_confirmation"])
        self.assertEqual([row["name"] for row in warning["overlapping_contracts"]], [name])
        self.assertEqual(frappe.db.count("Contract", {"party_type": "Employee", "party_name": self.employee.name}), 1)
        second = personnel_file.save_contract(self.person.name, "2026-03-01", "متن",
                                              overlap_confirmation=warning["overlap_token"])
        self.assertEqual(second["meta"]["warnings"][0]["code"], "contract_overlap")
        row = next(r for r in second["data"] if r["name"] == name)
        self.assertEqual((row["status_label"], row["contract_type"], len(row["overlaps"])), ("پیش‌نویس", None, 1))
        listed = employment_contracts.list_contracts(self.company, page_length=500)["data"]
        self.assertIsNone(next(r for r in listed if r["contract_id"] == name)["contract_type"])

    def test_prepared_contract_names_the_missing_employment_fields(self):
        from asoud_erp.integration_tests.fixtures import publish_test_contract_template

        publish_test_contract_template(self.company)
        data = employment_contracts.prepare_contract(self.company, self.employee.name)["data"]
        missing = {row["field"]: row["section"] for row in data["missing_employment_fields"]}
        self.assertEqual(missing["job_title"], "organization")
        self.assertNotIn("department", missing)

    def test_promotion_rejects_a_job_title_the_chart_puts_in_another_unit(self):
        if not frappe.db.exists("ASOUD Company Setup", {"company": self.company}):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        title = f"کارشناس مالی {str(uuid4().int)[:9]}"
        designation = organization.save_designation(self.company, title)["data"]["name"]
        chart = organization.get_chart(self.company)["data"]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"], {"code": frappe.generate_hash(length=8), "title": "جایگاه مالی",
                             "designation_id": designation, "department_id": self.units[1], "occupants": []},
        ]})
        with self.assertRaisesRegex(frappe.ValidationError, "واحد"):
            personnel_file.add_promotion(self.person.name, nowdate(), designation=designation, remarks="آزمون")
        result = personnel_file.add_promotion(self.person.name, nowdate(), designation=designation,
                                              department=self.units[1], remarks="آزمون")["data"]
        self.assertEqual(result["docstatus"], 1)

    def test_salary_conflict_and_employment_status(self):
        for base in (100, 200):
            frappe.get_doc({"doctype": "Salary Structure Assignment", "name": frappe.generate_hash(length=14),
                            "employee": self.employee.name, "company": self.company, "from_date": "2026-01-01",
                            "salary_structure": "Sections", "base": base, "docstatus": 1}).db_insert()
        salary = self.file()["salary"]
        self.assertIsNone(salary["current"])
        self.assertTrue(salary["conflict"])
        self.assertEqual((salary["state"], salary["conflict_date"], len(salary["conflicts"])),
                         ("unavailable", "2026-01-01", 2))
        self.assertEqual(salary["employment_status"]["code"], "active")
        details = [e["details"] for e in self.file()["history"] if e["kind"] == "salary"]
        self.assertEqual(details, ["Sections", "Sections"])

    def test_attendance_filter_labels_and_bounds(self):
        day = add_days(nowdate(), -40)
        doc = frappe.get_doc({"doctype": "Attendance", "employee": self.employee.name, "company": self.company,
                              "attendance_date": day, "status": "Absent", "late_entry": 1}).insert()
        doc.submit()
        other = add_days(nowdate(), -39)
        frappe.get_doc({"doctype": "Employee Checkin", "employee": self.employee.name, "log_type": "IN",
                        "time": f"{other} 08:05:00"}).insert()
        data = personnel_file.get_attendance(self.person.name, from_date=day, to_date=other)["data"]
        for query in ("", "   "):
            self.assertEqual(personnel_file.get_attendance(self.person.name, from_date=day,
                to_date=other, query=query)["data"], data)
        self.assertEqual([row["date"] for row in data["rows"]], [other, day])
        self.assertEqual((data["rows"][1]["status_label"], data["rows"][1]["late_entry"]), ("غایب", True))
        self.assertIsNone(data["rows"][0]["status"])
        self.assertEqual(data["rows"][0]["checkins"][0]["log_type_label"], "ورود")
        self.assertEqual((data["summary"]["absent"], data["summary"]["late_entries"]), (1, 1))
        self.assertEqual(data["overtime"], {"state": "partial", "value": None})
        self.assertTrue(data['work_summary']['partial'])
        empty = personnel_file.get_attendance(self.person.name, from_date=other, to_date=other,
                                              start=5)["data"]
        self.assertEqual((empty["total"], empty["rows"], empty["state"]), (1, [], "ok"))
        with self.assertRaisesRegex(frappe.ValidationError, "یک سال"):
            personnel_file.get_attendance(self.person.name, from_date="2020-01-01", to_date=nowdate())
        record = next(r for r in personnel.get_personnel(self.person.name)["data"]["records"]
                      if r["name"] == f"native:Attendance:{doc.name}")
        self.assertEqual((record["title"], record["status"]), ("غایب", "Absent"))
        stranger = frappe.get_doc({"doctype": "User", "send_welcome_email": 0, "first_name": "Other",
                                   "email": f"other.{frappe.generate_hash(length=8)}@example.com",
                                   "roles": [{"role": "Employee"}]}).insert().name
        frappe.set_user(stranger)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_attendance(self.person.name)

    def test_work_totals_match_directory_dossier_and_self_and_ignore_page_length(self):
        from asoud_erp.api.v1 import hr_self_service

        first, last = add_days(nowdate(), -4), add_days(nowdate(), -3)
        suffix = frappe.generate_hash(length=8)
        holiday = frappe.get_doc({'doctype': 'Holiday List', 'holiday_list_name': f'Work {suffix}',
            'from_date': first, 'to_date': nowdate()}).insert()
        shift = frappe.get_doc({'doctype': 'Shift Type', 'name': f'Work {suffix}',
            'start_time': '08:00:00', 'end_time': '16:00:00', 'holiday_list': holiday.name,
            'working_hours_calculation_based_on': 'First Check-in and Last Check-out'}).insert()
        self.change(default_shift=shift.name, holiday_list=holiday.name)
        for day, end, hours in ((first, '18:00:00', 10), (last, '15:00:00', 7)):
            attendance = frappe.get_doc({'doctype': 'Attendance', 'employee': self.employee.name,
                'company': self.company, 'attendance_date': day, 'status': 'Present', 'shift': shift.name,
                'in_time': f'{day} 08:00:00', 'out_time': f'{day} {end}', 'working_hours': hours}).insert()
            attendance.submit()
        report = personnel_file.get_attendance(self.person.name, first, last, page_length=1)['data']
        total = report['work_summary']
        self.assertEqual((total['actual_minutes'], total['excess_minutes'], total['deficit_minutes']), (1020, 120, 60))
        self.assertEqual((len(report['rows']), report['total']), (1, 2))
        filtered = personnel_file.get_attendance(self.person.name, first, last,
            page_length=1, day_filter='excess')['data']
        self.assertEqual(filtered['total'], 1)
        self.assertEqual(filtered['rows'][0]['date'], first)
        self.assertEqual(filtered['work_summary'], total)
        self.assertEqual(personnel_file.get_attendance(self.person.name, first, last,
            day_filter='deficit')['data']['rows'][0]['date'], last)
        directory = personnel_file.get_attendance(company=self.company, from_date=first, to_date=last,
            query=self.employee.name, page_length=1)['data']
        self.assertEqual(directory['rows'][0]['work_summary'], total)
        page_only = personnel_file.get_attendance(company=self.company, from_date=first, to_date=last,
            query=self.employee.name, page_length=1, include_summary=0)['data']
        self.assertEqual(page_only['rows'], directory['rows'])
        self.assertEqual(page_only['total'], directory['total'])
        self.assertNotIn('work_summary', page_only)
        frappe.set_user(self.user)
        own = hr_self_service.list_my_attendance(first, last, report=1)['data']
        self.assertEqual(own['work_summary'], total)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_attendance(company=self.company, from_date=first, to_date=last)

    def test_holiday_zero_requires_calendar_coverage_and_no_pending_work(self):
        day = add_days(nowdate(), -2)
        holiday = frappe.get_doc({'doctype': 'Holiday List',
            'holiday_list_name': f'Coverage {frappe.generate_hash(length=8)}',
            'from_date': day, 'to_date': nowdate(),
            'holidays': [{'holiday_date': day, 'description': 'تعطیل'}]}).insert()
        self.change(holiday_list=holiday.name)
        report = personnel_file.get_attendance(self.person.name, day, day)['data']
        self.assertEqual(report['rows'][0]['actual_minutes'], 0)
        self.assertEqual(report['rows'][0]['required_minutes'], 0)
        outside = add_days(day, -1)
        unknown = personnel_file.get_attendance(self.person.name, outside, outside)['data']['rows'][0]
        self.assertIsNone(unknown['required_minutes'])
        self.assertIsNone(unknown['actual_minutes'])
        self.assertTrue(unknown['needs_review'])

    def test_night_shift_checkouts_stay_on_attendance_date_at_month_boundary(self):
        from hrms.hr.doctype.employee_checkin.employee_checkin import mark_attendance_and_link_log

        from asoud_erp.services.jalali import gregorian_to_jalali, jalali_to_gregorian

        year, month, _ = gregorian_to_jalali(frappe.utils.getdate())
        next_day = str(jalali_to_gregorian(year, month, 1))
        day = add_days(next_day, -1)
        shift = frappe.get_doc({'doctype': 'Shift Type', 'name': f'Night {frappe.generate_hash(length=8)}',
            'start_time': '22:00:00', 'end_time': '06:00:00'}).insert()
        self.change(default_shift=shift.name)
        checkins = [frappe.get_doc({'doctype': 'Employee Checkin', 'employee': self.employee.name,
            'log_type': kind, 'time': stamp}).insert()
            for kind, stamp in [('IN', f'{day} 22:00:00'), ('OUT', f'{next_day} 06:00:00')]]
        attendance = mark_attendance_and_link_log(checkins, 'Present', day,
            working_hours=8, in_time=checkins[0].time, out_time=checkins[1].time, shift=shift.name)
        self.assertIsNotNone(attendance)
        report = personnel_file.get_attendance(self.person.name, day, day)['data']
        self.assertEqual(len(report['rows']), 1)
        self.assertEqual(len(report['rows'][0]['checkins']), 2)
        self.assertEqual(report['work_summary']['actual_minutes'], 480)
        shift.db_set('working_hours_calculation_based_on', 'Every Valid Check-in and Check-out')
        paired = personnel_file.get_attendance(self.person.name, day, day)['data']
        self.assertEqual(paired['work_summary']['actual_minutes'], 480)
        self.assertEqual(len(paired['rows'][0]['checkins']), 2)
        attendance.cancel()
        amended = personnel_file.get_attendance(self.person.name, day, day)['data']
        self.assertIsNone(amended['work_summary']['actual_minutes'])

    def test_unscored_appraisal_has_no_score(self):
        native = frappe.new_doc("Appraisal")
        native.update({"name": "x", "appraisal_cycle": "c", "start_date": "2026-01-01", "total_score": 0,
                       "docstatus": 0})
        self.assertIsNone(personnel_native.read_external(native)["score"])
        native.total_score = 4
        self.assertEqual(personnel_native.read_external(native)["score"], 80)
        native.update({"total_score": 0, "docstatus": 1})
        self.assertEqual(personnel_native.read_external(native)["score"], 0)
        with self.assertRaisesRegex(frappe.ValidationError, "دوره ارزیابی"):
            personnel_native.evaluation_context(self.person, None)
