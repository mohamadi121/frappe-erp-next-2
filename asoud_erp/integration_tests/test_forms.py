"""Versioned forms and calendar records remain inside the caller's company."""

import json

import frappe
from frappe.utils import now_datetime

from asoud_erp.api.v1 import calendar, forms
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form
from asoud_erp.integration_tests.tenancy import HR_MANAGER_USER, MANAGER_USER, setup_tenancy


def schema(title="فرم آزمایشی"):
    return {
        "kind": "Request",
        "title": title,
        "sections": [{"id": "main", "title": "اصلی", "fields": [
            {"key": "amount", "label": "مبلغ", "type": "Money", "required": True},
            {"key": "priority", "label": "اولویت", "type": "Select", "required": True,
             "options": [{"id": "normal", "label": "عادی"}, {"id": "urgent", "label": "فوری"}]},
        ]}],
    }


def document_schema(title="سند آزمایشی"):
    return {
        "kind": "Document",
        "target": "Journal Entry",
        "title": title,
        "sections": [{
            "id": "main",
            "title": "اصلی",
            "fields": [
                {"key": "posting_date", "label": "تاریخ ثبت", "type": "Date", "native_key": "posting_date"},
                {"key": "accounts", "label": "ردیف‌ها", "type": "Table", "native_key": "accounts", "columns": [
                    {"key": "debit", "label": "مبلغ", "type": "Money", "native_key": "debit_in_account_currency"},
                ]},
            ],
        }],
    }


