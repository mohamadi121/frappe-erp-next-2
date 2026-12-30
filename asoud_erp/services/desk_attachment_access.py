"""Desk exposes private attachment metadata only to readers of the File."""

from html import unescape
from urllib.parse import unquote

import frappe
from frappe.desk.form import load

from asoud_erp.services.native_bank_access import redact_versions
from asoud_erp.services.request_access import guarded_file_denied


def _filter_attachments():
    info = frappe.response.get("docinfo")
    if not info:
        return
    redact_versions(info)
    from asoud_erp.services.directive_history_access import redact_docinfo

    redact_docinfo(info)
    visible = []
    hidden = set()
    for row in info.get("attachments", []):
        if not row.get("is_private"):
            visible.append(row)  # Legacy public files require a separate policy decision.
            continue
        file_id = row.get('name')
        allowed = False
        try:
            if file_id:
                file = frappe.get_doc('File', file_id)
                allowed = (file.is_private and file.attached_to_doctype == info.get('doctype')
                           and file.attached_to_name == info.get('name') and not guarded_file_denied(file)
                           and file.has_permission('read'))
        except (frappe.DoesNotExistError, frappe.PermissionError):
            frappe.clear_last_message()
        if not allowed:
            hidden.update(str(row.get(field)) for field in ('name', 'file_url', 'file_name') if row.get(field))
            continue
        visible.append(row)
    info["attachments"] = visible
    # Native Attachment timeline comments can carry the same href and label as
    # the attachment row. No removed/unresolved private URL should leak here.
    allowed_private = {row['file_url'] for row in visible if row.get('is_private') and row.get('file_url')}
    for key in ('attachment_logs', 'comments'):
        if key not in info:
            continue
        def safe(log):
            if key == 'comments' and log.get('comment_type') not in ('Attachment', 'Attachment Removed'):
                return True
            content = unquote(unescape(log.get('content') or ''))
            if any(value in content for value in hidden):
                return False
            if '/private/files/' in content or 'fa-lock' in content:
                return any(f'href="{unquote(url)}"' in content for url in allowed_private)
            return True
        info[key] = [log for log in info[key] if safe(log)]


@frappe.whitelist()
def getdoc(doctype, name):
    # Native getdoc replaces the response object if the docs buffer is absent.
    if frappe.response.get('docs') is None:
        frappe.response['docs'] = []
    result = load.getdoc(doctype, name)
    from asoud_erp.services.security_audit import sensitive_document_read

    for document in frappe.response.get('docs', []):
        sensitive_document_read(document)
    _filter_attachments()
    return result


@frappe.whitelist()
def get_docinfo(doc=None, doctype=None, name=None):
    if doc is not None:
        # Native get_docinfo trusts an already loaded document; never accept
        # that trust boundary from an HTTP caller supplying document contents.
        if not hasattr(doc, 'doctype') or not getattr(doc, 'name', None):
            frappe.throw('سند پیوست معتبر نیست.', frappe.PermissionError)
        doctype, name = doc.doctype, doc.name
        doc = frappe.get_doc(doctype, name)
        doc.check_permission('read')
    result = load.get_docinfo(doc=doc, doctype=doctype, name=name)
    _filter_attachments()
    return result
