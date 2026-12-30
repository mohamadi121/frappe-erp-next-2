"""Login, first-run onboarding, system administrator, roles, audit and HR onboarding on a real site."""

import json
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate
from frappe.utils.password import check_password

from asoud_erp.api.v1 import (
    account_security,
    directives,
    first_office_setup,
    hr,
    hr_onboarding,
    onboarding,
    party,
    personnel,
    personnel_file,
    role_management,
    session,
    setup,
    user_access,
)
from asoud_erp.integration_tests import legacy_access_fixture
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase, _employee, _user
from asoud_erp.integration_tests.tenancy import setup_tenancy
from asoud_erp.services import account_recovery, account_state, office_access, system_admin
from asoud_erp.services.delegation import DELEGATE_ROLE, OFFICE_CREATOR_ROLE
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.request_access import company_access

ADMIN = "asoud.lo-admin@example.com"
ADMIN2 = "asoud.lo-admin2@example.com"
HR_USER = "asoud.lo-hr@example.com"
PLAIN = "asoud.lo-plain@example.com"
CREATOR = "asoud.lo-creator@example.com"
OFFICE_MGR = "asoud.lo-officemgr@example.com"
DELEGATE = "asoud.lo-delegate@example.com"
NEWBIE = "asoud.lo-newbie@example.com"
STRONG = "Correct-Horse-Battery-9"
STRONGER = "Another-Long-Passphrase-42"
DIGITS_MOBILE = "۰۹۱۲۳۴۵۶۷۸۹"


def clear_office_state():
    """The shared site may already contain saved offices; these tests control the bootstrap state."""
    frappe.db.sql("update `tabASOUD Company Setup` set office_saved=0")
    settings = frappe.get_single("ASOUD Settings")
    settings.first_office_company = None
    settings.save(ignore_permissions=True)


def audit(action, **filters):
    return frappe.get_all("ASOUD Security Audit", filters={"action": action, **filters},
                          fields=["actor", "result", "target", "details", "occurred_on", "source"])


LO_PERSON_NATIONAL_IDS = ("0013542419",)


def purge_leftovers():
    """Rows an earlier (possibly interrupted) run committed; keeps every run starting from the same state."""
    frappe.set_user("Administrator")
    if frappe.db.table_exists("ASOUD Office Role Assignment"):
        frappe.db.delete("ASOUD Office Role Assignment", {"user": ["like", "asoud.lo-%"]})
    if frappe.db.table_exists("ASOUD Access Assignment"):
        frappe.db.delete("ASOUD Access Assignment", {"user": ["like", "asoud.lo-%"]})
    for name in frappe.get_all("ASOUD Role Definition", filters={"name": ["like", "LO%"]}, pluck="name"):
        frappe.delete_doc("ASOUD Role Definition", name, force=True, ignore_permissions=True)
    for name in frappe.get_all("Role Profile", filters={"name": ["like", "ASOUD:LO%"]}, pluck="name"):
        frappe.db.set_value("User", {"role_profile_name": name}, "role_profile_name", None)
        frappe.delete_doc("Role Profile", name, force=True, ignore_permissions=True)
    for name in frappe.get_all("Employee", filters={"user_id": ["like", "asoud.lo-%"]}, pluck="name"):
        if frappe.db.get_value("Employee", name, "user_id") != HR_USER:
            frappe.db.set_value("Employee", name, "user_id", None)
            try:
                frappe.delete_doc("Employee", name, force=True, ignore_permissions=True)
            except Exception:
                frappe.db.rollback()
    profiles = frappe.get_all("ASOUD Party Profile", or_filters=[["user", "like", "asoud.lo-%"],
                                                                ["national_id", "in", LO_PERSON_NATIONAL_IDS]],
                              pluck="name")
    for name in profiles:
        try:
            frappe.delete_doc("ASOUD Party Profile", name, force=True, ignore_permissions=True)
        except Exception:
            frappe.db.rollback()
    for name in frappe.get_all("User", filters={"name": ["like", "asoud.lo-%"]}, pluck="name"):
        if name in (ADMIN, ADMIN2, HR_USER, PLAIN, CREATOR, OFFICE_MGR, DELEGATE, NEWBIE):
            continue
        try:
            frappe.delete_doc("User", name, force=True, ignore_permissions=True)
        except Exception:
            frappe.db.rollback()
    frappe.db.commit()


def fresh_user(email, roles):
    """The account with exactly these roles, enabled, with no mobile number left over."""
    _user(email, roles)
    frappe.db.set_value("User", email, {"enabled": 1, "user_type": "System User", "mobile_no": None,
                                        "phone": None}, update_modified=False)
    frappe.db.delete("Has Role", {"parent": email, "parenttype": "User"})
    for idx, role in enumerate(roles, start=1):
        frappe.get_doc({"doctype": "Has Role", "parent": email, "parenttype": "User", "parentfield": "roles",
                        "role": role, "idx": idx}).db_insert()
    frappe.db.delete("ASOUD Account State", {"user": email})
    frappe.clear_cache(user=email)
    return email


class LoginOnboardingBase(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        purge_leftovers()
        for role in (OFFICE_CREATOR_ROLE, DELEGATE_ROLE):
            if not frappe.db.exists("Role", role):
                frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 0}).insert()
        fresh_user(ADMIN, ["System Manager"])
        fresh_user(ADMIN2, ["System Manager"])
        from frappe.permissions import add_user_permission

        # Preserve existing personal restrictions before explicit site designation;
        # designation suspends them reversibly rather than limiting the site owner.
        add_user_permission('Company', cls.company, ADMIN, ignore_permissions=True)
        add_user_permission('Company', cls.company, ADMIN2, ignore_permissions=True)
        system_admin.bootstrap(ADMIN, "Explicit integration fixture")
        system_admin.bootstrap(ADMIN2, "Explicit integration fixture")
        # ERPNext strips the Employee role from accounts without a personnel file, so the plain accounts
        # carry another desk role; the HR lead is a real employee of the office.
        fresh_user(HR_USER, ["HR Manager"])
        fresh_user(PLAIN, ["Sales User"])
        fresh_user(CREATOR, ["Stock User", OFFICE_CREATOR_ROLE])
        fresh_user(OFFICE_MGR, ["Accounts Manager"])
        fresh_user(DELEGATE, ["Accounts User", DELEGATE_ROLE])
        fresh_user(NEWBIE, ["Stock User"])
        _employee(HR_USER, "HR Lead")
        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        purge_leftovers()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        clear_office_state()

    def login(self, user):
        frappe.set_user(user)


