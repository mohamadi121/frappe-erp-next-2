import base64
import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests.utils import FrappeTestCase

from asoud_erp.api.v1 import form_excel, forms
from asoud_erp.services.form_excel_workbook import read_workbook, write_workbook


class TestFormExcel(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.savepoint("asoud_form_excel_test")
        self.addCleanup(frappe.db.rollback, save_point="asoud_form_excel_test")
        self.addCleanup(frappe.set_user, "Administrator")
        self.test_key = patch.dict(frappe.conf, {"asoud_form_excel_origin_key": uuid4().hex + uuid4().hex})
        self.test_key.start()
        self.addCleanup(self.test_key.stop)
        self.office, self.other = [self._office() for _ in range(2)]
        frappe.defaults.set_user_default("company", self.office, user="Administrator")

    def _office(self):
        name = "XLSX Test " + uuid4().hex[:12]
        frappe.get_doc({"doctype": "Company", "name": name, "company_name": name,
                        "default_currency": "IRR", "abbr": uuid4().hex[:5].upper()}).db_insert()
        return name

    def _content(self, schemas, company=None, *, version="0.2"):
        company = company or self.office
        data = form_excel.get_template(company)["data"]["content"]
        manifest, _ = read_workbook(base64.b64decode(data))
        rows = [{"ref": f"r{i:03}", "schema": s} for i, s in enumerate(schemas, 1)]
        content = write_workbook(rows, kind="template", ticket=manifest["origin_ticket"], version=version)
        return base64.b64encode(content).decode()

    def _schema(self, title="آزمون درخواست جدید"):
        return {"title": title, "kind": "Request", "schema_version": 2, "module": "HR",
                "sections": [{"id": "main", "title": "مشخصات", "fields": [
                    {"key": "description", "label": "توضیح", "type": "LongText", "required": True}]}]}

    def _drafts(self):
        return frappe.get_all("ASOUD Form", filters={"company": self.office,
                                                    "kind": ["in", ["Request", "Document"]]},
                              pluck="name", limit_page_length=0)

    def _document(self, title="سند عمومی آزمایشی"):
        return {"title": title, "kind": "Document", "schema_version": 2, "module": "Finance",
                "target": "Journal Entry", "sections": [{"id": "main", "title": "مشخصات", "fields": [
                    {"key": "posting_date", "label": "تاریخ ثبت", "type": "Date", "native_key": "posting_date"},
                    {"key": "accounts", "label": "ردیف‌ها", "type": "Table", "native_key": "accounts",
                     "columns": [{"key": "debit", "label": "مبلغ", "type": "Money",
                                  "native_key": "debit_in_account_currency"}]},
                ]}]}

    def test_all_ten_are_new_drafts_preview_preserves_schema_and_retry_replays(self):
        src = Path(__file__).parents[1] / "services" / "hr_form_presets.json"
        schemas = list(json.loads(src.read_text(encoding="utf-8")).values())
        content = self._content(schemas)
        preview = form_excel.preview_workbook(self.office, content)["data"]
        self.assertEqual(preview["errors"], [])
        self.assertEqual([x["schema"] for x in preview["forms"]], schemas)
        self.assertEqual(self._drafts(), [])
        result = form_excel.commit_workbook(self.office, content, preview["confirmation"])["data"]
        self.assertEqual(len(result["forms"]), 10)
        for item, original in zip(result["forms"], schemas, strict=True):
            stored = frappe.get_doc("ASOUD Form", item["name"])
            self.assertEqual(json.loads(stored.draft_json), original)
            self.assertFalse(stored.active_revision)
        self.assertEqual(frappe.db.count("ASOUD Form Entry", {"company": self.office}), 0)
        self.assertEqual(frappe.db.count("ASOUD Workflow Request", {"company": self.office}), 0)
        self.assertTrue(form_excel.commit_workbook(self.office, content, preview["confirmation"])["data"]["replayed"])
        self.assertEqual(len(self._drafts()), 10)
        self.assertEqual(form_excel.list_history(self.office)["data"]["items"][0]["count"], 10)

    def test_middle_error_and_database_rollback_are_atomic(self):
        invalid = self._schema("تعریف نامعتبر")
        # A semantic error in the middle: a date comparison pointing to a missing field.
        invalid["sections"][0]["fields"] = [{"key": "date", "label": "تاریخ", "type": "Date",
                                            "after_or_equal": "missing_date"}]
        bad = self._content([self._schema("اول"), invalid, self._schema("آخر")])
        broken = form_excel.preview_workbook(self.office, bad)["data"]
        self.assertEqual(broken["errors"][0]["row"], 8)
        self.assertFalse(broken["confirmation"])
        self.assertEqual(self._drafts(), [])

        good = self._content([self._schema("اول"), self._document("دوم")], version="0.3")
        key = form_excel.preview_workbook(self.office, good)["data"]["confirmation"]
        original = forms.save_form

        def fail_second(company, schema, *args, **kwargs):
            if schema["title"] == "دوم":
                self.assertEqual(len(self._drafts()), 1)
                frappe.throw("خطای آزمایشی پس از نوشتن فرم اول")
            return original(company, schema, *args, **kwargs)

        with patch.object(forms, "save_form", side_effect=fail_second), self.assertRaises(frappe.ValidationError):
            form_excel.commit_workbook(self.office, good, key)
        self.assertEqual(self._drafts(), [])
        self.assertEqual(form_excel.list_history(self.office)["data"]["items"], [])
        self.assertEqual(len(form_excel.commit_workbook(self.office, good, key)["data"]["forms"]), 2)

    def test_mixed_general_forms_roundtrip_and_specialty_is_not_writable(self):
        schemas = [self._schema("درخواست آزمایشی"), self._document()]
        content = self._content(schemas, version="0.3")
        preview = form_excel.preview_workbook(self.office, content)["data"]
        self.assertEqual(preview["errors"], [])
        result = form_excel.commit_workbook(self.office, content, preview["confirmation"])["data"]
        names = [item["name"] for item in result["forms"]]
        for name, schema in zip(names, schemas, strict=True):
            stored = frappe.get_doc("ASOUD Form", name)
            self.assertEqual(stored.kind, schema["kind"])
            self.assertEqual(json.loads(stored.draft_json), schema)
            self.assertFalse(stored.active_revision)
        self.assertEqual(set(names), {r["name"] for r in form_excel.get_catalog(self.office)["data"]["items"]})
        exported = form_excel.export_workbook(self.office, names)["data"]["content"]
        manifest, actual = read_workbook(base64.b64decode(exported))
        self.assertEqual(manifest["revision"], "0.3")
        self.assertEqual([r["schema"] for r in actual], schemas)
        self.assertTrue(form_excel.commit_workbook(self.office, content, preview["confirmation"])["data"]["replayed"])
        blocked = self._content([{**schemas[1], "module": "hiring_order"}], version="0.3")
        denied = form_excel.preview_workbook(self.office, blocked)["data"]
        self.assertTrue(denied["errors"])
        self.assertFalse(denied["confirmation"])
        self.assertEqual(set(self._drafts()), set(names))
        self.assertEqual(frappe.db.count("ASOUD Form Entry", {"company": self.office}), 0)
        self.assertEqual(frappe.db.count("ASOUD Workflow Request", {"company": self.office}), 0)
        self.assertEqual(frappe.db.count("Journal Entry", {"company": self.office}), 0)

    def test_live_office_change_and_role_gate(self):
        content = self._content([self._schema()])
        ticket = form_excel.preview_workbook(self.office, content)["data"]["confirmation"]
        frappe.defaults.set_user_default("company", self.other, user="Administrator")
        with self.assertRaises(frappe.PermissionError):
            form_excel.commit_workbook(self.office, content, ticket)
        self.assertIn("منشأ", form_excel.preview_workbook(self.other, content)["data"]["errors"][0]["message"])
        account = frappe.get_doc({"doctype": "User", "email": f"xlsx-{uuid4().hex}@example.test",
                                  "first_name": "کاربر آزمایشی", "send_welcome_email": 0})
        account.insert(ignore_permissions=True)
        frappe.set_user(account.name)
        with self.assertRaises(frappe.PermissionError):
            form_excel.get_template(self.office)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            form_excel.get_template(self.office)

    def test_existing_published_definition_and_revision_are_not_rewritten(self):
        source = forms.save_form(self.office, self._schema("فرم منتشرشده قبلی"), client_id=uuid4().hex)["data"]
        forms.transition(source["name"], "publish", source["draft_version"])
        baseline = frappe.get_doc("ASOUD Form", source["name"])
        revision = frappe.db.get_value("ASOUD Form Revision", baseline.active_revision, "schema_json")
        exported = form_excel.export_workbook(self.office, [source["name"]], "published")["data"]["content"]
        preview = form_excel.preview_workbook(self.office, exported)["data"]
        self.assertEqual(preview["errors"], [])
        result = form_excel.commit_workbook(self.office, exported, preview["confirmation"])["data"]
        self.assertNotEqual(result["forms"][0]["name"], source["name"])
        after = frappe.get_doc("ASOUD Form", source["name"])
        self.assertEqual(after.active_revision, baseline.active_revision)
        self.assertEqual(after.draft_json, baseline.draft_json)
        self.assertEqual(frappe.db.get_value("ASOUD Form Revision", after.active_revision, "schema_json"), revision)


    def test_salary_designer_cannot_preview_or_export_another_hr_family(self):
        from asoud_erp.services import office_permission_profiles as access

        office = frappe.new_doc('ASOUD Company Setup')
        office.company, office.office_saved = self.office, 1
        office.save(ignore_permissions=True)
        all_templates = form_excel.get_template(self.office, include_hr=1)['data']['content']
        preview = form_excel.preview_workbook(self.office, all_templates)['data']
        saved = form_excel.commit_workbook(self.office, all_templates, preview['confirmation'])['data']
        employee = frappe.get_doc({'doctype': 'Employee', 'first_name': 'Excel Designer',
            'gender': 'Male', 'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': self.office, 'status': 'Active', 'create_user_permission': 0}).insert(ignore_permissions=True)
        account = access.create_account(self.office, employee.name, 'xlsx.' + uuid4().hex + '@example.com')
        access.save_account_access(self.office, employee.name, {}, account['token'],
                                   action_permissions=['forms.design', 'salary.orders.design'])
        frappe.set_user(account['user'])
        frappe.defaults.set_user_default('company', self.office)
        workbook = form_excel.get_template(self.office, include_hr=1)['data']['content']
        _, rows = read_workbook(base64.b64decode(workbook))
        self.assertEqual([row['schema']['hr_template']['family'] for row in rows], ['salary'])
        self.assertFalse(form_excel.preview_workbook(self.office, workbook)['data']['errors'])
        self.assertEqual(len(form_excel.get_catalog(self.office)['data']['items']), 1)
        with self.assertRaises(frappe.PermissionError):
            form_excel.preview_workbook(self.office, all_templates)
        with self.assertRaises(frappe.PermissionError):
            form_excel.export_workbook(self.office, [item['name'] for item in saved['forms']])

    def test_hr_templates_preview_version_replay_and_company_scope(self):
        from asoud_erp.api.v1 import employment_contracts, salary_change_orders

        content = form_excel.get_template(self.office, include_hr=1)['data']['content']
        preview = form_excel.preview_workbook(self.office, content)['data']
        self.assertEqual(preview['errors'], [])
        self.assertEqual(len(preview['forms']), 4)
        with self.assertRaises(frappe.PermissionError):
            form_excel.preview_workbook(self.other, content)
        frappe.defaults.set_user_default('company', self.other, user='Administrator')
        try:
            self.assertTrue(form_excel.preview_workbook(self.other, content)['data']['errors'])
        finally:
            frappe.defaults.set_user_default('company', self.office, user='Administrator')
        # Salary orders are ASOUD Form Entry records, not a separate DocType.
        before = {dt: frappe.db.count(dt) for dt in ('Contract', 'ASOUD Form Entry', 'ASOUD Workflow Request')}
        result = form_excel.commit_workbook(self.office, content, preview['confirmation'])['data']
        self.assertEqual(len(result['forms']), 4)
        self.assertTrue(form_excel.commit_workbook(self.office, content, preview['confirmation'])['data']['replayed'])
        self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})
        for item in result['forms']:
            self.assertFalse(frappe.db.get_value('ASOUD Form', item['name'], 'active_revision'))
        exported = form_excel.export_workbook(self.office, [r['name'] for r in result['forms']])['data']['content']
        self.assertFalse(form_excel.preview_workbook(self.office, exported)['data']['errors'])
        salary_change_orders.save_salary_change_order_template(self.office, template=salary_change_orders.default_template())
        self.assertTrue(form_excel.preview_workbook(self.office, exported)['data']['errors'])
        self.assertEqual(frappe.db.get_value('ASOUD Form', employment_contracts._template_name(self.office), 'draft_version'), 1)
