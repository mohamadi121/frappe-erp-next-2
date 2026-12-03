from frappe.model.document import Document


class ASOUDWorkflowActivity(Document):
    def validate(self):
        from asoud_erp.services.secretariat_workflow_guard import guard_recovery_activity

        guard_recovery_activity(self)

    def on_trash(self):
        from asoud_erp.services.secretariat_workflow_guard import guard_recovery_activity

        guard_recovery_activity(self, deleting=True)