class TestForms(APITestCase):
    def _assert_personal_form_request(self, entry, form, builtin):
        from asoud_erp.api.v1 import workflow_request

        rows = workflow_request.list_my_requests(company=self.company, workspace=1, type_key=form)["data"]
        row, = [item for item in rows if item["entry_name"] == entry]
        self.assertEqual(row["builtin_key"], builtin)

    def test_registration_catalog_checks_native_create_and_rejects_direct_access(self):
        from uuid import uuid4

        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER

        frappe.set_user("Administrator")
        document = save_legacy_form(self.company, document_schema(), client_id=str(uuid4()))["data"]
        doc_revision = forms.transition(document["name"], "publish", document["draft_version"])["data"]["active_revision"]
        gated_schema = {**schema("فرم مدیر منابع انسانی"), "access": {"mode": "roles", "roles": ["HR Manager"]}}
        request = save_legacy_form(self.company, gated_schema, client_id=str(uuid4()))["data"]
        req_revision = forms.transition(request["name"], "publish", request["draft_version"])["data"]["active_revision"]
        pending = save_legacy_form(self.company, document_schema("سند منتشرنشده"), client_id=str(uuid4()))["data"]
        listed = forms.list_forms(self.company, "Document")
        self.assertTrue(listed["meta"]["registration_allowed"])
        self.assertIn(document["name"], {item["name"] for item in listed["data"]})
        self.assertNotIn(pending["name"], {item["name"] for item in listed["data"]})
        self.assertEqual(forms.get_form(document["name"])["data"]["revision"], doc_revision)

        frappe.set_user(EMPLOYEE_USER)
        listed = forms.list_forms(self.company, "Request")
        self.assertTrue(listed["meta"]["registration_allowed"])
        self.assertNotIn(request["name"], {item["name"] for item in listed["data"]})
        docs = forms.list_forms(self.company, "Document")
        self.assertFalse(docs["meta"]["registration_allowed"])
        self.assertEqual(docs["data"], [])
        for item, rev in ((document, doc_revision), (request, req_revision)):
            with self.assertRaises(frappe.PermissionError):
                forms.get_form(item["name"], revision_name=rev)
            with self.assertRaises(frappe.PermissionError):
                forms.submit_form(item["name"], rev, "عنوان آزمایشی", {}, str(uuid4()))

        frappe.set_user("Administrator")
        forms.transition(document["name"], "disable", forms.get_form(document["name"], manage=1)["data"]["draft_version"])
        self.assertNotIn(document["name"], {row["name"] for row in forms.list_forms(self.company, "Document")["data"]})
        with self.assertRaises(frappe.PermissionError):
            forms.get_form(document["name"], revision_name=doc_revision)

    def test_registration_catalog_exposes_published_specialty_only_by_existing_issuer_role(self):
        from asoud_erp.api.v1 import employment_certificates
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER

        frappe.set_user("Administrator")
        template = employment_certificates.get_template(self.company)["data"]
        employment_certificates.publish_template(self.company, revision=template["revision"])
        published = next(row for row in forms.list_forms(self.company, "Document")["data"]
                         if row.get("specialized") == "certificate")
        detail = forms.get_form(published["name"], revision_name=published["revision"])["data"]
        self.assertEqual(detail["specialized"], "certificate")
        self.assertNotIn("schema", detail)
        frappe.set_user(EMPLOYEE_USER)
        self.assertFalse(any(row.get("specialized") for row in forms.list_forms(self.company, "Document")["data"]))
        with self.assertRaises(frappe.PermissionError):
            forms.get_form(published["name"], revision_name=published["revision"])

    def test_registration_contract_draft_and_finalization_require_their_own_office_grants(self):
        from frappe.utils import nowdate

        from asoud_erp.api.v1 import employment_contracts
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER

        employee = self.records["employee"]
        draft = frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": employee,
                               "start_date": nowdate(), "contract_terms": "داده آزمایشی"}).insert()
        frappe.get_doc("User", EMPLOYEE_USER).add_roles("HR Manager")
        role = frappe.get_doc({"doctype": "Role", "role_name": "Form picker fixture " + frappe.generate_hash(length=8)}).insert()
        frappe.get_doc({"doctype": "ASOUD Access Assignment", "name": frappe.generate_hash(length=12),
                        "user": EMPLOYEE_USER, "employee": employee, "company": self.company,
                        "native_role": role.name}).db_insert()
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            employment_contracts.save_contract_draft(self.company, employee, nowdate())
        with self.assertRaises(frappe.PermissionError):
            employment_contracts.finalize_contract(draft.name)
        self.assertEqual(frappe.db.get_value("Contract", draft.name, "docstatus"), 0)

    def test_registration_catalog_document_posts_only_an_idempotent_native_draft(self):
        from uuid import uuid4

        from frappe.utils import nowdate

        from asoud_erp.api.v1 import workflow_request
        from asoud_erp.integration_tests.tenancy import _fiscal_year, ledger

        _fiscal_year(self.company)
        layout = document_schema()
        layout["sections"][0]["fields"][1]["columns"].extend([
            {"key": "account", "label": "حساب", "type": "Link", "source": "Account", "native_key": "account"},
            {"key": "credit", "label": "بستانکار", "type": "Money", "native_key": "credit_in_account_currency"},
            {"key": "unit", "label": "مرکز هزینه", "type": "Link", "source": "Cost Center", "native_key": "cost_center"},
        ])
        layout["sections"][0]["fields"].append(
            {"key": "voucher", "label": "نوع سند", "type": "Text", "native_key": "voucher_type"})
        form = forms.save_form(self.company, layout, client_id=str(uuid4()))["data"]
        forms.transition(form["name"], "publish", form["draft_version"])
        revision = forms.get_form(form["name"])["data"]["revision"]
        unit = frappe.db.get_value("Company", self.company, "cost_center")
        key = str(uuid4())
        payload = {"voucher": "Journal Entry", "posting_date": nowdate(), "accounts": [
            {"account": ledger(self.company, "Expense"), "debit": 105, "credit": 0, "unit": unit},
            {"account": ledger(self.company, "Equity"), "debit": 0, "credit": 105, "unit": unit},
        ]}
        submitted = forms.submit_form(form["name"], revision, "پیش‌نویس سند آزمایشی", payload, key)["data"]
        self.assertEqual(submitted["reference_doctype"], "Journal Entry")
        self.assertEqual(frappe.db.get_value("Journal Entry", submitted["reference_name"], "docstatus"), 0)
        self.assertEqual(forms.submit_form(
            form["name"], revision, "پیش‌نویس سند آزمایشی", payload, key,
        )["data"]["name"], submitted["name"])
        self.assertIn(submitted["name"], {item["name"] for item in forms.list_my_entries(self.company)["data"]})
        self.assertIn(submitted["name"], {item["name"] for item in forms.list_my_entries(self.company, "Document")["data"]})
        self.assertNotIn(submitted["name"], {item["name"] for item in forms.list_my_entries(self.company, "Request")["data"]})
        self.assertTrue(forms.get_entry(submitted["name"])["data"]["current_native_values"])
        personal = workflow_request.list_my_requests(company=self.company, workspace=1)
        self.assertNotIn(submitted["name"], {item["name"] for item in personal["data"]})

    def test_entry_history_paginates_past_two_hundred_by_revision_kind_and_owner(self):
        from uuid import uuid4

        from asoud_erp.integration_tests.fixtures import _user

        user = _user(f"entry-history-{uuid4().hex}@example.com", ["Employee"])
        other = _user(f"entry-history-other-{uuid4().hex}@example.com", ["Employee"])
        frappe.permissions.add_user_permission("Company", self.company, user, ignore_permissions=True)
        self.addCleanup(frappe.clear_cache, user=user)
        self.addCleanup(frappe.db.delete, "User Permission",
                        {"allow": "Company", "for_value": self.company, "user": user})
        document = forms.save_form(self.company, document_schema("قالب قدیمی"), client_id=uuid4().hex)["data"]
        doc_revision = forms.transition(document["name"], "publish", document["draft_version"])["data"]["active_revision"]
        request = forms.save_form(self.company, schema("درخواست آزمایشی"), client_id=uuid4().hex)["data"]
        req_revision = forms.transition(request["name"], "publish", request["draft_version"])["data"]["active_revision"]
        expected = [uuid4().hex for _ in range(205)]
        date = "2023-01-01 09:00:00"
        request_entries = [uuid4().hex for _ in range(2)]
        records = [
            (name, user, self.company, document["name"], doc_revision, "سند قدیمی", date, "", "", uuid4().hex)
            for name in expected
        ] + [
            (name, user, self.company, request["name"], req_revision, "درخواست متصل", date,
             "ASOUD Workflow Request", "test-canonical-" + user, uuid4().hex)
            for name in request_entries
        ] + [
            (uuid4().hex, other, self.company, document["name"], doc_revision, "سند شخص دیگر", date,
             "", "", uuid4().hex),
        ]
        frappe.db.bulk_insert("ASOUD Form Entry",
            fields=("name", "owner", "company", "form", "revision", "subject", "creation",
                    "reference_doctype", "reference_name", "request_key"), values=records)
        # A current template classification must not replace the submitted revision's kind.
        frappe.db.set_value("ASOUD Form", document["name"], "kind", "Request")
        frappe.set_user(user)
        pages = [forms.list_my_entries(self.company, "Document", offset, 100) for offset in (0, 100, 200)]
        self.assertEqual([len(page["data"]) for page in pages], [100, 100, 5])
        self.assertEqual({page["meta"]["total"] for page in pages}, {205})
        self.assertEqual({page["meta"]["kind"] for page in pages}, {"Document"})
        self.assertEqual([row["name"] for page in pages for row in page["data"]], sorted(expected, reverse=True))
        requests = forms.list_my_entries(self.company, "Request")
        self.assertEqual(requests["meta"]["total"], 1)
        self.assertEqual([row["name"] for row in requests["data"]], [max(request_entries)])
        with self.assertRaises(frappe.ValidationError):
            forms.list_my_entries(self.company, "Stage")
        with self.assertRaises(frappe.ValidationError):
            forms.list_my_entries(self.company, "Document", -1)

    def test_training_tracks_enrollment_without_confusing_approval_and_budget(self):
        from asoud_erp.api.v1 import workflow_runtime
        from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition
        from asoud_erp.integration_tests.test_form_execution_training import make_event
        from asoud_erp.services.form_schema import fields

        source = forms.open_builtin(self.company, "training", manage=1)["data"]
        definition, _ = make_definition(self.company, approvals=1, fields=[])
        schema = source["schema"]
        schema.update(workflow=definition, workflow_mode="Fixed")
        for field in fields(schema):
            if field["key"] == "training_course":
                field["execution_key"] = "training_event"
        schema["execution"] = {"kind": "training_enrollment"}
        saved = forms.save_form(self.company, schema, name=source["name"],
                                expected_version=source["draft_version"])["data"]
        revision = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]["active_revision"]
        event = make_event(self.company)
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(
            name=source["name"], revision_name=revision, subject="درخواست آموزش", request_key="training-view",
            values={"request_type": "existing_course", "training_course": event,
                    "training_goal": "job_skill", "cost_status": "no_cost"},
        )["data"]
        detail = forms.get_entry(entry["name"])["data"]
        self.assertEqual(detail["builtin_key"], "training")
        self._assert_personal_form_request(entry["name"], source["name"], "training")
        self.assertEqual(detail["training_outcome"], {})
        task = frappe.db.get_value("ASOUD Workflow Task", {
            "workflow_instance": detail["workflow_instance"], "status": "Open",
        }, "name")
        frappe.set_user(APPROVER_USER)
        snapshot = workflow_runtime.get_workflow_task(task)["data"]["submitted_form"]
        self.assertEqual(snapshot["training_viewer"], "manager")
        self.assertEqual(snapshot["training_outcome"], {})
        with self.assertRaises(frappe.PermissionError):
            forms.get_entry(entry["name"])
        workflow_runtime.complete_workflow_task(task, "Approve", response={})
        frappe.set_user(EMPLOYEE_USER)
        outcome = forms.get_entry(entry["name"])["data"]["training_outcome"]
        self.assertEqual(outcome["registration"], "listed")
        self.assertNotIn("result_recorded", outcome)
        self.assertNotIn("budget_status", outcome)

    def test_settlement_tracks_real_unit_and_preserves_proposed_end_date(self):
        from asoud_erp.api.v1 import workflow_runtime
        from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition

        source = forms.open_builtin(self.company, "settlement", manage=1)["data"]
        definition, stages = make_definition(self.company, approvals=1, fields=[])
        approval = next(stage for stage in stages.values() if stage.stage_type == "Approval")
        department = frappe.get_doc({
            "doctype": "Department", "department_name": "ASOUD Settlement Inventory",
            "company": self.company,
        }).insert(ignore_permissions=True)
        frappe.db.set_value("Employee", self.records["approver"], "department", department.name)
        config = json.loads(approval.config_json)
        config.update(assignment_type="Department", approver_departments=[department.name])
        frappe.db.set_value(approval.doctype, approval.name, "config_json", json.dumps(config))
        schema = source["schema"]
        schema.update(workflow=definition, workflow_mode="Fixed")
        saved = forms.save_form(self.company, schema, name=source["name"],
                                expected_version=source["draft_version"])["data"]
        revision = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]["active_revision"]
        initial_end = frappe.db.get_value("Employee", self.records["employee"], "relieving_date")
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(
            name=source["name"], revision_name=revision, subject="درخواست تسویه‌حساب", request_key="settlement-view",
            values={"settlement_reason": "resignation", "proposed_end_date": "2026-12-20",
                    "property_declaration": "needs_review", "additional_notes": "Private notes"},
        )["data"]
        detail = forms.get_entry(entry["name"])["data"]
        self.assertEqual(detail["builtin_key"], "settlement")
        self._assert_personal_form_request(entry["name"], source["name"], "settlement")
        self.assertEqual(detail["settlement_units"], [{"name": department.department_name, "status": "Open"}])
        self.assertIsNone(detail["settlement_statement"])
        self.assertEqual(frappe.db.get_value("Employee", self.records["employee"], "relieving_date"), initial_end)
        task = frappe.db.get_value("ASOUD Workflow Task", {
            "workflow_instance": detail["workflow_instance"], "status": "Open",
        }, "name")
        frappe.set_user(APPROVER_USER)
        snapshot = workflow_runtime.get_workflow_task(task)["data"]["submitted_form"]
        self.assertEqual(snapshot["settlement_viewer"], "unit")
        self.assertEqual(snapshot["settlement_unit"], department.department_name)
        self.assertNotIn("additional_notes", snapshot["values"])
        with self.assertRaises(frappe.PermissionError):
            forms.get_entry(entry["name"])
        workflow_runtime.complete_workflow_task(task, "Approve", response={})
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(forms.get_entry(entry["name"])["data"]["settlement_units"][0]["status"], "Completed")

    def test_fixed_shift_task_shows_linked_form_without_changing_request_values(self):
        from asoud_erp.api.v1 import workflow_runtime
        from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition

        source = forms.open_builtin(self.company, "shift_change", manage=1)["data"]
        definition, _ = make_definition(self.company, approvals=1, fields=[])
        schema = source["schema"]
        schema.update(workflow=definition, workflow_mode="Fixed")
        saved = forms.save_form(self.company, schema, name=source["name"],
                                expected_version=source["draft_version"])["data"]
        revision = forms.transition(saved["name"], "publish", saved["draft_version"])["data"]["active_revision"]
        shift = frappe.get_doc({
            "doctype": "Shift Type", "name": "ASOUD Fixed Shift View",
            "start_time": "12:00:00", "end_time": "18:00:00",
        }).insert(ignore_permissions=True).name
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(
            name=source["name"], revision_name=revision, subject="درخواست تغییر شیفت", request_key="fixed-shift-view",
            values={"change_type": "swap_with_colleague", "duration_mode": "single_day", "change_date": "2026-10-23",
                    "reason": "medical", "exchange_colleague": self.records["approver"],
                    "requested_shifts": [{"date": "2026-10-23", "shift_type": shift}]},
        )["data"]
        self.assertEqual(entry["reference_doctype"], "ASOUD Workflow Request")
        detail = forms.get_entry(entry["name"])["data"]
        self.assertTrue(detail["shift_colleague_pending"])
        task = frappe.db.get_value("ASOUD Workflow Task", {
            "workflow_instance": detail["workflow_instance"], "status": "Open",
        }, "name")
        frappe.set_user(APPROVER_USER)
        task_detail = workflow_runtime.get_workflow_task(task)["data"]
        snapshot = task_detail["submitted_form"]
        self.assertEqual(snapshot["shift_comparison"]["viewer"], "colleague")
        self.assertEqual(snapshot["values"]["requested_shifts"][0]["shift_type"], shift)
        self.assertNotIn("reason", snapshot["values"])
        self.assertNotIn("requested_shifts", task_detail["request_values"])

    def test_shift_view_distinguishes_selected_colleague_from_org_reviewer(self):
        from asoud_erp.api.v1 import workflow, workflow_runtime
        from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition

        source = forms.open_builtin(self.company, "shift_change")["data"]
        shifts = [frappe.get_doc({
            "doctype": "Shift Type", "name": label,
            "start_time": start, "end_time": end,
        }).insert(ignore_permissions=True).name for label, start, end in [
            ("ASOUD Shift View Morning", "08:00:00", "16:00:00"),
            ("ASOUD Shift View Evening", "16:00:00", "23:00:00"),
        ]]
        frappe.db.set_value("Employee", self.records["employee"], "default_shift", shifts[0])
        colleague = self.records["approver"]
        frappe.db.set_value("Employee", colleague, "default_shift", shifts[1])
        definition, stages = make_definition(self.company, approvals=1, fields=[])
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Inactive")
        workflow.save_start_settings(definition, "Document Event", [], "Referenced Document")
        first = next(s for s in stages.values() if s.stage_type == "User Task")
        approval = next(s for s in stages.values() if s.stage_type == "Approval")
        workflow.save_stage_settings(definition, first.name, {
            "title": "بررسی درخواست شیفت", "activity_type": "Review", "assignment_type": "Initiator",
            "submission_source": {"form": source["name"], "revision": source["revision"]},
        })
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active")
        for mode, expected_viewer in (("swap_with_colleague", "colleague"), ("self_change", "reviewer")):
            frappe.set_user(EMPLOYEE_USER)
            entry = forms.submit_form(
                name=source["name"], revision_name=source["revision"], subject="درخواست تغییر شیفت",
                request_key=f"shift-view-{mode}",
                values={"change_type": mode, "duration_mode": "single_day", "change_date": "2026-10-23",
                        "reason": "medical", "requested_shifts": [{"date": "2026-10-23", "shift_type": shifts[1]}],
                        **({"exchange_colleague": colleague} if mode == "swap_with_colleague" else {})},
            )["data"]
            detail = forms.get_entry(entry["name"])["data"]
            self.assertEqual(detail["shift_comparison"]["viewer"], "applicant")
            self.assertEqual(detail["shift_comparison"]["applicant_current"][0]["shift_type"], shifts[0])
            self.assertEqual(detail["shift_comparison"]["applicant_proposed"][0]["shift_type"], shifts[1])
            self.assertFalse(detail["shift_colleague_pending"])
            instance = detail["workflow_instance"]
            first_task = frappe.db.get_value(
                "ASOUD Workflow Task", {"workflow_instance": instance, "workflow_stage": first.name}, "name",
            )
            workflow_runtime.complete_workflow_task(first_task, "Complete", response={})
            detail = forms.get_entry(entry["name"])["data"]
            self.assertEqual(detail["shift_colleague_pending"], mode == "swap_with_colleague")
            self.assertNotIn("shift_draft_created", detail)
            task = frappe.db.get_value(
                "ASOUD Workflow Task", {"workflow_instance": instance, "workflow_stage": approval.name}, "name",
            )
            frappe.set_user(APPROVER_USER)
            snapshot = workflow_runtime.get_workflow_task(task)["data"]["submitted_form"]
            self.assertEqual(snapshot["shift_comparison"]["viewer"], expected_viewer)
            if expected_viewer == "colleague":
                self.assertNotIn("reason", snapshot["values"])
                self.assertEqual(snapshot["shift_comparison"]["colleague_current"][0]["shift_type"], shifts[1])
            else:
                self.assertEqual(snapshot["values"]["reason"], "medical")
            with self.assertRaises(frappe.PermissionError):
                forms.get_entry(entry["name"])

    def test_salary_advance_shows_only_actual_stage_approval(self):
        from asoud_erp.api.v1 import workflow, workflow_runtime
        from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition

        source = forms.open_builtin(self.company, "salary_advance")["data"]
        self.assertIn("currency", source)
        definition, stages = make_definition(self.company, approvals=1, fields=[])
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Inactive")
        workflow.save_start_settings(definition, "Document Event", [], "Referenced Document")
        first = next(s for s in stages.values() if s.stage_type == "User Task")
        approval = next(s for s in stages.values() if s.stage_type == "Approval")
        workflow.save_stage_settings(definition, first.name, {
            "title": "بررسی درخواست مساعده", "activity_type": "Review", "assignment_type": "Initiator",
            "submission_source": {"form": source["name"], "revision": source["revision"]},
        })
        config = json.loads(approval.config_json)
        config.update(form_fields=[
            {"key": "approved_amount", "label": "مبلغ مورد تأیید مدیر", "type": "Currency", "required": True,
             "max_from_request": "requested_amount", "min_value_exclusive": 0,
             "reason_required_if_less_than": "requested_amount", "reason_field": "reduction_reason"},
            {"key": "reduction_reason", "label": "علت کاهش مبلغ", "type": "Long Text"},
        ])
        frappe.db.set_value("ASOUD Workflow Stage", approval.name, "config_json", json.dumps(config))
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active")
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(
            name=source["name"], revision_name=source["revision"],
            subject="درخواست مساعده", request_key="salary-advance-details-key",
            values={"requested_amount": "20000000", "advance_reason": "essential_personal_expenses",
                    "repayment_method": "payroll_deduction", "installment_count": "installments_2"},
        )["data"]
        registered = forms.get_entry(entry["name"])["data"]
        self.assertEqual(registered["builtin_key"], "salary_advance")
        self._assert_personal_form_request(entry["name"], source["name"], "salary_advance")
        self.assertEqual(registered["currency"], source["currency"])
        self.assertNotIn("stage_approved_amount", registered)
        instance = registered["workflow_instance"]
        review_task = frappe.db.get_value(
            "ASOUD Workflow Task", {"workflow_instance": instance, "workflow_stage": first.name}, "name",
        )
        workflow_runtime.complete_workflow_task(review_task, "Complete", response={})
        approval_task = frappe.db.get_value(
            "ASOUD Workflow Task", {"workflow_instance": instance, "workflow_stage": approval.name}, "name",
        )
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Task", approval_task, "assigned_to"), APPROVER_USER)
        frappe.set_user(APPROVER_USER)
        snapshot = workflow_runtime.get_workflow_task(approval_task)["data"]["submitted_form"]
        self.assertEqual(snapshot["builtin_key"], "salary_advance")
        self.assertNotIn("advance_reason", snapshot["values"])
        with self.assertRaises(frappe.ValidationError):
            workflow_runtime.complete_workflow_task(approval_task, "Approve", response={"approved_amount": "15000000"})
        workflow_runtime.complete_workflow_task(approval_task, "Approve", response={
            "approved_amount": "15000000", "reduction_reason": "مبلغ در این مرحله کاهش یافت.",
        })
        frappe.set_user(EMPLOYEE_USER)
        approved = forms.get_entry(entry["name"])["data"]
        self.assertEqual(approved["stage_approved_amount"], "15000000")
        self.assertNotIn("paid_amount", approved)

    def test_traffic_entry_read_keeps_scope_and_identifies_the_builtin(self):
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER

        source = forms.open_builtin(self.company, "traffic_correction")["data"]
        frappe.set_user(EMPLOYEE_USER)
        entry = forms.submit_form(
            name=source["name"], revision_name=source["revision"],
            subject="درخواست اصلاح تردد", request_key="traffic-details-test-key",
            values={
                "correction_type": "missing_check_in",
                "attendance_date": "2026-01-01",
                "proposed_check_in_time": "08:00",
                "correction_reason": "ثبت ورود فراموش شده است.",
            },
        )["data"]
        detail = forms.get_entry(entry["name"])["data"]
        self.assertEqual(detail["builtin_key"], "traffic_correction")
        self.assertEqual(detail["number"], entry["name"])
        self.assertEqual(detail["values"]["proposed_check_in_time"], "08:00")
        self.assertNotIn("workflow_instance", detail)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            forms.get_entry(entry["name"])

    def test_traffic_entry_reopens_the_real_workflow_and_task_snapshot(self):
        from asoud_erp.api.v1 import workflow, workflow_request, workflow_runtime
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition

        source = forms.open_builtin(self.company, "traffic_correction")["data"]
        definition, stages = make_definition(self.company, approvals=0, fields=[])
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Inactive")
        workflow.save_start_settings(definition, "Document Event", [], "Referenced Document")
        stage = next(s for s in stages.values() if s.stage_type == "User Task")
        workflow.save_stage_settings(definition, stage.name, {
            "title": "بررسی ثبت تردد", "activity_type": "Review", "assignment_type": "Initiator",
            "submission_source": {"form": source["name"], "revision": source["revision"]},
        })
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active")
        frappe.set_user(EMPLOYEE_USER)
        values = {"correction_type": "missing_check_in", "attendance_date": "2026-01-01",
                  "proposed_check_in_time": "08:14", "correction_reason": "ثبت نشده است."}
        subject, key = "درخواست اصلاح تردد", "traffic-tracking-test-key"
        def preflight(request_key):
            return forms.get_validation(self.company, form=source["name"], revision_name=source["revision"],
                                        subject=subject, values=values, request_key=request_key)["data"]
        ready = preflight(key)
        self.assertTrue(ready["valid"])
        applicant = frappe.db.get_value("Employee", self.records["employee"], "employee_name")
        self.assertEqual(ready["applicant"]["employee_name"], applicant)
        entry = forms.submit_form(source["name"], source["revision"], subject, values, key)["data"]
        self.assertEqual(preflight(key), {"confirmed": entry["name"]})
        with self.assertRaisesRegex(frappe.ValidationError, "درخواست باز"):
            preflight(key + "-other")
        with self.assertRaisesRegex(frappe.ValidationError, "درخواست باز"):
            forms.submit_form(source["name"], source["revision"], subject, values, key + "-other")
        detail = forms.get_entry(entry["name"])["data"]
        self.assertTrue(detail["workflow_instance"])
        self.assertEqual(detail["workflow_instance"], entry["workflow_instance"])
        tracking = workflow_runtime.get_workflow_instance(detail["workflow_instance"])["data"]
        self.assertEqual(tracking["reference_name"], entry["name"])
        self.assertEqual(tracking["status"], "Running")
        workspace = workflow_request.list_my_requests(company=self.company, workspace=1, search="اصلاح تردد")
        row = next(item for item in workspace["data"] if item["name"] == entry["name"])
        self.assertEqual(row["workflow_instance"], detail["workflow_instance"])
        self.assertEqual(row["workspace_group"], "processing")
        self.assertEqual(row["stage_title"], "بررسی ثبت تردد")
        task = frappe.db.get_value(
            "ASOUD Workflow Task", {"workflow_instance": tracking["name"]}, "name",
        )
        snapshot = workflow_runtime.get_workflow_task(task)["data"]["submitted_form"]
        self.assertEqual(snapshot["builtin_key"], "traffic_correction")
        self.assertEqual(snapshot["values"]["proposed_check_in_time"], "08:14")
        self.assertEqual(snapshot["applicant_name"], "")

    def test_traffic_review_uses_real_punch_and_overnight_shift(self):
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER

        source = forms.open_builtin(self.company, "traffic_correction")["data"]
        employee = self.records["employee"]
        night = frappe.get_doc({"doctype": "Shift Type", "name": "Review night " + frappe.generate_hash(length=8),
                                "start_time": "22:00:00", "end_time": "06:00:00"}).insert()
        frappe.db.set_value("Employee", employee, "default_shift", night.name)
        day = "2026-01-03"

        def context():
            return forms.get_validation(self.company, form=source["name"], revision_name=source["revision"],
                                        attendance_date=day)["data"]["attendance"]

        def preflight(values):
            return forms.get_validation(self.company, form=source["name"], revision_name=source["revision"],
                                        subject="اصلاح تردد شب", request_key="test-night-traffic-review",
                                        values={"attendance_date": day, "correction_reason": "آزمایشی", **values})["data"]

        frappe.set_user(EMPLOYEE_USER)
        self.assertFalse(context()["has_records"])
        frappe.set_user("Administrator")
        frappe.get_doc({"doctype": "Employee Checkin", "employee": employee, "log_type": "IN",
                        "time": day + " 22:30:00", "skip_auto_attendance": 1}).insert()
        frappe.set_user(EMPLOYEE_USER)
        self.assertTrue(context()["has_records"])
        self.assertEqual(context()["in_time"][:5], "۲۲:۳۰")
        with self.assertRaisesRegex(frappe.ValidationError, "قبلاً ثبت"):
            preflight({"correction_type": "missing_check_in", "proposed_check_in_time": "22:45"})
        values = {"correction_type": "missing_check_out", "proposed_check_out_time": "05:00"}
        with self.assertRaisesRegex(frappe.ValidationError, "بازه"):
            preflight(values)
        self.assertTrue(preflight({**values, "proposed_check_out_time__next_day": True})["valid"])

    def test_document_sections_can_move_existing_fields_without_changing_keys(self):
        original = document_schema()
        name = forms.save_form(self.company, original, client_id="f8" * 12)["data"]["name"]
        draft = forms.get_form(name, manage=1)["data"]
        moved = draft["schema"]
        existing = moved["sections"][0]["fields"].pop(0)
        moved["sections"].insert(0, {"id": "dates", "title": "تاریخ‌ها", "fields": [existing]})
        saved = forms.save_form(self.company, moved, name=name, expected_version=draft["draft_version"])["data"]
        reloaded = forms.get_form(name, manage=1)["data"]["schema"]["sections"]
        self.assertEqual([row["id"] for row in reloaded], ["dates", "main"])
        self.assertEqual(reloaded[0]["fields"][0], existing)
        self.assertEqual(existing["key"], "posting_date")
        self.assertEqual(existing["native_key"], "posting_date")
        self.assertEqual(saved["draft_version"], draft["draft_version"] + 1)

    def test_request_review_text_round_trips_in_published_schema(self):
        draft_schema = schema("معرفی‌نامه")
        draft_schema["review_text"] = "مبلغ {{form.amount}} و اولویت {{form.priority}}"
        saved = forms.save_form(self.company, draft_schema, client_id="f9" * 12)["data"]
        forms.transition(saved["name"], "publish", expected_version=saved["draft_version"])
        loaded = forms.get_form(saved["name"])["data"]["schema"]
        self.assertEqual(loaded["review_text"], draft_schema["review_text"])

    def test_generic_template_display_round_trips_without_rewriting_published_revision(self):
        body = {"key": "body", "label": "متن قالبی", "type": "Display", "readonly": True}
        for document, payload in ((False, schema("درخواست قالبی")), (True, document_schema("سند قالبی"))):
            ref = "posting_date" if document else "amount"
            original = {**body, "template_body": "مقدار {{form." + ref + "}}"}
            payload["sections"][0]["fields"].append(original)
            saved = forms.save_form(self.company, payload, client_id=("d2" if document else "d3") * 12)["data"]
            revision = forms.transition(saved["name"], "publish", expected_version=saved["draft_version"])["data"]
            archive = forms.get_form(saved["name"], manage=1)["data"]
            self.assertEqual(archive["schema"]["sections"][0]["fields"][-1], original)
            updated = {**original, "template_body": "متن تازه"}
            payload["sections"][0]["fields"][-1] = updated
            edited = forms.save_form(self.company, payload, name=saved["name"],
                                     expected_version=archive["draft_version"])["data"]
            self.assertEqual(forms.get_form(saved["name"], manage=1)["data"]["schema"]["sections"][0]["fields"][-1], updated)
            active = revision["active_revision"]
            published = forms.transition(saved["name"], "publish", expected_version=edited["draft_version"])["data"]
            self.assertNotEqual(published["active_revision"], active)
            archived = json.loads(frappe.db.get_value("ASOUD Form Revision", active, "schema_json"))
            self.assertEqual(archived["sections"][0]["fields"][-1], original)

    def test_builtin_catalog_is_read_only_until_open_and_removal_preserves_revision(self):
        from asoud_erp.services.form_schema import validate_schema
        from asoud_erp.services.hr_form_catalog import catalog, form_name

        for preset in catalog().values():
            validate_schema(preset)
        name = form_name(self.company, 'leave')
        self.assertFalse(frappe.db.exists('ASOUD Form', name))
        rows = forms.list_forms(company=self.company, manage=1)['data']
        self.assertEqual(len([r for r in rows if r.get('builtin_key')]), 10)
        self.assertFalse(frappe.db.exists('ASOUD Form', name))
        opened = forms.open_builtin(self.company, 'leave', manage=1)['data']
        again = forms.open_builtin(self.company, 'leave', manage=1)['data']
        self.assertEqual(opened['name'], again['name'])
        self.assertEqual(opened['active_revision'], again['active_revision'])
        frappe.set_user(HR_MANAGER_USER)
        with self.assertRaises(frappe.PermissionError):
            forms.remove_builtin(self.company, 'leave')
        with self.assertRaises(frappe.PermissionError):
            forms.open_builtin(self.second, 'leave', manage=1)
        frappe.set_user('Administrator')
        forms.remove_builtin(self.company, 'leave')
        self.assertTrue(frappe.db.exists('ASOUD Form Revision', opened['active_revision']))
        self.assertNotIn(name, [r['name'] for r in forms.list_forms(self.company, manage=1)['data']])
        with self.assertRaises(frappe.PermissionError):
            forms.open_builtin(self.company, 'leave')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope = setup_tenancy()
        cls.second = cls.scope["second"]

    def test_draft_publish_revision_and_entry_are_company_scoped(self):
        created = save_legacy_form(company=self.company, schema=schema(), client_id="a" * 24)["data"]
        self.assertEqual(created["status"], "Draft")
        self.assertEqual(forms.list_forms(company=self.company, manage=1)["data"][0]["name"], created["name"])

        published = forms.transition(name=created["name"], action="publish", expected_version=1)["data"]
        first_revision = published["active_revision"]
        self.assertEqual(published["version"], 1)

        updated_schema = schema("فرم بازبینی‌شده")
        revised = forms.save_form(name=created["name"], company=self.company, schema=updated_schema,
                                  expected_version=published["draft_version"])["data"]
        published = forms.transition(name=created["name"], action="publish",
                                     expected_version=revised["draft_version"])["data"]
        self.assertNotEqual(published["active_revision"], first_revision)
        self.assertEqual(forms.get_form(name=created["name"])["data"]["revision"], published["active_revision"])

        frappe.set_user(MANAGER_USER)
        entry = forms.submit_form(name=created["name"], revision_name=published["active_revision"],
                                  subject="ثبت آزمایشی", values={"amount": "125", "priority": "normal"},
                                  request_key="b" * 24)["data"]
        self.assertEqual(forms.get_entry(entry["name"])["data"]["values"]["priority"], "normal")
        with self.assertRaises(frappe.PermissionError):
            forms.list_forms(company=self.second)

    def test_form_extensions_validate_submission_and_employee_defaults(self):
        employee_user = "asoud.form-extensions@example.com"
        if not frappe.db.exists("User", employee_user):
            frappe.get_doc({
                "doctype": "User", "email": employee_user, "first_name": "Form extensions",
                "send_welcome_email": 0, "user_type": "System User",
                "roles": [{"role": "Employee"}],
            }).insert(ignore_permissions=True)
        employee_name = frappe.db.get_value("Employee", {"user_id": employee_user, "company": self.company}, "name")
        if not employee_name:
            employee_name = frappe.get_doc({
                "doctype": "Employee", "first_name": "Form extensions", "gender": "Male",
                "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-02",
                "company": self.company, "status": "Active", "user_id": employee_user,
                "create_user_permission": 0,
            }).insert(ignore_permissions=True).name
        frappe.db.set_value("Employee", employee_name, "designation", "کارشناس منابع انسانی")

        extension_schema = {
            "kind": "Request", "title": "فرم امکانات جدید", "schema_version": 2,
            "sections": [{
                "id": "main", "title": "اصلی", "description": "راهنمای بخش", "icon": "event",
                "color": "blue", "background_color": "#e3f2fd", "collapsible": True,
                "collapsed": False,
                "fields": [
                    {"key": "designation", "label": "سمت", "type": "Text", "readonly": True,
                     "default_source": "designation", "help": "از پرونده پرسنلی"},
                    {"key": "joining_date", "label": "تاریخ استخدام", "type": "Date", "readonly": True,
                     "default_source": "joining_date"},
                    {"key": "start_date", "label": "تاریخ شروع", "type": "Date", "required": True},
                    {"key": "end_date", "label": "تاریخ پایان", "type": "Date", "required": True,
                     "after_or_equal": "start_date"},
                    {"key": "priority", "label": "اولویت", "type": "Select", "style": "radio",
                     "options": [{"id": "normal", "label": "عادی"}, {"id": "urgent", "label": "فوری"}]},
                    {"key": "items", "label": "اقلام", "type": "Table", "required": True, "min_rows": 2,
                     "columns": [{"key": "name", "label": "نام", "type": "Text", "required": True}]},
                ],
            }],
        }
        frappe.set_user("Administrator")
        created = save_legacy_form(company=self.company, schema=extension_schema, client_id="e" * 24)["data"]
        published = forms.transition(name=created["name"], action="publish", expected_version=1)["data"]

        frappe.set_user(employee_user)
        consumed = forms.get_form(name=created["name"])["data"]["schema"]["sections"][0]["fields"]
        defaults = {field["key"]: field.get("default") for field in consumed}
        self.assertEqual(defaults["designation"], "کارشناس منابع انسانی")
        self.assertEqual(defaults["joining_date"], "2020-01-02")

        with self.assertRaisesRegex(frappe.ValidationError, "حداقل 2 ردیف لازم است"):
            forms.submit_form(
                name=created["name"], revision_name=published["active_revision"], subject="ثبت نامعتبر",
                values={"start_date": "2026-10-23", "end_date": "2026-10-23", "priority": "normal",
                        "items": [{"name": "الف"}]}, request_key="e" * 24,
            )
        with self.assertRaisesRegex(frappe.ValidationError, "تاریخ پایان نباید قبل از تاریخ شروع باشد"):
            forms.submit_form(
                name=created["name"], revision_name=published["active_revision"], subject="ثبت ترتیب نامعتبر",
                values={"start_date": "2026-10-23", "end_date": "2026-10-22", "priority": "normal",
                        "items": [{"name": "الف"}, {"name": "ب"}]}, request_key="g" * 24,
            )
        entry = forms.submit_form(
            name=created["name"], revision_name=published["active_revision"], subject="ثبت معتبر",
            values={"start_date": "2026-10-23", "end_date": "2026-10-23", "priority": "normal",
                    "items": [{"name": "الف"}, {"name": "ب"}]}, request_key="f" * 24,
        )["data"]
        self.assertIsNotNone(entry["name"])

    def test_employee_consumption_and_permission_boundaries(self):
        # 1. Active employee with only the Employee role
        emp_user = "asoud.form-employee@example.com"
        if not frappe.db.exists("User", emp_user):
            frappe.get_doc({
                "doctype": "User", "email": emp_user, "first_name": "Form employee",
                "send_welcome_email": 0, "user_type": "System User",
                "roles": [{"role": "Employee"}],
            }).insert(ignore_permissions=True)
        if not frappe.db.exists("Employee", {"user_id": emp_user}):
            frappe.get_doc({
                "doctype": "Employee", "first_name": "Form employee", "gender": "Male",
                "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                "company": self.company, "status": "Active", "user_id": emp_user,
                "create_user_permission": 0,
            }).insert(ignore_permissions=True)

        # 2. User without an active Employee record in this company
        stranger_user = "asoud.form-stranger@example.com"
        if not frappe.db.exists("User", stranger_user):
            frappe.get_doc({
                "doctype": "User", "email": stranger_user, "first_name": "Form stranger",
                "send_welcome_email": 0, "user_type": "System User",
                "roles": [{"role": "Employee"}],
            }).insert(ignore_permissions=True)

        # 3. Publish a Request form and a Document form as Administrator
        frappe.set_user("Administrator")
        req_form = save_legacy_form(company=self.company, schema=schema("فرم درخواست پرسنلی"), client_id="r" * 24)["data"]
        published_req = forms.transition(name=req_form["name"], action="publish", expected_version=1)["data"]

        doc_form = save_legacy_form(company=self.company, schema=document_schema("فرم سند حسابداری"), client_id="d" * 24)["data"]
        published_doc = forms.transition(name=doc_form["name"], action="publish", expected_version=1)["data"]

        # 4. As an Employee-only user:
        frappe.set_user(emp_user)

        # a) CAN list published requests, but the catalog does not offer a
        # document for which this user lacks the native create permission.
        published_req_names = [f["name"] for f in forms.list_forms(company=self.company, kind="Request")["data"]]
        self.assertIn(req_form["name"], published_req_names)

        published_doc_names = [f["name"] for f in forms.list_forms(company=self.company, kind="Document")["data"]]
        self.assertNotIn(doc_form["name"], published_doc_names)
        with self.assertRaises(frappe.PermissionError):
            forms.get_form(doc_form["name"])

        # b) CAN submit a Request form and read own entries
        entry = forms.submit_form(
            name=req_form["name"],
            revision_name=published_req["active_revision"],
            subject="درخواست اداری پرسنل",
            values={"amount": "250", "priority": "urgent"},
            request_key="k" * 24,
        )["data"]
        self.assertIsNotNone(entry["name"])

        read_entry = forms.get_entry(entry["name"])["data"]
        self.assertEqual(read_entry["subject"], "درخواست اداری پرسنل")
        self.assertEqual(read_entry["values"]["amount"], "250")

        my_entries = [e["name"] for e in forms.list_my_entries(company=self.company)["data"]]
        self.assertIn(entry["name"], my_entries)

        # c) CAN use the personal calendar with the explicit office action.
        from asoud_erp.integration_tests.test_calendar import grant_personal_calendar

        frappe.db.savepoint('form_calendar_grant')
        grant_personal_calendar(self.company, EMPLOYEE_USER)
        frappe.defaults.set_user_default('company', self.company)
        cal_res = calendar.save_personal(
            company=self.company,
            payload={
                "id": "1" * 24, "mutation_id": "2" * 24, "kind": "Reminder",
                "title": "یادآوری کارمند", "date": "2026-10-22",
            },
        )
        self.assertTrue(cal_res["data"]["saved"])
        cal_items = calendar.get_calendar(company=self.company, start="2026-10-22", end="2026-10-22")["data"]["items"]
        self.assertTrue(any(item["id"] == "1" * 24 for item in cal_items))

        frappe.db.rollback(save_point='form_calendar_grant')
        frappe.clear_cache(user=EMPLOYEE_USER)

        # d) CANNOT call designer/management operations
        with self.assertRaises(frappe.PermissionError):
            forms.save_form(company=self.company, schema=schema("فرم غیرمجاز"), client_id="x" * 24)
        with self.assertRaises(frappe.PermissionError):
            forms.transition(name=req_form["name"], action="disable", expected_version=1)
        with self.assertRaises(frappe.PermissionError):
            forms.get_history(name=req_form["name"])
        with self.assertRaises(frappe.PermissionError):
            calendar.save_holiday(company=self.company, payload={"id": "3" * 24, "title": "تعطیلی", "date": "2026-10-22"})

        # e) CANNOT read another company's forms
        with self.assertRaises(frappe.PermissionError):
            forms.list_forms(company=self.second)
        with self.assertRaises(frappe.PermissionError):
            calendar.get_calendar(company=self.second, start="2026-10-22", end="2026-10-22")

        # f) For document forms: employee without native permission on target DocType is refused by ERPNext
        with self.assertRaises(frappe.PermissionError):
            forms.submit_form(
                name=doc_form["name"],
                revision_name=published_doc["active_revision"],
                subject="ثبت سند مالی",
                values={
                    "posting_date": "2026-10-22",
                    "accounts": [{"debit": "100"}],
                },
                request_key="doc-k-" + "4" * 20,
            )

        # 5. A user who is not an active employee of the company is refused
        frappe.set_user(stranger_user)
        with self.assertRaises(frappe.PermissionError):
            forms.list_forms(company=self.company)
        with self.assertRaises(frappe.PermissionError):
            calendar.get_calendar(company=self.company, start="2026-10-22", end="2026-10-22")

    def test_legacy_schema_migrated_on_read_and_revisions_stay_immutable(self):
        legacy_schema = {
            "kind": "Request",
            "title": "فرم قدیمی",
            "schema_version": 1,
            "sections": [{"id": "main", "title": "اصلی", "fields": [
                {"key": "amount", "label": "مبلغ", "type": "Money", "required": True},
                {"key": "priority", "label": "اولویت", "type": "Select", "required": True,
                 "options": ["عادی", "فوری"]},
            ]}],
        }
        form_name = "test_legacy_form_migrate"
        if frappe.db.exists("ASOUD Form", form_name):
            frappe.db.delete("ASOUD Form Revision", {"form": form_name})
            frappe.db.delete("ASOUD Form", {"name": form_name})
        form_doc = frappe.get_doc({
            "doctype": "ASOUD Form",
            "name": form_name,
            "company": self.company,
            "title": "فرم قدیمی",
            "kind": "Request",
            "module_key": "General",
            "draft_version": 1,
            "draft_json": json.dumps(legacy_schema, ensure_ascii=False),
        })
        form_doc.flags.form_service = True
        form_doc.insert(ignore_permissions=True, set_name=form_name)

        rev = frappe.get_doc({
            "doctype": "ASOUD Form Revision",
            "form": form_doc.name,
            "version": 1,
            "schema_json": json.dumps(legacy_schema, ensure_ascii=False),
            "published_by": "Administrator",
            "published_on": now_datetime(),
        })
        rev.flags.form_service = True
        rev.insert(ignore_permissions=True)
        form_doc.active_revision = rev.name
        form_doc.save(ignore_permissions=True)

        read_form = forms.get_form(name=form_doc.name)["data"]
        self.assertEqual(read_form["schema"]["schema_version"], 2)
        options = read_form["schema"]["sections"][0]["fields"][1]["options"]
        self.assertEqual(options, [
            {"id": "option_0_1_0", "label": "عادی"},
            {"id": "option_0_1_1", "label": "فوری"},
        ])

        managed = forms.list_forms(company=self.company, manage=1)["data"]
        legacy_row = next(r for r in managed if r["name"] == form_doc.name)
        self.assertEqual(legacy_row["schema"]["schema_version"], 2)

        frappe.set_user(MANAGER_USER)
        entry_doc = frappe.get_doc({
            "doctype": "ASOUD Form Entry",
            "form": form_doc.name,
            "revision": rev.name,
            "company": self.company,
            "subject": "ثبت قدیمی",
            "values_json": json.dumps({"amount": "200", "priority": "عادی"}, ensure_ascii=False),
            "request_key": "c" * 32,
            "fingerprint": "d" * 32,
        })
        entry_doc.flags.form_service = True
        entry_doc.insert(ignore_permissions=True)

        read_entry = forms.get_entry(entry_doc.name)["data"]
        self.assertEqual(read_entry["schema"]["schema_version"], 2)
        self.assertEqual(read_entry["values"]["priority"], "option_0_1_0")

        rev_db = frappe.get_doc("ASOUD Form Revision", rev.name)
        self.assertEqual(json.loads(rev_db.schema_json)["sections"][0]["fields"][1]["options"], ["عادی", "فوری"])
        entry_db = frappe.get_doc("ASOUD Form Entry", entry_doc.name)
        self.assertEqual(json.loads(entry_db.values_json)["priority"], "عادی")

    def test_saving_legacy_schema_stores_version_two(self):
        legacy_schema = {
            "kind": "Request",
            "title": "فرم ذخیره قدیمی",
            "schema_version": 1,
            "sections": [{"id": "main", "title": "اصلی", "fields": [{
                "key": "priority", "label": "اولویت", "type": "Select",
                "options": ["عادی", "فوری"],
            }]}],
        }
        saved = forms.save_form(
            company=self.company,
            schema=legacy_schema,
            client_id="legacy-save-" + "s" * 20,
        )["data"]
        stored = json.loads(frappe.get_doc("ASOUD Form", saved["name"]).draft_json)
        self.assertEqual(stored["schema_version"], 2)
        self.assertEqual(stored["sections"][0]["fields"][0]["options"], [
            {"id": "option_0_0_0", "label": "عادی"},
            {"id": "option_0_0_1", "label": "فوری"},
        ])

    def test_form_file_field_maps_to_request_attachment(self):
        from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER
        from asoud_erp.integration_tests.request_fixtures import make_definition
        from asoud_erp.integration_tests.request_helpers import valid_pdf_bytes

        # A request type whose form has an Attachment field (`proof` in the default form).
        definition, _stages = make_definition(self.company, approvals=0)
        schema = {'kind': 'Request', 'title': 'فرم پیوست', 'workflow': definition,
                  'sections': [{'id': 'main', 'title': 'اصلی', 'fields': [
                      {'key': 'note', 'label': 'توضیح', 'type': 'LongText', 'workflow_key': 'reason'},
                      {'key': 'doc', 'label': 'مدرک', 'type': 'File', 'workflow_key': 'proof'}]}]}
        saved = save_legacy_form(company=self.company, schema=schema, client_id='pa049-' + 'f' * 20)['data']
        published = forms.transition(name=saved['name'], action='publish', expected_version=1)['data']

        # A private File owned by the submitting user, as the form's upload path creates it.
        frappe.set_user(EMPLOYEE_USER)
        pdf = valid_pdf_bytes()
        file = frappe.get_doc({'doctype': 'File', 'file_name': 'madrak.pdf', 'content': pdf,
                               'is_private': 1}).insert(ignore_permissions=True)
        entry = forms.submit_form(name=saved['name'], revision_name=published['active_revision'],
                                  subject='ثبت پیوست', values={'note': 'شرح', 'doc': file.name},
                                  request_key='pa049-' + 'k' * 16)['data']
        frappe.set_user('Administrator')

        request = frappe.get_doc('ASOUD Workflow Request', entry['reference_name'])
        values = json.loads(frappe.db.get_value('ASOUD Workflow Request', request.name, 'values_json'))
        # The form's file was transferred to the request as a private attachment.
        self.assertTrue(values['proof'].startswith('/private/files/'))
        attached = frappe.get_all('File', filters={'attached_to_doctype': 'ASOUD Workflow Request',
                                                   'attached_to_name': request.name, 'is_private': 1},
                                  fields=['name', 'file_name'])
        self.assertEqual(len(attached), 1)
        self.assertEqual(attached[0]['file_name'], 'madrak.pdf')
        self.assertEqual(frappe.get_doc('File', attached[0]['name']).get_content(), pdf)
        self.assertNotEqual(attached[0]['name'], file.name)
        frappe.set_user(EMPLOYEE_USER)
        detail = forms.get_entry(entry['name'])['data']
        self.assertEqual(detail['request_attachments'], [{
            'filename': 'madrak.pdf', 'type': 'application/pdf', 'sources': ['form', 'request'],
            'download_name': attached[0]['name'],
        }])
        from asoud_erp.api.v1 import workflow_request

        classic = workflow_request.get_request(request.name)['data']
        self.assertEqual(classic['request_attachments'], detail['request_attachments'])
        self.assertEqual(detail['display_number'], classic['display_number'])
        self.assertNotEqual(detail['display_number'], entry['name'])
        self.assertEqual(detail['applicant_name'], classic['applicant_name'])
        self.assertTrue(classic['applicant_name'])
        self.assertEqual(workflow_request.get_attachment(attached[0]['name'])['data']['content_type'], 'application/pdf')
        frappe.set_user('Administrator')
        frappe.db.delete('File', {'name': file.name})
        frappe.set_user(EMPLOYEE_USER)
        incomplete = forms.get_entry(entry['name'])['data']
        self.assertTrue(incomplete['attachments_incomplete'])
        self.assertEqual(incomplete['request_attachments'][0]['sources'], ['request'])



