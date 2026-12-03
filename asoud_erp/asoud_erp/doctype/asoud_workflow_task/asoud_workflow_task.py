from frappe.model.document import Document


class ASOUDWorkflowTask(Document):
    def validate(self):
        from asoud_erp.services.workflow_secretariat_members import block_direct_task

        block_direct_task(self)

    def on_trash(self):
        self.validate()
