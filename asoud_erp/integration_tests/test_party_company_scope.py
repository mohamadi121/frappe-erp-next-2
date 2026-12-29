"""SEC-BP-02: party.list_parties must be company scoped and must not dump bank data.

`company` used to be optional, so the endpoint answered for every company and
returned the bank name, IBAN and account numbers of parties the caller could not
even see. Before the fix an Accounts User restricted to Company A received every
party of Company B, IBAN included.
"""

import json

import frappe

from asoud_erp.api.v1 import party
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    ACCOUNTS_A_USER,
    EMPLOYEE_A_USER,
    IBAN_A,
    IBAN_B,
    MANAGER_USER,
    setup_tenancy,
)


def _rows(**kwargs) -> list[dict]:
    return party.list_parties(**kwargs)["data"]


class TestPartyCompanyScope(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]
        cls.party_a = cls.scope["party_a"]
        cls.party_b = cls.scope["party_b"]

    def test_company_is_required(self):
        """No company means no answer, instead of every company."""
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(TypeError):
            party.list_parties()
        with self.assertRaises(frappe.PermissionError):
            party.list_parties(company="")

    def test_foreign_company_is_rejected(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            party.list_parties(company=self.second)

    def test_employee_role_cannot_list_parties_of_own_company(self):
        """An Active Employee passes the company check but holds no accounting role."""
        frappe.set_user(EMPLOYEE_A_USER)
        with self.assertRaises(frappe.PermissionError):
            party.list_parties(company=self.company)

    def test_foreign_party_and_bank_details_never_leak(self):
        """Company B's party exists and carries IBAN_B, so the leak is observable."""
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_b, "iban"), IBAN_B)
        frappe.set_user(ACCOUNTS_A_USER)
        body = json.dumps(_rows(company=self.company), ensure_ascii=False, default=str)
        self.assertNotIn(self.party_b, body)
        self.assertNotIn(IBAN_B, body)

    def test_bank_details_need_the_party_master_roles(self):
        """Accounts Manager pays suppliers and keeps them; an Accounts User may not."""
        frappe.set_user(MANAGER_USER)
        manager_rows = _rows(company=self.company)
        self.assertEqual([row["iban"] for row in manager_rows if row["name"] == self.party_a], [frappe.db.get_value("ASOUD Party Profile", self.party_a, "iban")])
        frappe.set_user(ACCOUNTS_A_USER)
        own = next(row for row in _rows(company=self.company) if row["name"] == self.party_a)
        for field in ("iban", "bank_name", "account_number", "card_number", "account_holder"):
            self.assertNotIn(field, own)

    def test_save_party_response_redacts_bank_details_for_accounts_user(self):
        """SEC-BP-05: the write response must not hand a cashier the bank data.

        `save_party` redacted only the salary `FINANCIAL_FIELDS`; the party's bank
        keys came back to an `Accounts User` even though `list_parties` hides them.
        """
        frappe.set_user(ACCOUNTS_A_USER)
        # The revised contract explicitly rejects unauthorized bank payloads;
        # it no longer reports success while silently dropping those fields.
        current = party.get_party(self.company, self.party_a)["data"]
        with self.assertRaises(frappe.PermissionError):
            party.save_party(
                name=self.party_a, party_type="Individual", display_name="ASOUD Scope Party A",
                roles=["Other"], company=self.company, iban=IBAN_B,
                revision=current["profile_revision"],
            )
        # The same role must not silently overwrite the stored bank data either.
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_a, "iban"), IBAN_A)

    def test_save_party_response_keeps_bank_details_for_accounts_manager(self):
        frappe.set_user(MANAGER_USER)
        data = party.save_party(
            name=self.party_a,
            revision=party.get_party(self.company, self.party_a)["data"]["profile_revision"],
            party_type="Individual",
            display_name="ASOUD Scope Party A",
            roles=json.dumps(["Other"]),
            company=self.company,
        )["data"]
        for field in ("bank_name", "iban", "account_number", "card_number", "account_holder"):
            self.assertIn(field, data)

    def test_scoped_page_count_and_direct_detail(self):
        frappe.set_user(ACCOUNTS_A_USER)
        page = party.get_party_page(self.company, search="ASOUD Scope Party", page_length=1)["data"]
        self.assertLessEqual(len(page["items"]), 1)
        expected = frappe.get_list("ASOUD Party Profile", filters={"company": self.company, "disabled": 0},
            or_filters=[["display_name", "like", "%ASOUD Scope Party%"]], pluck="name", limit_page_length=0)
        self.assertEqual(page["total"], len(expected))
        self.assertNotIn(self.party_b, [row["name"] for row in page["items"]])
        own = party.get_party(self.company, self.party_a)["data"]
        self.assertEqual(own["name"], self.party_a)
        for field in (*party.BANK_FIELDS, "credit_limit", "opening_balance", "balance_type"):
            self.assertNotIn(field, own)
        with self.assertRaises(frappe.PermissionError):
            party.get_party(self.company, self.party_b)

    def test_required_revision_and_stale_revision_do_not_write(self):
        frappe.set_user(MANAGER_USER)
        original = frappe.db.get_value("ASOUD Party Profile", self.party_a, "display_name")
        payload = dict(name=self.party_a, company=self.company, party_type="Individual",
                       display_name="Changed Without Revision", roles=["Other"])
        for revision in (None, "stale"):
            with self.assertRaises(frappe.TimestampMismatchError):
                party.save_party(**payload, revision=revision)
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_a, "display_name"), original)

    def test_organization_registration_replays_same_profile(self):
        from uuid import uuid4

        frappe.set_user("Administrator")
        payload = dict(company=self.company, party_type="Organization", roles=["Other"],
                       display_name="Directory Organization " + uuid4().hex, identity_request_id=str(uuid4()))
        first = party.save_party(**payload)["data"]
        replay = party.save_party(**payload)["data"]
        self.assertEqual(first["name"], replay["name"])
        self.assertFalse(frappe.db.get_value("ASOUD Party Profile", first["name"], "person_identity"))

    def test_import_preview_never_inserts_and_rejects_finance(self):
        from uuid import uuid4

        frappe.set_user("Administrator")
        title = "Preview Only " + uuid4().hex
        row = dict(party_type="Organization", display_name=title, role="Other", identity_request_id=str(uuid4()))
        result = party.import_party_rows(self.company, [row], preview=1)["data"]
        self.assertEqual(result["saved"], 0)
        self.assertEqual(result["rows"][0]["status"], "valid")
        self.assertFalse(frappe.db.exists("ASOUD Party Profile", {"display_name": title}))
        denied = party.import_party_rows(self.company, [{**row, "iban": IBAN_A}], preview=0)["data"]
        self.assertEqual(denied["failed"], 1)
        self.assertEqual(denied["saved"], 0)

    def test_related_contact_revision_and_foreign_record_are_enforced(self):
        from uuid import uuid4

        frappe.set_user("Administrator")
        title = "Directory Contact " + uuid4().hex
        request_id = str(uuid4())
        values = {"first_name": title, "phone": "02112345678", "mobile_no": "09121234567"}
        created = party.save_party_related(self.company, self.party_a, "contacts",
            values, request_id=request_id)["data"]
        replay = party.save_party_related(self.company, self.party_a, "contacts",
            values, request_id=request_id)["data"]
        self.assertEqual(created["name"], replay["name"])
        self.assertEqual(frappe.db.count("Contact", {"first_name": title}), 1)
        with self.assertRaises(frappe.ValidationError):
            party.save_party_related(self.company, self.party_a, "contacts",
                {**values, "first_name": "Different"}, request_id=request_id)
        current = frappe.get_doc("Contact", created["name"])
        with self.assertRaises(frappe.TimestampMismatchError):
            party.save_party_related(self.company, self.party_a, "contacts", {"first_name": "Stale"},
                record=current.name, revision="stale")
        party.save_party_related(self.company, self.party_a, "contacts", {"phone": "02187654321"},
            record=current.name, revision=str(current.modified))
        current.reload()
        self.assertEqual(current.mobile_no, "09121234567")
        self.assertEqual(current.phone, "02187654321")
        with self.assertRaises(frappe.PermissionError):
            party.save_party_related(self.second, self.party_b, "contacts", {"first_name": "Foreign"},
                record=current.name, revision=str(current.modified))

    def test_foreign_identifier_is_not_reported_as_missing_identity(self):
        from uuid import uuid4

        frappe.set_user("Administrator")
        created = party.save_party(company=self.company, party_type="Organization", roles=["Other"],
            display_name="Foreign Directory " + uuid4().hex, nationality="Germany",
            foreign_identifier="DE-" + uuid4().hex, identity_request_id=str(uuid4()))["data"]
        page = party.get_party_page(self.company, search=created["display_name"], review="incomplete")["data"]
        self.assertEqual(page["total"], 0)
        self.assertEqual(page["items"], [])


