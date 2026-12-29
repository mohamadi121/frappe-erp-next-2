import hashlib
import json
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase

from asoud_erp.api.v1 import (
    employment_certificates,
    employment_contracts,
    forms,
    hiring_orders,
    personnel_introduction_letters,
    salary_change_orders,
)


def document_schema():
    return {
        "kind": "Document",
        "module": "HR",
        "target": "Journal Entry",
        "title": "قالب عمومی آزمایشی",
        "sections": [{"id": "main", "title": "اصلی", "fields": [
            {"key": "posting_date", "label": "تاریخ", "type": "Date", "native_key": "posting_date"},
            {"key": "accounts", "label": "ردیف‌ها", "type": "Table", "native_key": "accounts", "columns": [
                {"key": "debit", "label": "مبلغ", "type": "Money", "native_key": "debit_in_account_currency"},
            ]},
        ]}],
    }


def fingerprint(name):
    stored = frappe.db.get_value("ASOUD Form", name,
        ["name", "title", "kind", "module_key", "draft_json", "draft_version",
         "active_revision", "disabled", "pending_review", "modified"], as_dict=True)
    history = frappe.get_all("ASOUD Form Revision", filters={"form": name},
        fields=["name", "version", "schema_json", "published_on"], order_by="version")
    return hashlib.sha256(json.dumps([stored, history], sort_keys=True, default=str).encode()).hexdigest()


