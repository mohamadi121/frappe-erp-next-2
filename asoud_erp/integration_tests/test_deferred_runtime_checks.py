"""Real processes and connections: HTTP reads of a submitted form, two starts at once,
a revoked service user and a worker killed in the middle of an action.

These tests commit their data because other processes must see it, so each one removes
what it created.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest.mock
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import frappe
import requests
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from asoud_erp.api.v1 import forms, workflow, workflow_runtime
from asoud_erp.integration_tests import test_automatic_action_audit as audit
from asoud_erp.integration_tests.fixtures import ACCOUNTANT_USER, EMPLOYEE_USER, APITestCase, _user
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.services import automatic_action_runtime as runtime
from asoud_erp.services.automatic_action_metadata import validate_config

SECRET = "مقدار-محرمانه-فرم"

SLOW_WORKER = """
import os, pathlib, sys, time
import frappe
site, sites_path, receipt, marker, user, company = sys.argv[1:]
os.chdir(sites_path)
frappe.init(site=site, sites_path='.')
frappe.connect()
frappe.conf.asoud_workflow_service_user = user
frappe.conf.asoud_workflow_service_companies = [company]
from asoud_erp.services import automatic_action_runtime as runtime
real = runtime.perform

def slow(*args):
    result = real(*args)
    pathlib.Path(marker).write_text(result['name'])
    time.sleep(300)

