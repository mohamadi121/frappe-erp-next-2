from frappe.model.document import Document


class ASOUDWorkflowInstance(Document):
    def validate(self):
        import frappe

        from asoud_erp.services.secretariat_workflow_guard import forbid_run
        from asoud_erp.services.workflow_secretariat_members import deny, marked_instance

        previous = self.get_doc_before_save()
        if self.workflow_definition and (not previous or previous.workflow_definition != self.workflow_definition):
            # Raw Desk/REST inserts must not bypass the guarded workflow start.
            frappe.db.get_value('ASOUD Workflow Definition', self.workflow_definition, 'name', for_update=True)
            stages = frappe.db.sql('select config_json from `tabASOUD Workflow Stage` '
                                   'where workflow_definition=%s for update', self.workflow_definition, as_dict=True)
            forbid_run(stages)
        if not self.flags.ignore_permissions and (marked_instance(self) or (previous and marked_instance(previous))):
            deny()

    def on_trash(self):
        from asoud_erp.services.workflow_secretariat_members import deny, marked_instance

        if not self.flags.ignore_permissions and marked_instance(self):
            deny()