class TestLoginStateAndFirstRun(LoginOnboardingBase):
    def test_keyed_admin_created_before_office_is_completed_by_first_office(self):
        from asoud_erp.services import person_identity
        from asoud_erp.services.onboarding import mark_first_office

        self.login(ADMIN)
        profile = onboarding.save_admin_profile(
            "مریم", "راه‌اندازی", identity_request_id=str(uuid4()),
        )["data"]["person"]
        row = frappe.get_doc("ASOUD Party Profile", profile)
        self.assertFalse(row.company)
        self.assertEqual(session.login_state()["data"]["next"]["route"], "create-first-office")
        self.assertEqual(row.identity_request_hash, person_identity._first_office_marker(ADMIN))
        with self.assertRaises(frappe.ValidationError):
            personnel_file.get_my_personnel_file()
        # Exercise the actual post-create hook with an isolated, existing
        # Company fixture: native company insertion may commit mid-test.
        office = self.company
        frappe.set_user("Administrator")
        if not frappe.db.exists("ASOUD Company Setup", office):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": office,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", office, {"office_saved": 1, "parent_office": "ندارد"})
        self.login(ADMIN)
        mark_first_office(office, ADMIN)
        row = frappe.get_doc("ASOUD Party Profile", profile)
        self.assertEqual(row.company, office)
        self.assertTrue(row.person_identity)
        after = personnel_file.get_my_personnel_file()["data"]
        self.assertEqual(after["profile_id"], profile)
        self.assertEqual(after["header"]["company"], office)
        code = after["header"]["shared_person_code"]
        self.assertTrue(code.isdigit())
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", code, "linked_document"), profile)
        self.assertFalse(row.person_identity.startswith("ASOUD-PERSON-"))
        self.assertFalse(after["header"]["linked"])
        self.assertFalse(after["detail"]["can_complete_employment"])
        self.assertFalse(frappe.has_permission("Employee", "create"))

        self.login("Administrator")
        revision = party.get_party(company=office, name=profile)["data"]["profile_revision"]
        completed = party.save_party(
            name=profile, display_name="مریم راه‌اندازی ویرایش‌شده", party_type="Individual",
            company=office, roles=["Employee"], employee_gender="Female",
            birth_date="1990-05-01", date_of_joining=nowdate(), revision=revision,
        )["data"]
        self.assertEqual(completed["name"], profile)
        self.login(ADMIN)
        current = personnel_file.get_my_personnel_file()["data"]
        self.assertEqual(current["profile_id"], profile)
        self.assertTrue(current["header"]["linked"])
        self.assertEqual(current["header"]["shared_person_code"], completed["shared_person_code"])
        self.assertEqual(current["header"]["shared_person_code"], code)
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": profile,
        }), 1)
        self.assertFalse(frappe.db.get_value("Employee", current["header"]["employee_code"], "user_id"))
        self.login("Administrator")
        contracts = personnel_file.save_contract(profile, nowdate(), "پیش‌نویس آزمایشی")["data"]
        self.assertEqual(contracts[0]["state"], "draft")
        self.login(ADMIN)
        self.assertEqual(personnel_file.get_my_personnel_file()["data"]["contracts"][0]["name"],
                         contracts[0]["name"])

    def test_keyed_first_admin_profile_keeps_one_shared_identity(self):
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, {"office_saved": 1, "parent_office": "ندارد"})
        frappe.db.set_single_value("ASOUD Settings", "first_office_company", self.company)
        frappe.set_user(ADMIN)
        params = dict(first_name="مریم", last_name="آزمایشی",
                      identity_request_id=str(uuid4()))
        first = onboarding.save_admin_profile(**params)["data"]
        second = onboarding.save_admin_profile(**(params | {"identity_request_id": str(uuid4())}))["data"]
        self.assertEqual(first["person"], second["person"])
        code = personnel_file.get_my_personnel_file()["data"]["header"]["shared_person_code"]
        self.assertTrue(code.isdigit())
        self.assertEqual(first["mobile"], "")
        self.assertTrue(session.login_state()["data"]["admin_profile_complete"])
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", code, "detail_type"), "Employee")
        people = party.list_parties(self.company, search=code, role="Employee")["data"]
        rows = [row for row in people if row["name"] == first["person"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["shared_person_code"], code)
        self.assertNotIn("Employee", rows[0]["roles"])
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": first["person"],
        }), 1)
        self.assertTrue(frappe.db.get_value("ASOUD Party Profile", first["person"], "person_identity"))
        self.assertFalse(frappe.db.exists("Employee", {"user_id": ADMIN}))

    def test_explicit_retry_completes_unambiguous_legacy_first_office_owner(self):
        office = self.company
        self.login(ADMIN)
        profile = onboarding.save_admin_profile("مریم", "صاحب دفتر")["data"]["person"]
        self.login("Administrator")
        if not frappe.db.exists("ASOUD Company Setup", office):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": office,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", office, {
            "office_saved": 1, "parent_office": "ندارد", "office_admin": ADMIN,
        })
        frappe.db.set_single_value("ASOUD Settings", "first_office_company", office)
        frappe.db.set_single_value("ASOUD Settings", "first_office_created_by", ADMIN)
        frappe.db.set_value("ASOUD Party Profile", profile, {
            "company": office, "identity_request_key": None, "identity_request_hash": None,
            "identity_review_required": 0,
        })
        self.login(ADMIN)
        self.assertIsNone(personnel_file.get_my_personnel_file()["data"]["header"]["shared_person_code"])
        for _ in range(2):
            self.assertEqual(onboarding.save_admin_profile("مریم", "صاحب دفتر")["data"]["person"], profile)
        code = personnel_file.get_my_personnel_file()["data"]["header"]["shared_person_code"]
        self.assertTrue(code.isdigit())
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": profile,
        }), 1)

    def test_admin_own_file_uses_standard_personnel_without_employee(self):
        frappe.set_user(ADMIN)
        identity = onboarding.save_admin_profile("مریم", "احمدی", DIGITS_MOBILE)["data"]
        profile = identity["person"]
        self.assertTrue(session.login_state()["data"]["admin_profile_complete"])
        self.assertFalse(frappe.db.exists("Employee", {"user_id": ADMIN}))
        home = personnel_file.get_my_home()["data"]
        self.assertEqual(home["name"], "مریم احمدی")
        self.assertEqual(home["profile_id"], profile)
        frappe.set_user("Administrator")
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, {"office_saved": 1, "parent_office": "ندارد"})
        # Emulate a deployed first office and an older Party without an identity marker.
        frappe.db.set_value("ASOUD Party Profile", profile, {
            "identity_request_key": None, "identity_request_hash": None, "company": self.company,
            "identity_review_required": 0, "identity_review_national_id": None,
        })
        frappe.db.set_single_value("ASOUD Settings", "first_office_company", self.company)
        frappe.db.set_single_value("ASOUD Settings", "first_office_created_by", ADMIN)
        frappe.db.set_value("ASOUD Company Setup", self.company, "office_admin", ADMIN)
        self.login(ADMIN)
        with mock.patch.object(frappe, "request", SimpleNamespace(method="GET")):
            data = personnel_file.get_my_personnel_file(complete_first_office=True)["data"]
            self.assertIsNone(data["header"]["shared_person_code"])
        with mock.patch.object(frappe, "request", SimpleNamespace(method="POST")):
            data = personnel_file.get_my_personnel_file(complete_first_office=True)["data"]
            self.assertIsNone(data["header"]["shared_person_code"])
            self.assertFalse(frappe.db.get_value("ASOUD Party Profile", profile, "person_identity"))
            self.assertFalse(data["detail"]["can_edit"])
            self.assertFalse(data["detail"]["can_add_portrait"])
            self.assertEqual(
                personnel_file.get_my_personnel_file(complete_first_office=True)["data"]["header"]["shared_person_code"],
                data["header"]["shared_person_code"],
            )
        self.assertEqual(frappe.db.count("ASOUD Party Profile", {"user": ADMIN}), 1)
        self.login("Administrator")
        before = frappe.db.get_value("User", ADMIN, ["first_name", "last_name", "enabled", "user_type"])
        roles = frappe.get_roles(ADMIN)
        # The administrator can manage the same record from the HR list.
        data = personnel_file.get_personnel_file(profile)["data"]
        match = [row for row in personnel.list_personnel(self.company)["data"]["rows"] if row["id"] == profile]
        self.assertEqual(len(match), 1)
        code = match[0]["shared_person_code"]
        self.assertIsNone(code)
        self.assertEqual(data["detail"]["profile"]["id"], profile)
        self.assertTrue(data["detail"]["can_add_portrait"])
        self.assertEqual(data["header"]["status"], "")
        self.assertIsNone(data["header"]["employee_code"])
        self.assertFalse(data["header"]["linked"])

        personnel.update_personnel(profile, {
            "display_name": "مریم احمدی نیا", "father_name": "علی", "address_line": "تهران",
            "postal_code": "۱۲۳۴۵۶۷۸۹۰",
        }, data["revision"], request_id=str(uuid4()))
        self.assertEqual(frappe.db.get_value("User", ADMIN, ["first_name", "last_name", "enabled", "user_type"]), before)
        self.assertEqual(frappe.get_roles(ADMIN), roles)
        self.login(ADMIN)
        self.assertTrue(session.login_state()["data"]["is_system_admin"])
        self.assertEqual(personnel_file.get_my_home()["data"]["name"], "مریم احمدی نیا")
        file = personnel_file.get_my_personnel_file()["data"]
        self.assertEqual(file["profile_id"], profile)
        self.assertTrue(file.pop("admin_identity"))
        self.assertEqual(file["header"]["shared_person_code"], code)
        self.assertEqual(file["personal"]["father_name"], "علی")
        self.assertEqual(file["personal"]["postal_code"], "1234567890")
        managed_file = personnel_file.get_personnel_file(profile)["data"]
        self.assertTrue(managed_file["can_edit"])
        self.assertFalse(file["can_edit"])
        self.assertTrue(managed_file["detail"]["can_add_records"])
        flags = {key: False for key in ("can_edit", "can_add_records", "can_add_portrait",
                                        "can_remove_portrait", "can_complete_employment")}
        self.assertEqual({**managed_file, "can_edit": False, "detail": {**managed_file["detail"], **flags}}, file)
        with self.assertRaises(frappe.ValidationError):
            onboarding.save_admin_profile("مریم", "احمدی نیا", DIGITS_MOBILE,
                                          personal_details={"role": "System Manager"})
        frappe.set_user(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_my_personnel_file()
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_personnel_file(profile)

    def test_non_admin_gets_no_office_message_never_first_office(self):
        self.login(PLAIN)
        state = session.login_state()["data"]
        self.assertFalse(state["is_system_admin"])
        self.assertEqual(state["next"]["route"], "no-office")
        self.assertIn("هنوز دسترسی به دفتر کاری", state["next"]["message"])
        self.assertFalse(state["capabilities"]["create_office"])

    def test_admin_is_recognised_by_role_and_routed_to_first_office(self):
        self.login(ADMIN)
        onboarding.save_admin_profile(first_name="علی", last_name="رضایی", mobile="09123456789")
        state = session.login_state()["data"]
        self.assertTrue(state["is_system_admin"])
        self.assertEqual(state["scope"], "global")
        self.assertEqual(state["next"]["route"], "create-first-office")
        self.assertFalse(state["first_office_exists"])
        self.assertTrue(state["capabilities"]["manage_roles"])

    def test_temporary_password_precedes_everything(self):
        account_state.set_must_change(ADMIN, True, expires_in_hours=24)
        self.login(ADMIN)
        self.assertEqual(session.login_state()["data"]["next"]["route"], "change-password")

    def test_non_admin_cannot_reach_first_office_or_admin_profile(self):
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            onboarding.create_first_office(office_type="Legal", company_name="Sneaky Office")
        with self.assertRaises(frappe.PermissionError):
            onboarding.save_admin_profile(first_name="علی", last_name="رضایی", mobile="09123456789")
        with self.assertRaises(frappe.PermissionError):
            onboarding.get_admin_profile()
        self.assertTrue(audit("onboarding.denied", actor=PLAIN))

    def test_first_office_created_once_and_admin_linked(self):
        self.login(ADMIN)
        before = frappe.db.count("Company")
        name = "ASOUD First Office LO " + frappe.generate_hash(length=5)
        first = onboarding.create_first_office(office_type="Legal", company_name=name)["data"]
        self.assertTrue(first["created"])
        company = first["office"]["company"]
        self.assertEqual(frappe.db.count("Company"), before + 1)
        self.assertTrue(frappe.db.exists("User Permission", {
            "user": ADMIN, "allow": "Company", "for_value": company, "apply_to_all_doctypes": 1,
        }))
        again = onboarding.create_first_office(office_type="Legal", company_name="Another Name Entirely")["data"]
        self.assertFalse(again["created"])
        self.assertTrue(again["already_exists"])
        self.assertEqual(again["office"]["company"], company)
        self.assertEqual(frappe.db.count("Company"), before + 1)
        settings = frappe.get_single("ASOUD Settings")
        self.assertEqual(settings.first_office_company, company)
        self.assertEqual(settings.first_office_created_by, ADMIN)
        self.assertEqual(frappe.db.get_value("ASOUD Company Setup", company, "office_admin"), ADMIN)
        state = session.login_state()["data"]
        self.assertTrue(state["first_office_exists"])
        self.assertEqual(state["next"]["route"], "home")
        self.assertIn(company, [o["id"] for o in state["offices"]])
        self.assertEqual(len(audit("office.create_first", result="success", target=company)), 1)

    def test_admin_profile_validation_persian_digits_and_no_duplicates(self):
        self.login(ADMIN)
        onboarding.create_first_office(office_type="Legal", company_name="ASOUD Profile Office LO")
        users = frappe.db.count("User")
        employees = frappe.db.count("Employee")
        details = frappe.db.count("ASOUD Floating Detail")
        for kwargs in ({"mobile": "12345"}, {"mobile": "09123456789", "national_id": "0013542418"},
                       {"mobile": "09123456789", "email": "not-an-email"}):
            with self.assertRaises(frappe.ValidationError):
                onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", **kwargs)
        result = onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", mobile=DIGITS_MOBILE,
                                               national_id="۰۰۱۳۵۴۲۴۱۹", email="Contact@Example.com")["data"]
        self.assertEqual(result["mobile"], "09123456789")
        self.assertEqual(result["national_id"], "0013542419")
        self.assertEqual(result["email"], "contact@example.com")
        self.assertFalse(result["mobile_verified"])
        self.assertFalse(result["email_verified"])
        person = result["person"]
        again = onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", mobile="09123456789")["data"]
        self.assertEqual(again["person"], person)
        self.assertEqual(frappe.db.count("ASOUD Party Profile", {"user": ADMIN}), 1)
        self.assertEqual(frappe.db.count("User"), users)
        self.assertEqual(frappe.db.count("Employee"), employees)
        self.assertEqual(frappe.db.count("ASOUD Floating Detail"), details + 1)
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": person,
        }), 1)
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", person, "user"), ADMIN)
        self.assertNotIn("System Manager", [r.role for r in frappe.get_doc("User", ADMIN).roles if r.role != "System Manager"])
        self.assertEqual(session.login_state()["data"]["next"]["route"], "home")
        company = frappe.db.get_single_value("ASOUD Settings", "first_office_company")
        frappe.get_doc({"doctype": "Fiscal Year", "year": "LO " + frappe.generate_hash(length=12),
                        "year_start_date": "2041-01-01", "year_end_date": "2041-12-31",
                        "companies": [{"company": company}]}).insert(ignore_permissions=True)
        first_office_setup.complete(company)
        self.assertEqual(session.login_state()["data"]["next"]["route"], "home")

    def test_optional_admin_profile_does_not_block_office_and_setup(self):
        self.login(ADMIN)
        self.assertEqual(session.login_state()["data"]["next"]["route"], "create-first-office")
        company = onboarding.create_first_office(
            office_type="Legal", company_name="ASOUD Profile First LO " + frappe.generate_hash(length=5)
        )["data"]["office"]["company"]
        self.assertEqual(session.login_state()["data"]["next"]["route"], "home")
        onboarding.save_admin_profile(first_name="علی", last_name="رضایی", mobile="09123456789")
        self.assertEqual(session.login_state()["data"]["next"], {
            "route": "home", "office": company, "message": None})

    def test_completed_onboarding_cannot_change_account_mobile(self):
        self.login(ADMIN)
        onboarding.create_first_office(office_type="Legal", company_name="ASOUD Verify Office LO")
        onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", mobile="09123456789")
        frappe.db.set_value("ASOUD Account State", ADMIN, "mobile_verified", 1)
        onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", mobile="09351112233")
        self.assertTrue(account_state.get(ADMIN)["mobile_verified"])
        self.assertEqual(frappe.db.get_value("User", ADMIN, "mobile_no"), "09123456789")

    def test_duplicate_mobile_of_another_account_is_refused(self):
        frappe.db.set_value("User", PLAIN, "mobile_no", "09121110000")
        self.login(ADMIN)
        with self.assertRaises(frappe.ValidationError):
            onboarding.save_admin_profile(first_name="مریم", last_name="احمدی", mobile="۰۹۱۲۱۱۱۰۰۰۰")


