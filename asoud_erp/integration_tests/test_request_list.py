"""`list_my_requests`: status tabs and counts, filters, search, pagination and scoping."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import forms, session, workflow_request
from asoud_erp.integration_tests.fixtures import APITestCase, _employee, _user
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.request_fixtures import make_definition, patched_specs, seed_test_templates
from asoud_erp.integration_tests.request_helpers import act, create
from asoud_erp.integration_tests.tenancy import setup_tenancy
from asoud_erp.services import security_audit
from asoud_erp.services.request_access import company_access


class TestRequestList(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # This shared helper commits; provision offices before transactional cases.
        cls.second = setup_tenancy()["second"]

    def setUp(self):
        super().setUp()
        # A fresh owner isolates both request engines and cannot inherit an old office grant.
        self.user = _user(f"request-list-{uuid4().hex}@example.com", ["Employee"])
        self.approver = _user(f"request-list-approver-{uuid4().hex}@example.com", ["Employee"])
        manager = _employee(self.approver, "List Approver")
        _employee(self.user, "List Requester", reports_to=manager)
        self.specs = patched_specs()
        self.specs.__enter__()
        self.definitions = seed_test_templates(self.company)
        self.custom, _stages = make_definition(self.company)
        # pending, approved, rejected, cancelled (custom type) and returned.
        self.pending = create(self.company, user=self.user, template_key="purchase", subject="خرید تجهیزات ICU",
                              values={"priority": "High", "reason": "تجهیز بخش"})
        self.approved = create(self.company, user=self.user, template_key="purchase", subject="خرید کاغذ")
        act(self.approved["workflow_instance"], "Approve", user=self.approver)
        self.rejected = create(self.company, user=self.user, template_key="leave")
        act(self.rejected["workflow_instance"], "Reject", comment="مقدور نیست", user=self.approver)
        self.cancelled = create(self.company, user=self.user, definition=self.custom, subject="درخواست لغوشده")
        frappe.set_user(self.user)
        workflow_request.cancel_request(self.cancelled["name"], "نیاز نیست")
        self.returned = create(self.company, user=self.user, template_key="purchase", subject="خرید اصلاحی")
        act(self.returned["workflow_instance"], "Return", comment="اصلاح شود", user=self.approver)
        frappe.set_user(self.user)

    def tearDown(self):
        self.specs.__exit__()
        super().tearDown()

    def _list(self, **kwargs):
        return workflow_request.list_my_requests(company=self.company, **kwargs)

    def _names(self, **kwargs):
        return {row["name"] for row in self._list(**kwargs)["data"]}

    def test_personal_workspace_date_range_and_filtered_counts(self):
        empty = self._list(workspace=1, date_from="2999-01-01")
        self.assertEqual(empty["data"], [])
        self.assertEqual(empty["meta"]["counts"],
                         {"all": 0, "processing": 0, "correction": 0, "resolved": 0})
        filtered = self._list(workspace=1, exact_status="returned")
        self.assertEqual(filtered["meta"]["counts"]["all"], 1)
        self.assertEqual(filtered["meta"]["counts"]["correction"], 1)
        with self.assertRaises(frappe.ValidationError):
            self._list(workspace=1, date_from="2027-01-02", date_to="2027-01-01")

    def test_personal_workspace_small_database_batches_keep_cursor_and_counts(self):
        full = self._list(workspace=1, limit_page_length=50)
        with patch.object(workflow_request, "_WORKSPACE_DB_BATCH", 2):
            first = self._list(workspace=1, limit_page_length=2)
            names = [row["name"] for row in first["data"]]
            meta = first["meta"]
            while meta.get("next_cursor"):
                page = self._list(workspace=1, limit_page_length=2, cursor=meta["next_cursor"])
                names.extend(row["name"] for row in page["data"])
                self.assertEqual(page["meta"]["counts"], full["meta"]["counts"])
                meta = page["meta"]
            self.assertEqual(names, [row["name"] for row in full["data"]])
            self.assertEqual(len(names), len(set(names)))

    def test_tabs_and_counts(self):
        everything = self._list()
        self.assertEqual(everything["meta"]["counts"], {"all": 5, "pending": 2, "approved": 1, "rejected": 1})
        self.assertEqual(everything["meta"]["total"], 5)
        self.assertEqual(self._names(status_group="pending"), {self.pending["name"], self.returned["name"]})
        self.assertEqual(self._names(status_group="approved"), {self.approved["name"]})
        self.assertEqual(self._names(status_group="rejected"), {self.rejected["name"]})
        self.assertEqual(self._names(), {r["name"] for r in (self.pending, self.approved, self.rejected,
                                                            self.cancelled, self.returned)})
        tab = self._list(status_group="pending")
        self.assertEqual((tab["meta"]["total"], tab["meta"]["counts"]["all"]), (2, 5))
        by_name = {row["name"]: row for row in everything["data"]}
        self.assertEqual(by_name[self.returned["name"]]["status_key"], "returned")
        self.assertEqual(by_name[self.cancelled["name"]]["status_key"], "cancelled")
        self.assertEqual(by_name[self.cancelled["name"]]["status_group"], "")
        self.assertEqual(by_name[self.rejected["name"]]["summary"]["rejection_reason"], "مقدور نیست")
        self.assertEqual(by_name[self.approved["name"]]["status"], "Completed")

    def test_workspace_merges_forms_without_duplicate_requests_or_documents(self):
        from asoud_erp.integration_tests.test_forms import document_schema, schema

        frappe.set_user("Administrator")
        request = save_legacy_form(self.company, {**schema("فرم کمک مالی"), "module": "HR"},
                                  client_id=str(uuid4()))["data"]
        revision = forms.transition(request["name"], "publish", request["draft_version"])["data"]["active_revision"]
        document = save_legacy_form(self.company, document_schema(), client_id=str(uuid4()))["data"]
        doc_revision = forms.transition(document["name"], "publish", document["draft_version"])["data"]["active_revision"]
        frappe.set_user(self.user)
        params = dict(name=request["name"], revision_name=revision, subject="درخواست كمك ۱۲۸",
                      values={"amount": 1000, "priority": "normal"}, request_key=str(uuid4()))
        entry = forms.submit_form(**params)["data"]["name"]
        self.assertEqual(forms.submit_form(**params)["data"]["name"], entry)
        for form, rev, doctype, reference in (
            (request["name"], revision, "ASOUD Workflow Request", self.pending["name"]),
            (document["name"], doc_revision, None, None),
        ):
            forms.store(frappe.get_doc({"doctype": "ASOUD Form Entry", "company": self.company,
                "form": form, "revision": rev, "subject": "ثبت ممیزی", "values_json": "{}",
                "reference_doctype": doctype, "reference_name": reference, "request_key": str(uuid4())}))
        # A later catalog edit must not move existing requests out of their saved module.
        frappe.db.set_value("ASOUD Form", request["name"], "module_key", "Finance")
        frappe.db.set_value("ASOUD Workflow Request", self.approved["name"], "native_status", "Pending")
        data = self._list(workspace=1, limit_page_length=2)
        self.assertEqual(len(data["data"]), 2)
        self.assertEqual(data["meta"]["counts"], {"all": 6, "processing": 2, "correction": 1, "resolved": 3})
        rows = self._list(workspace=1, sort_order="oldest")["data"]
        self.assertEqual([row["creation"] for row in rows], sorted(row["creation"] for row in rows))
        self.assertEqual({row["name"] for row in rows if row["source"] == "entry"}, {entry})
        self.assertEqual(self._names(workspace=1, status_group="processing"),
                         {self.pending["name"], self.approved["name"]})
        self.assertEqual(self._names(workspace=1, status_group="correction"), {self.returned["name"]})
        self.assertEqual(self._names(workspace=1, search="کمک 128", module_key="HR",
                                     type_key=request["name"], exact_status="submitted"), {entry})
        tracking = forms.get_entry(entry)["data"]
        row = next(row for row in rows if row["name"] == entry)
        for field in ("tracking_state", "display_number", "workspace_status", "workspace_group"):
            self.assertEqual(tracking[field], row[field])
        self.assertEqual(tracking["tracking_state"], "recorded_only")
        self.assertEqual(tracking["display_number"], "")
        # A legacy link with no primary request in this user's list still has
        # its own entry. The list must not return the related identifier.
        legacy = forms.store(frappe.get_doc({"doctype": "ASOUD Form Entry", "company": self.company,
            "form": request["name"], "revision": revision, "subject": "درخواست قدیمی",
            "values_json": "{}", "reference_doctype": "ASOUD Workflow Request",
            "reference_name": "legacy-unresolved-reference", "request_key": uuid4().hex}))
        rows = self._list(workspace=1, search="درخواست قدیمی")["data"]
        self.assertEqual([row["name"] for row in rows], [legacy.name])
        self.assertEqual(rows[0]["entry_name"], legacy.name)
        self.assertNotIn("reference_name", rows[0])
        self.assertEqual(rows[0]["tracking_state"], "unavailable")
        self.assertEqual(forms.get_entry(legacy.name)["data"]["tracking_state"], "unavailable")
        frappe.set_user(self.approver)
        self.assertEqual(self._list(workspace=1)["data"], [])
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.list_my_requests(company=self.second, workspace=1)

    def test_explicit_record_only_entry_attachment_download(self):
        from asoud_erp.integration_tests.test_forms import schema

        frappe.set_user("Administrator")
        form = save_legacy_form(self.company, {**schema("ثبت پیوست"), "workflow_mode": "RecordOnly"},
                               client_id=uuid4().hex)["data"]
        revision = forms.transition(form["name"], "publish", form["draft_version"])["data"]["active_revision"]
        frappe.set_user(self.user)
        entry = forms.submit_form(form["name"], revision, "پیوست خصوصی", {"amount": 100, "priority": "normal"},
                                  uuid4().hex)["data"]["name"]
        filename = f"request-test-{uuid4().hex}.txt"
        file = frappe.get_doc({"doctype": "File", "file_name": filename, "content": b"synthetic attachment",
            "is_private": 1, "attached_to_doctype": "ASOUD Form Entry",
            "attached_to_name": entry}).insert(ignore_permissions=True)
        detail = forms.get_entry(entry)["data"]
        row = self._list(workspace=1, search="پیوست خصوصی")["data"][0]
        self.assertEqual((row["tracking_state"], detail["tracking_state"]), ("recorded_only", "recorded_only"))
        self.assertEqual(detail["request_attachments"][0]["download_name"], file.name)
        self.assertEqual(detail["request_attachments"][0]["filename"], filename)
        attachment = workflow_request.get_attachment(file.name)["data"]
        self.assertEqual(attachment["filename"], filename)
        self.assertEqual(attachment["size"], len(b"synthetic attachment"))
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment(file.name)

    def test_filters_and_counts_follow_them_but_not_the_tab(self):
        self.assertEqual(self._names(template_key="leave"), {self.rejected["name"]})
        purchases = self._list(template_key="purchase")
        self.assertEqual(purchases["meta"]["counts"], {"all": 3, "pending": 2, "approved": 1, "rejected": 0})
        self.assertEqual(self._names(priority="High"), {self.pending["name"]})
        self.assertEqual(self._names(search="ICU"), {self.pending["name"]})
        self.assertEqual(self._names(search=self.approved["name"]), {self.approved["name"]})
        self.assertEqual(self._names(search="کاغذ", status_group="approved"), {self.approved["name"]})
        self.assertEqual(self._names(search="no-such-text"), set())
        today = nowdate()
        self.assertEqual(len(self._names(date_from=today, date_to=today)), 5)
        self.assertEqual(self._names(date_from=add_days(today, 1)), set())
        self.assertEqual(self._names(date_to=add_days(today, -1)), set())
        self.assertEqual(self._list(search="ICU")["meta"]["counts"]["all"], 1)

    def test_classic_tracking_uses_recorded_applicant_not_owner_or_current_assignee(self):
        target = self.records["employee"]
        frappe.db.set_value("ASOUD Workflow Request", self.pending["name"], "requester_employee", target)
        row = next(item for item in self._list(workspace=1)["data"] if item["name"] == self.pending["name"])
        detail = workflow_request.get_request(self.pending["name"])["data"]
        self.assertEqual(detail["owner"], self.user)
        self.assertEqual(detail["applicant_name"], frappe.db.get_value("Employee", target, "employee_name"))
        self.assertNotEqual(detail["applicant_name"], detail["requester_name"])
        for field in ("applicant_name", "display_number", "workspace_status", "stage_title"):
            self.assertEqual(detail[field], row[field])
        self.assertTrue(detail["display_number"])

    def test_pagination(self):
        pages = [self._list(limit_start=start, limit_page_length=2) for start in (0, 2, 4)]
        self.assertEqual([len(page["data"]) for page in pages], [2, 2, 1])
        self.assertEqual({page["meta"]["total"] for page in pages}, {5})
        names = [row["name"] for page in pages for row in page["data"]]
        self.assertEqual(len(set(names)), 5)
        creations = [row["creation"] for page in pages for row in page["data"]]
        self.assertEqual(creations, sorted(creations, reverse=True))
        self.assertEqual(self._list(limit_page_length=1000)["meta"]["limit_page_length"], 100)

    def test_workspace_cursor_keeps_tied_rows_after_insert(self):
        names = [row["name"] for row in self._list(workspace=1)["data"]]
        for name in names:
            frappe.db.set_value("ASOUD Workflow Request", name, "creation", "2020-01-01 10:00:00")
        for order in ("newest", "oldest"):
            first = self._list(workspace=1, sort_order=order, limit_page_length=2)
            cursor = first["meta"]["next_cursor"]
            inserted = create(self.company, user=self.user, definition=self.custom, subject="ثبت بین صفحات")["name"]
            frappe.db.set_value("ASOUD Workflow Request", inserted, "creation",
                                "2020-01-02" if order == "newest" else "2019-12-31")
            rows = list(first["data"])
            while cursor:
                page = self._list(workspace=1, sort_order=order, limit_page_length=2, cursor=cursor)
                self.assertTrue(page["data"])
                rows.extend(page["data"])
                cursor = page["meta"]["next_cursor"]
            self.assertEqual([row["name"] for row in rows], sorted(names, reverse=order == "newest"))
            names.append(inserted)
            for name in names:
                frappe.db.set_value("ASOUD Workflow Request", name, "creation", "2020-01-01 10:00:00")

    def test_list_rows_keep_the_legacy_keys_and_add_the_new_ones(self):
        row = self._list(limit_page_length=1)["data"][0]
        for key in ("name", "company", "workflow_definition", "request_type", "subject", "priority", "required_by",
                    "project", "department", "workflow_instance", "status", "request_id", "display_status", "owner",
                    "requester_name", "creation", "number", "template_key", "status_key", "status_label",
                    "status_group", "item_count", "attachment_count", "summary", "native_status"):
            self.assertIn(key, row)
        self.assertNotIn("values", row)
        self.assertNotIn("attachments", row)

    def test_no_per_row_get_doc_and_a_constant_number_of_queries(self):
        self._list()  # warm the caches
        with patch("frappe.get_doc", wraps=frappe.get_doc) as get_doc, \
                patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
            self._list(limit_page_length=2)
            small = sql.call_count
            sql.reset_mock()
            self._list(limit_page_length=5)
            large = sql.call_count
        self.assertEqual(small, large)
        self.assertFalse([call for call in get_doc.call_args_list
                          if call.args and call.args[0] == "ASOUD Workflow Request"])

    def test_another_company_and_other_users_are_out_of_reach(self):
        self.assertTrue(company_access(self.company, self.user))
        self.assertFalse(company_access(self.second, self.user))
        for workspace in (0, 1):
            with self.assertRaises(frappe.PermissionError):
                workflow_request.list_my_requests(company=self.second, workspace=workspace)
        frappe.set_user(self.approver)
        theirs = workflow_request.list_my_requests(company=self.company)
        self.assertEqual(theirs["data"], [])
        self.assertEqual(theirs["meta"]["counts"], {"all": 0, "pending": 0, "approved": 0, "rejected": 0})
        self.assertEqual(self._list(workspace=1)["meta"]["counts"]["all"], 0)

        from asoud_erp.integration_tests.test_forms import schema

        frappe.set_user("Administrator")
        for office in (self.company, self.second):
            if not frappe.db.exists("ASOUD Company Setup", office):
                frappe.get_doc({"doctype": "ASOUD Company Setup", "company": office,
                                "office_type": "Legal"}).insert()
            frappe.db.set_value("ASOUD Company Setup", office, "office_saved", 1)
        # Office A is authorised solely by employment; office B by User Permission.
        grant = frappe.get_doc({"doctype": "User Permission", "user": self.user, "allow": "Company",
                                "for_value": self.second, "apply_to_all_doctypes": 1}).insert()
        definition, _ = make_definition(self.second, approvals=0, fields=[])
        other_form = save_legacy_form(self.second, schema("درخواست دفتر دوم"), client_id=uuid4().hex)["data"]
        other_revision = forms.transition(other_form["name"], "publish", other_form["draft_version"])["data"]["active_revision"]
        frappe.set_user(self.user)
        other = create(self.second, user=self.user, definition=definition)
        other_entry = forms.submit_form(other_form["name"], other_revision, "ثبت دفتر دوم",
                                        {"amount": 100, "priority": "normal"}, uuid4().hex)["data"]["name"]
        self.assertEqual(session.select_office(self.second)["data"]["selected_office"], self.second)
        page = workflow_request.list_my_requests(company=self.second, workspace=1, limit_page_length=1)
        self.assertEqual(page["meta"]["counts"]["all"], 2)
        self.assertEqual(page["meta"]["total"], 2)
        page = workflow_request.list_my_requests(company=self.second, workspace=1)
        self.assertEqual({row["name"] for row in page["data"]}, {other["name"], other_entry})
        self.assertEqual(workflow_request.get_request(other["name"])["data"]["name"], other["name"])
        self.assertEqual(forms.get_entry(other_entry)["data"]["name"], other_entry)
        self.assertEqual(session.select_office(self.company)["data"]["selected_office"], self.company)
        current = session.login_state()["data"]["selected_office"]
        self.assertEqual(current, self.company)
        first_page = workflow_request.list_my_requests(company=current, workspace=1)
        self.assertEqual(first_page["meta"]["counts"]["all"], 5)
        names = {row["name"] for row in first_page["data"]}
        self.assertIn(self.pending["name"], names)
        self.assertNotIn(other["name"], names)
        self.assertNotIn(other_entry, names)
        self.assertEqual(workflow_request.get_request(self.pending["name"])["data"]["company"], current)

        self.assertEqual(session.select_office(self.second)["data"]["selected_office"], self.second)
        frappe.set_user("Administrator")
        grant.delete()
        frappe.set_user(self.user)
        self.assertEqual(session.login_state()["data"]["selected_office"], self.company)
        for read in (
            lambda: workflow_request.list_my_requests(company=self.second),
            lambda: workflow_request.list_my_requests(company=self.second, workspace=1),
            lambda: forms.list_my_entries(self.second),
            lambda: forms.list_my_entries(self.second, "Request"),
            lambda: forms.list_my_entries(self.second, "Document"),
            lambda: forms.get_entry(other_entry),
        ):
            with self.assertRaises(frappe.PermissionError):
                read()
        # Keep the denial audit inside the test transaction; do not mock the ACL.
        audit = security_audit.record
        with patch.object(security_audit, "record",
                          side_effect=lambda *args, **kw: audit(*args, **{**kw, "commit": False})):
            with self.assertRaises(frappe.PermissionError):
                workflow_request.get_request(other["name"])
        self.assertEqual(self._list(workspace=1)["meta"]["counts"]["all"], 5)

    def test_bad_arguments_are_refused(self):
        for kwargs in ({"status_group": "everything"}, {"priority": "Whenever"}):
            with self.assertRaises(frappe.ValidationError):
                workflow_request.list_my_requests(company=self.company, **kwargs)
