"""The general person form and the personnel file edit one person, not two copies."""

import json
from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import organization, party, personnel, personnel_bank, personnel_file
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    HR_MANAGER_USER,
    PERSONNEL_USER,
    SECOND_COMPANY,
    setup_tenancy,
)
from asoud_erp.integration_tests.test_personnel_bank import card, iban, persian

PARTY = "ASOUD Party Profile"
COUNTED = (PARTY, "Employee", "ASOUD Floating Detail", "ASOUD Person Identity", "Customer", "Supplier")
#: Employee columns that belong to the personnel file only.
HR_COLUMNS = ("department", "designation", "employment_type", "date_of_joining", "reports_to", "status")


def national_code() -> str:
    body = f"{uuid4().int % 10**9:09d}"
    total = sum(int(body[i]) * (10 - i) for i in range(9)) % 11
    return body + str(total if total < 2 else 11 - total)


def ensure(doctype: str, filters: dict, values: dict) -> str:
    return frappe.db.get_value(doctype, filters, "name") or frappe.get_doc(
        {"doctype": doctype, **values}).insert(ignore_permissions=True).name


class TestPersonnelIdentityForms(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        for gender in ("Male", "Female"):
            ensure("Gender", {"name": gender}, {"gender": gender})
        frappe.db.commit()

    def setUp(self):
        super().setUp()
        # Native Designation read permission belongs to HR User, which is a
        # separate role from HR Manager on ERPNext v15.
        frappe.get_doc("User", PERSONNEL_USER).add_roles("HR User")
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, "parent_office", "")
        if not party._default_group_for_role("Employee"):
            frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": "87654321",
                            "group_name": "تفصیلی پرسنل آزمایشی", "party_role": "Employee"}).insert()
        suffix = uuid4().hex[:8]
        self.display = f"شخص آزمایشی {suffix}"
        self.unit = ensure("Department", {"department_name": f"واحد الف {suffix}", "company": self.company},
                           {"department_name": f"واحد الف {suffix}", "company": self.company})
        self.other_unit = ensure(
            "Department", {"department_name": f"واحد ب {suffix}", "company": self.company},
            {"department_name": f"واحد ب {suffix}", "company": self.company})
        title = f"کارشناس {str(uuid4().int)[:10]}"
        self.designation = organization.save_designation(self.company, title)["data"]["name"]

    # helpers -------------------------------------------------------------

    def general(self, **values) -> dict:
        """What the general person form sends: a full replacement."""
        frappe.set_user(PERSONNEL_USER)
        payload = {"company": self.company, "party_type": "Individual", "roles": ["Employee"],
                   "display_name": self.display, **values}
        if payload.get("name") and "revision" not in payload:
            payload["revision"] = party.profile_revision(frappe.get_doc(PARTY, payload["name"]))
        return party.save_party(**payload)["data"]

    def listed(self, name: str) -> dict:
        frappe.set_user(PERSONNEL_USER)
        return next(row for row in party.list_parties(self.company)["data"] if row["name"] == name)

    def file(self, name: str, user: str = HR_MANAGER_USER) -> dict:
        frappe.set_user(user)
        return personnel.get_personnel(name)["data"]

    def edit(self, name: str, values: dict, user: str = HR_MANAGER_USER) -> dict:
        revision = self.file(name, user)["revision"]
        return personnel.update_personnel(name, values, revision, str(uuid4()))["data"]

    def counts(self) -> dict:
        frappe.set_user("Administrator")
        return {doctype: frappe.db.count(doctype) for doctype in COUNTED}

    def hr_data(self, employee: str) -> dict:
        return frappe.db.get_value("Employee", employee, list(HR_COLUMNS), as_dict=True)

    def detail_title(self, name: str) -> str:
        return frappe.db.get_value("ASOUD Floating Detail",
                                   {"linked_doctype": PARTY, "linked_document": name}, "title")

    def hired(self, **values) -> dict:
        return self.general(
            identity_request_id=str(uuid4()), employee_gender="Male", birth_date="1990-01-01",
            date_of_joining="2025-01-01", department=self.unit, job_title=self.designation, **values)

    def save_again(self, name: str, **values) -> dict:
        row = self.listed(name)
        form = {key: row.get(key) for key in (
            "national_id", "mobile", "phone", "email", "website", "secondary_phone", "province", "city",
            "address_line", "postal_code", "birth_date", "employee_gender", "date_of_joining", "department",
            "job_title", "employment_type", "region", "neighborhood", "plaque", "unit", "latitude",
            "longitude")}
        form.update(display_name=row["display_name"], name=name, revision=row["profile_revision"])
        form.update(values)
        return self.general(**form)

    # the mandatory round trip ---------------------------------------------

    def test_mandatory_round_trip_between_general_form_and_personnel_file(self):
        created = self.hired(national_id=national_code(), mobile="09121111111", address_line="نشانی اول")
        name, employee = created["name"], created["employee"]
        self.assertTrue(employee)
        hr_before = self.hr_data(employee)
        rows_before = self.counts()

        opened = self.file(name)["profile"]
        self.assertEqual(opened["display_name"], self.display)
        self.assertEqual(opened["mobile"], "09121111111")
        stale = self.listed(name)["profile_revision"]

        renamed = f"{self.display} تغییر"
        new_id = national_code()
        self.edit(name, {"display_name": renamed, "national_id": new_id, "mobile": "09122222222",
                         "address_line": "نشانی دوم", "secondary_phone": "09123333333",
                         "region": "منطقه ۳", "neighborhood": "محله", "plaque": "12/1", "unit": "4",
                         "latitude": 35.7, "longitude": 51.4})
        reopened = self.listed(name)
        for key, value in (("display_name", renamed), ("national_id", new_id), ("mobile", "09122222222"),
                           ("address_line", "نشانی دوم"), ("secondary_phone", "09123333333"),
                           ("region", "منطقه ۳"), ("plaque", "12/1"), ("latitude", 35.7),
                           ("longitude", 51.4)):
            self.assertEqual(reopened[key], value, key)
        self.assertEqual(reopened["employee"], employee)
        self.assertEqual(self.detail_title(name), renamed)
        self.assertEqual(frappe.db.get_value("Employee", employee, "employee_name"), renamed)

        with self.assertRaises(frappe.TimestampMismatchError):
            self.general(name=name, mobile="09129999999", revision=stale)
        self.assertEqual(frappe.db.get_value("Employee", employee, "cell_number"), "09122222222")

        self.display = f"{renamed} دوباره"
        saved = self.save_again(
            name, display_name=self.display, mobile="09124444444", address_line="نشانی سوم",
            national_id=new_id, region="منطقه ۵",
            # A general form holding old or foreign HR values must not rewrite them.
            department=self.other_unit, job_title=None, date_of_joining="2020-01-01",
            employment_type=None)
        self.assertEqual((saved["name"], saved["employee"]), (name, employee))
        self.assertTrue(saved["profile_revision"])
        final = self.file(name)["profile"]
        for key, value in (("display_name", self.display), ("mobile", "09124444444"),
                           ("address_line", "نشانی سوم"), ("region", "منطقه ۵"), ("national_id", new_id),
                           ("latitude", 35.7), ("department", self.unit),
                           ("job_title", self.designation), ("date_of_joining", "2025-01-01")):
            self.assertEqual(final[key], value, key)
        self.assertEqual(final["employee_code"], employee)
        self.assertEqual(self.detail_title(name), self.display)
        self.assertEqual(self.hr_data(employee), hr_before)
        self.assertEqual(self.counts(), rows_before)
        self.assertEqual(frappe.db.get_value(PARTY, name, "employee"), employee)

    def test_hr_manager_without_system_manager_links_once_and_keeps_title_in_step(self):
        draft = self.general(identity_request_id=str(uuid4()))
        name = draft["name"]
        self.assertFalse(draft["employee"])
        self.assertNotIn("System Manager", frappe.get_roles(HR_MANAGER_USER))
        rows_before = self.counts()
        renamed = f"{self.display} جدید"
        result = self.edit(name, {"display_name": renamed, "employee_gender": "Female",
                                  "birth_date": "1992-02-02", "date_of_joining": "2025-02-01",
                                  "company_email": "person@example.com"})
        employee = frappe.db.get_value(PARTY, name, "employee")
        self.assertTrue(employee)
        self.assertEqual(result["profile"]["employee_code"], employee)
        self.assertEqual(frappe.db.get_value("Employee", employee, ["employee_name", "company_email"]),
                         (renamed, "person@example.com"))
        self.assertEqual(self.detail_title(name), renamed)
        self.edit(name, {"alias_name": "مستعار"})
        self.assertEqual(self.counts(), {**rows_before, "Employee": rows_before["Employee"] + 1})

    def test_review_rows_never_get_an_employee(self):
        code = national_code()
        self.general(identity_request_id=str(uuid4()), national_id=code)
        self.display = f"{self.display} دیگر"
        rows = frappe.db.count("Employee")
        review = self.hired(national_id=code)
        self.assertTrue(review["identity_review_required"])
        self.assertFalse(review["employee"])
        result = self.edit(review["name"], {"employee_gender": "Male", "birth_date": "1990-01-01",
                                            "date_of_joining": "2025-01-01"})
        self.assertFalse(result["can_complete_employment"])
        self.assertFalse(frappe.db.get_value(PARTY, review["name"], "employee"))
        self.assertEqual(frappe.db.count("Employee"), rows)

    def test_mandatory_fields_of_a_linked_person_cannot_be_cleared(self):
        name = self.hired()["name"]
        for values, text in (({"employee_gender": ""}, "جنسیت"), ({"birth_date": ""}, "تاریخ تولد"),
                             ({"date_of_joining": ""}, "تاریخ شروع")):
            with self.assertRaisesRegex(frappe.ValidationError, text):
                self.edit(name, values)
        for values, text in (({"employee_gender": ""}, "جنسیت"), ({"birth_date": ""}, "تاریخ تولد")):
            with self.assertRaisesRegex(frappe.ValidationError, text):
                self.save_again(name, **values)

    def test_both_routes_share_one_validation(self):
        name = self.hired()["name"]
        for values, text in (({"email": "bad"}, "ایمیل"), ({"phone": "123"}, "تلفن"),
                             ({"postal_code": "12"}, "کد پستی"), ({"latitude": 100, "longitude": 1}, "مختصات")):
            with self.assertRaisesRegex(frappe.ValidationError, text):
                self.edit(name, values)
            with self.assertRaisesRegex(frappe.ValidationError, text):
                self.save_again(name, **values)
        self.save_again(name, mobile="+989125555555")
        self.assertEqual(self.file(name)["profile"]["mobile"], "09125555555")

    def test_coordinates_read_as_null_until_recorded(self):
        name = self.hired()["name"]
        for row in (self.file(name)["profile"], self.listed(name)):
            self.assertIsNone(row["latitude"])
            self.assertIsNone(row["longitude"])
        self.edit(name, {"latitude": "۳۵٫۵", "longitude": "51.25"})
        self.assertEqual(self.file(name)["profile"]["latitude"], 35.5)
        self.edit(name, {"latitude": None, "longitude": None})
        self.assertIsNone(self.file(name)["profile"]["latitude"])

    def test_operational_roles_fall_back_without_touching_access_roles(self):
        name = self.hired(employee_roles=json.dumps(["فروشنده", "cashier"]))["name"]
        self.assertEqual(self.file(name)["profile"]["operational_roles"], ["فروشنده"])
        self.assertEqual(self.listed(name)["operational_roles"], ["فروشنده"])
        self.edit(name, {"operational_roles": ["صندوق", "بازاریاب"]})
        self.assertEqual(self.listed(name)["operational_roles"], ["صندوق", "بازاریاب"])
        self.assertEqual(json.loads(frappe.db.get_value(PARTY, name, "employee_roles")),
                         ["فروشنده", "cashier"])
        self.edit(name, {"operational_roles": []})
        self.assertEqual(self.file(name)["profile"]["operational_roles"], [])
        with self.assertRaisesRegex(frappe.ValidationError, "نقش عملیاتی"):
            self.edit(name, {"operational_roles": ["system_manager"]})

    def test_units_with_positions_are_selectable_and_pairs_are_checked(self):
        group = frappe.get_doc({"doctype": "Department", "department_name": f"گروه {uuid4().hex[:6]}",
                                "company": self.company, "is_group": 1}).insert().name
        name = self.hired()["name"]
        frappe.set_user("Administrator")
        chart = organization.get_chart(self.company)["data"]
        code = uuid4().hex[:8]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"], {"code": code, "title": "سرپرست گروه", "department_id": group,
                             "designation_id": self.designation, "occupants": []}]})
        # A new registration with a pair the chart places elsewhere is refused too.
        with self.assertRaisesRegex(frappe.ValidationError, "هنوز جایگاهی تعریف نشده"):
            self.hired(display_name=f"{self.display} دوم")
        frappe.set_user("Administrator")
        frappe.db.set_value("Employee", frappe.db.get_value(PARTY, name, "employee"),
                            {"department": None, "designation": None})
        frappe.set_user(HR_MANAGER_USER)
        options = personnel.get_profile_options(name)["data"]
        self.assertIn(group, [row["name"] for row in options["department"]])
        self.assertIn(group, party.get_form_options(self.company)["data"]["department"])
        with self.assertRaisesRegex(frappe.ValidationError, "هنوز جایگاهی تعریف نشده"):
            self.edit(name, {"department": self.other_unit, "job_title": self.designation})
        self.edit(name, {"department": group, "job_title": self.designation})
        with self.assertRaisesRegex(frappe.ValidationError, "هنوز جایگاهی تعریف نشده"):
            self.general(identity_request_id=str(uuid4()), display_name=f"{self.display} نو",
                         employee_gender="Male", birth_date="1990-01-01", date_of_joining="2025-01-01",
                         department=self.other_unit, position_code=code)

    def test_manager_of_a_chart_managed_person_is_read_only(self):
        name = self.hired()["name"]
        employee = frappe.db.get_value(PARTY, name, "employee")
        profile = self.file(name)["profile"]
        self.assertEqual((profile["manager_source"], profile["manager_editable"]), (None, True))
        frappe.set_user("Administrator")
        chart = organization.get_chart(self.company)["data"]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"], {"code": uuid4().hex[:8], "title": "جایگاه", "occupants": ["employee:" + employee]}]})
        profile = self.file(name)["profile"]
        self.assertEqual((profile["manager_source"], profile["manager_editable"]), ("chart", False))
        with self.assertRaisesRegex(frappe.ValidationError, "مدیر مستقیم"):
            self.edit(name, {"reports_to": self.scope["employee_a"]})

    def test_one_status_and_tenure_in_detail_list_and_header(self):
        name = self.hired()["name"]
        employee = frappe.db.get_value(PARTY, name, "employee")
        draft = self.general(identity_request_id=str(uuid4()), display_name=f"{self.display} نو")["name"]

        def views(profile):
            frappe.set_user(HR_MANAGER_USER)
            row = next(row for row in personnel.list_personnel(self.company)["data"]["rows"]
                       if row["id"] == profile)
            header = personnel_file.get_personnel_file(profile)["data"]["header"]
            return self.file(profile)["profile"], row, header

        def codes(profile):
            return [view["collaboration_status"]["code"] for view in views(profile)]

        self.assertEqual(codes(name), ["active"] * 3)
        detail, _row, header = views(name)
        self.assertEqual(detail["service_length"], header["service_length"])
        self.assertEqual(codes(draft), ["unlinked"] * 3)
        self.assertIsNone(self.file(draft)["profile"]["service_length"])
        with patch("asoud_erp.services.form_execution.exit.ended_employees", return_value={employee}):
            self.assertEqual(codes(name), ["ended"] * 3)
            detail, _row, header = views(name)
            self.assertEqual(detail["service_length"], header["service_length"])

    def test_the_employee_write_itself_refuses_a_pair_the_chart_contradicts(self):
        from asoud_erp.services.personnel_employee import write_shared

        chart = organization.get_chart(self.company)["data"]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"], {"code": uuid4().hex[:8], "title": "جایگاه", "department_id": self.unit,
                             "designation_id": self.designation, "occupants": []}]})
        name = self.hired()["name"]
        frappe.set_user("Administrator")
        with self.assertRaisesRegex(frappe.ValidationError, "هنوز جایگاهی تعریف نشده"):
            write_shared(frappe.get_doc(PARTY, name), {"department": self.other_unit})

    def test_labels_keep_ids_and_a_standalone_office_has_an_organisation(self):
        name = self.hired()["name"]
        self.edit(name, {"nationality": "Iran", "residence_country": "Iran"})
        profile = self.file(name)["profile"]
        self.assertEqual((profile["nationality"], profile["nationality_label"]), ("Iran", "ایران"))
        self.assertEqual(profile["residence_country_label"], "ایران")
        self.assertEqual(profile["organization_label"],
                         frappe.db.get_value("Company", self.company, "company_name"))
        options = personnel.get_profile_options(name)["data"]
        iran = next(row for row in options["countries"] if row["name"] == "Iran")
        self.assertEqual(iran["label"], "ایران")
        kinds = {row["name"]: row["label"] for row in options["employment_type"]}
        self.assertEqual(kinds.get("Full-time", "تمام‌وقت"), "تمام‌وقت")
        self.assertEqual(kinds.get("Intern", "کارورز"), "کارورز")
        geo = party.get_geo_options()["data"]
        self.assertEqual(len(geo["provinces"]), 31)
        self.assertEqual(geo["source"]["license"].split(",")[0], "MIT")

    def test_gender_seed_fills_only_an_empty_table(self):
        from asoud_erp.services.gender_seed import ensure_genders

        frappe.db.delete("Gender")
        ensure_genders()
        ensure_genders()
        self.assertEqual(sorted(frappe.get_all("Gender", pluck="name")), ["Female", "Male", "Other"])
        frappe.db.delete("Gender", {"name": "Other"})
        ensure_genders()
        self.assertFalse(frappe.db.exists("Gender", "Other"))

    def test_general_form_names_the_hr_values_it_did_not_apply(self):
        created = self.hired(mobile="09121111111")
        self.assertEqual(created["ignored_fields"], [])
        name, employee = created["name"], created["employee"]
        self.assertEqual(self.save_again(name)["ignored_fields"], [])
        frappe.set_user("Administrator")
        code, other_code = uuid4().hex[:8], uuid4().hex[:8]
        chart = organization.get_chart(self.company)["data"]
        organization.save_chart({"company": self.company, "revision": chart["revision"], "rows": [
            *chart["rows"],
            {"code": code, "title": "جایگاه", "department_id": self.unit, "designation_id": self.designation,
             "occupants": ["employee:" + employee]},
            {"code": other_code, "title": "جایگاه دیگر", "department_id": self.other_unit, "occupants": []}]})
        hr_before = self.hr_data(employee)
        row = self.listed(name)
        self.assertEqual(row["position_code"], code)
        # The same values written as titles, Persian digits or omitted are not a change.
        for values in ({"position_code": code},
                       {"department": frappe.db.get_value("Department", self.unit, "department_name"),
                        "job_title": None, "date_of_joining": "۲۰۲۵-۰۱-۰۱", "employment_type": ""}):
            self.assertEqual(self.save_again(name, **values)["ignored_fields"], [], values)
        saved = self.save_again(name, department=self.other_unit, job_title="عنوان دیگر",
                                date_of_joining="2020-01-01", employment_type="Intern",
                                position_code=other_code)
        self.assertEqual(saved["ignored_fields"], [
            "department", "job_title", "employment_type", "date_of_joining", "position_code"])
        self.assertEqual(self.hr_data(employee), hr_before)
        self.assertEqual(self.listed(name)["position_code"], code)

    def test_unticking_employee_does_not_remove_a_linked_person(self):
        created = self.hired()
        name = created["name"]
        row = self.listed(name)
        saved = self.save_again(name, roles=["Other"], first_name=None, last_name=None)
        self.assertEqual(saved["ignored_fields"], ["roles"])
        self.assertEqual(sorted(saved["roles"]), ["Employee", "Other"])
        self.assertEqual(sorted(self.listed(name)["roles"]), ["Employee", "Other"])
        frappe.set_user(HR_MANAGER_USER)
        self.assertIn(name, [item["id"] for item in personnel.list_personnel(self.company)["data"]["rows"]])
        self.assertEqual(self.listed(name)["employee"], row["employee"])
        draft = self.general(identity_request_id=str(uuid4()), display_name=f"{self.display} نو")["name"]
        plain = self.general(name=draft, display_name=f"{self.display} نو", roles=["Other"])
        self.assertEqual((plain["roles"], plain["ignored_fields"]), (["Other"], []))

    def test_a_replayed_registration_has_the_same_response_shape(self):
        request_id = str(uuid4())
        first = self.general(identity_request_id=request_id)
        replay = self.general(identity_request_id=request_id)
        self.assertEqual((replay["name"], replay["ignored_fields"]), (first["name"], []))

    def test_changed_bank_numbers_follow_the_shared_rules(self):
        name = self.general(identity_request_id=str(uuid4()))["name"]
        good_iban, good_card = iban("017"), card("603799")
        for values in ({"iban": good_iban[:-1] + str((int(good_iban[-1]) + 1) % 10)},
                       {"card_number": "6037990000000000"}, {"account_number": "12ab34"}):
            with self.assertRaises(frappe.ValidationError) as general_form:
                self.save_again(name, **values)
            frappe.set_user(PERSONNEL_USER)
            revision = personnel_bank.get_bank_details(name)["data"]["revision"]
            with self.assertRaises(frappe.ValidationError) as bank_form:
                personnel_bank.save_bank_details(name, revision=revision, **values)
            self.assertEqual(str(general_form.exception), str(bank_form.exception), values)
        self.save_again(name, iban=persian(f"{good_iban[2:6]} {good_iban[6:]}"),
                        card_number=persian(good_card), account_number="۰۰۱۲ ۳۴۵")
        self.assertEqual(frappe.db.get_value(PARTY, name, ["iban", "card_number", "account_number"]),
                         (good_iban, good_card, "0012345"))

    def test_an_unchanged_legacy_bank_value_does_not_block_other_edits(self):
        name = self.general(identity_request_id=str(uuid4()))["name"]
        legacy = {"bank_name": "بانک قدیمی", "iban": "IR12-OLD", "card_number": "1234",
                  "account_number": "ABC 1"}
        frappe.db.set_value(PARTY, name, dict(legacy))
        columns = list(legacy)
        for values in (legacy, {**legacy, "card_number": "۱۲۳۴", "account_number": "ABC1"}, {}):
            self.save_again(name, address_line="نشانی تازه", **values)
            self.assertEqual(frappe.db.get_value(PARTY, name, columns, as_dict=True), legacy, values)
        with self.assertRaisesRegex(frappe.ValidationError, "شماره حساب"):
            self.save_again(name, account_number="ABC2")

    def test_two_companies_stay_isolated(self):
        other = self.scope["personnel_b"]
        rows = self.counts()
        before = frappe.db.get_value(PARTY, other, ["display_name", "modified"])
        for user in (HR_MANAGER_USER, PERSONNEL_USER):
            frappe.set_user(user)
            with self.assertRaises(frappe.PermissionError):
                personnel.get_personnel(other)
            with self.assertRaises(frappe.PermissionError):
                personnel.update_personnel(other, {"mobile": "09126666666"}, "x", str(uuid4()))
        frappe.set_user(PERSONNEL_USER)
        with self.assertRaises(frappe.PermissionError):
            party.save_party(name=other, company=SECOND_COMPANY, party_type="Individual",
                             display_name="تغییر غیرمجاز", roles=["Employee"])
        with self.assertRaises(frappe.PermissionError):
            party.list_parties(SECOND_COMPANY)
        self.assertEqual(frappe.db.get_value(PARTY, other, ["display_name", "modified"]), before)
        self.assertEqual(self.counts(), rows)