class TestChangePassword(LoginOnboardingBase):
    def setUp(self):
        super().setUp()
        from frappe.utils.password import update_password

        update_password(PLAIN, "Initial-Password-123")

    def other_session(self, user):
        frappe.db.sql("delete from tabSessions where sid=%s", ("other-sid-" + user,))
        frappe.db.sql("insert into tabSessions (sid, user, lastupdate, sessiondata, status) values (%s,%s,now(),%s,'Active')",
                      ("other-sid-" + user, user, "{}"))

    def test_policy_and_current_password_checks(self):
        self.login(PLAIN)
        for current, new, repeat in (("wrong-current-1", STRONG, STRONG), ("Initial-Password-123", "short", "short"),
                                     ("Initial-Password-123", STRONG, "different-repeat-1"),
                                     ("Initial-Password-123", "Initial-Password-123", "Initial-Password-123")):
            with self.assertRaises(frappe.ValidationError):
                account_security.change_password(current, new, repeat)
        self.assertTrue(check_password(PLAIN, "Initial-Password-123"))

    def test_success_changes_hash_clears_temp_flag_and_revokes_other_sessions(self):
        account_state.set_must_change(PLAIN, True, expires_in_hours=24)
        self.other_session(PLAIN)
        self.login(PLAIN)
        result = account_security.change_password("Initial-Password-123", STRONG, STRONG)["data"]
        self.assertTrue(result["changed"])
        self.assertTrue(check_password(PLAIN, STRONG))
        with self.assertRaises(frappe.AuthenticationError):
            check_password(PLAIN, "Initial-Password-123")
        self.assertFalse(account_state.must_change_password(PLAIN))
        self.assertFalse(frappe.db.exists("Sessions", "other-sid-" + PLAIN))
        events = audit("auth.password_change", actor=PLAIN)
        self.assertTrue(events)
        for event in events:
            self.assertNotIn(STRONG, event.details or "")
            self.assertNotIn("Initial-Password-123", event.details or "")

    def test_failed_attempts_are_rate_limited_even_with_the_right_password(self):
        self.login(PLAIN)
        frappe.cache.delete_value(f"asoud_pwchange_failures:{PLAIN}")
        for _ in range(5):
            with self.assertRaises(frappe.ValidationError):
                account_security.change_password("nope-nope-nope-1", STRONG, STRONG)
        with self.assertRaises(frappe.ValidationError) as ctx:
            account_security.change_password("Initial-Password-123", STRONG, STRONG)
        self.assertIn("تلاش", str(ctx.exception))
        self.assertTrue(check_password(PLAIN, "Initial-Password-123"))
        frappe.cache.delete_value(f"asoud_pwchange_failures:{PLAIN}")

    def test_guest_cannot_change_a_password(self):
        frappe.set_user("Guest")
        with self.assertRaises(frappe.AuthenticationError):
            account_security.change_password("a", STRONG, STRONG)


