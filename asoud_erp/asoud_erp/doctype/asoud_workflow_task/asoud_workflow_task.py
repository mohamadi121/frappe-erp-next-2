from frappe.model.document import Document


class ASOUDWorkflowTask(Document):
    def validate(self):
        from asoud_erp.services.workflow_secretariat_members import block_direct_task

        block_direct_task(self)
        previous = self.get_doc_before_save()
        if previous and any(self.get(field) != previous.get(field)
                            for field in ("assigned_to", "reminder_on", "due_on")):
            self.reminder_attempts = 0
            self.reminder_retry_after = None

    def on_trash(self):
        self.validate()
