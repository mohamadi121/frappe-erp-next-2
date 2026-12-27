from frappe.model.document import Document


class ASOUDAccountState(Document):
    def validate(self):
        from asoud_erp.services.system_admin import guard_designation_state

        guard_designation_state(self)

    def on_trash(self):
        from asoud_erp.services.system_admin import guard_designation_state

        guard_designation_state(self, 'on_trash')