class TestRecovery(LoginOnboardingBase):
    def setUp(self):
        super().setUp()
        from frappe.utils.password import update_password

        update_password(PLAIN, "Initial-Password-123")
        for key in ("asoud_recovery_id:" + PLAIN, "asoud_recovery_confirm:" + PLAIN, "asoud_recovery_ip:"):
            frappe.cache.delete_value(key)
        frappe.set_user("Guest")

    def request(self, identifier):
        sent = {}

        def fake_send(**kwargs):
            sent.update(kwargs)

        with mock.patch.object(account_recovery, "recovery_available", return_value=True), \
                mock.patch("frappe.sendmail", side_effect=fake_send):
            answer = account_security.request_password_reset(identifier)["data"]
        return answer, sent

    def code_from(self, sent):
        import re
        return re.search(r"<b dir='ltr'>([A-Z0-9]+)</b>", sent["message"]).group(1)

    def test_unknown_and_known_accounts_get_the_same_answer(self):
        known, sent = self.request(PLAIN)
        unknown, none_sent = self.request("nobody-here@example.com")
        self.assertEqual(known, unknown)
        self.assertTrue(sent)
        self.assertFalse(none_sent)

    def test_reset_with_code_sets_password_and_burns_the_code(self):
        _, sent = self.request(PLAIN)
        code = self.code_from(sent)
        stored = frappe.get_all("ASOUD Account Token", filters={"user": PLAIN}, fields=["token_hash", "salt"])[0]
        self.assertNotIn(code, json.dumps(stored))
        with self.assertRaises(frappe.ValidationError):
            account_security.confirm_password_reset(PLAIN, "WRONGCODE1", STRONG, STRONG)
        with self.assertRaises(frappe.ValidationError):
            account_security.confirm_password_reset(PLAIN, code, "short", "short")
        result = account_security.confirm_password_reset(PLAIN, code.lower(), STRONG, STRONG)["data"]
        self.assertTrue(result["changed"])
        self.assertTrue(check_password(PLAIN, STRONG))
        with self.assertRaises(frappe.ValidationError):
            account_security.confirm_password_reset(PLAIN, code, STRONGER, STRONGER)
        self.assertTrue(audit("auth.password_reset_complete", actor=PLAIN))

    def test_reset_works_when_the_token_carries_a_default_company(self):
        name = frappe.db.get_value("Company", {}, "name")
        self.assertTrue(name)
        previous = frappe.db.get_default("company")
        try:
            frappe.db.set_default("company", name)
            _, sent = self.request(PLAIN)
            code = self.code_from(sent)
            stored = frappe.get_all("ASOUD Account Token", filters={"user": PLAIN, "purpose": "password_reset"},
                                    fields=["company"])[0]
            self.assertEqual(stored.company, name)
            result = account_security.confirm_password_reset(PLAIN, code, STRONG, STRONG)["data"]
            self.assertTrue(result["changed"])
            self.assertTrue(check_password(PLAIN, STRONG))
        finally:
            if previous:
                frappe.db.set_default("company", previous)
            else:
                frappe.defaults.clear_default("company", parent="__default")

    def test_expired_code_and_too_many_wrong_attempts_are_refused(self):
        _, sent = self.request(PLAIN)
        code = self.code_from(sent)
        name = frappe.get_all("ASOUD Account Token", filters={"user": PLAIN}, pluck="name")[0]
        frappe.db.set_value("ASOUD Account Token", name, "expires_on", add_days(nowdate(), -1))
        with self.assertRaises(frappe.ValidationError):
            account_security.confirm_password_reset(PLAIN, code, STRONG, STRONG)
        _, sent = self.request(PLAIN)
        code = self.code_from(sent)
        for _ in range(5):
            with self.assertRaises(frappe.ValidationError):
                account_security.confirm_password_reset(PLAIN, "AAAAAAAAAA", STRONG, STRONG)
            frappe.cache.delete_value("asoud_recovery_confirm:" + PLAIN)
        with self.assertRaises(frappe.ValidationError):
            account_security.confirm_password_reset(PLAIN, code, STRONG, STRONG)
        self.assertTrue(check_password(PLAIN, "Initial-Password-123"))

    def test_recovery_status_reports_false_without_outgoing_email(self):
        with mock.patch.object(account_recovery, "recovery_available", return_value=False):
            self.assertFalse(account_security.recovery_status()["data"]["available"])

    def test_disabled_and_system_accounts_are_never_recoverable(self):
        frappe.db.set_value("User", NEWBIE, "enabled", 0)
        self.assertIsNone(account_recovery.find_user(NEWBIE))
        self.assertIsNone(account_recovery.find_user("Administrator"))