class TestHrTemplateGuard(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.savepoint("hr_template_guard_fixture")
        self.addCleanup(frappe.db.rollback, save_point="hr_template_guard_fixture")
        # The template paths only need the office identity; no charts/HR/financial
        # fixtures are created and no pre-existing template is used.
        self.company = f"HR Template Guard {uuid4().hex[:12]}"
        frappe.get_doc({"doctype": "Company", "name": self.company,
            "company_name": self.company, "abbr": uuid4().hex[:5].upper(),
            "default_currency": "IRR"}).db_insert()

    def test_generic_hr_document_still_saves_and_publishes(self):
        draft = forms.save_form(self.company, document_schema(), client_id=uuid4().hex)["data"]
        published = forms.transition(draft["name"], "publish", draft["draft_version"])["data"]
        self.assertEqual(published["status"], "Published")
        self.assertEqual(published["schema"]["sections"][0]["id"], "main")
        self.assertNotIn("template_family", published)
        saved = forms.save_form(self.company, {**document_schema(), "title": "ویرایش فرم عمومی"},
            name=draft["name"], expected_version=published["draft_version"])["data"]
        self.assertEqual(saved["title"], "ویرایش فرم عمومی")

    def test_shared_designer_contract_reuses_identity_and_checks_version(self):
        template = {"title": "قالب قرارداد کار", "clauses": employment_contracts.DEFAULT_CLAUSES,
                    "salary_rows": employment_contracts.DEFAULT_SALARY_ROWS}
        saved = forms.save_form(self.company, template, specialist_family="contract", expected_version=0)["data"]
        name = saved["template_id"]
        with self.assertRaises(frappe.ValidationError):
            forms.save_form(self.company, template, specialist_family="contract", expected_version=0)
        forms.transition(name, "publish", saved["draft_version"], company=self.company, specialist_family="contract")
        self.assertEqual(frappe.db.count("ASOUD Form", {"company": self.company}), 1)
        self.assertEqual(frappe.db.count("ASOUD Form Revision", {"form": name}), 1)

    def test_specialized_drafts_and_versions_are_preserved(self):
        company = self.company
        families = (
            ("contract", lambda: employment_contracts.save_contract_template(
                company, employment_contracts.DEFAULT_CLAUSES, employment_contracts.DEFAULT_SALARY_ROWS),
             lambda: employment_contracts.publish_contract_template(company)),
            ("hiring", lambda: hiring_orders.save_hiring_order_template(company),
             lambda: hiring_orders.publish_hiring_order_template(company)),
            ("certificate", lambda: employment_certificates.save_template_draft(
                company, clauses=employment_certificates.DEFAULT_TEMPLATE["clauses"]),
             lambda: employment_certificates.publish_template(company)),
            ("introduction", lambda: personnel_introduction_letters.save_template_draft(company),
             lambda: personnel_introduction_letters.publish_template(company)),
            ("salary", lambda: salary_change_orders.save_salary_change_order_template(company),
             lambda: salary_change_orders.publish_salary_change_order_template(company)),
        )
        for family, save, publish in families:
            with self.subTest(family=family):
                save()
                row, = [r for r in forms.list_forms(company, "Document", manage=1)["data"]
                        if r.get("template_family") == family]
                name = row["name"]
                self.assertNotIn("schema", row)
                self.assertEqual(forms.get_form(name, manage=1)["data"]["template_family"], family)
                self.assertFalse(row["template_design_blocked"])
                self.assertIsNone(row["active_revision"])
                self._assert_generic_writes_denied(row)
                publish()
                row = forms.get_form(name, manage=1)["data"]
                self.assertEqual(row["status"], "Published")
                self.assertTrue(row["active_revision"])
                self._assert_generic_writes_denied(row)

    def _assert_generic_writes_denied(self, row):
        name, version = row["name"], row["draft_version"]
        before = fingerprint(name)
        with self.assertRaisesRegex(frappe.ValidationError, "طراح اختصاصی سند"):
            forms.save_form(self.company, document_schema(), name=name, expected_version=version)
        self.assertEqual(fingerprint(name), before)
        for action in ("publish", "review", "disable", "enable"):
            with self.assertRaisesRegex(frappe.ValidationError, "طراح اختصاصی سند"):
                forms.transition(name, action, version)
            self.assertEqual(fingerprint(name), before)
        with self.assertRaisesRegex(frappe.ValidationError, "طراح اختصاصی سند"):
            forms.copy_form(self.company, name)
        self.assertEqual(fingerprint(name), before)

    def test_public_schema_cannot_claim_reserved_modules(self):
        for key in ("hiring_order", "salary_change_order"):
            with self.assertRaisesRegex(frappe.ValidationError, "طراح اختصاصی سند"):
                forms.save_form(self.company, {**document_schema(), "module": key}, client_id=uuid4().hex)

    def test_duplicate_module_templates_are_not_safe_design_destinations(self):
        hiring_orders.save_hiring_order_template(self.company)
        source = frappe.get_doc("ASOUD Form", hiring_orders._template_form_name(self.company))
        duplicate = frappe.copy_doc(source)
        duplicate.name = uuid4().hex
        duplicate.docstatus = 0
        duplicate.db_insert()
        rows = [r for r in forms.list_forms(self.company, "Document", manage=1)["data"]
                if r.get("template_family") == "hiring"]
        self.assertEqual({r["name"] for r in rows}, {source.name, duplicate.name})
        self.assertTrue(all(r["template_design_blocked"] for r in rows))
        self.assertTrue(forms.get_form(duplicate.name, manage=1)["data"]["template_design_blocked"])

    def test_legacy_introduction_revision_remains_readable_without_rewrite(self):
        personnel_introduction_letters.save_template_draft(self.company)
        name = personnel_introduction_letters._template_name(self.company)
        doc = frappe.get_doc("ASOUD Form", name)
        legacy = frappe.get_doc({"doctype": "ASOUD Form Revision",
            "version": 1, "schema_json": doc.draft_json})
        legacy.db_insert()
        frappe.db.set_value("ASOUD Form", name, "active_revision", legacy.name)
        before = fingerprint(name)
        row = forms.get_form(name, manage=1)["data"]
        self.assertEqual(row["template_family"], "introduction")
        self.assertEqual(row["version"], 1)
        self._assert_generic_writes_denied(row)
        self.assertEqual(fingerprint(name), before)
        self.assertFalse(frappe.db.get_value("ASOUD Form Revision", legacy.name, "form"))