runtime.perform = slow
frappe.set_user('Administrator')
runtime.run(receipt)
"""


def _purge(definition):
    instances = frappe.get_all("ASOUD Workflow Instance", filters={"workflow_definition": definition}, pluck="name")
    for name in instances:
        for doctype in ("ASOUD Workflow Activity", "ASOUD Workflow Task", "ASOUD Action Execution"):
            frappe.db.delete(doctype, {"workflow_instance": name})
        reference = frappe.db.get_value("ASOUD Workflow Instance", name, ["reference_doctype", "reference_name"])
        if reference and reference[1]:
            frappe.db.delete(reference[0], {"name": reference[1]})
        frappe.db.delete("ASOUD Workflow Instance", {"name": name})
    for doctype in ("ASOUD Workflow Transition", "ASOUD Workflow Stage"):
        frappe.db.delete(doctype, {"workflow_definition": definition})
    frappe.db.delete("ASOUD Workflow Definition", {"name": definition})
    frappe.db.commit()


def _actor(label, roles, company=None):
    user = _user(f"deferred-{label}-{uuid4().hex[:8]}@example.com", roles)
    if company:
        frappe.permissions.add_user_permission("Company", company, user, ignore_permissions=True)
    doc = frappe.get_doc("User", user)
    doc.api_key, secret = uuid4().hex[:15], uuid4().hex
    doc.api_secret = secret
    doc.save(ignore_permissions=True)
    return user, {"Authorization": f"token {doc.api_key}:{secret}"}


class TestSubmittedFormOverHttp(APITestCase):
    def test_only_the_owner_sees_the_confidential_value(self):
        definition, stages = make_definition(self.company, approvals=0, fields=[])
        self.addCleanup(_purge, definition)
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Inactive")
        workflow.save_start_settings(definition, "Document Event", [], "Referenced Document")
        stage = next(row for row in stages.values() if row.stage_type == "User Task")
        from asoud_erp.integration_tests.legacy_access_fixture import save_legacy_form

        saved = save_legacy_form(self.company, {"kind": "Request", "title": "فرم آزمون HTTP", "sections": [
            {"id": "main", "title": "اطلاعات", "fields": [
                {"key": "note", "label": "توضیح", "type": "Text"},
                {"key": "secret", "label": "خصوصی", "type": "Text", "sensitive": True}]}]},
            client_id=uuid4().hex)["data"]
        forms.transition(saved["name"], "publish", saved["draft_version"])
        source = forms.get_form(saved["name"])["data"]
        workflow.save_stage_settings(definition, stage.name, {"title": "بررسی", "activity_type": "Review",
            "assignment_type": "Initiator",
            "submission_source": {"form": source["name"], "revision": source["revision"]}})
        frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active")

        owner, owner_key = _actor("owner", ["Employee"], self.company)
        readers = {
            "system-manager": _actor("sm", ["System Manager"], self.company),
            "system-manager-other-office": _actor("sm-outside", ["System Manager"]),
            "accounts-manager": _actor("accounts", ["Accounts Manager"], self.company),
            "employee": _actor("employee", ["Employee"], self.company),
        }
        frappe.set_user(owner)
        entry = forms.submit_form(source["name"], source["revision"], "درخواست آزمایشی",
                                  {"note": "عادی", "secret": SECRET}, uuid4().hex)["data"]["name"]
        frappe.set_user("Administrator")
        frappe.db.commit()

        base = self._serve()
        api = f"{base}/api/method/asoud_erp.api.v1.forms.get_entry"
        raw = f"{base}/api/resource/ASOUD Form Entry/{quote(entry)}"
        listing = f"{base}/api/resource/ASOUD Form Entry"
        params = {"fields": json.dumps(["name", "values_json"]), "filters": json.dumps([["name", "=", entry]])}

        def read(url, key, **kwargs):
            response = requests.get(url, headers=key, timeout=60, **kwargs)
            return response.status_code, json.dumps(response.json(), ensure_ascii=False)

        status, body = read(api, owner_key, params={"name": entry})
        self.assertEqual(status, 200, body)
        self.assertIn(SECRET, body)

        status, body = read(api, readers["system-manager"][1], params={"name": entry})
        self.assertEqual(status, 200, body)
        self.assertIn("عادی", body)
        self.assertNotIn(SECRET, body)

        for label, (_, key) in readers.items():
            with self.subTest(label):
                if label != "system-manager":
                    status, body = read(api, key, params={"name": entry})
                    self.assertEqual(status, 403, body)
                    self.assertNotIn(SECRET, body)
                status, body = read(raw, key)
                self.assertEqual(status, 403, body)
                self.assertNotIn(SECRET, body)
                status, body = read(listing, key, params=params)
                self.assertNotIn(SECRET, body)
                self.assertNotIn(entry, body if status == 200 else "")

    def _serve(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        log = tempfile.TemporaryFile()
        server = subprocess.Popen(
            [sys.executable, "-m", "frappe.utils.bench_helper", "frappe", "--site", frappe.local.site,
             "serve", "--port", str(port), "--noreload"],
            cwd=os.path.abspath(frappe.local.sites_path), stdout=log, stderr=log)
        self.addCleanup(server.wait, 30)
        self.addCleanup(server.terminate)
        base = f"http://127.0.0.1:{port}"
        for _ in range(90):
            try:
                requests.get(f"{base}/api/method/ping", timeout=5).raise_for_status()
                return base
            except requests.RequestException:
                time.sleep(1)
        log.seek(0)
        self.fail(log.read()[-2000:].decode(errors="replace"))


def _start_in_own_connection(site, sites_path, definition, request_id, barrier, out):
    frappe.init(site=site, sites_path=sites_path)
    frappe.connect()
    try:
        frappe.set_user(EMPLOYEE_USER)
        # Both sessions read before either locks, as two HTTP requests would.
        frappe.db.get_value("ASOUD Workflow Definition", definition, "status")
        barrier.wait(timeout=60)
        try:
            result = workflow_runtime.start_workflow_instance(
                definition, "شروع هم‌زمان", reason="آزمون", request_id=request_id)["data"]
            frappe.db.commit()
            out.append(("ok", result["name"]))
        except Exception as error:  # the outcome is asserted by the test
            frappe.db.rollback()
            out.append(("error", f"{type(error).__name__}: {error}"))
    finally:
        frappe.destroy()


class TestTwoStartsAtOnce(APITestCase):
    def test_the_same_start_sent_twice_at_once_creates_one_run(self):
        definition, _ = make_definition(self.company, approvals=0, fields=[])
        self.addCleanup(_purge, definition)
        workflow.save_start_settings(definition, "Manual", ["Employee"], "General Subject",
                                     settings={"trigger_type": "Manual", "initiator_roles": ["Employee"]})
        frappe.db.commit()
        barrier, out, request_id = threading.Barrier(2), [], uuid4().hex
        args = (frappe.local.site, frappe.local.sites_path, definition, request_id, barrier, out)
        threads = [threading.Thread(target=_start_in_own_connection, args=args) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        frappe.db.rollback()
        runs = frappe.get_all("ASOUD Workflow Instance", filters={"workflow_definition": definition}, pluck="name")
        self.assertEqual(len(runs), 1, out)
        self.assertEqual(out, [("ok", runs[0])] * 2)


class TestAutomaticActionWorker(APITestCase):
    def _scheduled(self):
        """A queued Create Document action with a success route to End."""
        definition, stage, instance, _, stages = audit.TestAutomaticActionAudit.execution(self)
        self.addCleanup(_purge, definition)
        config = validate_config(definition, stage, {"schema_version": 2, "action_type": "Create Document",
            "operation": {"doctype": "Material Request", "initial_state": "Draft", "link_original": True,
                "mapping": {"transaction_date": {"source": "system", "value": "today"},
                            "schedule_date": {"source": "constant", "value": add_days(nowdate(), 3)},
                            "items": {"source": "current", "value": "items"}}},
            "execution": {"extra_attempts": 1, "retry_seconds": 60, "timeout_seconds": 120}})
        end = next(row for row in stages.values() if row.stage_type == "End")
        frappe.get_doc({"doctype": "ASOUD Workflow Transition", "workflow_definition": definition,
                        "from_stage": stage, "to_stage": end.name,
                        "condition_json": json.dumps({"action": "Success"})}).insert(ignore_permissions=True)
        instance.reload()
        instance.current_stage, instance.graph_snapshot_json = stage, None
        instance.save(ignore_permissions=True)
        runtime.schedule(instance, frappe._dict(name=stage), config)
        receipt = frappe.db.get_value(runtime.RECEIPT, {"workflow_instance": instance.name}, "name")
        frappe.db.commit()
        return instance.name, receipt

    def service(self):
        audit.TestAutomaticActionAudit.service(self)

    def test_a_service_user_without_permission_fails_the_run_and_creates_nothing(self):
        instance, receipt = self._scheduled()
        role = "Deferred read only " + uuid4().hex[:8]
        frappe.get_doc({"doctype": "Role", "role_name": role}).insert()
        for doctype in ("Company", "ASOUD Workflow Request"):
            frappe.permissions.add_permission(doctype, role, 0)
            frappe.permissions.update_permission_property(doctype, role, 0, "read", 1)
        frappe.conf.asoud_workflow_service_user = _user(f"deferred-ro-{uuid4().hex[:8]}@example.com", [role])
        frappe.db.commit()
        before = frappe.db.count("Material Request")

        runtime.run(receipt)
        frappe.db.commit()

        status, code = frappe.db.get_value(runtime.RECEIPT, receipt, ["status", "error_code"])
        self.assertEqual((status, code), ("Failed", "PermissionError"))
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", instance, "status"), "Failed")
        self.assertEqual(frappe.db.count("Material Request"), before)
        self.assertEqual(frappe.session.user, "Administrator")

    def test_a_killed_worker_leaves_no_half_work_and_the_retry_completes_once(self):
        instance, receipt = self._scheduled()
        before = frappe.db.count("Material Request")
        marker = Path(tempfile.mkdtemp()) / "written"
        worker = subprocess.Popen([sys.executable, "-c", SLOW_WORKER, frappe.local.site,
                                   os.path.abspath(frappe.local.sites_path), receipt, str(marker),
                                   ACCOUNTANT_USER, self.company])
        self.addCleanup(worker.kill)
        for _ in range(120):
            if marker.exists() or worker.poll() is not None:
                break
            time.sleep(1)
        self.assertTrue(marker.exists(), "the worker never wrote the document")
        worker.kill()
        worker.wait(30)
        frappe.db.rollback()
        self.assertFalse(frappe.db.exists("Material Request", marker.read_text()))
        self.assertEqual(frappe.db.get_value(runtime.RECEIPT, receipt, "status"), "Running")

        frappe.db.set_value(runtime.RECEIPT, receipt, "started_on", add_to_date(now_datetime(), seconds=-600))
        frappe.db.commit()
        with unittest.mock.patch.object(frappe, "enqueue"):
            runtime.dispatch()
        frappe.db.commit()
        status, code = frappe.db.get_value(runtime.RECEIPT, receipt, ["status", "error_code"])
        self.assertEqual((status, code), ("Retry Pending", "WorkerInterrupted"))

        frappe.db.set_value(runtime.RECEIPT, receipt, "next_attempt", add_to_date(now_datetime(), seconds=-1))
        frappe.db.commit()
        runtime.run(receipt)
        runtime.run(receipt)
        frappe.db.commit()

        self.assertEqual(frappe.db.get_value(runtime.RECEIPT, receipt, ["status", "attempts"]), ("Succeeded", 2))
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Instance", instance, "status"), "Completed")
        self.assertEqual(frappe.db.count("Material Request"), before + 1)
