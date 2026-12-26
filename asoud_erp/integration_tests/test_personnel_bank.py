"""Bank reference seeding and one person's bank details. All numbers are synthetic."""

import json

import frappe
from frappe import client
from frappe.utils import add_days, getdate, nowdate

from asoud_erp.api.v1 import employment_contracts, personnel_bank, personnel_file
from asoud_erp.integration_tests import test_personnel_documents as base
from asoud_erp.integration_tests.test_personnel_documents import account
from asoud_erp.services import native_bank_access, native_bank_reports
from asoud_erp.services import personnel_bank as service
from asoud_erp.services.bank_reference import banks, ensure_banks, load_data
from asoud_erp.services.employment_contract import (
    DEFAULT_CLAUSES,
    DEFAULT_SALARY_ROWS,
    build_personnel_context,
)

MELLI = "بانک ملی ایران"


def iban(code: str) -> str:
    bban = code + "0000000000000000123"
    return f"IR{98 - int(bban + '182700') % 97:02d}{bban}"


def card(prefix: str) -> str:
    body = prefix + "0" * (15 - len(prefix))
    total = sum(sum(divmod(int(c) * (2 if i % 2 == 0 else 1), 10)) for i, c in enumerate(body))
    return body + str(-total % 10)


def persian(text: str) -> str:
    return text.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


