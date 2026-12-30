"""Issuer-only, audited changes to an already issued directive."""

import frappe
from frappe.utils import getdate, now_datetime, nowdate

from asoud_erp.services.directive_paging import matching_revision


def reason_text(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 4000:
        frappe.throw('دلیل غیرخالی حداکثر ۴۰۰۰ نویسه الزامی است.')
    return reason.strip()


def change(company, directive, version, reason, request_key, *, due_date=None, cancel=False):
    from asoud_erp.api.v1 import directives as api

    reason = reason_text(reason)
    action = 'cancel' if cancel else 'extend'
    if not cancel:
        if not isinstance(due_date, str) or len(due_date) != 10:
            frappe.throw('تاریخ مهلت جدید معتبر نیست.')
        try:
            new_due = getdate(due_date)
        except (ValueError, TypeError):
            frappe.throw('تاریخ مهلت جدید معتبر نیست.')

    def run():
        doc = api._get(directive, company, True)
        if doc.sender != frappe.session.user or doc.status != 'Sent' or action not in api._actions(doc):
            frappe.throw('این اقدام فقط برای مدیر مجاز دستور باز است.', frappe.PermissionError)
        if not matching_revision(version, doc.directive_version):
            frappe.throw('دستور تغییر کرده است؛ اطلاعات تازه را دریافت کنید.')
        instance = frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance, for_update=True)
        if instance.status != 'Running':
            frappe.throw('گردش کار دستور دیگر باز نیست.')
        task_ids = frappe.get_all('ASOUD Workflow Task', filters={
            'workflow_instance': doc.workflow_instance, 'status': 'Open'}, pluck='name', order_by='name')
        if cancel:
            # Preserve completed reports and every historical decision. No open
            # task, reminder or escalation may survive cancellation.
            for task_id in task_ids:
                task = frappe.get_doc('ASOUD Workflow Task', task_id, for_update=True)
                task.status, task.action, task.comment = 'Cancelled', 'Cancel', reason
                task.completed_on, task.reminder_on = now_datetime(), None
                task.save(ignore_permissions=True)
            doc.status, doc.closed_on = 'Cancelled', now_datetime()
            instance.status, instance.completed_on = 'Cancelled', now_datetime()
            instance.save(ignore_permissions=True)
            audit = reason
            title = 'دستور لغو شد'
        else:
            if not doc.due_date or new_due <= getdate(doc.due_date) or new_due < getdate(nowdate()):
                frappe.throw('مهلت جدید باید بعد از مهلت فعلی و غیرگذشته باشد.')
            old_due = doc.due_date
            doc.due_date = new_due
            for task_id in task_ids:
                task = frappe.get_doc('ASOUD Workflow Task', task_id, for_update=True)
                if task.directive_kind == 'Report':
                    task.due_on = f'{new_due} 23:59:59'
                    task.escalated_on = None
                    task.save(ignore_permissions=True)
            audit = f'{old_due} → {new_due}: {reason}'
            title = 'مهلت دستور تمدید شد'
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        api._audit(doc, title, audit)
        for row in api._active(doc):
            api._notify(doc, row.user, title)
        return {'id': doc.name}, doc

    return api._mutation(action, dict(company=company, directive=directive, version=version,
        reason=reason, due_date=due_date), request_key, run)
