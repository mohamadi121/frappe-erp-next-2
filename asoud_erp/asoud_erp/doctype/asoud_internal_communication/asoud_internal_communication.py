from frappe.model.document import Document


class ASOUDInternalCommunication(Document):
    def has_permission(self, permtype="read", *args, **kwargs):
        from asoud_erp.services.communication_access import permission

        if self.communication_type != 'Directive' and permission(self, user=kwargs.get('user'), ptype=permtype) is False:
            return False
        return super().has_permission(permtype, *args, **kwargs)

    def validate(self):
        from asoud_erp.services.communication_access import guard_communication

        guard_communication(self)

    def on_trash(self):
        from asoud_erp.services.communication_access import guard_communication

        guard_communication(self, action='delete')

