"""Use the existing File policy for private correspondence metadata in Desk."""

import frappe
from frappe.desk.form import load

from asoud_erp.services.directive_access import COMMUNICATION
from asoud_erp.services.directive_access import file_permission as directive_file_permission
from asoud_erp.services.request_access import file_permission


def _filter_attachments():
    info = frappe.response.get("docinfo")
    if not info or info.get("doctype") not in {COMMUNICATION, "ASOUD Workflow Task"}:
        return
    policy = file_permission if info["doctype"] == COMMUNICATION else directive_file_permission
    visible = []
    for row in info.get("attachments", []):
        if not row.get("is_private"):
            visible.append(row)  # Legacy public files require a separate policy decision.
            continue
        try:
            file = frappe.get_doc("File", row["name"])
        except frappe.DoesNotExistError:
            frappe.clear_last_message()
            continue
        if (file.attached_to_doctype == info["doctype"] and file.attached_to_name == info["name"]
                and policy(file, permission_type="read") is not False):
            visible.append(row)
    info["attachments"] = visible


@frappe.whitelist()
def getdoc(doctype, name):
    result = load.getdoc(doctype, name)
    _filter_attachments()
    return result


@frappe.whitelist()
def get_docinfo(doc=None, doctype=None, name=None):
    result = load.get_docinfo(doc=doc, doctype=doctype, name=name)
    _filter_attachments()
    return result
