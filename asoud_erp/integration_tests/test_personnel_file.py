import base64
from io import BytesIO

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import organization, personnel, personnel_file
from asoud_erp.asoud_erp.doctype.asoud_personnel_record import test_asoud_personnel_record as fixtures


def _pdf(pages: int = 1) -> str:
    from pypdf import PdfWriter

    writer, buffer = PdfWriter(), BytesIO()
    for width in range(70 + pages, 71 + pages):
        writer.add_blank_page(width=width, height=72)
    writer.write(buffer)
    return base64.b64encode(buffer.getvalue()).decode()


PDF = _pdf()


def ensure(doctype: str, name: str, values: dict) -> str:
    if not frappe.db.exists(doctype, name):
        frappe.get_doc({"doctype": doctype, **values}).insert()
    return name


class TestPersonnelFile(FrappeTestCase):
    rollback_test = fixtures.TestASOUDPersonnelNative.rollback_test

    def setUp(self):
        fixtures.TestASOUDPersonnelNative.setUp(self)
        self.user = "file.employee@example.com"
        if not frappe.db.exists("User", self.user):
            frappe.get_doc({"doctype": "User", "email": self.user, "first_name": "File",
                            "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert()
        ensure("Designation", "کارشناس فروش", {"designation_name": "کارشناس فروش"})
        ensure("Designation", "سرپرست فروش", {"designation_name": "سرپرست فروش"})
        self.department = frappe.get_doc({"doctype": "Department", "department_name": "فروش",
                                          "company": self.company}).insert().name
        self.manager = frappe.get_doc({"doctype": "Employee", "first_name": "مدیر", "last_name": "فروش",
                                       "company": self.company, "gender": "Male", "date_of_birth": "1985-01-01",
                                       "date_of_joining": "2018-01-01", "designation": "سرپرست فروش"}).insert()
        self.employee.reload()
        self.employee.update({"user_id": self.user, "designation": "کارشناس فروش", "department": self.department,
                              "reports_to": self.manager.name, "marital_status": "Married",
                              "person_to_be_contacted": "زهرا", "emergency_phone_number": "09120000000",
                              "relation": "همسر", "bank_name": "Bank Secret", "iban": "IR050170000000123456789012"})
        self.employee.append("education", {"school_univ": "دانشگاه تهران", "qualification": "کارشناسی",
                                           "level": "Graduate", "year_of_passing": 2012})
        self.employee.save()

    def test_chart_reporting_changes_reuse_personnel_change_form(self):
        from asoud_erp.api.v1 import organization

        chart = organization.get_chart(self.company)["data"]
        prefix = frappe.generate_hash(length=8)
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"],
            {"code": prefix + "M", "title": "مدیر جایگاه", "occupants": ["employee:" + self.manager.name]},
            {"code": prefix + "A", "title": "جایگاه الف", "parent": prefix + "M",
             "occupants": ["employee:" + self.employee.name]},
            {"code": prefix + "B", "title": "جایگاه ب", "designation_id": "سرپرست فروش", "occupants": []},
        ]})
        draft = personnel_file.add_promotion(
            self.person.name, add_days(nowdate(), 2), position_code=prefix + "B",
            manager_mode="automatic", remarks="پیش‌نویس انتقال",
        )["data"]
        self.assertEqual(draft["docstatus"], 0)
        current = personnel.get_personnel(self.person.name)["data"]["profile"]
        self.assertEqual(current["position_id"], prefix + "A")
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "reports_to"), self.manager.name)
        result = personnel_file.add_promotion(
            self.person.name, nowdate(), position_code=prefix + "B",
            manager_mode="automatic", remarks="انتقال مصوب",
        )["data"]
        self.assertEqual(result["docstatus"], 1)
        current = personnel.get_personnel(self.person.name)["data"]["profile"]
        self.assertEqual(current["position_id"], prefix + "B")
        self.assertEqual(current["job_title"], "سرپرست فروش")
        self.assertFalse(frappe.db.get_value("Employee", self.employee.name, "reports_to"))

    def test_first_chart_assignment_uses_the_form_and_rejects_future_activation(self):
        chart = organization.get_chart(self.company)["data"]
        code = frappe.generate_hash(length=8)
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"], {"code": code, "title": "جایگاه ثبت اولیه", "occupants": []},
        ]})
        with self.assertRaises(frappe.ValidationError):
            personnel_file.add_promotion(self.person.name, add_days(nowdate(), 2),
                                         position_code=code, remarks="انتساب آینده")
        result = personnel_file.add_promotion(self.person.name, nowdate(),
                                              position_code=code, remarks="انتساب معتبر")["data"]
        self.assertEqual(result["docstatus"], 1)
        self.assertEqual(personnel.get_personnel(self.person.name)["data"]["profile"]["position_id"], code)

    def test_open_request_count_uses_only_linked_pending_requests_in_the_office(self):
        from asoud_erp.services.daily_work import _pending_requests

        self.assertEqual(personnel_file.get_personnel_file(self.person.name)["data"]["open_requests"],
                         {"count": 0, "state": "ready"})
        for office, status, employee in ((self.company, "submitted", self.employee.name),
                (self.company, "approved", self.employee.name), (self.company, "submitted", self.manager.name),
                (self.company, "submitted", None), ("other-org-fixture", "in_review", self.employee.name)):
            row = frappe.get_doc({"doctype": "ASOUD Workflow Request", "name": frappe.generate_hash(length=16),
                            "company": office, "owner": self.user, "requester_employee": employee,
                            "subject": "آزمون شمارنده", "status_key": status})
            row.db_insert()
            # db_insert sets the test runner as creator, while a production request uses its submitter.
            frappe.db.set_value("ASOUD Workflow Request", row.name, "owner", self.user, update_modified=False)
        self.assertEqual(_pending_requests(self.company, self.user, self.employee.name), 1)
        frappe.set_user(self.user)
        data = personnel_file.get_personnel_file(self.person.name)["data"]
        self.assertEqual(data["open_requests"], {"count": 1, "state": "ready"})
        self.assertEqual(data["document_followup_count"], 0)

    def test_managed_account_cannot_use_global_hr_role_as_an_office_write_grant(self):
        from asoud_erp.api.v1 import employment_contracts

        contract = frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": self.manager.name,
                                   "start_date": nowdate(), "contract_terms": "آزمون مجوز"}).insert()
        frappe.get_doc("User", self.user).add_roles("HR Manager")
        role = frappe.get_doc({"doctype": "Role", "role_name": "Personnel fixture " + frappe.generate_hash(length=8)}).insert()
        frappe.get_doc({"doctype": "ASOUD Access Assignment", "name": frappe.generate_hash(length=12),
                        "user": self.user, "employee": self.employee.name, "company": self.company,
                        "native_role": role.name}).db_insert()
        frappe.set_user(self.user)
        data = personnel_file.get_personnel_file(self.person.name)["data"]
        self.assertFalse(data["can_edit"])
        self.assertEqual(data["profile_id"], self.person.name)
        with self.assertRaises(frappe.PermissionError):
            personnel.update_personnel(self.person.name, {"alias_name": "نباید ذخیره شود"}, data["revision"], "managed-denial")
        with self.assertRaises(frappe.PermissionError):
            employment_contracts.get_contract(contract.name)

    def test_direct_manager_needs_separate_record_permission(self):
        from asoud_erp.services import office_permission_profiles as access

        doc = {'kind': 'document', 'title': 'مدرک با مجوز مستقل', 'date': nowdate(), 'file': PDF}
        record = personnel.add_record(self.person.name, doc, frappe.generate_hash(length=24))['data']['id']
        attachment = frappe.get_doc('File', frappe.db.get_value('ASOUD Personnel Record', record, 'native_name'))
        operator = access.create_account(self.company, self.manager.name,
            'personnel.scope.' + frappe.generate_hash(length=10) + '@example.com')
        frappe.get_doc('User', operator['user']).add_roles('HR Manager')
        profile_grants = {'ASOUD Party Profile': ['read', 'write']}
        saved = access.save_account_access(self.company, self.manager.name, profile_grants, operator['token'])
        frappe.set_user(operator['user'])
        self.assertNotIn(record, [row['name'] for row in personnel.get_personnel(self.person.name)['data']['records']])
        self.assertEqual(personnel_file.get_personnel_file(self.person.name)['data']['documents'], [])
        self.assertFalse(attachment.is_downloadable())
        self.assertFalse(frappe.get_list('File', filters={'name': attachment.name}, pluck='name'))
        with self.assertRaises(frappe.PermissionError):
            personnel.get_record(record)
        with self.assertRaises(frappe.PermissionError):
            personnel.add_record(self.person.name, doc, frappe.generate_hash(length=24))

        frappe.set_user('Administrator')
        access.save_account_access(self.company, self.manager.name,
            {**profile_grants, 'ASOUD Personnel Record': ['read']}, saved['token'])
        frappe.set_user(operator['user'])
        detail = personnel.get_record(record)['data']
        self.assertEqual(detail['title'], doc['title'])
        self.assertFalse(detail['_can_edit'])
        with self.assertRaises(frappe.PermissionError):
            personnel.update_record(self.person.name, record, doc, detail['_revision'], frappe.generate_hash(length=24))

        frappe.set_user(self.user)
        self.assertEqual(personnel.get_record(record)['data']['title'], doc['title'])

    def test_settlement_draft_is_visible_separately_and_never_reported_as_paid(self):
        scheduled = add_days(nowdate(), 8)
        frappe.db.set_value("Employee", self.employee.name, "relieving_date", scheduled)
        frappe.get_doc({"doctype": "Full and Final Statement", "name": frappe.generate_hash(length=14),
                        "employee": self.employee.name, "company": self.company,
                        "relieving_date": scheduled, "status": "Paid", "docstatus": 0}).db_insert()
        data = personnel_file.get_personnel_file(self.person.name)["data"]
        self.assertEqual((data["employment"]["status"], data["employment"]["settlement"]["state"]), ("Active", "draft"))
        self.assertTrue(any(event["kind"] == "planned_exit" for event in data["history"]))
        self.assertFalse(any(event["kind"] == "relieving" for event in data["history"]))

    def test_future_native_contract_does_not_replace_current_contract_end(self):
        end = add_days(nowdate(), 8)
        personnel_file.save_contract(self.person.name, add_days(nowdate(), -2), "دورهٔ جاری",
                                     end_date=end, is_signed=1, signed_on=nowdate(), submit=1)
        rows = personnel_file.save_contract(self.person.name, add_days(nowdate(), 9), "دورهٔ آتی",
                                             end_date=add_days(nowdate(), 20), is_signed=1,
                                             signed_on=nowdate(), submit=1)["data"]
        self.assertIn("upcoming", [row["state"] for row in rows])
        self.assertEqual(str(frappe.db.get_value("Employee", self.employee.name, "contract_end_date")), str(end))

    def test_employment_type_change_uses_native_promotion_and_keeps_future_as_draft(self):
        names = ["HR type " + frappe.generate_hash(length=8) for _ in range(3)]
        for name in names:
            ensure("Employment Type", name, {"employee_type_name": name})
        frappe.db.set_value("Employee", self.employee.name, "employment_type", names[0])
        before = frappe.db.get_value("Employee", self.employee.name, ["company", "user_id", "ctc"])
        future = add_days(nowdate(), 2)
        pending = personnel_file.add_promotion(self.person.name, future, employment_type=names[1], remarks="توافق آینده")["data"]
        retry = personnel_file.add_promotion(self.person.name, future, employment_type=names[1], remarks="توافق آینده")["data"]
        self.assertEqual((pending["name"], pending["docstatus"]), (retry["name"], 0))
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "employment_type"), names[0])
        result = personnel_file.add_promotion(self.person.name, nowdate(), employment_type=names[2], remarks="توافق جدید")["data"]
        saved = frappe.get_doc("Employee Promotion", result["name"]).promotion_details[0]
        self.assertEqual((saved.fieldname, saved.property, saved.current, saved.new),
                         ("employment_type", "Employment Type", names[0], names[2]))
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "employment_type"), names[2])
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, ["company", "user_id", "ctc"]), before)

    def test_hr_sees_a_complete_file(self):
        doc = personnel.add_record(self.person.name, {
            "kind": "document", "title": "کارت ملی", "date": "2015-05-01", "file": PDF, "filename": "id.pdf",
            "document_category": "Identity", "document_number": "0012345678",
            "expiry_date": add_days(nowdate(), 10)}, "file-doc-request-1")["data"]["id"]
        contracts = personnel_file.save_contract(self.person.name, "2026-01-01", "شرح وظایف و مزایا",
                                                 end_date="2026-12-31", is_signed=1, signed_on="2026-01-01", file=PDF,
                                                 filename="contract.pdf", submit=1)["data"]
        self.assertEqual((contracts[0]["state"], contracts[0]["file"]["filename"]), ("active", "contract.pdf"))
        promotion = personnel_file.add_promotion(self.person.name, nowdate(), designation="سرپرست فروش",
                                                 remarks="عملکرد عالی")["data"]
        self.assertEqual(promotion["docstatus"], 1)
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "designation"), "سرپرست فروش")

        data = personnel_file.get_personnel_file(self.person.name)["data"]
        header = data["header"]
        self.assertEqual(data["detail"], personnel.get_personnel(self.person.name)["data"])
        self.assertEqual(data["detail"]["profile"]["id"], data["profile_id"])
        self.assertEqual(data["detail"]["profile"]["photo_record"], header["photo_record"])
        self.assertEqual((header["employee_code"], header["designation"], header["department_name"]),
                         (self.employee.name, "سرپرست فروش", "فروش"))
        self.assertEqual(header["service_length"]["years"] >= 6, True)
        self.assertEqual(data["personal"]["emergency"], {"name": "زهرا", "phone": "09120000000", "relation": "همسر"})
        self.assertEqual(data["personal"]["education"][0]["qualification"], "کارشناسی")
        self.assertEqual(data["organization"]["reports_to"]["name"], "مدیر فروش")
        self.assertEqual(data["organization"]["department_path"], ["فروش"])
        self.assertEqual(data["employment"]["contract_end_date"], "2026-12-31")
        document = next(row for row in data["documents"] if row["id"] == doc)
        self.assertEqual((document["category"], document["document_number"], document["status"]),
                         ("Identity", "0012345678", "expiring"))
        kinds = [event["kind"] for event in data["history"]]
        self.assertIn("promotion", kinds)
        self.assertIn("contract", kinds)
        self.assertEqual(kinds[-1], "joining")
        promotion_event = next(e for e in data["history"] if e["kind"] == "promotion")
        self.assertIn("سرپرست فروش", promotion_event["details"])
        titles = [item["title"] for item in data["activity"]]
        self.assertIn("ثبت قرارداد", titles)
        self.assertIn("ثبت مدرک", titles)
        self.assertTrue(data["can_edit"])
        self.assertNotIn("Bank Secret", frappe.as_json(data))
        self.assertNotIn("IR050170000000123456789012", frappe.as_json(data))
        attachment = personnel_file.get_contract_file(contracts[0]["name"])["data"]
        self.assertEqual(base64.b64decode(attachment["content_base64"])[:5], b"%PDF-")

    def test_profile_links_use_current_titles_and_reject_disabled_assignments(self):
        frappe.db.set_value("Department", self.department, "department_name", "فروش منطقه‌ای")
        file = personnel_file.get_personnel_file(self.person.name)["data"]
        self.assertEqual(file["header"]["department_name"], "فروش منطقه‌ای")
        profile = personnel.get_personnel(self.person.name)["data"]["profile"]
        self.assertEqual(profile["reports_to_label"], self.manager.employee_name)
        disabled = frappe.get_doc({"doctype": "Department", "department_name": "واحد بایگانی",
                                   "company": self.company, "disabled": 1}).insert().name
        choices = personnel.get_profile_options(self.person.name)["data"]
        self.assertNotIn(disabled, [row["name"] for row in choices["department"]])
        revision = personnel.get_personnel(self.person.name)["data"]["revision"]
        with self.assertRaises(frappe.ValidationError):
            personnel.update_personnel(self.person.name, {"department": disabled},
                                       revision, "file-disabled-dept")
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "department"), self.department)

    def test_organization_assignment_source_and_manager_cycle(self):
        office = personnel.get_personnel(self.person.name)["data"]
        self.assertTrue(office["profile"]["office_label"])
        self.assertNotIn("assignment_date", office["profile"])
        organization.save_chart({
            "company": self.company,
            "revision": 0,
            "rows": [{
                "code": "personnel-position", "title": "متصدی چارت", "department_id": self.department,
                "occupants": [f"employee:{self.employee.name}"],
            }],
        })
        data = personnel.get_personnel(self.person.name)["data"]
        self.assertEqual(data["profile"]["position_label"], "متصدی چارت")
        self.assertEqual(data["profile"]["assignment_date"], nowdate())
        self.assertEqual(data["profile"]["reports_to_label"], self.manager.employee_name)
        with self.assertRaisesRegex(frappe.ValidationError, "مدیریت انتساب"):
            personnel.update_personnel(self.person.name, {"job_title": "سرپرست فروش"},
                                       data["revision"], "chart-managed-position")
        frappe.db.set_value("Employee", self.employee.name, "reports_to", None)
        frappe.db.set_value("Employee", self.manager.name, "reports_to", self.employee.name)
        data = personnel.get_personnel(self.person.name)["data"]
        with self.assertRaisesRegex(frappe.ValidationError, "مدیریت انتساب"):
            personnel.update_personnel(self.person.name, {"reports_to": self.manager.name},
                                       data["revision"], "personnel-manager-cycle")
        self.assertFalse(frappe.db.get_value("Employee", self.employee.name, "reports_to"))

    def test_new_employee_fields_are_edited_on_employee(self):
        detail = personnel.get_personnel(self.person.name)["data"]
        personnel.update_personnel(self.person.name, {"blood_group": "O+", "emergency_phone": "09121111111",
                                                      "company_email": "sales@example.com"},
                                   detail["revision"], "file-update-request-1")
        values = frappe.db.get_value("Employee", self.employee.name,
                                     ["blood_group", "emergency_phone_number", "company_email"], as_dict=True)
        self.assertEqual((values.blood_group, values.emergency_phone_number, values.company_email),
                         ("O+", "09121111111", "sales@example.com"))
        with self.assertRaises(frappe.ValidationError):
            personnel.update_personnel(self.person.name, {"iban": "IR1"}, detail["revision"], "file-update-2")

    def test_personal_details_can_be_saved_on_party_before_employment(self):
        frappe.db.set_value("ASOUD Party Profile", self.person.name, "employee", None)
        detail = personnel.get_personnel(self.person.name)["data"]
        values = {"marital_status": "Single", "blood_group": "O+",
                  "emergency_contact_name": "مریم", "emergency_phone": "۰۹۱۲۱۲۳۴۵۶۷",
                  "emergency_relation": "خواهر"}
        after = personnel.update_personnel(self.person.name, values, detail["revision"],
                                           "pending-personal-data-01")["data"]["profile"]
        self.assertTrue(after["needs_employee_details"])
        self.assertEqual(after["emergency_phone"], "09121234567")
        self.assertEqual(after["blood_group"], "O+")
        self.assertEqual(after["marital_status"], "Single")
        self.assertFalse(frappe.db.get_value("ASOUD Party Profile", self.person.name, "employee"))

    def test_profile_edit_round_trips_names_and_preserves_read_only_legacy_pay(self):
        frappe.db.set_value("ASOUD Party Profile", self.person.name, {"base_salary": 10000, "net_salary": 11000})
        detail = personnel.get_personnel(self.person.name)["data"]
        result = personnel.update_personnel(self.person.name, {
            "first_name": "صبا", "last_name": "آزمایشی", "reports_to": self.manager.name,
            "final_confirmation_date": "2025-06-01", "contract_end_date": "2027-01-01",
            "notice_number_of_days": "۰", "emergency_phone": "۰۹۱۲۱۲۳۴۵۶۷",
        }, detail["revision"], "file-editor-roundtrip")["data"]
        profile = result["profile"]
        self.assertEqual((profile["first_name"], profile["last_name"]), ("صبا", "آزمایشی"))
        self.assertEqual(profile["reports_to"], self.manager.name)
        self.assertEqual(profile["final_confirmation_date"], "2025-06-01")
        self.assertEqual(profile["contract_end_date"], "2027-01-01")
        self.assertEqual(profile["notice_number_of_days"], "0")
        self.assertEqual(profile["emergency_phone"], "09121234567")
        self.assertEqual(float(profile["net_salary"]), 11000)
        with self.assertRaisesRegex(frappe.ValidationError, "فقط خواندنی"):
            personnel.update_personnel(self.person.name, {"base_salary": "12000"}, result["revision"], "file-financial")
        self.assertEqual(float(frappe.db.get_value("ASOUD Party Profile", self.person.name, "base_salary")), 10000)
        with self.assertRaises(frappe.ValidationError):
            personnel.update_personnel(self.person.name, {"emergency_phone": "123"}, result["revision"], "file-invalid-phone")

    def test_employee_sees_only_their_own_file_and_cannot_change_it(self):
        personnel_file.create_announcement("جلسه عمومی", "پنجشنبه ساعت ۱۰", expire_on=add_days(nowdate(), 5))
        frappe.set_user(self.user)
        mine = personnel_file.get_my_personnel_file()["data"]
        self.assertEqual(mine["profile_id"], self.person.name)
        self.assertFalse(mine["can_edit"])
        self.assertIsNone(mine["salary"]["legacy"])
        home = personnel_file.get_my_home()["data"]
        self.assertEqual((home["employee"], home["designation"]), (self.employee.name, "کارشناس فروش"))
        self.assertIn("جلسه عمومی", [row["title"] for row in home["announcements"]])
        self.assertEqual(set(home["counts"]), {"open_requests", "open_tasks", "unread_notifications",
                                               "pending_leave_applications", "leave_remaining"})
        with self.assertRaises(frappe.PermissionError):
            personnel_file.save_contract(self.person.name, "2026-01-01", "x")
        with self.assertRaises(frappe.PermissionError):
            personnel_file.add_promotion(self.person.name, nowdate(), designation="سرپرست فروش")
        with self.assertRaises(frappe.PermissionError):
            personnel_file.create_announcement("عنوان", "متن")
        other = frappe.get_doc({"doctype": "ASOUD Party Profile", "party_type": "Individual",
                                "display_name": "Other", "company": self.company, "roles_text": '["Employee"]',
                                "employee": self.manager.name}).insert(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_personnel_file(other.name)

    def test_expired_announcements_are_hidden(self):
        personnel_file.create_announcement("قدیمی", "منقضی", expire_on=add_days(nowdate(), -1))
        titles = [row["title"] for row in personnel_file.list_announcements()["data"]]
        self.assertNotIn("قدیمی", titles)

    def _other_employee(self, email: str, first_name: str):
        user = frappe.get_doc({"doctype": "User", "email": email, "first_name": first_name,
                               "send_welcome_email": 0, "roles": [{"role": "Employee"}]}).insert().name
        employee = frappe.get_doc({"doctype": "Employee", "first_name": first_name,
                                   "company": self.company, "gender": "Male", "date_of_birth": "1992-02-02",
                                   "date_of_joining": "2021-01-01", "designation": "کارشناس فروش",
                                   "user_id": user, "create_user_permission": 0}).insert()
        person = frappe.get_doc({"doctype": "ASOUD Party Profile", "party_type": "Individual",
                                 "display_name": first_name, "company": self.company,
                                 "roles_text": '["Employee"]', "employee": employee.name}).insert()
        return user, employee, person

    def _contract(self, values: dict, content: str = PDF, filename: str = "contract.pdf") -> str:
        frappe.set_user("Administrator")
        doc = frappe.get_doc(values).insert()
        frappe.get_doc({"doctype": "File", "file_name": filename, "content": base64.b64decode(content),
                        "is_private": 1, "attached_to_doctype": "Contract",
                        "attached_to_name": doc.name}).insert(ignore_permissions=True)
        return doc.name

    def test_contract_file_download_is_limited_to_its_own_employee_and_hr(self):
        secret, other_secret = _pdf(), _pdf(pages=2)
        self.assertNotEqual(base64.b64decode(secret), base64.b64decode(other_secret))
        own = personnel_file.save_contract(self.person.name, "2026-01-01", "terms", is_signed=1,
                                          signed_on="2026-01-01", file=secret,
                                           filename="mine.pdf", submit=1)["data"][0]["name"]
        other_user, _, other_person = self._other_employee("file.other@example.com", "Other")
        other = personnel_file.save_contract(other_person.name, "2026-01-01", "terms", is_signed=1, signed_on="2026-01-01",
                                             file=other_secret, filename="other.pdf",
                                             submit=1)["data"][0]["name"]
        own_file = frappe.get_doc("File", frappe.db.get_value("File", {"attached_to_doctype": "Contract",
                                                                       "attached_to_name": own,
                                                                       "is_private": 1}, "name"))

        frappe.set_user(self.user)
        downloaded = personnel_file.get_contract_file(own)["data"]
        self.assertEqual(downloaded["filename"], "mine.pdf")
        self.assertEqual(base64.b64decode(downloaded["content_base64"]), base64.b64decode(secret))
        with self.assertRaises(frappe.PermissionError) as denied:
            personnel_file.get_contract_file(other)
        self.assertIn("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", str(denied.exception))
        self.assertNotIn(base64.b64decode(other_secret), str(denied.exception).encode())
        self.assertNotIn("other.pdf", str(denied.exception))

        frappe.set_user(other_user)
        with self.assertRaises(frappe.PermissionError) as reversed_denial:
            personnel_file.get_contract_file(own)
        self.assertIn("به پروندهٔ پرسنلی این فرد دسترسی ندارید.", str(reversed_denial.exception))
        self.assertNotIn(base64.b64decode(secret), str(reversed_denial.exception).encode())
        self.assertNotIn("mine.pdf", str(reversed_denial.exception))
        other_file = frappe.get_doc("File", frappe.db.get_value("File", {"attached_to_doctype": "Contract",
                                                                         "attached_to_name": other,
                                                                         "is_private": 1}, "name"))
        self.assertFalse(frappe.has_permission("File", "read", other_file))
        self.assertFalse(other_file.is_downloadable())

        frappe.set_user("Administrator")
        foreign = "ASOUD Foreign HR Test"
        if not frappe.db.exists("Company", foreign):
            frappe.get_doc({"doctype": "Company", "company_name": foreign, "abbr": "AFHT",
                            "default_currency": "USD", "country": "United States",
                            "chart_of_accounts": "Standard"}).insert()
        hr_user = frappe.get_doc({"doctype": "User", "email": "file.foreign.hr@example.com",
                                  "first_name": "Foreign HR", "send_welcome_email": 0,
                                  "roles": [{"role": "HR Manager"}]}).insert().name
        frappe.get_doc({"doctype": "User Permission", "user": hr_user, "allow": "Company",
                        "for_value": foreign, "apply_to_all_doctypes": 1}).insert()
        frappe.set_user(hr_user)
        from asoud_erp.services.request_access import company_access

        self.assertFalse(company_access(self.company, hr_user))
        with self.assertRaises(frappe.PermissionError) as hr_denied:
            personnel_file.get_contract_file(own)
        self.assertNotIn(base64.b64decode(secret), str(hr_denied.exception).encode())
        self.assertNotIn("mine.pdf", str(hr_denied.exception))

        frappe.set_user("Administrator")
        supplier = frappe.db.get_value("Supplier", {"is_transporter": 0}, "name") or ensure(
            "Supplier", "file-test-supplier", {"supplier_name": "file-test-supplier",
                                               "supplier_group": "All Supplier Groups",
                                               "supplier_type": "Company"})
        orphan = frappe.get_doc({"doctype": "Employee", "company": self.company, "first_name": "Orphan",
                                 "gender": "Male", "date_of_birth": "1985-01-01",
                                 "date_of_joining": "2020-01-01"}).insert().name
        vendor_contract = self._contract({"doctype": "Contract", "party_type": "Supplier",
                                          "party_name": supplier, "start_date": "2026-01-01",
                                          "contract_terms": "vendor", "is_signed": 1,
                                          "signee": "Vendor", "signed_on": nowdate()})
        orphan_contract = self._contract({"doctype": "Contract", "party_type": "Employee",
                                         "party_name": orphan, "start_date": "2026-01-01",
                                         "contract_terms": "orphan", "is_signed": 1,
                                         "signee": orphan, "signed_on": nowdate()}, other_secret, "orphan.pdf")
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError) as vendor:
            personnel_file.get_contract_file(vendor_contract)
        self.assertIn("Not a personnel contract", str(vendor.exception))
        self.assertNotIn(base64.b64decode(secret), str(vendor.exception).encode())
        self.assertNotIn("vendor.pdf", str(vendor.exception))
        with self.assertRaises(frappe.PermissionError) as missing:
            personnel_file.get_contract_file(orphan_contract)
        # A native Employee without a Party Profile still exists. Do not disclose
        # the existence, file name or contents of their contract to another employee.
        self.assertEqual(str(missing.exception), str(denied.exception))
        self.assertNotIn("orphan.pdf", str(missing.exception))
        self.assertNotIn(base64.b64decode(other_secret), str(missing.exception).encode())

        frappe.set_user("Administrator")
        self.assertEqual(base64.b64decode(personnel_file.get_contract_file(own)["data"]["content_base64"]),
                         base64.b64decode(secret))
        self.assertTrue(frappe.has_permission("File", "read", own_file))
        self.assertTrue(own_file.is_downloadable())
        self.assertEqual(personnel_file.get_contract_file(orphan_contract)["data"]["filename"], "orphan.pdf")

    def test_promotion_effective_dates_preserve_employee_until_submission(self):
        joining = frappe.db.get_value("Employee", self.employee.name, "date_of_joining")
        previous = frappe.db.get_value("Employee", self.employee.name, "designation")
        with self.assertRaisesRegex(frappe.ValidationError, "پیش از شروع"):
            personnel_file.add_promotion(self.person.name, str(add_days(joining, -1)), designation="سرپرست فروش")
        with self.assertRaisesRegex(frappe.ValidationError, "دلیل تغییر"):
            personnel_file.add_promotion(self.person.name, nowdate(), designation="سرپرست فروش")
        draft = personnel_file.add_promotion(self.person.name, str(add_days(nowdate(), 2)),
                                             designation="سرپرست فروش", remarks="تغییر برنامه‌ریزی‌شده")["data"]
        self.assertEqual(draft["docstatus"], 0)
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "designation"), previous)

    def test_contract_rules(self):
        with self.assertRaises(frappe.ValidationError):
            personnel_file.save_contract(self.person.name, "2026-01-01", "   ")
        with self.assertRaisesRegex(frappe.ValidationError, "تاریخ شروع"):
            personnel_file.save_contract(self.person.name, "", "terms")
        with self.assertRaisesRegex(frappe.ValidationError, "تاریخ پایان"):
            personnel_file.save_contract(self.person.name, "2026-01-02", "terms", end_date="2026-01-01")
        with self.assertRaises(frappe.ValidationError):
            personnel_file.save_contract(self.person.name, "2026-01-01", "terms", file="bm90IGEgcGRm")
        with self.assertRaises(frappe.ValidationError):
            personnel_file.add_promotion(self.person.name, nowdate(), designation="کارشناس فروش")

    def test_existing_contract_records_actual_signature_method_and_date(self):
        from asoud_erp.api.v1 import employment_contracts

        with self.assertRaisesRegex(frappe.ValidationError, "تاریخ واقعی امضا"):
            personnel_file.save_contract(self.person.name, nowdate(), "متن", is_signed=1)
        with self.assertRaisesRegex(frappe.ValidationError, "آینده"):
            personnel_file.save_contract(self.person.name, nowdate(), "متن", is_signed=1,
                                         signed_on=add_days(nowdate(), 1))
        signed = add_days(nowdate(), -1)
        external = personnel_file.save_contract(self.person.name, nowdate(), "متن", is_signed=1,
                                                signed_on=signed, signature_method="digital")["data"][0]
        self.assertEqual(external["signature_method"], "digital")
        self.assertEqual(external["signed_on"][:10], signed)
        with self.assertRaises(frappe.PermissionError):
            employment_contracts.finalize_contract(external["name"])
        physical = personnel_file.save_contract(self.person.name, nowdate(), "متن", is_signed=1,
                                                 signed_on=signed, signature_method="physical",
                                                 contract=external["name"])["data"][0]
        self.assertEqual(physical["signature_method"], "physical")
        self.assertEqual(physical["signed_on"][:10], signed)

    def test_contract_requires_employee_and_personnel_show_department_title(self):
        profile = personnel.get_personnel(self.person.name)["data"]["profile"]
        self.assertEqual(profile["department"], self.department)
        self.assertEqual(profile["department_label"], "فروش")
        self.assertFalse(profile["needs_employee_details"])
        frappe.db.set_value("ASOUD Party Profile", self.person.name, "employee", None)
        profile = personnel.get_personnel(self.person.name)["data"]["profile"]
        self.assertTrue(profile["needs_employee_details"])
        with self.assertRaisesRegex(frappe.ValidationError, "پرونده پرسنلی را تکمیل کنید"):
            personnel_file.save_contract(self.person.name, "2026-01-01", "terms")

    def test_incomplete_profile_uses_the_same_private_portrait_pipeline(self):
        from PIL import Image

        from asoud_erp.services.request_access import hr_file_denied

        frappe.db.set_value("ASOUD Party Profile", self.person.name, "employee", None)
        buffer = BytesIO()
        Image.new("RGB", (4, 4), (13, 51, 101)).save(buffer, format="PNG")
        png = base64.b64encode(buffer.getvalue()).decode()
        data = {"kind": "photo", "title": "تصویر پرسنل", "date": nowdate(),
                "filename": "portrait.png", "file": png}
        record = personnel.add_record(self.person.name, data, "pending-portrait-test")["data"]["id"]
        self.assertEqual(personnel.add_record(self.person.name, data, "pending-portrait-test")["data"]["id"], record)
        detail = personnel_file.get_personnel_file(self.person.name)["data"]
        self.assertEqual(detail["header"]["photo_record"], record)
        self.assertTrue(detail["detail"]["can_add_portrait"])
        self.assertIn("employee_link", detail["detail"]["profile"]["completion_missing"])
        photo = personnel.get_record(record)["data"]
        self.assertEqual(photo["file"], png)
        try:
            frappe.set_user(self.user)
            with self.assertRaises(frappe.PermissionError):
                personnel.get_record(record)
            with self.assertRaises(frappe.PermissionError):
                personnel.add_record(self.person.name, data, "pending-portrait-denied")
        finally:
            frappe.set_user("Administrator")
        file = frappe.get_doc("File", photo["_native_name"])
        self.assertTrue(file.is_private)
        self.assertEqual(file.attached_to_name, self.person.name)
        self.assertTrue(hr_file_denied(file, user=self.user))
        replacement = BytesIO()
        Image.new("RGB", (4, 4), (90, 51, 101)).save(replacement, format="PNG")
        next_png = base64.b64encode(replacement.getvalue()).decode()
        next_record = personnel.add_record(
            self.person.name, {**data, "file": next_png}, "pending-portrait-replacement")["data"]["id"]
        self.assertEqual(personnel.photo_record(self.person.name), next_record)
        frappe.db.set_value("ASOUD Party Profile", self.person.name, "employee", self.employee.name)
        self.assertEqual(personnel.get_record(record)["data"]["file"], png)
        self.assertEqual(personnel.get_record(next_record)["data"]["file"], next_png)
        personnel.remove_personnel_portrait(self.person.name, next_record, "pending-portrait-clear")
        self.assertIsNone(personnel.photo_record(self.person.name))
        self.assertTrue(frappe.db.exists("File", file.name))

    def test_daily_work_uses_selected_office_and_personal_sources(self):
        for owner, status in ((self.user, "draft"), (self.user, "in_review"),
                              (self.user, "approved"), ("Administrator", "in_review")):
            row = frappe.get_doc({"doctype": "ASOUD Workflow Request",
                "company": self.company, "owner": owner, "status_key": status,
                "subject": "Daily work count fixture", "request_type": "Daily work test",
                "workflow_definition": "test placeholder"})
            row.name = "daily-count-" + frappe.generate_hash(length=12)
            if status == "in_review":
                instance = frappe.get_doc({
                    "doctype": "ASOUD Workflow Instance",
                    "name": "daily-instance-" + frappe.generate_hash(length=12),
                    "workflow_definition": row.workflow_definition,
                    "subject": row.subject, "status": "Running", "started_by": owner,
                    "reference_doctype": row.doctype, "reference_name": row.name,
                })
                instance.db_insert()
                row.workflow_instance = instance.name
            row.set_user_and_timestamp()
            row.owner = owner
            row.db_insert()
            frappe.db.set_value("ASOUD Workflow Request", row.name,
                                {"owner": owner, "status_key": status}, update_modified=False)
        frappe.set_user(self.user)
        try:
            data = personnel_file.get_my_home(self.company)["data"]
            self.assertEqual(data["employee"], self.employee.name)
            self.assertEqual(data["employment_link"], "linked")
            self.assertEqual(data["company"], self.company)
            self.assertEqual(data["pending_requests"], 1)
            self.assertEqual(data["work_report_today"], "none")
            self.assertEqual(data["notifications"], {"items": [], "unread": 0})
            self.assertFalse(data["section_errors"], data)
            self.assertIn(data["attendance_today"]["status"], {"unknown", "holiday", "no_checkin"})
            with self.assertRaises(frappe.PermissionError):
                personnel_file.get_my_home("invalid-daily-work-office")
        finally:
            frappe.set_user("Administrator")

    def test_daily_work_night_window_keeps_next_morning(self):
        from datetime import date, datetime

        from asoud_erp.services.daily_work import _window

        start, end = _window(date(2026, 12, 4), {"start_time": "22:00:00", "end_time": "06:00:00"})
        self.assertEqual(start, datetime(2026, 12, 4, 22))
        self.assertEqual(end, datetime(2026, 12, 5, 6))
