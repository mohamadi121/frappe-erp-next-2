import json

import frappe
from frappe import _
from frappe.model.document import Document


class ASOUDWorkflowStage(Document):
    def validate(self) -> None:
        # Backstop for design writes that bypass the guarded whitelisted functions
        # (raw /api/resource, frappe.client, Desk, import, bulk edit): a running
        # instance reads its graph from these rows, so editing them while an
        # instance is Running (or the definition is Active) must be refused (PA-015).
        from asoud_erp.services.workflow_condition_binding import assert_design_editable

        previous = self.get_doc_before_save()
        if not (self.flags.start_metadata_service and previous and self.stage_type == previous.stage_type == "Start"):
            assert_design_editable(self)
        if self.stage_type == "Start" and frappe.db.exists(
            "ASOUD Workflow Stage",
            {"workflow_definition": self.workflow_definition, "stage_type": "Start", "name": ["!=", self.name]},
        ):
            frappe.throw(_("A workflow can only have one start stage"))
        try:
            config = json.loads(self.config_json or "{}")
        except (TypeError, json.JSONDecodeError):
            frappe.throw(_("Stage configuration must be valid JSON"))
        if not isinstance(config, dict):
            frappe.throw(_("Stage configuration must be a JSON object"))
        if self.flags.start_metadata_service and previous:
            old_config = json.loads(previous.config_json or "{}")
            mutable = {"initiator_roles", "allow_manager_restart"}
            graph_fields = ("workflow_definition", "stage_key", "stage_type", "stage_subtype",
                            "stage_title", "sequence_no", "position_x", "position_y", "configuration_status")
            if ({key: value for key, value in old_config.items() if key not in mutable}
                    != {key: value for key, value in config.items() if key not in mutable}
                    or any(self.get(key) != previous.get(key) for key in graph_fields)):
                frappe.throw(_("Only Start metadata may change through this service"))
        from asoud_erp.services.secretariat_workflow_guard import guard_stage

        guard_stage(self, config, previous)
        if previous:
            old = json.loads(previous.config_json or '{}')
            is_v1 = (config.get('action_contract_version') == 1 or old.get('action_contract_version') == 1)
            if is_v1 and frappe.db.exists('ASOUD Workflow Task', {'workflow_stage': self.name}):
                config_or_type_changed = (old != config or previous.stage_type != self.stage_type)
                if config_or_type_changed and not self.flags.form_revision_rebind:
                    task_count = frappe.db.count('ASOUD Workflow Task', {'workflow_stage': self.name})
                    frappe.throw(f'این مرحله توسط {task_count} کار در گردش‌کار استفاده می‌شود؛ تغییر تنظیمات یا ساختار نیازمند بازطراحی روی یک کپی مستقل است.')
        if self.stage_type == 'User Task' and config.get('action_contract_version') is not None and (
                not previous or old != config or previous.configuration_status != self.configuration_status):
            from asoud_erp.services.workflow_user_action import validate_design
            from asoud_erp.services.workflow_user_action_policy import normalize_action

            try:
                if self.configuration_status == 'Complete':
                    validate_design(self.workflow_definition, config)
                else:
                    config.update(normalize_action(config))
            except ValueError as error:
                frappe.throw(str(error))
        self.config_json = json.dumps(config, ensure_ascii=False)

    def on_trash(self) -> None:
        from asoud_erp.services.secretariat_workflow_guard import forbid_run
        from asoud_erp.services.workflow_condition_binding import assert_design_editable

        assert_design_editable(self)
        forbid_run([self])