class TestSystemAdminRules(LoginOnboardingBase):
    def test_native_manager_is_not_designated_by_login_or_role_grant(self):
        doc = frappe.get_doc('User', PLAIN)
        doc.append('roles', {'role': 'System Manager'})
        doc.save(ignore_permissions=True)
        self.assertFalse(system_admin.is_system_admin(PLAIN))
        self.login(PLAIN)
        self.assertFalse(session.login_state()['data']['is_system_admin'])
        with self.assertRaises(frappe.PermissionError):
            system_admin.set_designation(PLAIN, True, 'Self elevation')

    def test_explicit_designation_is_audited_and_does_not_create_employee(self):
        from asoud_erp.services.request_access import company_access

        self.assertTrue(system_admin.is_system_admin(ADMIN))
        self.assertFalse(frappe.db.exists('Employee', {'user_id': ADMIN}))
        self.assertTrue(company_access(self.company, ADMIN))
        self.assertTrue(audit('system_admin.designation', target=ADMIN))
        state = frappe.get_doc('ASOUD Account State', ADMIN)
        state.site_admin_designated = 0
        with self.assertRaises(frappe.PermissionError):
            state.save(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc('ASOUD Account State', ADMIN, ignore_permissions=True)

    def test_last_named_admin_cannot_be_disabled_demoted_or_deleted(self):
        others = [n for n in system_admin.active_named_admins() if n != ADMIN]
        for name in others:
            frappe.db.set_value("User", name, "enabled", 0)
        doc = frappe.get_doc("User", ADMIN)
        doc.enabled = 0
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        doc = frappe.get_doc("User", ADMIN)
        doc.set("roles", [r for r in doc.roles if r.role != "System Manager"])
        doc.save(ignore_permissions=True)
        self.assertTrue(system_admin.is_system_admin(ADMIN))
        self.assertIn('System Manager', frappe.get_roles(ADMIN))
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc("User", ADMIN, ignore_permissions=True, force=True)
        frappe.db.set_value("User", ADMIN2, "enabled", 1)
        doc = frappe.get_doc("User", ADMIN)
        doc.enabled = 0
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        system_admin.set_designation(ADMIN, False, 'Explicit revocation before account deactivation')
        doc = frappe.get_doc('User', ADMIN)
        doc.enabled = 0
        doc.save(ignore_permissions=True)

    def test_primary_owner_requires_explicit_transfer_and_rejects_stale_owner(self):
        self.login('Administrator')
        current = system_admin.primary_user()
        first = system_admin.transfer_ownership(ADMIN, 'Explicit owner fixture', current)
        self.assertEqual(first['primary_user'], ADMIN)
        self.login(ADMIN)
        with self.assertRaises(frappe.PermissionError):
            system_admin.set_designation(ADMIN, False, 'Owner cannot be revoked')
        doc = frappe.get_doc('User', ADMIN)
        doc.enabled = 0
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        with self.assertRaises(frappe.TimestampMismatchError):
            system_admin.transfer_ownership(ADMIN2, 'Stale ownership transfer', 'not-the-owner')
        result = system_admin.transfer_ownership(ADMIN2, 'Explicit ownership transfer', ADMIN)
        self.assertEqual(result['previous_owner'], ADMIN)
        self.assertEqual(system_admin.primary_user(), ADMIN2)
        self.assertTrue(audit('system_admin.ownership_transfer', target=ADMIN2))

    def test_native_scope_snapshot_restores_restrictions_after_explicit_revoke(self):
        from frappe.permissions import add_user_permission
        from asoud_erp.services.site_operational_grants import ROLE
        self.login('Administrator')
        add_user_permission('Company', self.company, PLAIN, ignore_permissions=True)
        system_admin.set_designation(PLAIN, True, 'Grant isolated full site authority')
        self.assertTrue(system_admin.is_system_admin(PLAIN))
        self.assertIn(ROLE, frappe.get_roles(PLAIN))
        self.assertFalse(frappe.db.exists('User Permission', {'user': PLAIN}))
        with self.assertRaises(frappe.PermissionError):
            add_user_permission('Company', self.company, PLAIN, ignore_permissions=True)
        system_admin.set_designation(PLAIN, False, 'Revoke isolated authority and restore prior scope')
        self.assertFalse(system_admin.is_system_admin(PLAIN))
        self.assertNotIn(ROLE, frappe.get_roles(PLAIN))
        self.assertNotIn('System Manager', frappe.get_roles(PLAIN))
        self.assertTrue(frappe.db.exists('User Permission', {'user': PLAIN, 'allow': 'Company', 'for_value': self.company}))

    def test_role_changes_are_audited_with_actor(self):
        self.login(ADMIN)
        doc = frappe.get_doc("User", PLAIN)
        doc.append("roles", {"role": "Accounts User"})
        doc.save(ignore_permissions=True)
        rows = audit("role.grant", target=PLAIN)
        self.assertTrue(rows)
        self.assertEqual(rows[0].actor, ADMIN)
        doc = frappe.get_doc("User", PLAIN)
        doc.enabled = 0
        doc.save(ignore_permissions=True)
        self.assertTrue(audit("account.deactivate", target=PLAIN))

    def test_admin_authority_transfer_is_audited(self):
        self.login(ADMIN)
        doc = frappe.get_doc("User", PLAIN)
        doc.append("roles", {"role": "System Manager"})
        doc.save(ignore_permissions=True)
        self.assertTrue(audit("admin.native_role_change", target=PLAIN))
        self.assertFalse(system_admin.is_system_admin(PLAIN))
        system_admin.set_designation(PLAIN, True, 'Explicit authority transfer')
        self.assertTrue(system_admin.is_system_admin(PLAIN))
        self.assertTrue(audit("system_admin.designation", target=PLAIN))


class TestCreateOfficePermission(LoginOnboardingBase):
    def test_office_manager_without_create_permission_cannot_create(self):
        self.login(OFFICE_MGR)
        with self.assertRaises(frappe.PermissionError):
            setup.save_office(office_type="Legal", company_name="Forbidden Office LO")
        self.assertFalse(frappe.db.exists("Company", {"company_name": "Forbidden Office LO"}))
        self.assertTrue(audit("office.create", actor=OFFICE_MGR, result="denied"))

    def test_creator_can_create_without_becoming_admin_or_manager(self):
        self.login(CREATOR)
        result = setup.save_office(office_type="Legal", company_name="Creator Office LO")["data"]
        company = result["company"]
        self.assertTrue(frappe.db.exists("Company", company))
        self.assertFalse(system_admin.is_system_admin(CREATOR))
        roles = set(frappe.get_roles(CREATOR))
        self.assertNotIn("System Manager", roles)
        self.assertNotIn("Accounts Manager", roles)
        # the right to create is not the right to manage: editing the office is refused
        with self.assertRaises(frappe.PermissionError):
            setup.save_office(office_type="Legal", company_name="Creator Office Renamed", company=company)
        created = audit("office.create", actor=CREATOR)
        self.assertTrue(created)

    def test_granting_create_office_makes_nobody_admin(self):
        self.login(ADMIN)
        doc = frappe.get_doc("User", NEWBIE)
        doc.append("roles", {"role": OFFICE_CREATOR_ROLE})
        doc.save(ignore_permissions=True)
        self.assertFalse(system_admin.is_system_admin(NEWBIE))
        self.assertTrue(audit("office.create_permission_grant", target=NEWBIE))


class TestAdminCanDirectAndReport(LoginOnboardingBase):
    """The reported bug: the system administrator could not issue directives nor send work reports."""

    def test_admin_without_personnel_file_issues_a_directive(self):
        self.assertFalse(frappe.db.exists("Employee", {"user_id": ADMIN}))
        self.login(ADMIN)
        frappe.defaults.set_user_default('company', self.company, user=ADMIN)
        options = directives.options(company=self.company)["data"]
        self.assertIn(EMPLOYEE_USER, [p["id"] for p in options["people"]])
        self.assertIn("issue", options["allowed_actions"])
        draft = directives.save_draft(company=self.company, request_key="adm-draft-" + "1" * 20, payload={
            "subject": "دستور مدیر کل", "body": "انجام شود", "priority": "High",
            "due_date": str(add_days(nowdate(), 5)), "allow_transfer": True,
            "executor_ids": [EMPLOYEE_USER], "primary_id": EMPLOYEE_USER})["data"]
        issued = directives.issue(company=self.company, directive=draft["id"], version=draft["version"], request_key="adm-issue-" + "2" * 20)["data"]
        self.assertEqual(issued["id"], draft["id"])
        view = directives.get_directive(company=self.company, directive=draft["id"])["data"]
        self.assertEqual(view["current_user_id"], ADMIN)
        self.login(EMPLOYEE_USER)
        seen = directives.get_directive(company=self.company, directive=draft["id"])["data"]
        self.assertIn("report", seen["allowed_actions"])
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            directives.get_directive(company=self.company, directive=draft["id"])

    def test_non_admin_without_personnel_file_still_cannot_issue(self):
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            directives.options(company=self.company)

    def test_admin_sends_work_report_and_another_admin_reviews_it(self):
        self.login(ADMIN)
        payload = {"status": "Submitted", "company": self.company,
                   "activities": [{"title": "بازدید", "duration_minutes": 60}]}
        saved = hr.save_report(payload)["data"]
        self.assertEqual(saved["status"], "Submitted")
        self.assertEqual(saved["review"]["route"], "managers_pool")
        self.assertEqual(frappe.db.get_value("ASOUD Work Report", saved["name"], "reporter"), ADMIN)
        self.assertIn(saved["name"], [r["name"] for r in hr.list_reports()["data"]])
        with self.assertRaises(frappe.PermissionError):
            hr.review_report(saved["name"], "approve")  # nobody reviews their own report
        self.login(ADMIN2)
        reviewed = hr.review_report(saved["name"], "approve", "تأیید")["data"]
        self.assertEqual(reviewed["status"], "Approved")
        with self.assertRaises(frappe.ValidationError):
            hr.review_report(saved["name"], "return", "بازنویسی")
        self.assertEqual(frappe.db.get_value("ASOUD Work Report", saved["name"], "manager_comment"), "تأیید")

    def test_employee_report_still_goes_to_the_direct_manager(self):
        self.login(EMPLOYEE_USER)
        with self.assertRaises(frappe.ValidationError):
            hr.save_report({"status": "Approved", "activities": [{"title": "کار", "duration_minutes": 30}]})
        saved = hr.save_report({"status": "Submitted", "activities": [{"title": "کار", "duration_minutes": 30}]})["data"]
        self.assertEqual(saved["review"]["route"], "direct_manager")

    def test_user_without_personnel_file_cannot_report(self):
        self.login(PLAIN)
        with self.assertRaises(frappe.ValidationError):
            hr.save_report({"status": "Submitted", "activities": [{"title": "کار", "duration_minutes": 30}]})


class TestRoleCatalogAndHrModes(LoginOnboardingBase):
    def make_role(self, code, base, scope="global"):
        try:
            legacy_access_fixture.create_category(json.dumps({"code": "LOCAT", "title": "آزمون"}))
        except Exception:
            pass
        return legacy_access_fixture.save_role(json.dumps({
            "code": code, "title": "نقش آزمون " + code, "category": "LOCAT", "base_roles": base, "scope": scope}))["data"]

    def test_admin_role_is_listed_with_global_scope_and_full_real_permissions(self):
        self.login(ADMIN)
        catalog = role_management.catalog()["data"]
        row = catalog["system_roles"][0]
        self.assertEqual(row["scope"], "global")
        self.assertEqual(row["title"], "مدیر کل سیستم")
        full = role_management.system_admin_permissions()["data"]
        self.assertTrue(all(c["granted"] for c in full["capabilities"]))
        self.assertGreater(full["document_permission_count"], 50)
        doctypes = {d["doctype"] for d in full["document_permissions"]}
        self.assertIn("User", doctypes)
        self.assertIn("ASOUD Work Report", doctypes)
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            role_management.system_admin_permissions()

    def test_public_role_creation_is_retired_for_all_actors(self):
        for actor in (HR_USER, ADMIN):
            self.login(actor)
            with self.assertRaises(frappe.PermissionError):
                role_management.save_role({'code': 'LOHR1', 'title': 'Legacy', 'base_roles': ['HR User']})
            self.assertFalse(frappe.db.exists('ASOUD Role Definition', 'LOHR1'))

    def test_retired_route_cannot_create_office_system_administrator(self):
        self.login(ADMIN)
        with self.assertRaises(frappe.PermissionError):
            role_management.save_role({'code': 'LOADM', 'title': 'Legacy',
                'base_roles': ['System Manager'], 'scope': 'office'})
        self.assertFalse(frappe.db.exists('ASOUD Role Definition', 'LOADM'))

    def test_legacy_advanced_catalog_is_readable_but_companyless_write_is_blocked(self):
        self.login(ADMIN)
        self.make_role("LOHR3", ["Employee"])
        editor = user_access.editor("LOHR3")["data"]
        rows = {r["doctype"]: r for r in editor["catalog"]}
        self.assertIn("Leave Application", rows)
        leave = rows["Leave Application"]
        self.assertEqual(leave["levels"]["medium"], ["read", "create", "write", "delete"])
        self.assertNotEqual(leave["levels"]["advanced"], leave["levels"]["medium"])
        self.assertIn("submit", leave["advanced_actions"])
        self.assertNotIn("submit", rows["Department"]["advanced_actions"])
        for hr_doctype in ("Employee", "Attendance", "Salary Slip", "ASOUD Work Report"):
            self.assertIn(hr_doctype, rows)
        grants = {dt: [] for dt in rows}
        advanced = {dt: [] for dt in rows}
        grants["Leave Application"] = ["read", "create"]
        advanced["Leave Application"] = ["submit", "print"]
        audit_count = len(audit('role.permission_change', target='LOHR3'))
        with self.assertRaisesRegex(frappe.ValidationError, 'دفتر'):
            user_access.apply(json.dumps({"code": "LOHR3", "grants": grants, "advanced_grants": advanced,
                                          "token": editor["token"]}))
        after = user_access.editor("LOHR3")["data"]
        self.assertEqual(after["grants"], editor["grants"])
        self.assertEqual(after["advanced_grants"], editor["advanced_grants"])
        # an action the document type does not offer is refused
        bad = {dt: [] for dt in rows}
        bad["Department"] = ["submit"]
        with self.assertRaises(frappe.ValidationError):
            user_access.apply(json.dumps({"code": "LOHR3", "grants": grants, "advanced_grants": bad,
                                          "token": after["token"]}))
        # extras without read are refused
        nore = {dt: [] for dt in rows}
        nore["Leave Application"] = ["print"]
        with self.assertRaises(frappe.ValidationError):
            user_access.apply(json.dumps({"code": "LOHR3", "grants": {dt: [] for dt in rows},
                                          "advanced_grants": nore, "token": after["token"]}))
        self.assertEqual(len(audit('role.permission_change', target='LOHR3')), audit_count)

    def test_older_client_companyless_write_does_not_change_existing_extras(self):
        self.login(ADMIN)
        self.make_role("LOHR4", ["Employee"])
        editor = user_access.editor("LOHR4")["data"]
        rows = [r["doctype"] for r in editor["catalog"]]
        grants = {dt: [] for dt in rows}
        grants["Leave Application"] = ["read"]
        advanced = {dt: [] for dt in rows}
        advanced["Leave Application"] = ["print"]
        from frappe.permissions import add_permission, update_permission_property

        role = user_access._native('LOHR4')
        frappe.get_doc({'doctype': 'Role', 'role_name': role}).insert(ignore_permissions=True)
        add_permission('Leave Application', role)
        update_permission_property('Leave Application', role, 0, 'read', 1, validate=False)
        update_permission_property('Leave Application', role, 0, 'print', 1, validate=False)
        frappe.clear_cache(doctype='Leave Application')
        token = user_access.editor("LOHR4")["data"]["token"]
        previous = user_access.editor('LOHR4')['data']['advanced_grants']
        grants["Leave Application"] = ["read", "write"]
        with self.assertRaisesRegex(frappe.ValidationError, 'دفتر'):
            user_access.apply(json.dumps({"code": "LOHR4", "grants": grants, "token": token}))
        after = user_access.editor("LOHR4")["data"]
        self.assertEqual(after['advanced_grants'], previous)

    def test_role_completion_and_summary(self):
        self.login(ADMIN)
        # A role with base roles is complete.
        self.make_role("LOCOMP", ["HR User"])
        # A role with no base roles is incomplete until a role-wide grant exists.
        self.make_role("LOEMPTY", [])
        data = role_management.catalog()["data"]
        rows = {r["code"]: r for r in data["roles"]}
        self.assertEqual(rows["LOCOMP"]["completion"], "complete")
        self.assertEqual(rows["LOEMPTY"]["completion"], "incomplete")
        # The summary is consistent with the rows it aggregates.
        managed = [r for r in data["roles"] if not r["system"]]
        self.assertEqual(data["summary"]["roles"], len(managed))
        self.assertEqual(data["summary"]["categories"], len(data["categories"]))
        self.assertEqual(data["summary"]["incomplete"],
                         sum(1 for r in managed if r["completion"] == "incomplete"))
        # A role-wide grant (no user) makes the empty-base role complete.
        editor = user_access.editor("LOEMPTY")["data"]
        doctypes = [r["doctype"] for r in editor["catalog"]]
        grants = {dt: [] for dt in doctypes}
        grants["Leave Application"] = ["read"]
        with self.assertRaisesRegex(frappe.ValidationError, 'دفتر'):
            user_access.apply(json.dumps({"code": "LOEMPTY", "grants": grants, "token": editor["token"]}))
        after = {r["code"]: r for r in role_management.catalog()["data"]["roles"]}
        self.assertEqual(after["LOEMPTY"]["completion"], "incomplete")


class TestRoleAssignment(LoginOnboardingBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.first, cls.second = cls.scope["first"], cls.scope["second"]
        for c in (cls.first, cls.second):
            if not frappe.db.exists("ASOUD Company Setup", c):
                frappe.get_doc({"doctype": "ASOUD Company Setup", "company": c, "office_type": "Legal",
                                "office_saved": 1, "accounting_saved": 1, "roles_saved": 1}).insert(ignore_permissions=True)
        frappe.db.commit()

    def setUp(self):
        super().setUp()
        frappe.db.sql("update `tabASOUD Company Setup` set office_saved=1")
        for email, roles in ((NEWBIE, ["Stock User"]), (PLAIN, ["Sales User"])):
            frappe.db.delete("ASOUD Office Role Assignment", {"user": email})
            frappe.db.delete("ASOUD Access Assignment", {"user": email})
            fresh_user(email, roles)

    def role(self, code, base, scope):
        frappe.set_user(ADMIN)
        try:
            legacy_access_fixture.create_category(json.dumps({"code": "LOCAT", "title": "آزمون"}))
        except Exception:
            pass
        legacy_access_fixture.save_role(json.dumps({"code": code, "title": "نقش " + code, "category": "LOCAT",
                                              "base_roles": base, "scope": scope}))

    def test_one_account_holds_different_roles_in_different_offices(self):
        self.role("LOFIN", ["Accounts User"], "office")
        self.login(ADMIN)
        result = legacy_access_fixture.assign_role(NEWBIE, "LOFIN", self.first)["data"]
        self.assertTrue(result["assigned"])
        again = legacy_access_fixture.assign_role(NEWBIE, "LOFIN", self.first)["data"]
        self.assertTrue(again["already_assigned"])
        self.assertEqual(frappe.db.count("ASOUD Office Role Assignment", {"user": NEWBIE}), 1)
        # not leaked into the global roles
        self.assertNotIn("Accounts User", frappe.get_roles(NEWBIE))
        self.assertIn("Accounts User", office_access.effective_roles(NEWBIE, self.first))
        self.assertNotIn("Accounts User", office_access.effective_roles(NEWBIE, self.second))
        self.assertTrue(company_access(self.first, NEWBIE))
        self.assertFalse(company_access(self.second, NEWBIE))
        frappe.set_user(NEWBIE)
        require_roles(["Accounts User"], company=self.first)
        with self.assertRaises(frappe.PermissionError):
            require_roles(["Accounts User"], company=self.second)
        with self.assertRaises(frappe.PermissionError):
            require_roles(["Accounts User"])
        state = session.login_state()["data"]
        self.assertEqual([o["id"] for o in state["offices"]], [self.first])
        self.assertEqual(state["next"]["route"], "home")
        self.assertEqual(state["next"]["office"], self.first)
        # a changed office id in an API call does not widen access
        with self.assertRaises(frappe.PermissionError):
            setup.get_setup_status(company=self.second)
        with self.assertRaises(frappe.PermissionError):
            session.select_office(self.second)
        self.login(ADMIN)
        removed = legacy_access_fixture.unassign_role(NEWBIE, "LOFIN", self.first)["data"]
        self.assertTrue(removed["removed"])
        self.assertFalse(company_access(self.first, NEWBIE))

    def test_global_role_assignment_adds_and_removes_base_roles(self):
        self.role("LOGLOB", ["Stock User"], "global")
        self.login(ADMIN)
        legacy_access_fixture.assign_role(PLAIN, "LOGLOB")
        self.assertIn("Stock User", frappe.get_roles(PLAIN))
        legacy_access_fixture.unassign_role(PLAIN, "LOGLOB")
        self.assertNotIn("Stock User", frappe.get_roles(PLAIN))
        self.assertIn("Sales User", frappe.get_roles(PLAIN))
        self.assertTrue(audit("role.assign", target=PLAIN))
        self.assertTrue(audit("role.unassign", target=PLAIN))

    def test_scope_mismatch_and_self_assignment_are_refused(self):
        self.role("LOOFF", ["Accounts User"], "office")
        self.role("LOGL2", ["Stock User"], "global")
        self.login(ADMIN)
        with self.assertRaises(frappe.ValidationError):
            legacy_access_fixture.assign_role(NEWBIE, "LOOFF")
        with self.assertRaises(frappe.ValidationError):
            legacy_access_fixture.assign_role(NEWBIE, "LOGL2", self.first)
        with self.assertRaises(frappe.PermissionError):
            legacy_access_fixture.assign_role(ADMIN, "LOGL2")

    def test_delegate_cannot_escalate(self):
        self.role("LOUSER", ["Accounts User"], "global")
        self.role("LOMGR", ["Accounts Manager"], "global")
        self.role("LOADMIN", ["System Manager"], "global")
        self.login(DELEGATE)
        legacy_access_fixture.assign_role(NEWBIE, "LOUSER")
        with self.assertRaises(frappe.PermissionError):
            legacy_access_fixture.assign_role(NEWBIE, "LOMGR")
        with self.assertRaises(frappe.PermissionError):
            legacy_access_fixture.assign_role(NEWBIE, "LOADMIN")
        self.assertNotIn("System Manager", frappe.get_roles(NEWBIE))
        self.assertTrue(audit("role.assign", actor=DELEGATE, result="denied"))
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            legacy_access_fixture.assign_role(NEWBIE, "LOUSER")


class TestHrOnboarding(LoginOnboardingBase):
    def register(self, **over):
        args = dict(company=self.company, first_name="سارا", last_name="محمدی", mobile=DIGITS_MOBILE,
                    email="asoud.lo-new1@example.com", national_id="0013542419", gender="Female",
                    birth_date="1995-05-05", date_of_joining="2024-01-01", activation="temporary_password")
        args.update(over)
        return hr_onboarding.register_personnel(**args)["data"]

    def test_accountless_registration_and_additional_employment(self):
        self.login(HR_USER)
        first = self.register(
            mobile=None, email=None, first_name="مینای آزمایشی", last_name=None, national_id=None,
        )
        self.assertTrue(first["employee_id"])
        self.assertFalse(first["user_id"])
        self.assertFalse(frappe.db.get_value("Employee", first["employee_id"], "user_id"))
        self.assertFalse(frappe.db.get_value("Employee", first["employee_id"], "last_name"))
        period = {
            "profile_id": first["profile_id"], "new_employment": True, "account_mode": "none",
            "mobile": None, "email": None, "national_id": None, "date_of_joining": "2025-01-01",
            "first_name": None, "last_name": None, "gender": None, "birth_date": None, "request_id": str(uuid4()),
        }
        with self.assertRaises(frappe.ValidationError):
            self.register(**(period | {"gender": "Male"}))
        with self.assertRaises(frappe.ValidationError):
            self.register(**(period | {"first_name": "مریم"}))
        second = self.register(**period)
        retry = self.register(**period)
        self.assertEqual(second["employee_id"], retry["employee_id"])
        self.assertNotEqual(first["employee_id"], second["employee_id"])
        self.assertEqual(first["profile_id"], second["profile_id"])
        self.assertEqual(first["person_id"], second["person_id"])
        self.assertTrue(second["personnel_number"])
        self.assertEqual(second["effective_personnel_number"], second["personnel_number"])
        self.assertEqual(second["personnel_number"], retry["personnel_number"])
        self.assertNotEqual(first["effective_personnel_number"], second["effective_personnel_number"])
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", first["profile_id"], "employee"),
                         first["employee_id"])
        for result in (first, second):
            self.assertEqual(frappe.db.get_value("Employee", result["employee_id"], "custom_asoud_party_profile"),
                             first["profile_id"])
            self.assertFalse(result["user_id"])
        employee = frappe.get_doc("Employee", second["employee_id"])
        employee.date_of_birth = "1994-05-05"
        with self.assertRaises(frappe.ValidationError):
            employee.save()

    def test_conflicting_native_profile_extensions_are_not_presented_as_identity(self):
        from asoud_erp.api.v1 import personnel

        self.login("Administrator")
        first = self.register(account_mode="none", mobile=None, email=None, national_id=None,
                              first_name="کارمند پرونده", last_name=None)
        second = self.register(account_mode="none", mobile=None, email=None, national_id=None,
                               first_name="کارمند آزمایش", last_name=None)
        frappe.db.set_value("Employee", first["employee_id"], "custom_asoud_party_profile", second["profile_id"])
        report = personnel.get_personnel(first["employee_id"])["data"]
        self.assertTrue(report["identity_link_conflict"])
        for key in ("profile_id", "person_id", "shared_person_code"):
            self.assertIsNone(report[key])
        with self.assertRaises(frappe.PermissionError):
            personnel.get_personnel(first["profile_id"])

    def test_registration_accepts_scoped_branch_type_and_string_personnel_number(self):
        self.login("Administrator")
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        kind = frappe.get_doc({"doctype": "Employment Type", "employee_type_name": f"ARCH03 {uuid4().hex[:8]}"}).insert()
        branch = frappe.get_doc({"doctype": "Branch", "branch": f"ARCH03 {uuid4().hex[:8]}",
                                 "company": self.company}).insert()
        # A fresh identity keeps this branch/type test independent of committed
        # registrations from earlier modules and their duplicate-review signals.
        suffix = uuid4().hex.translate(str.maketrans("0123456789", "ghijklmnop"))
        digits = f"{uuid4().int % 10**9:09d}"
        remainder = sum(int(value) * (10 - index) for index, value in enumerate(digits)) % 11
        national_id = digits + str(remainder if remainder < 2 else 11 - remainder)
        params = dict(account_mode="none", email=None, mobile=None, national_id=national_id,
                      last_name=f"محمدی {suffix}",
                      personnel_number="۰۰۰۷-I", employment_type=kind.name, branch=branch.name,
                      identity_request_id=str(uuid4()))
        self.login(HR_USER)
        with self.assertRaises(frappe.PermissionError):
            self.register(**params)
        self.login("Administrator")
        created = self.register(**params)
        self.assertFalse(created["identity_review_required"])
        self.assertTrue(created["employee_id"])
        self.assertEqual(created["personnel_number"], "0007-I")
        self.assertEqual(created["employment_type"], kind.name)
        self.assertEqual(created["branch_id"], branch.name)
        self.assertEqual(self.register(**params)["employee_id"], created["employee_id"])
        with self.assertRaises(frappe.ValidationError):
            self.register(**(params | {"personnel_number": "0008-I"}))
        self.login(HR_USER)
        self.assertNotIn(created["profile_id"], {row["profile_id"] for row in
                         hr_onboarding.search_verified_personnel(self.company, "سارا")["data"]})
        self.login("Administrator")
        party.review_person_identity(created["profile_id"])
        self.login(HR_USER)
        found = hr_onboarding.search_verified_personnel(self.company, "سارا")["data"]
        row = next(item for item in found if item["profile_id"] == created["profile_id"])
        self.assertEqual(row["employee_id"], created["employee_id"])
        self.assertNotIn("national_id", row)
        self.assertNotIn("email", row)
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.search_verified_personnel(self.company, "سارا")

    def test_existing_user_link_is_independent_of_employee_contacts(self):
        target = fresh_user("asoud.lo-existing-account@example.com", ["Sales User"])
        self.login(HR_USER)
        employee = self.register(
            account_mode="none", mobile=None, email="different@example.com", national_id=None,
            last_name="آزمون پیوند",
        )["employee_id"]
        login = {"company": self.company, "employee_id": employee, "account_mode": "link", "user_id": target}
        linked = hr_onboarding.manage_personnel_account(**login)["data"]
        self.assertEqual(linked["user_id"], target)
        self.assertFalse(linked["account_created"])
        self.assertIsNone(linked["activation"]["method"])
        self.assertEqual(frappe.db.get_value("Employee", employee, "personal_email"), "different@example.com")
        self.assertIn("Sales User", frappe.get_roles(target))
        self.assertIn("Employee", frappe.get_roles(target))
        self.assertEqual(hr_onboarding.manage_personnel_account(**login)["data"]["user_id"], target)
        other = self.register(account_mode="none", mobile=None, email=None, national_id=None,
                              last_name="آزمون پیوند دوم")["employee_id"]
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.manage_personnel_account(**(login | {"employee_id": other}))
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.manage_personnel_account(**login)

    def test_create_account_once_for_a_standard_employee_without_a_profile(self):
        self.login("Administrator")
        employee = frappe.get_doc({
            "doctype": "Employee", "first_name": "کارمند استاندارد", "company": self.company,
            "status": "Active", "gender": "Female", "date_of_birth": "1995-01-01",
            "date_of_joining": "2024-01-01", "personal_email": "staff-contact@example.com",
        }).insert()
        self.login(HR_USER)
        params = {"company": self.company, "employee_id": employee.name, "account_mode": "create",
                  "email": "asoud.lo-standalone@example.com", "activation": "temporary_password"}
        first = hr_onboarding.manage_personnel_account(**params)["data"]
        replay = hr_onboarding.manage_personnel_account(**params)["data"]
        self.assertTrue(first["account_created"])
        self.assertTrue(check_password(first["user_id"], first["activation"]["temporary_password"]))
        self.assertFalse(first["profile_id"])
        self.assertEqual(frappe.db.get_value("Employee", employee.name, "personal_email"), "staff-contact@example.com")
        self.assertEqual(replay["user_id"], first["user_id"])
        self.assertFalse(replay["account_created"])
        self.assertNotIn("temporary_password", replay["activation"])

    def test_keyed_hr_registration_and_uncertain_candidate(self):
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        frappe.db.set_value("ASOUD Company Setup", self.company, "parent_office", "ندارد")
        self.login(HR_USER)
        key = str(uuid4())
        first = self.register(identity_request_id=key)
        identity = frappe.db.get_value("ASOUD Party Profile", first["person"], "person_identity")
        self.assertTrue(identity and not identity.startswith("ASOUD-PERSON-"))
        self.assertEqual(first["shared_person_code"], frappe.db.get_value("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": first["person"], "disabled": 0,
        }, "detail_code"))
        retry = self.register(identity_request_id=key)
        self.assertEqual(retry["person"], first["person"])
        self.assertEqual(retry["shared_person_code"], first["shared_person_code"])
        self.assertNotIn("temporary_password", retry["activation"])

        pending = self.register(identity_request_id=str(uuid4()), email="asoud.lo-identity-review@example.com")
        self.assertTrue(pending["identity_review_required"])
        self.assertIsNone(pending["shared_person_code"])
        self.assertFalse(pending["employee"])
        self.assertFalse(frappe.db.exists("User", "asoud.lo-identity-review@example.com"))

    def test_hr_registers_personnel_without_duplicates_and_forces_password_change(self):
        self.login(HR_USER)
        persons = frappe.db.count("ASOUD Party Profile")
        result = self.register()
        self.assertTrue(result["account_created"])
        self.assertEqual(result["activation"]["method"], "temporary_password")
        temp = result["activation"]["temporary_password"]
        self.assertEqual(frappe.db.get_value("Employee", result["employee"], "user_id"), result["user"])
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", result["person"], "user"), result["user"])
        self.assertIn("Employee", frappe.get_roles(result["user"]))
        self.assertTrue(check_password(result["user"], temp))
        self.assertTrue(account_state.must_change_password(result["user"]))
        state = __import__("asoud_erp.services.login_state", fromlist=["build"]).build(result["user"])
        self.assertEqual(state["next"]["route"], "change-password")
        self.assertFalse(state["is_system_admin"])
        # same person, same login again: nothing is duplicated
        again = self.register()
        self.assertEqual(again["person"], result["person"])
        self.assertEqual(again["employee"], result["employee"])
        self.assertEqual(frappe.db.count("ASOUD Party Profile"), persons + 1)
        self.assertEqual(frappe.db.count("Employee", {"user_id": result["user"]}), 1)
        self.assertEqual(frappe.db.count("User", {"name": result["user"]}), 1)
        self.assertEqual(frappe.db.count("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": result["person"],
        }), 1)
        self.assertTrue(result["shared_person_code"].isdigit())
        self.assertEqual(again["shared_person_code"], result["shared_person_code"])
        for row in audit("hr.personnel_register"):
            self.assertNotIn(temp, row.details or "")

    def test_system_administrator_registers_personnel_without_an_hr_role(self):
        # A plain System Manager has no native Employee right; the documented endpoint must still work.
        self.login(ADMIN)
        self.assertNotIn("HR Manager", frappe.get_roles(ADMIN))
        result = self.register(email="asoud.lo-byadmin@example.com", national_id="0013542419",
                               mobile="09351230000")
        self.assertTrue(result["account_created"])
        self.assertEqual(frappe.db.get_value("Employee", result["employee"], "user_id"), result["user"])
        self.assertEqual(frappe.session.user, ADMIN)

    def test_existing_person_is_reused_by_national_id(self):
        self.login(HR_USER)
        first = self.register()
        other = self.register(national_id="0013542419", mobile="09351234567")
        self.assertEqual(other["person"], first["person"])
        self.assertTrue(other["reused_person"])
        # one person has one login: a different e-mail for the same person is refused, not duplicated
        with self.assertRaises(frappe.ValidationError):
            self.register(email="asoud.lo-new2@example.com", national_id="0013542419")
        self.assertFalse(frappe.db.exists("User", "asoud.lo-new2@example.com"))

    def test_registration_does_not_create_identity_for_unmapped_native_employee(self):
        account = "asoud.lo-existing-native@example.com"
        fresh_user(account, ["Sales User"])
        employee = _employee(account, "Native Legacy")
        before = frappe.db.count("ASOUD Person Identity")
        self.login(HR_USER)
        with self.assertRaisesRegex(frappe.ValidationError, "پیوند پرونده"):
            self.register(email=account, identity_request_id=str(uuid4()))
        self.assertEqual(frappe.db.count("Employee", {"user_id": account}), 1)
        self.assertEqual(frappe.db.get_value("Employee", {"user_id": account}, "name"), employee)
        self.assertEqual(frappe.db.count("ASOUD Person Identity"), before)

    def test_registration_does_not_replace_a_closed_employment_period(self):
        self.login(HR_USER)
        first = self.register()
        employee, user, person = first['employee'], first['user'], first['person']
        frappe.db.set_value('Employee', employee, {'status': 'Left', 'relieving_date': '2024-02-01'})
        fields = ['status', 'date_of_joining', 'relieving_date', 'user_id']
        before = frappe.db.get_value('Employee', employee, fields)
        for enabled in (1, 0):
            frappe.db.set_value('User', user, 'enabled', enabled)
            with self.assertRaisesRegex(frappe.ValidationError, 'دورهٔ همکاری پایان یافته'):
                self.register(date_of_joining='2024-01-02')
            self.assertEqual(frappe.db.get_value('Employee', employee, fields), before)
            self.assertEqual(frappe.db.get_value('User', user, 'enabled'), enabled)
        self.assertEqual(frappe.db.get_value('ASOUD Party Profile', person, 'employee'), employee)

    def test_invalid_input_is_rejected_with_persian_errors(self):
        self.login(HR_USER)
        for over in ({"mobile": "123"}, {"national_id": "0013542418"}, {"email": "bad"}, {"first_name": ""},
                     {"activation": "carrier-pigeon"}):
            with self.assertRaises(frappe.ValidationError):
                self.register(**over)

    def test_user_without_hr_permission_cannot_register(self):
        for user in (PLAIN, CREATOR, OFFICE_MGR):
            self.login(user)
            with self.assertRaises(frappe.PermissionError):
                self.register()

    def test_hr_cannot_grant_roles_beyond_authority(self):
        self.login(ADMIN)
        legacy_access_fixture.create_category(json.dumps({"code": "LOCAT", "title": "آزمون"})) if not frappe.db.exists(
            "ASOUD Role Category", "LOCAT") else None
        legacy_access_fixture.save_role(json.dumps({"code": "LOHRX", "title": "x", "category": "LOCAT",
                                              "base_roles": ["System Manager"]}))
        self.login(HR_USER)
        with self.assertRaises(frappe.PermissionError):
            self.register(roles=["LOHRX"])

    def test_first_hr_lead_bootstrap_needs_no_prior_hr(self):
        self.login(ADMIN)
        hr_before = frappe.get_all("Has Role", filters={"role": "HR Manager", "parenttype": "User",
                                                        "parent": ["in", [HR_USER]]}, pluck="parent")
        frappe.db.sql("delete from `tabHas Role` where role='HR Manager' and parent=%s", HR_USER)
        self.addCleanup(fresh_user, HR_USER, ["HR Manager"])
        result = hr_onboarding.bootstrap_hr_lead(
            company=self.company, first_name="رضا", last_name="کریمی", mobile="09191112233",
            email="asoud.lo-lead@example.com", activation="temporary_password", gender="Male",
            birth_date="1990-02-02", date_of_joining="2024-02-02")["data"]
        self.assertTrue(result["hr_lead"])
        self.assertIn("HR Manager", frappe.get_roles(result["user"]))
        self.assertFalse(system_admin.is_system_admin(result["user"]))
        self.assertTrue(audit("hr.first_lead_register"))
        self.assertEqual(hr_before, [HR_USER])
        self.login(HR_USER)
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.bootstrap_hr_lead(company=self.company, first_name="رضا", last_name="کریمی",
                                            mobile="09191112244", email="asoud.lo-lead2@example.com")

    def test_temporary_password_reissue_by_hr(self):
        self.login(HR_USER)
        result = self.register()
        again = hr_onboarding.issue_temporary_password(result["person"])["data"]
        self.assertTrue(check_password(result["user"], again["temporary_password"]))
        self.assertTrue(account_state.must_change_password(result["user"]))
        self.login(PLAIN)
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.issue_temporary_password(result["person"])

    def test_temporary_password_reissue_cannot_target_designated_admin(self):
        self.login(HR_USER)
        result = self.register()
        user = result["user"]
        self.login(ADMIN)
        account = frappe.get_doc("User", user)
        account.add_roles("System Manager")
        system_admin.set_designation(user, True, "Protect designated administrator from personnel reissue")
        with self.assertRaises(frappe.PermissionError):
            hr_onboarding.issue_temporary_password(result["person"])


