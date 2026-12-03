import frappe
from frappe.core.doctype.file.file import File

from asoud_erp.services.directive_access import COMMUNICATION
from asoud_erp.services.directive_access import file_permission as directive_file_permission
from asoud_erp.services.request_access import file_permission


class ASOUDPrivateFile(File):
    """Keep standard storage; apply request authorization to the download route."""

    def has_permission(self, permtype="read", *, debug=False, user=None):
        if permtype in ("read", "select") and not self.flags.ignore_permissions:
            permission = directive_file_permission(self, user, permtype)
            if permission is False:
                # Frappe's native File share must not widen a directive's ACL.
                return False
        return super().has_permission(permtype, debug=debug, user=user)

    def is_downloadable(self):
        if self.is_private and self.file_url:
            rows = frappe.get_all("File", filters={
                "file_url": self.file_url,
                "name": ["!=", self.name],
                "attached_to_doctype": ["in", [COMMUNICATION, "ASOUD Workflow Task"]],
            }, fields=["name", "owner", "is_private", "attached_to_doctype",
                       "attached_to_name", "attached_to_field"], limit_page_length=0)
            # Frappe resolves a storage URL through every alias. The same bytes
            # must remain protected even when a different File row is selected.
            for row in rows:
                row.doctype = "File"
                if directive_file_permission(row, permission_type="read") is False:
                    return False
        permission = file_permission(self, permission_type="read")
        return super().is_downloadable() if permission is None else permission
