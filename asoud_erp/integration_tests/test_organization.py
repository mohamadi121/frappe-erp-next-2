"""Run on an installed Frappe/ERPNext/HRMS test site, not production."""
import json
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import organization
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase, _employee, _user
from asoud_erp.integration_tests.tenancy import HR_MANAGER_USER, SECOND_COMPANY, setup_tenancy


class TestOrganization(APITestCase):
    def test_registered_designations_appear_only_in_authorized_office(self):
        from asoud_erp.api.v1.personnel_file import get_personnel_file
        from asoud_erp.services.personnel_employee import profile_options

        setup_tenancy()
        for company in (self.company, SECOND_COMPANY):
            if not frappe.db.exists("ASOUD Company Setup", company):
                frappe.get_doc({"doctype": "ASOUD Company Setup", "company": company,
                                "office_type": "Legal"}).insert()
        suffix = str(uuid4().int)[:9]
        local_title = f"کارشناس منابع انسانی {suffix}"
        foreign = organization.save_designation(SECOND_COMPANY, f"کارشناس فروش {suffix}")["data"]["name"]
        frappe.set_user(HR_MANAGER_USER)
        try:
            local = organization.save_designation(self.company, local_title)["data"]["name"]
            options = organization.list_designations(self.company)["data"]["designations"]
            self.assertIn({"name": local, "designation_name": local_title}, options)
            self.assertNotIn(foreign, {row.name for row in options})
            self.assertIn({"name": local, "label": local_title}, profile_options(self.company)["job_title"])
            with self.assertRaises(frappe.PermissionError):
                organization.save_designation(SECOND_COMPANY, local_title)
        finally:
            frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value("Designation", local, "designation_name"), local_title)
        legacy = frappe.db.get_value("Designation", {"designation_name": "Associate"}, "name")
        if not legacy:
            legacy = frappe.get_doc({"doctype": "Designation", "designation_name": "Associate"}).insert().name
        employee = frappe.get_doc({
            "doctype": "Employee", "first_name": "Legacy Designation", "gender": "Male",
            "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
            "company": self.company, "designation": legacy,
        }).insert()
        header = get_personnel_file(employee.name)["data"]["header"]
        self.assertEqual(header["designation"], legacy)
        self.assertEqual(header["designation_persian_label"], "")
        self.assertTrue(header["designation_requires_review"])
        self.assertNotIn(legacy, {row["name"] for row in profile_options(self.company)["job_title"]})
        frappe.set_user(EMPLOYEE_USER)
        try:
            with self.assertRaises(frappe.PermissionError):
                organization.save_designation(self.company, local_title)
        finally:
            frappe.set_user("Administrator")

    def test_designation_roundtrip_preserves_office_choices_and_shared_form_sources(self):
        from asoud_erp.api.v1 import party
        from asoud_erp.services.personnel_employee import profile_options

        setup_name = frappe.db.get_value("ASOUD Company Setup", {"company": self.company}, "name")
        if not setup_name:
            setup_name = frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                                         "office_type": "Legal"}).insert().name
        previous = set(json.loads(frappe.db.get_value("ASOUD Company Setup", setup_name, "designation_ids") or "[]"))
        suffix = str(frappe.utils.now_datetime().timestamp()).replace(".", "")
        first = organization.save_designation(self.company, "عنوان آزمون " + suffix)["data"]
        second = organization.save_designation(self.company, "عنوان دیگر " + suffix)["data"]
        repeated = organization.save_designation(self.company, first["designation_name"])["data"]
        self.assertEqual(first, repeated)
        stored = set(json.loads(frappe.get_doc("ASOUD Company Setup", setup_name).designation_ids))
        self.assertEqual(stored, previous | {first["name"], second["name"]})
        unrelated = frappe.get_doc({"doctype": "Designation", "designation_name": "عنوان نامرتبط " + suffix}).insert()
        listed = {row.name for row in organization.list_designations(self.company)["data"]["designations"]}
        self.assertTrue({first["name"], second["name"]} <= listed)
        self.assertNotIn(unrelated.name, listed)
        options = party.get_form_options(self.company)["data"]
        self.assertIn(first["name"], options["job_title"])
        self.assertEqual(options["job_title_labels"][first["name"]], first["designation_name"])
        self.assertNotIn(unrelated.name, options["job_title"])
        self.assertEqual({row["name"] for row in profile_options(self.company)["job_title"]}, listed)
        self.assertEqual(frappe.db.count("Designation", {"designation_name": first["designation_name"]}), 1)

    def test_chart_jobs_report_native_department_and_capacity_without_hiding_current_assignment(self):
        from asoud_erp.services.personnel_employee import chart_jobs

        prefix = frappe.generate_hash(length=7)
        unit = organization.save_unit(self.company, {"title": "واحد ظرفیت " + prefix})["data"]
        employee = frappe.get_doc({"doctype": "Employee", "first_name": "Capacity test", "gender": "Male",
                                   "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                                   "company": self.company}).insert()
        saved = organization.get_chart(self.company)["data"]
        rows = [*saved["rows"], {"code": prefix, "title": "جایگاه پر", "department_id": unit["name"],
                                "capacity": 1, "occupants": ["employee:" + employee.name]}]
        organization.save_chart({"company": self.company, "revision": saved["revision"], "rows": rows})
        current = next(row for row in chart_jobs(self.company) if row["code"] == prefix)
        self.assertEqual(current["available_capacity"], 0)
        self.assertFalse(current["department_disabled"])
        self.assertEqual(current["department"], unit["name"])

    def test_dated_promotion_keeps_the_source_vacant_and_retains_native_scope(self):
        employee = frappe.get_doc({"doctype": "Employee", "first_name": "Dated placement", "gender": "Male",
                                   "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                                   "company": self.company}).insert()
        prefix = frappe.generate_hash(length=7)
        saved = organization.get_chart(self.company)["data"]
        rows = [*saved["rows"], {"code": prefix + "A", "title": "عنوان مشترک",
                                "occupants": ["employee:" + employee.name]},
                {"code": prefix + "B", "title": "عنوان مشترک", "occupants": []}]
        saved = organization.save_chart({"company": self.company, "revision": saved["revision"],
                                         "rows": rows})["data"]
        old, new = [next(row for row in saved["rows"] if row["code"] == prefix + letter) for letter in "AB"]
        old["occupants"] = []
        new["occupants"] = ["employee:" + employee.name]
        new["assignment_changes"] = [{"employee": "employee:" + employee.name, "kind": "promotion",
                                      "effective_date": nowdate(), "reason": "ارتقای مصوب"}]
        result = organization.save_chart({"company": self.company, "revision": saved["revision"],
                                          "rows": saved["rows"]})["data"]
        old, new = [next(row for row in result["rows"] if row["code"] == prefix + letter) for letter in "AB"]
        self.assertEqual(old["occupants"], [])
        self.assertEqual(old["assignment_history"][0]["effective_end"], nowdate())
        self.assertEqual(new["assignment_history"][0]["effective_start"], nowdate())
        self.assertEqual(new["assignment_history"][0]["start_movement"]["movement_kind"], "promotion")
        self.assertEqual(frappe.db.get_value("Employee", employee.name, "company"), self.company)
        self.assertEqual(frappe.db.get_value("Employee", employee.name, "branch"), employee.branch)

    def test_reporting_policy_follows_codes_and_preserves_manual_history(self):
        foreign = setup_tenancy()["employee_b"]
        prefix = frappe.generate_hash(length=7)

        def employee(title):
            return frappe.get_doc({"doctype": "Employee", "first_name": title, "gender": "Male",
                                   "date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01",
                                   "company": self.company}).insert().name

        supervisor, substitute, worker = (employee(f"Org test {prefix} {i}") for i in range(3))
        existing = organization.get_chart(self.company)["data"]
        rows = [*existing["rows"],
                {"code": prefix + "A", "title": "عنوان مشترک", "occupants": ["employee:" + supervisor]},
                {"code": prefix + "B", "title": "عنوان مشترک", "occupants": ["employee:" + substitute]},
                {"code": prefix + "W", "title": "متصدی", "parent": prefix + "A", "occupants": ["employee:" + worker]}]

        def save(rows, revision):
            return organization.save_chart({"company": self.company, "revision": revision, "rows": rows})["data"]

        def reporting():
            return frappe.db.get_value("Employee", worker, "reports_to")

        saved = save(rows, existing["revision"])
        self.assertEqual(reporting(), supervisor)
        row = next(item for item in saved["rows"] if item["code"] == prefix + "W")
        row["reporting_changes"] = [{"employee": "employee:" + worker, "mode": "manual",
                                      "manager": foreign, "reason": "آزمون جداسازی دفاتر", "effective_date": nowdate()}]
        with self.assertRaises(frappe.ValidationError):
            save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), supervisor)
        row["reporting_changes"] = [{"employee": "employee:" + worker, "mode": "manual",
                                      "manager": substitute, "reason": "پوشش موقت", "effective_date": nowdate()}]
        saved = save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), substitute)
        row = next(item for item in saved["rows"] if item["code"] == prefix + "W")
        row["title"] = "متصدی با نام تازه"
        row["reporting_changes"] = [{"employee": "employee:" + worker, "mode": "automatic",
                                      "effective_date": add_days(nowdate(), 3)}]
        saved = save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), substitute)
        row = next(item for item in saved["rows"] if item["code"] == prefix + "W")
        events = row["assignment_history"][0]["reporting_history"]
        self.assertEqual(events[-1]["status"], "planned")
        self.assertEqual(events[-2]["reason"], "پوشش موقت")
        row["reporting_changes"] = [{"employee": "employee:" + worker, "mode": "automatic",
                                      "effective_date": nowdate()}]
        saved = save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), supervisor)
        requester = _user(f"org-{prefix}@example.com", [])
        old_manager = _user(f"org-old-{prefix}@example.com", ["Employee"])
        new_manager = _user(f"org-new-{prefix}@example.com", ["Employee"])
        frappe.db.set_value("Employee", supervisor, "user_id", old_manager)
        frappe.db.set_value("Employee", substitute, "user_id", new_manager)
        frappe.db.set_value("Employee", worker, "user_id", requester)
        definition = frappe.get_doc({"doctype": "ASOUD Workflow Definition", "workflow_code": prefix,
                                    "workflow_title": prefix, "company": self.company,
                                    "module_key": "HR", "target_doctype": "Employee"}).insert()
        instance = frappe.get_doc({"doctype": "ASOUD Workflow Instance", "workflow_definition": definition.name,
                                   "subject": prefix, "started_by": requester}).insert()
        stage = frappe.get_doc({"doctype": "ASOUD Workflow Stage", "workflow_definition": definition.name,
                               "stage_key": prefix + "direct", "stage_title": "مدیر مستقیم",
                               "stage_type": "Approval", "sequence_no": 1}).insert()
        explicit = frappe.get_doc({"doctype": "ASOUD Workflow Stage", "workflow_definition": definition.name,
                                   "stage_key": prefix + "explicit", "stage_title": "ارجاع صریح",
                                   "stage_type": "Approval", "sequence_no": 2}).insert()
        snapshot = json.dumps({"stages": [
            {"name": stage.name, "stage_type": "Approval", "config_json": '{"assignment_type":"Direct Manager"}'},
            {"name": explicit.name, "stage_type": "Approval", "config_json": '{"assignment_type":"Employee"}'},
        ], "transitions": []})
        frappe.db.set_value(instance.doctype, instance.name, "graph_snapshot_json", snapshot)
        task = frappe.get_doc({"doctype": "ASOUD Workflow Task", "workflow_instance": instance.name,
                               "workflow_stage": stage.name, "task_title": "مدیر مستقیم", "assigned_to": old_manager}).insert()
        completed = frappe.get_doc({"doctype": "ASOUD Workflow Task", "workflow_instance": instance.name,
                                    "workflow_stage": stage.name, "task_title": "سابقه", "assigned_to": old_manager,
                                    "status": "Completed", "response_json": '{"answer":1}'}).insert()
        named = frappe.get_doc({"doctype": "ASOUD Workflow Task", "workflow_instance": instance.name,
                                "workflow_stage": explicit.name, "task_title": "ارجاع صریح", "assigned_to": old_manager}).insert()
        frappe.db.set_value("User", new_manager, "enabled", 0)
        worker_row = next(item for item in saved["rows"] if item["code"] == prefix + "W")
        worker_row["parent"] = prefix + "B"
        with self.assertRaises(frappe.ValidationError):
            save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), supervisor)
        self.assertEqual(frappe.db.get_value(instance.doctype, instance.name, "graph_snapshot_json"), snapshot)
        self.assertEqual(frappe.db.get_value(task.doctype, task.name, "assigned_to"), old_manager)
        frappe.db.set_value("User", new_manager, "enabled", 1)
        saved = save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), substitute)
        self.assertEqual(frappe.db.get_value(task.doctype, task.name, ["assigned_to", "status"]), (new_manager, "Open"))
        self.assertEqual(frappe.db.get_value(completed.doctype, completed.name, ["assigned_to", "status", "response_json"]),
                         (old_manager, "Completed", '{"answer":1}'))
        self.assertEqual(frappe.db.get_value(named.doctype, named.name, ["assigned_to", "status"]), (old_manager, "Open"))
        history = frappe.db.get_value("ASOUD Workflow Activity", {"workflow_task": task.name}, "change_json")
        self.assertEqual(json.loads(history)["source"], "direct_manager")
        self.assertEqual(frappe.db.get_value(instance.doctype, instance.name, "graph_snapshot_json"), snapshot)
        frappe.db.set_value(instance.doctype, instance.name, "status", "Completed")
        worker_row = next(item for item in saved["rows"] if item["code"] == prefix + "W")
        worker_row["parent"] = prefix + "A"
        saved = save(saved["rows"], saved["revision"])
        self.assertEqual(reporting(), supervisor)
        row = next(item for item in saved["rows"] if item["code"] == prefix + "A")
        row["reporting_changes"] = [{"employee": "employee:" + supervisor, "mode": "manual",
                                      "manager": worker, "reason": "آزمون حلقه", "effective_date": nowdate()}]
        with self.assertRaises(frappe.ValidationError):
            save(saved["rows"], saved["revision"])
        row.pop("reporting_changes")
        row["occupants"] = []
        save(saved["rows"], saved["revision"])
        self.assertFalse(reporting())

    def test_explicit_reset_keeps_native_people_units_and_version(self):
        current = organization.get_chart(self.company)["data"]
        name = organization.save_unit(self.company, dict(
            title="Reset test " + frappe.generate_hash(length=8), is_group=True))["data"]["name"]
        code = "RESET-" + frappe.generate_hash(length=8)
        employee = self.records["employee"]
        saved = organization.save_chart(dict(company=self.company, revision=current["revision"],
            rows=[*current["rows"], dict(code=code, title="Reset occupied root", capacity=1,
                department_id=name, occupants=["employee:" + employee]),
                dict(code=code + "-CHILD", title="Child", parent=code, capacity=1, occupants=[])]))["data"]
        # Ordinary deletion is still protected; only the explicit endpoint resets.
        with self.assertRaises(frappe.ValidationError):
            organization.save_chart(dict(company=self.company, revision=saved["revision"], rows=[]))
        with self.assertRaises(frappe.TimestampMismatchError):
            organization.reset_chart(self.company, saved["revision"] - 1)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            organization.reset_chart(self.company, saved["revision"])
        frappe.set_user("Administrator")
        hr_manager = _user("hr-manager-" + frappe.generate_hash(length=6) + "@example.com", ["HR Manager"])
        _employee(hr_manager, "Reset HR")
        frappe.set_user(hr_manager)
        self.assertEqual(organization.get_chart(self.company)["data"]["revision"], saved["revision"])
        with self.assertRaises(frappe.PermissionError):
            organization.reset_chart(self.company, saved["revision"])
        frappe.set_user("Administrator")
        chart = frappe.db.get_value("ASOUD Organization Chart", {"company": self.company}, "name")
        before = frappe.db.get_value("ASOUD Organization Chart", chart, "structure_json")
        # Exercise native Version creation, which Frappe disables in test mode.
        with patch.dict(frappe.flags, {"in_test": False}):
            result = organization.reset_chart(self.company, saved["revision"])["data"]
        self.assertTrue(result["reset"])
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["revision"], saved["revision"] + 1)
        self.assertEqual(organization.get_chart(self.company)["data"]["rows"], [])
        self.assertTrue(frappe.db.exists("Employee", employee))
        self.assertTrue(frappe.db.exists("Department", name))
        audit = frappe.get_all("ASOUD Security Audit", filters={"action": "organization.chart.reset", "target": chart}, fields=["details"], limit=1)
        self.assertTrue(audit)
        details = json.loads(audit[0].details)
        self.assertGreaterEqual(details["positions_removed"], 2)
        versions = frappe.get_all("Version", filters={"ref_doctype": "ASOUD Organization Chart",
            "docname": chart}, pluck="data")
        self.assertTrue(any(any(change[0] == "structure_json" and change[1] == before
            for change in json.loads(data).get("changed", [])) for data in versions))
        again = organization.reset_chart(self.company, result["revision"])["data"]
        self.assertEqual(again["revision"], result["revision"])
        self.assertIsNone(getattr(frappe.flags, "asoud_reset_chart", None))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from asoud_erp.services.organization_metadata import ensure_department_description

        ensure_department_description()

    def test_unit_description_roundtrip_and_omitted_update_preserves_text(self):
        from asoud_erp.services.organization_metadata import DESCRIPTION_FIELD

        self.assertTrue(frappe.get_meta("Department").has_field(DESCRIPTION_FIELD))
        name = organization.save_unit(self.company, dict(title="توضیحات آزمون " + frappe.generate_hash(length=8),
            description="شرح واقعی واحد", is_group=True))["data"]["name"]
        try:
            listed = next(row for row in organization.list_units(self.company)["data"]["units"] if row["name"] == name)
            self.assertEqual(listed["description"], "شرح واقعی واحد")
            organization.save_unit(self.company, dict(name=name, modified=str(listed["modified"]),
                title=listed["department_name"], parent=listed["parent_department"], is_group=True))
            self.assertEqual(frappe.db.get_value("Department", name, DESCRIPTION_FIELD), "شرح واقعی واحد")
            frappe.set_user(EMPLOYEE_USER)
            with self.assertRaises(frappe.PermissionError):
                organization.save_unit(self.company, dict(name=name, modified=str(listed["modified"]),
                    title=listed["department_name"], description="غیرمجاز"))
        finally:
            frappe.set_user("Administrator")
            doc = frappe.get_doc("Department", name)
            organization.delete_unit(self.company, name, str(doc.modified))

    def test_unit_description_clear_with_null_and_empty(self):
        from asoud_erp.services.organization_metadata import DESCRIPTION_FIELD

        name = organization.save_unit(self.company, dict(
            title="واحد آزمون پاک‌کردن " + frappe.generate_hash(length=8),
            description="شرح اولیه", is_group=True))["data"]["name"]
        try:
            self.assertEqual(frappe.db.get_value("Department", name, DESCRIPTION_FIELD), "شرح اولیه")
            # Clear with null
            doc = frappe.get_doc("Department", name)
            organization.save_unit(self.company, dict(
                name=name, modified=str(doc.modified),
                title=doc.department_name, description=None, is_group=True))
            self.assertEqual(frappe.db.get_value("Department", name, DESCRIPTION_FIELD) or "", "")

            # Set again and clear with empty string
            doc = frappe.get_doc("Department", name)
            organization.save_unit(self.company, dict(
                name=name, modified=str(doc.modified),
                title=doc.department_name, description="شرح مجدد", is_group=True))
            self.assertEqual(frappe.db.get_value("Department", name, DESCRIPTION_FIELD), "شرح مجدد")

            doc = frappe.get_doc("Department", name)
            organization.save_unit(self.company, dict(
                name=name, modified=str(doc.modified),
                title=doc.department_name, description="", is_group=True))
            self.assertEqual(frappe.db.get_value("Department", name, DESCRIPTION_FIELD) or "", "")
        finally:
            frappe.set_user("Administrator")
            doc = frappe.get_doc("Department", name)
            organization.delete_unit(self.company, name, str(doc.modified))

    def test_persian_labels_preserve_native_names_and_saved_chart_titles(self):
        existing = frappe.db.get_value("Department", {"company": self.company,
            "department_name": "Human Resources"}, "name")
        name = existing or organization.save_unit(self.company, dict(
            title="Human Resources", is_group=True))["data"]["name"]
        before = frappe.db.get_value("Department", name,
            ["department_name", "parent_department", "modified"], as_dict=True)
        current = organization.get_chart(self.company)["data"]
        code = "LABEL-" + frappe.generate_hash(length=10)
        saved = None
        try:
            listed = next(row for row in organization.list_units(self.company)["data"]["units"]
                          if row["name"] == name)
            self.assertEqual(listed["department_name"], "Human Resources")
            self.assertEqual(listed["display_name"], "منابع انسانی")
            saved = organization.save_chart(dict(company=self.company, revision=current["revision"],
                rows=[*current["rows"], dict(code=code, title="HR Manager", department_id=name,
                    capacity=1, occupants=[])]))["data"]
            row = next(row for row in saved["rows"] if row["code"] == code)
            self.assertEqual(row["title"], "HR Manager")
            self.assertEqual(row["display_title"], "مدیر منابع انسانی")
            self.assertEqual(row["department_display_name"], "منابع انسانی")
            stored = json.loads(frappe.db.get_value("ASOUD Organization Chart",
                {"company": self.company}, "structure_json"))
            raw = next(row for row in stored if row["code"] == code)
            self.assertNotIn("display_title", raw)
            self.assertEqual(raw["title"], "HR Manager")
            after = frappe.db.get_value("Department", name,
                ["department_name", "parent_department", "modified"], as_dict=True)
            self.assertEqual(before, after)
        finally:
            if saved:
                organization.save_chart(dict(company=self.company, revision=saved["revision"], rows=current["rows"]))
            if not existing:
                doc = frappe.get_doc("Department", name)
                organization.delete_unit(self.company, name, str(doc.modified))

    def test_position_delete_review_and_transactional_recheck(self):
        current = organization.get_chart(self.company)["data"]
        code = "REVIEW-" + frappe.generate_hash(length=10)
        saved = organization.save_chart(dict(company=self.company, revision=current["revision"],
            rows=[*current["rows"], dict(code=code, title="Review position", capacity=1, occupants=[])]))["data"]
        result = organization.preview_delete_position(self.company, code, saved["revision"])["data"]
        self.assertTrue(result["can_delete"])
        self.assertEqual(result["counts"], dict(occupants=0, subordinates=0, history=0))
        with self.assertRaises(frappe.TimestampMismatchError):
            organization.preview_delete_position(self.company, code, saved["revision"] - 1)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            organization.preview_delete_position(self.company, code, saved["revision"])
        frappe.set_user("Administrator")
        updated = organization.save_chart(dict(company=self.company, revision=saved["revision"],
            rows=[*saved["rows"], dict(code=code + "-CHILD", title="Child", parent=code,
                                      capacity=1, occupants=[])]))["data"]
        self.assertFalse(organization.preview_delete_position(self.company, code, updated["revision"])["data"]["can_delete"])
        with self.assertRaises(frappe.ValidationError):
            organization.save_chart(dict(company=self.company, revision=updated["revision"], rows=current["rows"]))
        # Explicitly remove the leaf first; deletion never cascades.
        clean = organization.save_chart(dict(company=self.company, revision=updated["revision"], rows=saved["rows"]))["data"]
        organization.save_chart(dict(company=self.company, revision=clean["revision"], rows=current["rows"]))

    def test_native_root_is_preserved_on_title_edit(self):
        name = organization.save_unit(self.company, dict(
            title="Root preservation " + frappe.generate_hash(length=8), is_group=True))["data"]["name"]
        doc = frappe.get_doc("Department", name)
        parent = doc.parent_department
        organization.save_unit(self.company, dict(name=name, modified=str(doc.modified),
            title=doc.department_name + " edited", parent=parent, is_group=True))
        self.assertEqual(frappe.db.get_value("Department", name, "parent_department"), parent)

    def test_delete_preview_is_read_only_and_reports_children(self):
        name = organization.save_unit(self.company, dict(
            title="Delete preview " + frappe.generate_hash(length=8), is_group=True))["data"]["name"]
        child = organization.save_unit(self.company, dict(
            title="Child " + frappe.generate_hash(length=8), parent=name, is_group=True))["data"]["name"]
        modified = str(frappe.db.get_value("Department", name, "modified"))
        preview = organization.preview_delete_unit(self.company, name, modified)["data"]
        self.assertFalse(preview["can_delete"])
        self.assertTrue(preview["blockers"])
        self.assertTrue(frappe.db.exists("Department", child))
        self.assertTrue(frappe.db.exists("Department", name))

    def test_assignment_history_preserves_explicit_native_manager(self):
        original_manager = frappe.db.get_value("Employee", self.records["employee"], "reports_to")
        current = organization.get_chart(self.company)["data"]
        code = "TEST-" + frappe.generate_hash(length=10)
        row = dict(code=code, title="Test position", capacity=2, occupants=[
            "employee:" + self.records["employee"], "employee:" + self.records["approver"]])
        saved = organization.save_chart(dict(company=self.company, revision=current["revision"],
            rows=[*current["rows"], row]))["data"]
        self.assertEqual(frappe.db.get_value("Employee", self.records["employee"], "reports_to"),
            original_manager)
        created = next(r for r in saved["rows"] if r["code"] == code)
        self.assertEqual(len(created["assignment_history"]), 2)
        rows = [dict(r, occupants=[]) if r["code"] == code else r for r in saved["rows"]]
        ended = organization.save_chart(dict(company=self.company, revision=saved["revision"], rows=rows))["data"]
        history = next(r for r in ended["rows"] if r["code"] == code)["assignment_history"]
        self.assertTrue(all(h["ended_at"] and h["ended_by"] == "Administrator" for h in history))
        self.assertEqual(frappe.db.get_value("Employee", self.records["employee"], "reports_to"),
            original_manager)
        with self.assertRaises(frappe.ValidationError):
            organization.save_chart(dict(company=self.company, revision=ended["revision"], rows=current["rows"]))

    def test_unit_reference_blocks_native_delete_and_rename(self):
        name = organization.save_unit(self.company, dict(
            title="Test unit " + frappe.generate_hash(length=10), is_group=True))["data"]["name"]
        current = organization.get_chart(self.company)["data"]
        organization.save_chart(dict(company=self.company, revision=current["revision"],
            rows=[*current["rows"], dict(code="TEST-"+frappe.generate_hash(length=8),
                title="Native-linked position", department_id=name, capacity=1, occupants=[])]))
        with self.assertRaises(frappe.ValidationError):
            frappe.delete_doc("Department", name)
        with self.assertRaises(frappe.ValidationError):
            frappe.rename_doc("Department", name, "Changed-"+frappe.generate_hash(length=8))

    def test_employee_role_cannot_manage_structure(self):
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            organization.save_unit(self.company, dict(title="Unauthorized", is_group=True))

    def test_import_failure_rolls_back_native_units(self):
        current = organization.get_chart(self.company)["data"]
        title = "Import rollback " + frappe.generate_hash(length=8)
        payload = dict(units=[dict(code="U", title=title)], rows=[
            dict(code="P-"+frappe.generate_hash(length=8), title="Position",
                department_id="U", capacity=1, occupants=[])])
        preview = organization.preview_import(self.company, payload)["data"]
        unit_name = preview["units"][0]["name"]
        # Simulate a server validation failure after Department insertion.
        from unittest.mock import patch
        with patch.object(organization, "save_chart", side_effect=frappe.ValidationError("rejected")):
            with self.assertRaises(frappe.ValidationError):
                organization.apply_import(self.company, json.dumps(payload), current["revision"])
        self.assertFalse(frappe.db.exists("Department", unit_name))

    def test_employee_cannot_occupy_two_positions(self):
        current = organization.get_chart(self.company)["data"]
        employee = "employee:" + self.records["employee"]
        rows = [dict(code="TEST-" + frappe.generate_hash(length=8), title=f"Position {index}",
            capacity=1, occupants=[employee]) for index in range(2)]
        with self.assertRaises(frappe.ValidationError):
            organization.save_chart(dict(company=self.company, revision=current["revision"],
                rows=[*current["rows"], *rows]))
        self.assertEqual(organization.get_chart(self.company)["data"]["revision"], current["revision"])

    def _delete_unit_if_present(self, name, titles):
        """Delete the unit by its real name; ERPNext may have renamed it after a title change."""
        units = organization.list_units(self.company)["data"]["units"]
        unit = next((u for u in units if u["name"] == name), None) or next(
            (u for u in units if u["department_name"] in titles), None)
        if unit:
            organization.delete_unit(self.company, unit["name"], str(unit["modified"]))

    def test_title_rename_refused_while_legacy_rows_depend_on_it(self):
        title = "Legacy title " + frappe.generate_hash(length=8)
        name = organization.save_unit(self.company, dict(title=title, is_group=True))["data"]["name"]
        base = organization.get_chart(self.company)["data"]
        legacy = dict(code="TEST-" + frappe.generate_hash(length=8), title="Legacy position",
            department=title, capacity=1, occupants=[])
        organization.save_chart(dict(company=self.company, revision=base["revision"], rows=[*base["rows"], legacy]))

        def cleanup():
            chart = organization.get_chart(self.company)["data"]
            organization.save_chart(dict(company=self.company, revision=chart["revision"], rows=base["rows"]))
            self._delete_unit_if_present(name, titles)

        self.addCleanup(cleanup)
        unit = next(u for u in organization.list_units(self.company)["data"]["units"] if u["name"] == name)
        titles = [title]
        with self.assertRaises(frappe.ValidationError):
            organization.save_unit(self.company, dict(name=name, modified=str(unit["modified"]),
                title="Renamed " + frappe.generate_hash(length=8), is_group=True))
        self.assertEqual(frappe.db.get_value("Department", name, "department_name"), title)

    def test_title_rename_allowed_for_id_linked_positions_and_shows_new_title(self):
        name = organization.save_unit(self.company, dict(
            title="Linked unit " + frappe.generate_hash(length=8), is_group=True))["data"]["name"]
        base = organization.get_chart(self.company)["data"]
        position = dict(code="TEST-" + frappe.generate_hash(length=8), title="Linked position",
            department_id=name, capacity=1, occupants=[])
        organization.save_chart(dict(company=self.company, revision=base["revision"], rows=[*base["rows"], position]))

        titles = []

        def cleanup():
            chart = organization.get_chart(self.company)["data"]
            organization.save_chart(dict(company=self.company, revision=chart["revision"], rows=base["rows"]))
            self._delete_unit_if_present(name, titles)

        self.addCleanup(cleanup)
        unit = next(u for u in organization.list_units(self.company)["data"]["units"] if u["name"] == name)
        new_title = "Renamed " + frappe.generate_hash(length=8)
        titles.append(new_title)
        organization.save_unit(self.company, dict(name=name, modified=str(unit["modified"]),
            title=new_title, is_group=True))
        chart = organization.get_chart(self.company)["data"]
        linked = next(r for r in chart["rows"] if r["code"] == position["code"])
        self.assertEqual(linked["department"], new_title)


    def test_confirmed_legacy_labels_keep_ids_and_reject_shared_titles(self):
        from asoud_erp.services.organization_designations import legacy_review

        setup_tenancy()
        title = 'Legacy ' + uuid4().hex[:8]
        designation = frappe.get_doc({'doctype': 'Designation', 'designation_name': title}).insert()
        employee = frappe.get_doc({'doctype': 'Employee', 'first_name': 'Legacy local', 'gender': 'Male',
            'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': self.company, 'designation': designation.name}).insert()
        changes = [{'name': designation.name, 'previous': title, 'title': 'کارشناس قدیمی'}]
        with self.assertRaises(frappe.ValidationError):
            organization.save_designation(self.company, changes=changes)
        foreign = frappe.get_doc({'doctype': 'Employee', 'first_name': 'Legacy foreign', 'gender': 'Male',
            'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': SECOND_COMPANY, 'designation': designation.name}).insert()
        self.assertFalse(next(r for r in legacy_review(self.company) if r['name'] == designation.name)['can_correct'])
        with self.assertRaises(frappe.PermissionError):
            organization.save_designation(self.company, changes=changes, confirmed=1)
        frappe.db.set_value('Employee', foreign.name, 'designation', None)
        organization.save_designation(self.company, changes=changes, confirmed=1)
        self.assertEqual(frappe.db.get_value('Employee', employee.name, 'designation'), designation.name)
        self.assertEqual(frappe.db.get_value('Designation', designation.name, 'designation_name'), 'کارشناس قدیمی')

    def test_shared_designation_replacement_preserves_foreign_office_and_source(self):
        setup_tenancy()
        for company in (self.company, SECOND_COMPANY):
            if not frappe.db.exists('ASOUD Company Setup', company):
                frappe.get_doc({'doctype': 'ASOUD Company Setup', 'company': company, 'office_type': 'Legal'}).insert()
        source = frappe.get_doc({'doctype': 'Designation',
            'designation_name': 'Shared Engineer ' + uuid4().hex[:8]}).insert()
        people = []
        for company in (self.company, SECOND_COMPANY):
            people.append(frappe.get_doc({'doctype': 'Employee', 'first_name': 'Designation scope',
                'company': company, 'gender': 'Male', 'date_of_birth': '1990-01-01',
                'date_of_joining': '2020-01-01', 'designation': source.name}).insert())
        title = 'کارشناس مشترک ' + str(uuid4().int)[:8]
        target = organization.save_designation(self.company, title)['data']['name']
        changes = [{'name': source.name, 'previous': source.designation_name, 'title': title, 'replace': True}]
        frappe.set_user(HR_MANAGER_USER)
        try:
            with self.assertRaises(frappe.PermissionError):
                organization.save_designation(SECOND_COMPANY, changes=changes, preview=1)
        finally:
            frappe.set_user('Administrator')
        preview = organization.save_designation(self.company, changes=changes, preview=1)['data']
        self.assertEqual(preview['changes'][0]['employees'], 1)
        self.assertEqual(frappe.db.get_value('Employee', people[0].name, 'designation'), source.name)
        with self.assertRaises(frappe.ValidationError):
            organization.save_designation(self.company, changes=changes, confirmed=1, expected_preview='stale')
        organization.save_designation(self.company, changes=changes, confirmed=1,
            expected_preview=preview['preview_token'])
        self.assertEqual(frappe.db.get_value('Employee', people[0].name, 'designation'), target)
        self.assertEqual(frappe.db.get_value('Employee', people[1].name, 'designation'), source.name)
        self.assertEqual(frappe.db.get_value('Designation', source.name, 'designation_name'), source.designation_name)
        self.assertEqual(frappe.db.count('Designation', {'designation_name': title}), 1)