class TestPartyWriteCompanyScope(APITestCase):
    """SEC-BP-04: a party write must stay inside the caller's company."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]
        cls.party_a = cls.scope["party_a"]
        cls.party_b = cls.scope["party_b"]

    def _payload(self, name: str, **extra) -> dict:
        return {"name": name, "party_type": "Individual", "roles": json.dumps(["Other"]),
                "revision": party.profile_revision(frappe.get_doc("ASOUD Party Profile", name)), **extra}

    def test_writing_a_foreign_party_is_refused(self):
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            party.save_party(**self._payload(self.party_b, display_name="ASOUD Scope Party B",
                                            company=self.second))
        with self.assertRaises(frappe.PermissionError):
            party.disable_party(name=self.party_b)
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_b, "disabled"), 0)

    def test_moving_a_foreign_party_into_the_own_company_is_refused(self):
        """F-P1: the loaded profile's own company was never checked.

        An Accounts User of company A could load company B's profile and pass
        ``company=A``: only the *target* company was validated, so ``doc.save()``
        moved B's party (and returned its PII) into A. The origin company must be
        required too.
        """
        frappe.set_user(ACCOUNTS_A_USER)
        with self.assertRaises(frappe.PermissionError):
            party.save_party(
                name=self.party_b,
                party_type="Individual",
                display_name="ASOUD Scope Party B Moved",
                roles=json.dumps(["Other"]),
                company=self.company,
                iban=IBAN_A,
            )
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_b, "company"), self.second)
        self.assertEqual(
            frappe.db.get_value("ASOUD Party Profile", self.party_b, "display_name"), "ASOUD Scope Party B"
        )

    def test_update_keeps_the_company_when_the_argument_is_omitted(self):
        """Omitting `company` must not move a profile out of its tenant."""
        frappe.set_user(ACCOUNTS_A_USER)
        party.save_party(**self._payload(self.party_a, display_name="ASOUD Scope Party A"))
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.party_a, "company"), self.company)
