from uuid import uuid4

import frappe

from asoud_erp.api.v1 import workflow, workflow_versions
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.services.workflow_start_settings import save as save_start


class TestWorkflowVersions(APITestCase):
    def test_publishing_a_sibling_keeps_the_original_graph_and_replays_draft_creation(self):
        created = workflow.create_workflow_draft("گردش نمونه", "Support", "ASOUD Workflow Request",
                                                company=self.company)["data"]
        original = created["name"]
        start = frappe.db.get_value("ASOUD Workflow Stage",
            {"workflow_definition": original, "stage_type": "Start"}, "name")
        end = frappe.get_doc({"doctype": "ASOUD Workflow Stage", "workflow_definition": original,
            "stage_key": uuid4().hex, "stage_type": "End", "stage_title": "پایان", "sequence_no": 1,
            "configuration_status": "Complete", "config_json": '{"outcome":"Completed"}'}).insert()
        save_start(original, {"trigger_type": "Manual", "initiator_roles": ["System Manager"]})
        workflow.connect_workflow_stages(original, start, end.name, "ادامه")
        workflow.set_workflow_status(original, "Active")
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Definition", original, "published_version"), 1)
        workflow.set_workflow_status(original, "Inactive")
        from asoud_erp.services.workflow_condition_binding import assert_editable

        with self.assertRaises(frappe.ValidationError):
            assert_editable(original)
        self.assertEqual(frappe.db.get_value("ASOUD Workflow Definition", original, "published_version"), 1)
        workflow.set_workflow_status(original, "Active")
        original_stage_names = frappe.get_all("ASOUD Workflow Stage", filters={"workflow_definition": original},
                                             pluck="name", order_by="name")
        args = (original, str(frappe.db.get_value("ASOUD Workflow Definition", original, "modified")), uuid4().hex)
        draft = workflow_versions.create_draft(*args)["data"]
        self.assertEqual(workflow_versions.create_draft(*args)["data"]["name"], draft["name"])
        self.assertEqual(draft["status"], "Inactive")
        published = workflow_versions.publish_version(draft["name"], draft["version_no"])["data"]
        self.assertEqual((published["status"], published["published_version"]), ("Active", 2))
        family = {row["name"]: row for row in workflow_versions.get_versions(original)["data"]["items"]}
        self.assertEqual((family[original]["status"], family[original]["published_version"]), ("Archived", 1))
        self.assertEqual(frappe.get_all("ASOUD Workflow Stage", filters={"workflow_definition": original},
                                       pluck="name", order_by="name"), original_stage_names)
