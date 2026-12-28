"""Read receipts and terminal actions over the existing directive adapter."""

import frappe
from frappe.utils import now_datetime

from asoud_erp.services.directive_paging import matching_revision


def mark_read(company, directive, request_key):
    from asoud_erp.api.v1 import directives as api

    def run():
        doc = api._get(directive, company, True)
        recipient = next((r for r in doc.recipients if r.user == frappe.session.user), None)
        if not recipient or doc.status == 'Draft' or doc.get('directive_discarded'):
            frappe.throw('ثبت مشاهده برای این دستور مجاز نیست.', frappe.PermissionError)
        if not recipient.read_at:
            recipient.read_at = now_datetime()
            doc.save(ignore_permissions=True)
            api._audit(doc, 'مشاهده دستور')
        return {'id': doc.name}, doc

    return api._mutation('mark_read', {'company': company, 'directive': directive}, request_key, run)


def terminal(company, directive, version, request_key, *, discard=False):
    from asoud_erp.api.v1 import directives as api

    action = 'discard_draft' if discard else 'archive'

    def run():
        doc = api._get(directive, company, True)
        if doc.sender != frappe.session.user or action not in api._actions(doc):
            frappe.throw('این اقدام فقط برای صادرکننده مجاز است.', frappe.PermissionError)
        if not matching_revision(version, doc.directive_version):
            frappe.throw('دستور تغییر کرده است؛ اطلاعات تازه را دریافت کنید.')
        if discard:
            if doc.status != 'Draft' or doc.workflow_instance or doc.issued_on:
                frappe.throw('فقط پیش‌نویس ابلاغ‌نشده قابل حذف است.')
            doc.directive_discarded = 1
            doc.flags.ignore_mandatory = True  # An intentionally incomplete draft stays incomplete.
        elif doc.status != 'Closed' or frappe.db.exists('ASOUD Workflow Task', {
                'workflow_instance': doc.workflow_instance or '', 'status': 'Open'}):
            frappe.throw('بایگانی پس از اختتام و بسته‌شدن تمام اقدامات مجاز است.')
        doc.status = 'Archived'
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        api._audit(doc, 'کنارگذاری پیش‌نویس با حفظ سوابق' if discard else 'بایگانی دستور')
        return {'id': doc.name}, doc

    return api._mutation(action, {'company': company, 'directive': directive, 'version': version}, request_key, run)
