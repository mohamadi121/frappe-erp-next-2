from frappe.model.document import Document


class ASOUDCommunicationRecipient(Document):
    def has_permission(self, permtype="read", *args, **kwargs):
        if permtype in ('read', 'select') and not self.flags.ignore_permissions:
            from asoud_erp.services.directive_access import recipient_permission

            recipient_permission(self, user=kwargs.get('user'), ptype=permtype)
        return super().has_permission(permtype, *args, **kwargs)

