"""SEC-BP-04: `account.*` reads must not answer for a foreign company.

Every `account` endpoint gates on roles with `frappe.only_for` and reads with
`frappe.get_all`, which skips User Permissions, so none of them was tenant
scoped. Company B is given coded accounts here, otherwise `list_accounts` answers
with an empty list and the leak is invisible.
"""

import base64

import frappe
from frappe import client

from asoud_erp.api.v1 import account, detail_group, floating_detail, voucher, workflow_request
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.request_helpers import create, valid_pdf_bytes
from asoud_erp.integration_tests.tenancy import (
    ACCOUNTS_A_USER,
    EMPLOYEE_A_USER,
    EMPLOYEE_B_USER,
    HR_MANAGER_USER,
    MANAGER_USER,
    _account_mapping,
    coded_accounts,
    setup_tenancy,
)


class TestNativePersonnelCompanyScope(APITestCase):
    def test_native_personnel_reads_respect_office_and_legacy_shares(self):
        scope = setup_tenancy()
        for doctype, home, foreign in (
                ("Employee", scope["employee_a"], scope["employee_b"]),
                ("ASOUD Party Profile", scope["party_a"], scope["party_b"])):
            frappe.set_user("Administrator")
            frappe.share.add(doctype, home, HR_MANAGER_USER, read=1)
            frappe.set_user(HR_MANAGER_USER)
            self.assertEqual(client.get(doctype, home)["name"], home)
            with self.assertRaises(frappe.PermissionError):
                client.get(doctype, foreign)
            candidates = {"name": ["in", [home, foreign]]}
            self.assertEqual(frappe.get_list(doctype, filters=candidates, pluck="name"), [home])

            frappe.set_user("Administrator")
            frappe.share.add(doctype, foreign, HR_MANAGER_USER, read=1)
            frappe.set_user(HR_MANAGER_USER)
            with self.assertRaises(frappe.PermissionError):
                client.get(doctype, foreign)
            with self.assertRaises(frappe.PermissionError):
                frappe.get_list(doctype, filters={"name": foreign}, pluck="name")
            self.assertEqual(client.get(doctype, home)["name"], home)

    def test_shared_identity_storage_is_accessible_only_through_service_policy(self):
        from asoud_erp.services.person_identity import IDENTITY, allocate

        setup_tenancy()
        identity = allocate(self.company)
        with self.assertRaises(frappe.PermissionError):
            frappe.share.add(IDENTITY, identity, HR_MANAGER_USER, read=1)
        frappe.set_user(HR_MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            client.get(IDENTITY, identity)
        with self.assertRaises(frappe.PermissionError):
            frappe.get_list(IDENTITY, pluck="name")


def _linked_detail(title: str, party: str, detail_group: str = "10000") -> str:
    from asoud_erp.services.detail_code_service import next_detail_code

    existing = frappe.db.get_value("ASOUD Floating Detail", {"title": title}, "name")
    if existing:
        return existing
    settings = frappe.get_single("ASOUD Settings")
    return frappe.get_doc(
        {
            "doctype": "ASOUD Floating Detail",
            "title": title,
            "detail_type": "Customer",
            "detail_group": detail_group,
            "detail_code": next_detail_code(detail_group, int(settings.detail_code_digits or 5)),
            "linked_doctype": "ASOUD Party Profile",
            "linked_document": party,
        }
    ).insert(ignore_permissions=True).name


class TestFloatingDetailMutationCompanyScope(APITestCase):
    """A floating detail is a site-wide catalogue row, so its linked record is the tenant.

    `delete_account`/`update_account` validated only the base account and the
    shared group mapping, never the detail itself; `disable_floating_detail` had
    no tenant check at all; `list_accounts` expanded every detail of a mapped
    group. F-P2 / F-P3 / F-P4.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        scope = setup_tenancy()
        cls.party_a = scope["party_a"]
        cls.party_b = scope["party_b"]
        cls.account_a = coded_accounts(scope["first"], count=1)[0]
        _account_mapping(scope["first"], cls.account_a)
        cls.detail_a = _linked_detail("ASOUD Scope Detail A", cls.party_a)
        cls.detail_b = _linked_detail("ASOUD Scope Detail B", cls.party_b)
        frappe.db.commit()

    def _detail_ref(self, detail: str) -> str:
        return f"DETAIL::{detail}::{self.account_a}"

    def test_deleting_a_foreign_linked_detail_through_a_shared_group_is_refused(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            account.delete_account(company=self.company, account=self._detail_ref(self.detail_b))
        self.assertTrue(frappe.db.exists("ASOUD Floating Detail", self.detail_b))
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", self.detail_b, "disabled"), 0)

    def test_updating_a_foreign_linked_detail_is_refused(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            account.update_account(
                company=self.company,
                account=self._detail_ref(self.detail_b),
                account_name="ASOUD Scope Detail B Edited",
                disabled=1,
            )
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", self.detail_b, "title"),
                         "ASOUD Scope Detail B")
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", self.detail_b, "disabled"), 0)

    def test_own_company_linked_detail_still_mutates(self):
        frappe.set_user(MANAGER_USER)
        account.update_account(
            company=self.company,
            account=self._detail_ref(self.detail_a),
            account_name="ASOUD Scope Detail A Edited",
            disabled=1,
        )
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", self.detail_a, "disabled"), 1)

    def test_disabling_a_foreign_linked_detail_is_refused(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            floating_detail.disable_floating_detail(name=self.detail_b)
        self.assertEqual(frappe.db.get_value("ASOUD Floating Detail", self.detail_b, "disabled"), 0)

    def test_list_accounts_keeps_only_details_of_accessible_companies(self):
        frappe.set_user(ACCOUNTS_A_USER)
        names = {row["name"] for row in account.list_accounts(company=self.company)["data"]}
        self.assertIn(self._detail_ref(self.detail_a), names)
        self.assertNotIn(self._detail_ref(self.detail_b), names)


class TestAccountCompanyScope(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]
        cls.coded_b = cls.scope["coded_accounts_b"]

    def test_company_b_really_has_coded_accounts(self):
        self.assertTrue(self.coded_b)
        self.assertTrue(frappe.get_all("Account", filters={"company": self.second,
                                                          "account_number": ["is", "set"]}, pluck="name", limit=1))

    def test_account_list_endpoints_reject_foreign_company(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            account.list_accounts(company=self.second)
        with self.assertRaises(frappe.PermissionError):
            account.preview_chart_template(company=self.second)

    def test_account_write_endpoints_reject_foreign_company(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            account.preview_next_code(company=self.second, level="Group")
        with self.assertRaises(frappe.PermissionError):
            account.delete_account(company=self.second, account=self.coded_b[0])

    def test_own_company_accounts_still_read(self):
        frappe.set_user(ACCOUNTS_A_USER)
        self.assertIsInstance(account.list_accounts(company=self.company)["data"], list)
        self.assertTrue(account.preview_chart_template(company=self.company)["data"]["rows"])

    def test_scoped_chart_read_does_not_authorize_mutations_or_shared_masters(self):
        from asoud_erp.services import office_permission_profiles as access

        frappe.set_user('Administrator')
        setup = frappe.get_doc('ASOUD Company Setup', self.company) if frappe.db.exists(
            'ASOUD Company Setup', self.company) else frappe.new_doc('ASOUD Company Setup')
        setup.company, setup.office_saved = self.company, 1
        setup.save(ignore_permissions=True)
        frappe.defaults.set_user_default('company', self.company)
        employee = frappe.get_doc({'doctype': 'Employee', 'first_name': 'Chart Reader',
            'gender': 'Male', 'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': self.company, 'status': 'Active', 'create_user_permission': 0}).insert(ignore_permissions=True)
        user = access.create_account(self.company, employee.name, 'chart.' + frappe.generate_hash(length=12) + '@example.com')
        access.save_account_access(self.company, employee.name, {'Account': ['read']}, user['token'],
                                   action_permissions=['accounting.chart.read'])
        frappe.set_user(user['user'])
        frappe.defaults.set_user_default('company', self.company)
        rows = account.list_accounts(self.company)['data']
        self.assertTrue(rows)
        self.assertFalse(any(row['detail_groups'] or row['name'].startswith('DETAIL::') for row in rows))
        with self.assertRaises(frappe.PermissionError):
            account.list_accounts(self.second)
        with self.assertRaises(frappe.PermissionError):
            account.import_accounts(self.company, [])
        with self.assertRaises(frappe.PermissionError):
            account.update_account(self.company, rows[0]['name'], 'عنوان جدید')
        with self.assertRaises(frappe.PermissionError):
            account.delete_account(self.company, rows[0]['name'])


class TestFloatingDetailCompanyScope(APITestCase):
    """``ASOUD Floating Detail`` has no company column, so the tenant boundary is
    the document it is linked to: linking or creating one against another
    company's party must be refused."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.party_b = cls.scope["party_b"]
        cls.detail = cls.scope["floating_detail"]

    def test_linking_a_detail_to_a_foreign_party_is_refused(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            floating_detail.link_floating_detail(name=self.detail, party_profile=self.party_b)
        self.assertNotEqual(
            frappe.db.get_value("ASOUD Floating Detail", self.detail, "linked_document"), self.party_b
        )

    def test_creating_a_detail_linked_to_a_foreign_party_is_refused(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            floating_detail.create_floating_detail(
                title="ASOUD Scope Foreign", detail_type="Customer", detail_group="10000",
                linked_doctype="ASOUD Party Profile", linked_document=self.party_b,
            )

    def test_own_company_detail_still_links(self):
        profile = frappe.get_doc({
            "doctype": "ASOUD Party Profile", "company": self.company, "party_type": "Individual",
            "display_name": "ASOUD Scope Unlinked Party", "roles_text": '["Customer"]',
        }).insert().name
        frappe.set_user(ACCOUNTS_A_USER)
        data = floating_detail.link_floating_detail(name=self.detail, party_profile=profile)["data"]
        self.assertEqual(data["linked_document"], profile)

    def _linked_detail(self, title: str, party: str) -> str:
        existing = frappe.db.get_value("ASOUD Floating Detail", {
            "linked_doctype": "ASOUD Party Profile", "linked_document": party, "disabled": 0,
        }, "name")
        if existing:
            return existing
        return floating_detail.create_floating_detail(
            title=title, detail_type="Customer", detail_group="10000",
            linked_doctype="ASOUD Party Profile", linked_document=party,
        )["data"]["name"]

    def test_list_only_returns_details_of_accessible_companies(self):
        """F8: the global catalogue is filtered by the linked record's tenant.

        `ASOUD Floating Detail` has no company column, so `list_floating_details`
        answered with every company's rows. It must keep only rows whose linked
        record belongs to a company the caller may access; rows with no linked
        record stay with `System Manager`/`Accounts Manager` only.
        """
        frappe.set_user("Administrator")
        detail_a = self._linked_detail("ASOUD Scope Detail A", self.scope["party_a"])
        detail_b = self._linked_detail("ASOUD Scope Detail B", self.scope["party_b"])
        unlinked = self.detail

        frappe.set_user(ACCOUNTS_A_USER)
        names = {row["name"] for row in floating_detail.list_floating_details()["data"]}
        self.assertIn(detail_a, names)
        self.assertNotIn(detail_b, names)
        self.assertNotIn(unlinked, names)

        frappe.set_user(MANAGER_USER)
        names = {row["name"] for row in floating_detail.list_floating_details()["data"]}
        self.assertIn(detail_a, names)
        self.assertNotIn(detail_b, names)
        self.assertIn(unlinked, names)


class TestDetailGroupCompanyScope(APITestCase):
    """``ASOUD Detail Group`` is a site-wide catalogue, but ``ASOUD Account
    Mapping`` carries a company and must be tenant scoped."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]
        cls.mapping_b = cls.scope["mapping_b"]

    def test_listing_a_foreign_company_mapping_is_refused(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            detail_group.list_account_mappings(company=self.second)
        self.assertEqual(frappe.db.get_value("ASOUD Account Mapping", self.mapping_b, "company"), self.second)

    def test_saving_a_foreign_company_mapping_is_refused(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            detail_group.save_account_mapping(company=self.second, account=self.scope["coded_accounts_b"][1],
                                              detail_group="20000")

    def test_detail_group_catalogue_stays_site_wide(self):
        """The catalogue has no company column, so it is read as a whole."""
        frappe.set_user(ACCOUNTS_A_USER)
        codes = {row["group_code"] for row in detail_group.list_detail_groups()["data"]}
        self.assertIn("10000", codes)


class TestVoucherCompanyScope(APITestCase):
    """``list_vouchers`` reads with ``frappe.get_all`` and the state changes act on
    a voucher by name, so neither was tenant scoped."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]
        cls.voucher_b = cls.scope["voucher_b"]

    def test_listing_a_foreign_company_vouchers_is_refused(self):
        self.assertEqual(frappe.db.get_value("ASOUD Accounting Voucher", self.voucher_b, "company"), self.second)
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            voucher.list_vouchers(company=self.second)

    def test_listing_own_company_vouchers_succeeds(self):
        frappe.set_user(ACCOUNTS_A_USER)
        res = voucher.list_vouchers(company=self.company)
        self.assertIsInstance(res.get("data"), list)

    def test_acting_on_a_foreign_voucher_is_refused(self):
        frappe.set_user(MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            voucher.submit_for_approval(name=self.voucher_b)
        self.assertEqual(
            frappe.db.get_value("ASOUD Accounting Voucher", self.voucher_b, "workflow_status"), "Draft"
        )

    def test_saving_into_a_foreign_company_is_refused(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            voucher.save_voucher(
                company=self.second,
                posting_date="2026-01-02",
                lines=[
                    {"account": self.scope["coded_accounts_b"][0], "debit": 10, "credit": 0},
                    {"account": self.scope["coded_accounts_b"][1], "debit": 0, "credit": 10},
                ],
            )

def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class TestRequestCompanyScope(APITestCase):
    """The request endpoints answer for the caller's own company and own requests only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

    def setUp(self):
        super().setUp()
        # No approval stage: the request completes on submit, which is all these checks need.
        definition, _stages = make_definition(self.second, approvals=0)
        self.request_b = create(
            self.second, definition=definition, user=EMPLOYEE_B_USER, values={"reason": "درخواست شرکت دوم"},
            attachments=[{"filename": "a.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "a"}])
        frappe.set_user(EMPLOYEE_A_USER)

    def test_field_options_of_a_foreign_company_are_refused(self):
        for field_type in ("User", "Department", "Cost Center", "Warehouse", "Delivery Location", "Branch"):
            with self.assertRaises(frappe.PermissionError):
                workflow_request.request_field_options(self.second, field_type)
        self.assertIsInstance(workflow_request.request_field_options(self.company, "Department")["data"], list)

    def test_options_and_list_of_a_foreign_company_are_refused(self):
        with self.assertRaises(frappe.PermissionError):
            workflow_request.request_options(self.second)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.list_my_requests(company=self.second)

    def test_creating_in_a_foreign_company_is_refused(self):
        with self.assertRaises(frappe.PermissionError):
            workflow_request.create_request(
                company=self.second, template_key="leave", request_id="foreign-create-0001", values={})

    def test_a_foreign_request_cannot_be_read_commented_or_downloaded(self):
        name = self.request_b["name"]
        file_name = self.request_b["attachments"][0]["name"]
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_request(name)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.list_request_comments(name)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.add_request_comment(name, "نباید ثبت شود")
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment(file_name)
        self.assertEqual(frappe.db.count("Comment", {"reference_doctype": "ASOUD Workflow Request",
                                                     "reference_name": name, "comment_type": "Comment"}), 0)

    def test_the_owner_still_reads_their_own_request(self):
        frappe.set_user(EMPLOYEE_B_USER)
        self.assertEqual(workflow_request.get_request(self.request_b["name"])["data"]["company"], self.second)
        self.assertEqual(workflow_request.list_request_comments(self.request_b["name"])["data"], [])

    def test_an_hr_manager_of_another_company_is_refused_and_retry_needs_a_role(self):
        frappe.set_user(HR_MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_request(self.request_b["name"])
        with self.assertRaises(frappe.PermissionError):
            workflow_request.create_native_document(self.request_b["name"])
        frappe.set_user(EMPLOYEE_B_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.create_native_document(self.request_b["name"])


class TestOrganizationCompanyScope(APITestCase):
    """Organization chart, units, and positions gate on company scope."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

    def test_hr_manager_of_company_a_cannot_access_company_b_organization(self):
        from asoud_erp.api.v1 import organization

        frappe.set_user(HR_MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            organization.get_chart(self.second)
        with self.assertRaises(frappe.PermissionError):
            organization.save_chart({"company": self.second, "revision": 0, "rows": []})
        with self.assertRaises(frappe.PermissionError):
            organization.list_units(self.second)
        with self.assertRaises(frappe.PermissionError):
            organization.save_unit(self.second, {"title": "Unit B", "is_group": False})
        with self.assertRaises(frappe.PermissionError):
            organization.list_employees(self.second)

    def test_hr_manager_can_access_own_company_organization(self):
        from asoud_erp.api.v1 import organization

        frappe.set_user(HR_MANAGER_USER)
        res = organization.get_chart(self.company)
        self.assertIn("rows", res["data"])
        units = organization.list_units(self.company)
        self.assertIn("units", units["data"])