class TestPersonnelBank(base.PersonnelFixture):
    def setUp(self):
        super().setUp()
        ensure_banks()

    def details(self):
        return personnel_bank.get_bank_details(self.person.name)["data"]

    def save(self, **values):
        values.setdefault("revision", service.get_details(self.person).get("revision"))
        return personnel_bank.save_bank_details(self.person.name, **values)["data"]

    def filled(self):
        self.iban, self.card = iban("017"), card("603799")
        return self.save(bank_name=MELLI, account_holder="نام آزمایشی", iban=self.iban,
                         account_number="0012345", card_number=self.card)

    def test_seed_fills_the_list_and_runs_twice_without_changes(self):
        before = frappe.get_all("Bank", fields=["name", "modified"], order_by="name")
        ensure_banks()
        self.assertEqual(frappe.get_all("Bank", fields=["name", "modified"], order_by="name"), before)
        rows = personnel_bank.list_banks()["data"]
        self.assertGreaterEqual(len(rows), len(load_data()["banks"]))
        melli = next(row for row in rows if row["key"] == "melli")
        self.assertEqual((melli["id"], melli["iban_code"]), (MELLI, "017"))
        self.assertIn("603799", melli["card_bins"])
        self.assertFalse(next(row for row in rows if row["key"] == "ansar")["active"])
        self.assertIn("62198618", next(row for row in rows if row["key"] == "saman")["card_bins"])

    def test_seed_adopts_an_existing_row_without_renaming_it(self):
        frappe.db.delete("Bank")
        frappe.get_doc({"doctype": "Bank", "bank_name": "ملي", "asoud_name_en": "kept"}).insert()
        frappe.get_doc({"doctype": "Bank", "bank_name": "Manual test bank"}).insert()
        ensure_banks()
        ensure_banks()
        row = frappe.db.get_value("Bank", "ملي", ["asoud_key", "asoud_name_en", "asoud_iban_code"], as_dict=True)
        self.assertEqual((row.asoud_key, row.asoud_name_en, row.asoud_iban_code), ("melli", "kept", "017"))
        self.assertFalse(frappe.db.exists("Bank", MELLI))
        self.assertTrue(banks()["Manual test bank"]["active"])
        self.assertEqual(frappe.db.count("Bank"), len(load_data()["banks"]) + 1)

    def test_values_are_normalised_masked_and_revealed_with_an_audit_row(self):
        good, number = iban("017"), card("603799")
        saved = self.save(bank_name=MELLI, iban=persian(f"{good[2:6]} {good[6:]}"),
                          card_number=persian(number), account_number="۰۰۱۲۳۴۵",
                          cmd="asoud_erp.api.v1.personnel_bank.save_bank_details")
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name,
                         ["iban", "asoud_card_number", "bank_ac_no"]), (good, number, "0012345"))
        self.assertEqual((saved["state"], saved["masked"], saved["source"]), ("ok", True, "employee"))
        self.assertEqual(saved["card_number"], "*" * 12 + number[-4:])
        self.assertEqual(saved["warnings"], [])
        full = personnel_bank.get_full_bank_details(self.person.name)["data"]
        self.assertEqual((full["iban"], full["card_number"], full["account_number"]), (good, number, "0012345"))
        self.assertTrue(frappe.db.exists("ASOUD Security Audit",
                                         {"action": "personnel.bank_reveal", "target": self.person.name,
                                          "result": "success"}))
        logs = json.dumps([
            frappe.get_all("ASOUD Security Audit", filters={"action": ["like", "personnel.bank%"]}, pluck="details"),
            frappe.get_all("Version", filters={"docname": self.employee.name}, pluck="data")])
        self.assertNotIn(good, logs)
        self.assertNotIn(number, logs)
        self.assertNotIn("0012345", logs)
        self.assertIn("asoud_card_number", logs)
        # Nothing is copied to the Party Profile.
        self.assertFalse(frappe.db.get_value("ASOUD Party Profile", self.person.name, "iban"))

    def test_invalid_structure_is_rejected_in_persian_and_mismatch_only_warns(self):
        with self.assertRaisesRegex(frappe.ValidationError, "شبا"):
            self.save(iban="IR000000000000000000000000")
        with self.assertRaisesRegex(frappe.ValidationError, "کارت"):
            self.save(card_number="1111111111111111")
        with self.assertRaisesRegex(frappe.ValidationError, "فهرست"):
            self.save(bank_name="بانک ناموجود")
        with self.assertRaisesRegex(frappe.ValidationError, "CVV2"):
            personnel_bank.save_bank_details(
                self.person.name, cvv2="000", cmd="asoud_erp.api.v1.personnel_bank.save_bank_details",
            )
        with self.assertRaisesRegex(frappe.ValidationError, "فقط فیلدهای اطلاعات بانکی"):
            personnel_bank.save_bank_details(
                self.person.name, extra_field="unknown", cmd="asoud_erp.api.v1.personnel_bank.save_bank_details",
            )
        saved = self.save(bank_name=MELLI, iban=iban("012"), card_number=card("999999"))
        self.assertEqual([row["code"] for row in saved["warnings"]], ["iban_bank_mismatch"])

    def test_a_stale_revision_saves_nothing_and_an_unchanged_legacy_value_does_not_block(self):
        with self.assertRaises(frappe.TimestampMismatchError):
            self.save(iban=iban("017"), revision="stale")
        frappe.db.set_value("Employee", self.employee.name, "iban", "IR1")
        self.save(account_holder="نام آزمایشی")
        self.assertEqual(frappe.db.get_value("Employee", self.employee.name, "iban"), "IR1")

    def test_every_bank_change_reaches_the_history_without_numbers(self):
        self.filled()
        # Same length and last four digits, so both masks look the same.
        other = "9992345"
        self.save(account_number=other)
        self.save(account_holder="نام دوم")
        events = [event for event in personnel_file.get_personnel_file(self.person.name)["data"]["history"]
                  if event["kind"] == "bank"]
        changes = [change for event in events for change in event["changes"]]
        fields = [change["field"] for change in changes]
        self.assertEqual(fields.count("bank_ac_no"), 2)
        self.assertTrue({"bank_name", "iban", "asoud_card_number", "asoud_account_holder"} <= set(fields))
        self.assertEqual([(c["old"], c["new"]) for c in changes if c["field"] != "bank_name"],
                         [(None, None)] * (len(fields) - fields.count("bank_name")))
        for secret in (self.iban, self.card, "0012345", other):
            self.assertNotIn(secret, json.dumps(events, ensure_ascii=False))

    def test_party_values_that_differ_are_only_reported(self):
        frappe.db.set_value("ASOUD Party Profile", self.person.name, "iban", iban("012"))
        shown = self.details()
        self.assertEqual((shown["state"], shown["party_mismatch"], shown["mismatch_fields"]),
                         ("not_recorded", True, ["iban"]))
        self.assertFalse(frappe.db.get_value("Employee", self.employee.name, "iban"))

    def test_a_person_without_an_employee_uses_the_party_profile(self):
        self.person.employee = None
        self.person.save(ignore_permissions=True)
        saved = self.save(iban=iban("017"))
        self.assertEqual((saved["source"], saved["party_mismatch"]), ("party", False))
        self.assertEqual(frappe.db.get_value("ASOUD Party Profile", self.person.name, "iban"), iban("017"))

    def test_native_employee_bank_flow_tracks_format_status_and_existing_payment_mode(self):
        employee = frappe.get_doc({"doctype": "Employee", "first_name": "Native Bank",
            "company": self.company, "gender": "Male", "date_of_birth": "1980-01-01",
            "date_of_joining": "2018-01-01"}).insert()
        frappe.db.set_value("Employee", employee.name, "salary_mode", "Bank")
        original = personnel_bank.get_bank_details(employee.name)["data"]
        self.assertEqual(original["payment_account"]["state"], "needs_review")
        self.assertEqual(original["verification_state"], "not_recorded")
        result = personnel_bank.save_bank_details(employee.name, bank_name=MELLI, account_holder="صاحب حساب",
            account_number="۰۰۰۷۱۲", iban=iban("017"), revision=original["revision"])["data"]
        self.assertEqual(result["payment_account"], {"salary_mode": "Bank", "state": "default"})
        self.assertEqual(result["verification_state"], "valid_format")
        self.assertEqual(frappe.db.get_value("Employee", employee.name, "bank_ac_no"), "000712")
        self.assertNotIn("000712", json.dumps(result, ensure_ascii=False))

    def test_permissions(self):
        self.filled()
        system = self.office_admin("bank.system@example.com")
        frappe.set_user(system)
        shown = self.details()
        self.assertEqual((shown["can_edit"], shown["can_reveal"]), (True, True))
        self.assertNotIn(self.iban, json.dumps(shown, ensure_ascii=False))
        frappe.set_user("Administrator")

        frappe.set_user(self.user)
        own = self.details()
        self.assertEqual((own["state"], own["can_edit"], own["can_reveal"]), ("ok", False, False))
        self.assertNotIn(self.card, json.dumps(own, ensure_ascii=False))
        for call in (lambda: personnel_bank.get_full_bank_details(self.person.name),
                     lambda: self.save(account_holder="x")):
            with self.assertRaises(frappe.PermissionError):
                call()
        native = frappe.get_doc("Employee", self.employee.name)
        native.apply_fieldlevel_read_permissions()
        self.assertFalse(native.get("asoud_card_number"))
        frappe.set_user("Administrator")

        frappe.set_user(self.hr_without_grant(Employee=["read"]))
        hidden = self.details()
        self.assertEqual(hidden["state"], "not_permitted")
        self.assertFalse({"iban", "card_number", "account_number", "bank_name"} & set(hidden))
        # Native read permission stays available for nonsensitive Employee fields.
        native = frappe.get_doc("Employee", self.employee.name)
        native.check_permission("read")
        for field in ("iban", "bank_ac_no"):
            self.assertEqual(int(native.meta.get_field(field).permlevel or 0), native_bank_access.BANK_LEVEL)
        native_response = client.get("Employee", self.employee.name)
        self.assertEqual(native_response["name"], self.employee.name)
        self.assertNotIn(self.iban, frappe.as_json(native_response))
        self.assertNotIn(self.card, frappe.as_json(native_response))
        rows = client.get_list("Employee", filters={"name": self.employee.name},
                               fields=["name", "iban", "bank_ac_no", "asoud_card_number"])
        self.assertEqual(rows[0]["name"], self.employee.name)
        self.assertNotIn(self.iban, frappe.as_json(rows))
        self.assertNotIn("0012345", frappe.as_json(rows))
        with self.assertRaises(frappe.PermissionError):
            personnel_bank.get_full_bank_details(self.person.name)
        with self.assertRaises(frappe.PermissionError):
            personnel_bank.save_bank_details(self.person.name, account_holder="x", revision="any")
        frappe.set_user("Administrator")

        frappe.set_user(self.foreign_hr())
        for call in (self.details, lambda: personnel_bank.get_full_bank_details(self.person.name),
                     lambda: personnel_bank.save_bank_details(self.person.name, account_holder="x", revision="any")):
            with self.assertRaises(frappe.PermissionError):
                call()

    def test_native_bank_report_requires_financial_grant_and_requested_company(self):
        hr = self.hr_without_grant(Employee=["read"], **{"Salary Slip": ["read"]})
        finance = self.office_admin("bank.reports@example.com")
        frappe.set_user(hr)
        for report in sorted(native_bank_reports.BANK_REPORTS):
            with self.assertRaises(frappe.PermissionError):
                native_bank_reports.run(report, {"company": self.company})
        frappe.set_user(finance)
        report = frappe.get_doc("Report", "Bank Remittance")
        columns, *_ = report.execute_script_report({"company": self.company})
        self.assertIn("employee_account_no", [row["fieldname"] for row in columns])
        with self.assertRaises(frappe.PermissionError):
            report.execute_script_report({"company": "Foreign Synthetic Company"})

    def test_native_employee_bank_account_remains_available_to_in_scope_payment_staff(self):
        finance = account("native.payments@example.com", "Accounts User")
        frappe.get_doc({"doctype": "User Permission", "user": finance, "allow": "Company",
                        "for_value": self.company, "apply_to_all_doctypes": 1}).insert()
        acct = frappe.get_doc({"doctype": "Bank Account", "account_name": "Synthetic personnel payout",
            "bank": MELLI, "bank_account_no": "0007123", "party_type": "Employee",
            "party": self.employee.name, "company": self.company}).insert()
        frappe.set_user(finance)
        self.assertEqual(native_bank_access.get_bank_account_details(acct.name)["bank_account_no"], "0007123")
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            native_bank_access.get_bank_account_details(acct.name)

    def test_contract_iban_only_for_the_grant(self):
        self.filled()
        row = employment_contracts._employee_for_contract(self.employee.name)
        self.assertEqual(build_personnel_context(service.with_contract_iban(row))["iban"], self.iban)
        stored = {"rendered": [f"شبا: {self.iban}"]}
        self.assertEqual(service.hide_contract_iban(self.company, self.employee.name, stored), stored)
        frappe.set_user(self.hr_without_grant())
        row = frappe._dict(name=self.employee.name, company=self.company)
        self.assertEqual(build_personnel_context(service.with_contract_iban(row))["iban"], "")
        masked = service.hide_contract_iban(self.company, self.employee.name, stored)
        self.assertNotIn(self.iban, json.dumps(masked))
        frappe.set_user(self.user)
        self.assertEqual(service.hide_contract_iban(self.company, self.employee.name, stored), stored)

    def contract_with_iban(self) -> str:
        """A draft whose clause carries the employee's IBAN, saved by a grant holder."""
        clauses = [*DEFAULT_CLAUSES, {**DEFAULT_CLAUSES[-1], "id": "bank_account", "order": 99,
                                      "title": "حساب", "body": "شبا {{personnel.iban}}"}]
        employment_contracts.save_contract_template(self.company, clauses, DEFAULT_SALARY_ROWS)
        employment_contracts.publish_contract_template(self.company)
        return employment_contracts.save_contract_draft(
            self.company, self.employee.name, nowdate(), client_id=frappe.generate_hash(length=20),
        )["data"]["contract_id"]

    def contract_texts(self, contract: str) -> str:
        # An HR User cannot open the personnel file, so its contract rows are read at their source.
        row = frappe.db.get_value("Employee", self.employee.name, ["name", "company"], as_dict=True)
        return json.dumps([
            employment_contracts.get_contract(contract)["data"],
            employment_contracts.get_contract_print(contract)["data"],
            personnel_file._contracts(row, getdate()),
        ], ensure_ascii=False, default=str)

    def test_contract_text_shows_the_iban_to_the_grant_and_the_person_only(self):
        self.filled()
        old = self.iban
        contract = self.contract_with_iban()
        spaced = persian(" ".join(old[i:i + 4] for i in range(0, 26, 4)))
        personnel_file.save_contract(self.person.name, add_days(nowdate(), -700), f"واریز به {spaced} انجام می‌شود",
                                     end_date=add_days(nowdate(), -500))
        clerk = account("bank.clerk@example.com", "HR User")
        frappe.get_doc({"doctype": "User Permission", "user": clerk, "allow": "Company",
                        "for_value": self.company, "apply_to_all_doctypes": 1}).insert()
        preview = employment_contracts.prepare_contract(self.company, self.employee.name)["data"]
        self.assertIn(old, json.dumps(preview["rendered_clauses"]))
        full = self.contract_texts(contract)
        self.assertIn(old, full)
        self.assertIn(spaced, full)
        # The stored text keeps the old number after the employee's IBAN changes or is cleared.
        for current in (iban("012"), ""):
            self.save(iban=current, bank_name="")
            frappe.set_user(clerk)
            shown = self.contract_texts(contract)
            self.assertNotIn(old, shown)
            self.assertNotIn(spaced, shown)
            self.assertIn("IR" + "*" * 20 + old[-4:], shown)
            preview = employment_contracts.prepare_contract(self.company, self.employee.name)["data"]
            self.assertNotIn(iban("012"), json.dumps(preview))
            frappe.set_user("Administrator")
        frappe.set_user(self.user)
        own = json.dumps(personnel_file.get_personnel_file(self.person.name)["data"]["contracts"],
                         ensure_ascii=False)
        self.assertIn(spaced, own)
