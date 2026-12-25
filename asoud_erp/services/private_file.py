import frappe
from frappe.core.doctype.file.file import File

from asoud_erp.services.communication_access import COMMUNICATION, file_access, guard_file
from asoud_erp.services.directive_access import file_permission as directive_file_permission
from asoud_erp.services.native_bank_reports import bank_report_file_denied
from asoud_erp.services.request_access import file_permission, guarded_file_denied, hr_file_denied


class ASOUDPrivateFile(File):
    """Keep standard storage; apply request authorization to the download route."""

    def has_permission(self, permtype="read", *, debug=False, user=None):
        if permtype in ("read", "select") and not self.flags.ignore_permissions:
            if (file_access(self, user, permtype) is False
                    or directive_file_permission(self, user, permtype) is False
                    or hr_file_denied(self, user) or bank_report_file_denied(self, user)):
                return False
        return super().has_permission(permtype, debug=debug, user=user)

    def before_insert(self):
        # Frappe's File.before_insert can write the blob before validate runs.
        guard_file(self, 'before_insert')
        return super().before_insert()

    def is_downloadable(self):
        if guarded_file_denied(self) or hr_file_denied(self) or bank_report_file_denied(self):
            return False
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
        if permission is False:
            return False
        request = getattr(frappe.local, "request", None)
        form = getattr(frappe.local, "form_dict", None)
        # Frappe binds fid and file_url together before calling this method.
        # Only a positively authorized correspondence record may use that binding;
        # a generic File alias must never stand in for the protected attachment.
        if (permission is True and self.is_private and self.attached_to_doctype == COMMUNICATION
                and request is not None and request.path == self.file_url
                and form and form.get("fid") == self.name):
            return True
        # A private path may represent several File records. A more permissive
        # alias may not grant access to the protected attachment's bytes.
        if self.file_url and self.is_private:
            linked = frappe.get_all('File', filters={'file_url': self.file_url,
                'attached_to_doctype': ['in', [COMMUNICATION, "ASOUD Workflow Task"]], 'name': ['!=', self.name]},
                pluck='name', limit_page_length=0)
            for name in linked:
                row = frappe.get_doc("File", name)
                if (file_access(row) is False
                        or directive_file_permission(row, permission_type="read") is False):
                    return False
        if permission is not None:
            return permission
        try:
            return super().is_downloadable()
        except frappe.PermissionError:
            # Linked personnel controllers raise to prevent native share fallback.
            # The download predicate must still answer a boolean denial.
            return False