class TestCalendarCompanyScope(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.second = setup_tenancy()["second"]

    def test_personal_scope_is_private_and_second_company_is_refused(self):
        from asoud_erp.integration_tests.test_calendar import grant_personal_calendar

        grant_personal_calendar(self.company, MANAGER_USER)
        frappe.defaults.set_user_default('company', self.company, user=MANAGER_USER)
        frappe.set_user(MANAGER_USER)
        calendar.save_personal(company=self.company, payload={
            "id": "1" * 24, "mutation_id": "2" * 24, "kind": "Reminder", "title": "پیگیری آزمایشی",
            "date": "2026-10-20", "time": "09:00",
        })
        items = calendar.get_calendar(company=self.company, start="2026-10-20", end="2026-10-20")["data"]["items"]
        self.assertEqual([(item["id"], item["title"]) for item in items if item["id"] == "1" * 24],
                         [("1" * 24, "پیگیری آزمایشی")])
        with self.assertRaises(frappe.PermissionError):
            calendar.get_calendar(company=self.second, start="2026-10-20", end="2026-10-20")


def _scope_user(email, first_name):
    from asoud_erp.integration_tests.fixtures import _employee, _user
    _user(email, ["Employee"])
    return _employee(email, first_name)


class TestFormRecordSources(APITestCase):
    """Record sources are scoped to the signed-in Employee (contract C8-C14)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.second = setup_tenancy()["second"]

    def setUp(self):
        super().setUp()
        self.me_user = "asoud.src-me@example.com"
        self.other_user = "asoud.src-other@example.com"
        self.me = _scope_user(self.me_user, "Src Me")
        self.other = _scope_user(self.other_user, "Src Other")

    def attendance(self, employee, day, **extra):
        doc = frappe.get_doc({"doctype": "Attendance", "employee": employee, "status": "Present",
                              "attendance_date": day, "company": self.company, **extra})
        doc.flags.ignore_validate = True
        doc.insert(ignore_permissions=True, ignore_mandatory=True)
        frappe.db.set_value("Attendance", doc.name, "docstatus", 1)
        return doc.name

    def asset(self, custodian, label):
        item = frappe.get_all("Item", pluck="name", limit=1)[0]
        location = frappe.db.exists("Location", "ASOUD Src Location") or frappe.get_doc(
            {"doctype": "Location", "location_name": "ASOUD Src Location"}).insert(ignore_permissions=True).name
        doc = frappe.get_doc({"doctype": "Asset", "asset_name": label, "item_code": item, "company": self.company,
                              "location": location, "custodian": custodian, "purchase_date": "2026-01-01",
                              "available_for_use_date": "2026-01-01", "gross_purchase_amount": 100})
        doc.flags.ignore_validate = True
        doc.insert(ignore_permissions=True, ignore_mandatory=True)
        frappe.db.set_value("Asset", doc.name, "docstatus", 1)
        return doc.name

    def publish(self, fields):
        frappe.set_user("Administrator")
        self.published = getattr(self, "published", 0) + 1
        created = save_legacy_form(company=self.company, client_id=f"s{self.published}".ljust(24, "s"), schema={
            "kind": "Request", "title": "منابع رکورد", "schema_version": 2,
            "sections": [{"id": "main", "title": "اصلی", "fields": fields}]})["data"]
        published = forms.transition(name=created["name"], action="publish", expected_version=1)["data"]
        return created["name"], published["active_revision"]

    def submit(self, name, revision, values, key):
        return forms.submit_form(name=name, revision_name=revision, subject="ثبت منبع", values=values, request_key=key)

    def link(self, key, source, **extra):
        return {"key": key, "label": key, "type": "Link", "source": source, **extra}

    def test_employee_schedule_uses_default_and_allows_colleague_schedule_only(self):
        shift_name = "ASOUD Schedule Morning"
        if not frappe.db.exists("Shift Type", shift_name):
            frappe.get_doc({"doctype": "Shift Type", "name": shift_name,
                            "start_time": "08:00:00", "end_time": "16:00:00"}).insert(ignore_permissions=True)
        frappe.db.set_value("Employee", self.me, "default_shift", shift_name)
        frappe.db.set_value("Employee", self.other, "default_shift", shift_name)
        frappe.set_user(self.me_user)

        own = forms.employee_schedule(company=self.company, from_date="2026-10-23", to_date="2026-10-23")
        self.assertEqual(own["data"][0]["shift_type"], shift_name)
        self.assertEqual(own["data"][0]["source"], "default")
        self.assertRegex(own["data"][0]["date_label"], r"^[۰-۹]{4}/[۰-۹]{2}/[۰-۹]{2}$")
        self.assertEqual(own["meta"]["max_days"], 62)
        day = {"from_date": "2026-10-23", "to_date": "2026-10-23"}

        with self.assertRaisesRegex(frappe.PermissionError, "دسترسی به برنامه شیفت"):
            forms.employee_schedule(company=self.company, employee=self.other, **day)
        plain, _ = self.publish([self.link("pick", "Employee")])
        frappe.set_user(self.me_user)
        with self.assertRaisesRegex(frappe.PermissionError, "دسترسی به برنامه شیفت"):
            forms.employee_schedule(company=self.company, employee=self.other, form=plain, **day)
        scoped, _ = self.publish([self.link("boss", "Employee", exclude_self=True)])
        frappe.set_user(self.me_user)
        colleague = forms.employee_schedule(company=self.company, employee=self.other, form=scoped, field="boss", **day)
        self.assertEqual(colleague["data"][0]["shift_type"], shift_name)
        with self.assertRaisesRegex(frappe.PermissionError, "دسترسی به برنامه شیفت"):
            forms.employee_schedule(company=self.company, employee=self.other, form=scoped, field="other", **day)
        with self.assertRaises(frappe.PermissionError):
            forms.employee_schedule(company=self.second, employee=self.other, form=scoped, **day)

        frappe.set_user(HR_MANAGER_USER)
        manager = forms.employee_schedule(company=self.company, employee=self.other, **day)
        self.assertEqual(manager["data"][0]["shift_type"], shift_name)
        frappe.set_user(self.me_user)

        with self.assertRaisesRegex(frappe.ValidationError, "۶۲ روز"):
            forms.employee_schedule(company=self.company, from_date="2026-01-01", to_date="2026-03-04")

    def test_shift_proposal_rejects_same_shift_and_overlapping_assignments(self):
        current, other_shift = "ASOUD Schedule Morning", "ASOUD Schedule Night"
        for shift, start, end in ((current, "08:00:00", "16:00:00"), (other_shift, "20:00:00", "23:00:00")):
            if not frappe.db.exists("Shift Type", shift):
                frappe.get_doc({"doctype": "Shift Type", "name": shift,
                                "start_time": start, "end_time": end}).insert(ignore_permissions=True)
        frappe.db.set_value("Employee", self.me, "default_shift", current)
        table = {"key": "rows", "label": "شیفت‌ها", "type": "Table", "columns": [
            {"key": "d", "label": "تاریخ", "type": "Date"},
            {"key": "s", "label": "شیفت", "type": "Link", "source": "Shift Type"}]}
        sched = {"key": "sch", "label": "برنامه", "type": "Schedule", "schedule_of": "self",
                 "from_field": "from", "to_field": "to", "readonly": True}
        name, rev = self.publish([{"key": "from", "label": "از", "type": "Date"},
                                  {"key": "to", "label": "تا", "type": "Date"}, sched, table])
        frappe.set_user(self.me_user)
        base = {"from": "2026-10-23", "to": "2026-10-23"}
        with self.assertRaisesRegex(frappe.ValidationError, "یکسان است"):
            self.submit(name, rev, {**base, "rows": [{"d": "2026-10-23", "s": current}]}, "e" * 24)
        for start, end in (("2026-10-20", "2026-10-25"), ("2026-10-22", "2026-10-24")):
            frappe.get_doc({"doctype": "Shift Assignment", "employee": self.me, "company": self.company,
                            "shift_type": other_shift, "start_date": start, "end_date": end,
                            "status": "Active", "docstatus": 1}).db_insert()
        with self.assertRaisesRegex(frappe.ValidationError, "تداخل"):
            self.submit(name, rev, {**base, "rows": [{"d": "2026-10-23", "s": current}]}, "f" * 24)

    def test_open_ended_assignment_counts_and_inactive_is_ignored(self):
        night = "ASOUD Schedule Night"
        morning = "ASOUD Schedule Morning"
        for shift, start, end in ((morning, "08:00:00", "16:00:00"), (night, "20:00:00", "23:00:00")):
            if not frappe.db.exists("Shift Type", shift):
                frappe.get_doc({"doctype": "Shift Type", "name": shift,
                                "start_time": start, "end_time": end}).insert(ignore_permissions=True)
        frappe.db.set_value("Employee", self.me, "default_shift", morning)

        def assign(shift, status, end_date=None):
            frappe.get_doc({"doctype": "Shift Assignment", "employee": self.me, "company": self.company,
                            "shift_type": shift, "start_date": "2026-10-01", "end_date": end_date,
                            "status": status, "docstatus": 1}).db_insert()

        assign(night, "Inactive")
        frappe.set_user(self.me_user)
        day = forms.employee_schedule(company=self.company, from_date="2026-10-23", to_date="2026-10-23")
        self.assertEqual((day["data"][0]["source"], day["data"][0]["shift_type"]), ("default", morning))
        frappe.set_user(HR_MANAGER_USER)
        with self.assertRaisesRegex(frappe.ValidationError, "فعال نیست"):
            forms.employee_schedule(company=self.company, employee="NO-SUCH-EMP",
                                    from_date="2026-10-23", to_date="2026-10-23")
        frappe.set_user(self.me_user)

        frappe.set_user("Administrator")
        assign(night, "Active")
        frappe.set_user(self.me_user)
        day = forms.employee_schedule(company=self.company, from_date="2026-10-23", to_date="2026-10-23")
        self.assertEqual((day["data"][0]["source"], day["data"][0]["shift_type"]), ("assignment", night))

        table = {"key": "rows", "label": "شیفت‌ها", "type": "Table", "columns": [
            {"key": "d", "label": "تاریخ", "type": "Date"},
            {"key": "s", "label": "شیفت", "type": "Link", "source": "Shift Type"}]}
        sched = {"key": "sch", "label": "برنامه", "type": "Schedule", "schedule_of": "self",
                 "from_field": "from", "to_field": "to", "readonly": True}
        name, rev = self.publish([{"key": "from", "label": "از", "type": "Date"},
                                  {"key": "to", "label": "تا", "type": "Date"}, sched, table])
        frappe.set_user(self.me_user)
        base = {"from": "2026-10-23", "to": "2026-10-23"}
        with self.assertRaisesRegex(frappe.ValidationError, "یکسان است"):
            self.submit(name, rev, {**base, "rows": [{"d": "2026-10-23", "s": night}]}, "g" * 24)
        # an incomplete optional row is skipped instead of crashing
        self.submit(name, rev, {**base, "rows": [{"d": "2026-10-23"}, {"s": night}]}, "h" * 24)

    def test_attendance_scope_extra_and_submit_rejection(self):
        mine = self.attendance(self.me, "2026-09-01", in_time="2026-09-01 08:15:00")
        theirs = self.attendance(self.other, "2026-09-02")
        name, rev = self.publish([self.link("att", "Attendance"),
            {"key": "in_t", "label": "ورود", "type": "Time", "readonly": True, "fetch_from": "att.in_time"}])
        frappe.set_user(self.me_user)
        rows = forms.get_link_options(company=self.company, source="Attendance", form=name)["data"]
        self.assertEqual([r["name"] for r in rows], [mine])
        self.assertEqual(rows[0]["label"], "۱۴۰۵/۰۶/۱۰ · حاضر · ورود ۰۸:۱۵")
        self.assertEqual(rows[0]["extra"]["status"], "Present")
        self.assertEqual(rows[0]["extra"]["in_time"], "2026-09-01T08:15:00")
        self.assertEqual(rows[0]["extra"]["attendance_date"], "2026-09-01")
        with self.assertRaisesRegex(frappe.ValidationError, "محدوده مجاز شما نیست"):
            self.submit(name, rev, {"att": theirs}, "a" * 24)
        entry = self.submit(name, rev, {"att": mine, "in_t": "23:00:00"}, "b" * 24)["data"]["name"]
        # the client-supplied derived value is replaced by the database value
        self.assertEqual(forms.get_entry(entry)["data"]["values"]["in_t"], "08:15:00")

    def test_no_employee_user_gets_empty_list_with_reason(self):
        name, rev = self.publish([self.link("att", "Attendance"), self.link("ast", "Asset")])
        # Administrator has no Employee record, like many managers
        frappe.set_user("Administrator")
        self.assertFalse(frappe.db.exists("Employee", {"user_id": "Administrator", "company": self.company}))
        att = forms.get_link_options(company=self.company, source="Attendance", form=name)
        self.assertEqual((att["data"], att["meta"]["reason"]), ([], "no_employee"))
        result = forms.get_link_options(company=self.company, source="Asset", form=name)
        self.assertEqual(result["data"], [])
        self.assertEqual(result["meta"]["reason"], "no_employee")

    def test_asset_custodian_scope(self):
        mine = self.asset(self.me, "لپ‌تاپ من")
        theirs = self.asset(self.other, "لپ‌تاپ دیگری")
        name, rev = self.publish([self.link("ast", "Asset"),
            {"key": "loc", "label": "مکان", "type": "Text", "readonly": True, "fetch_from": "ast.asset_name"}])
        frappe.set_user(self.me_user)
        rows = forms.get_link_options(company=self.company, source="Asset", form=name)["data"]
        self.assertEqual([r["name"] for r in rows], [mine])
        self.assertEqual(rows[0]["label"], f"لپ‌تاپ من ({mine})")
        self.assertEqual(rows[0]["extra"]["asset_name"], "لپ‌تاپ من")
        with self.assertRaisesRegex(frappe.ValidationError, "محدوده مجاز شما نیست"):
            self.submit(name, rev, {"ast": theirs}, "c" * 24)
        entry = self.submit(name, rev, {"ast": mine}, "d" * 24)["data"]["name"]
        self.assertEqual(forms.get_entry(entry)["data"]["values"]["loc"], "لپ‌تاپ من")

    def test_training_event_future_scheduled_only_and_shift_type(self):
        def event(title, status, days):
            start = frappe.utils.add_days(frappe.utils.now_datetime(), days)
            doc = frappe.get_doc({"doctype": "Training Event", "event_name": title, "event_status": status,
                "type": "Seminar", "location": "تهران", "introduction": "x", "company": self.company,
                "course": "ایمنی کار", "trainer_name": "مدرس آزمون",
                "start_time": start, "end_time": frappe.utils.add_days(start, 1),
                "employees": [{"employee": self.me}]})
            doc.flags.ignore_validate = True
            return doc.insert(ignore_permissions=True, ignore_mandatory=True).name
        future = event("دوره آینده", "Scheduled", 5)
        past = event("دوره گذشته", "Scheduled", -5)
        done = event("دوره تمام‌شده", "Completed", 5)
        shift = frappe.get_doc({"doctype": "Shift Type", "name": "ASOUD Src Shift", "start_time": "08:00:00",
                                "end_time": "16:30:00"}).insert(ignore_permissions=True).name
        name, rev = self.publish([self.link("ev", "Training Event"), self.link("sh", "Shift Type")])
        frappe.set_user(self.me_user)
        event_rows = forms.get_link_options(company=self.company, source="Training Event", form=name)["data"]
        names = [r["name"] for r in event_rows]
        self.assertIn(future, names)
        labels = {r["name"]: r["label"] for r in event_rows}
        self.assertRegex(labels[future], r"^دوره آینده · [۰-۹]{4}/[۰-۹]{2}/[۰-۹]{2}$")
        extra = next(row["extra"] for row in event_rows if row["name"] == future)
        self.assertEqual((extra["course"], extra["trainer_name"], extra["location"], extra["employee_count"]),
                         ("ایمنی کار", "مدرس آزمون", "تهران", 1))
        self.assertNotIn(past, names)
        self.assertNotIn(done, names)
        with self.assertRaisesRegex(frappe.ValidationError, "محدوده مجاز شما نیست"):
            self.submit(name, rev, {"ev": past}, "e" * 24)
        shifts = {r["name"]: r for r in forms.get_link_options(company=self.company, source="Shift Type", form=name)["data"]}
        self.assertEqual(shifts[shift]["label"], f"{shift} · ۰۸:۰۰ تا ۱۶:۳۰")
        self.assertEqual(shifts[shift]["extra"], {"start_time": "08:00:00", "end_time": "16:30:00"})

    def test_exclude_self_not_equal_and_unique(self):
        plain_name, _ = self.publish([self.link("pick", "Employee")])
        name, rev = self.publish([
            self.link("boss", "Employee", exclude_self=True),
            {"key": "old", "label": "قدیم", "type": "Text"},
            {"key": "new", "label": "جدید", "type": "Text", "not_equal": "old"},
            {"key": "num", "label": "پرسنلی", "type": "Text", "readonly": True, "default_source": "employee_number"},
            {"key": "rows", "label": "ردیف", "type": "Table", "columns": [{"key": "n", "label": "نام", "type": "Text", "unique": True}]}])
        frappe.set_user(self.me_user)
        options = [r["name"] for r in forms.get_link_options(company=self.company, source="Employee", form=name, exclude_self=1)["data"]]
        self.assertNotIn(self.me, options)
        self.assertIn(self.other, options)
        with self.assertRaisesRegex(frappe.ValidationError, "حذف خود را پشتیبانی نمی"):
            forms.get_link_options(company=self.company, source="Employee", form=plain_name, exclude_self=1)
        with self.assertRaisesRegex(frappe.ValidationError, "نمی‌توانید خودتان را انتخاب کنید"):
            self.submit(name, rev, {"boss": self.me}, "f" * 24)
        with self.assertRaisesRegex(frappe.ValidationError, "مقدار جدید نباید با مقدار فعلی یکسان باشد"):
            self.submit(name, rev, {"old": "x", "new": "x"}, "g" * 24)
        with self.assertRaisesRegex(frappe.ValidationError, "ردیف تکراری: نام"):
            self.submit(name, rev, {"rows": [{"n": "a"}, {"n": "a"}]}, "h" * 24)
        entry = self.submit(name, rev, {"boss": self.other, "old": "x", "new": "y", "rows": [{"n": "a"}, {"n": "b"}]}, "i" * 24)["data"]["name"]
        self.assertEqual(forms.get_entry(entry)["data"]["values"]["boss"], self.other)
        # A legacy Employee without an identity link must not expose its
        # internal docname as the new display code.
        self.assertIsNone(forms.get_entry(entry)["data"]["values"]["num"])


class TestContractStartDefault(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_tenancy()

    def contract(self, employee, start, end):
        frappe.set_user("Administrator")
        return frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": employee,
                               "start_date": start, "end_date": end, "contract_terms": "t"}).insert().name

    def test_current_contract_start_then_joining_date_fallback(self):
        from asoud_erp.services.form_schema import default_value
        user = "asoud.cstart@example.com"
        employee = _scope_user(user, "Cstart")
        frappe.db.set_value("Employee", employee, "date_of_joining", "2019-02-03")
        field = {"default_source": "contract_start"}
        frappe.set_user(user)
        self.assertEqual(default_value(field, self.company), "2019-02-03")
        self.contract(employee, "2020-01-01", "2020-12-31")
        frappe.set_user(user)
        self.assertEqual(default_value(field, self.company), "2019-02-03")
        self.contract(employee, "2024-05-01", "2999-01-01")
        frappe.set_user(user)
        self.assertEqual(default_value(field, self.company), "2024-05-01")