class TestAuditTrail(LoginOnboardingBase):
    def test_failed_and_successful_logins_are_mirrored_without_secrets(self):
        from frappe.core.doctype.activity_log.activity_log import add_authentication_log

        add_authentication_log("Invalid login credentials", PLAIN, status="Failed")
        add_authentication_log("PLAIN logged in", PLAIN, status="Success")
        rows = audit("auth.login", actor=PLAIN)
        self.assertEqual({r.result for r in rows}, {"failure", "success"})
        for row in rows:
            self.assertNotIn("password", (row.details or "").lower())

    def test_audit_rows_are_append_only(self):
        from asoud_erp.services import security_audit

        security_audit.record("test.append_only", actor=PLAIN)
        name = frappe.get_all("ASOUD Security Audit", filters={"action": "test.append_only"}, pluck="name")[0]
        doc = frappe.get_doc("ASOUD Security Audit", name)
        doc.result = "failure"
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        flags = frappe.flags.in_test
        frappe.flags.in_test = False
        try:
            with self.assertRaises(frappe.PermissionError):
                frappe.delete_doc("ASOUD Security Audit", name, ignore_permissions=True, force=True)
        finally:
            frappe.flags.in_test = flags

    def test_office_settings_change_is_audited(self):
        self.login(ADMIN)
        office = onboarding.create_first_office(office_type="Legal", company_name="ASOUD Audit Office LO")["data"]["office"]
        setup.update_company_settings(company=office["company"], display_currency="Toman", fiscal_year_start_month=1,
                                      chart_template="Iran Standard")
        self.assertTrue(audit("office.settings_change", actor=ADMIN))


class TestLogout(LoginOnboardingBase):
    def test_logout_revokes_the_server_session(self):
        user = PLAIN
        frappe.db.sql("delete from tabSessions where sid=%s", ("logout-sid",))
        frappe.db.sql("insert into tabSessions (sid, user, lastupdate, sessiondata, status) values (%s,%s,now(),%s,'Active')",
                      ("logout-sid", user, "{}"))
        frappe.set_user(user)
        frappe.local.session.sid = "logout-sid"
        manager = mock.Mock()
        previous = getattr(frappe.local, "login_manager", None)

        def do_logout(*args, **kwargs):
            from frappe.sessions import delete_session

            delete_session("logout-sid", user=user, reason="User Manually Logged Out")

        manager.logout.side_effect = do_logout
        frappe.local.login_manager = manager
        try:
            result = session.logout()["data"]
        finally:
            frappe.local.login_manager = previous
        self.assertTrue(result["revoked"])
        self.assertFalse(frappe.db.exists("Sessions", "logout-sid"))

    def test_guest_logout_is_refused(self):
        frappe.set_user("Guest")
        with self.assertRaises(frappe.AuthenticationError):
            session.logout()
