"""Explicit administrator recovery of a blocked directive's responsible manager.

The immutable workflow instance.started_by remains the original issuer. Only
the current manager (communication.sender) changes. No report is auto-approved.
"""

import frappe

from asoud_erp.services.directive_access import (
    COMMUNICATION,
    can_read,
    has_execution_grant,
    selected_file_office,
)
from asoud_erp.services.directive_action_grants import task_kinds
from asoud_erp.services.directive_management import reason_text
from asoud_erp.services.directive_paging import matching_revision
from asoud_erp.services.system_admin import is_system_admin


def authority(company):
    from asoud_erp.services.request_access import company_access

    actor = frappe.session.user
    return (is_system_admin(actor) and not getattr(frappe.local, 'asoud_personnel_representation', None)
            and company_access(company, actor) and selected_file_office(company, actor)
            and has_execution_grant(actor, company))


def _require(company):
    if not authority(company):
        frappe.throw('تعیین جانشین فقط برای مدیر سیستم مجاز دفتر جاری است.', frappe.PermissionError)


def _orphan(doc):
    return not (can_read(doc, doc.sender) and has_execution_grant(doc.sender, doc.company)
                and {'Review', 'Close'}.issubset(task_kinds(doc.sender, doc.company)))


def _document(company, directive, *, lock=False):
    _require(company)
    doc = frappe.get_doc(COMMUNICATION, directive, for_update=lock)
    if (doc.company != company or doc.communication_type != 'Directive' or doc.status != 'Sent'
            or not doc.workflow_instance or not (_orphan(doc) or missing_tasks(doc))):
        frappe.throw('این دستور برای تعیین جانشین در دسترس نیست.', frappe.PermissionError)
    return doc


def missing_tasks(doc, tasks=None):
    from asoud_erp.api.v1 import directives as api

    tasks = api._tasks(doc) if tasks is None else tasks
    reviewed = {row.directive_subject_task for row in tasks if row.directive_kind == 'Review'}
    needed = [('Review', row.name) for row in tasks if row.directive_kind == 'Report'
              and row.action == 'Report' and row.name not in reviewed]
    active = api._active(doc)
    if active and all(row.directive_state == 'Approved' for row in active) and not any(
            row.directive_kind == 'Close' and row.status == 'Open' for row in tasks):
        needed.append(('Close', None))
    return needed


def restore_tasks(doc):
    from asoud_erp.api.v1 import directives as api

    for kind, subject in missing_tasks(doc):
        api._new_task(doc, doc.sender, kind, subject)


def list_page(company, start=0):
    from asoud_erp.services.directive_paging import next_cursor

    if not authority(company):
        return {'available': False, 'items': [], 'next_cursor': None}
    try:
        offset = max(0, int(start))
    except (TypeError, ValueError):
        frappe.throw('نشانگر صفحه معتبر نیست.')
    # A bounded raw page can be empty after filtering and still have a next cursor.
    rows = frappe.get_all(COMMUNICATION, filters={'company': company, 'communication_type': 'Directive',
        'status': 'Sent'}, fields=['name', 'sender', 'directive_version', 'due_date', 'company',
                                  'status', 'workflow_instance'],
        order_by='creation desc, name desc', limit_start=offset, limit_page_length=50)
    names = [row.name for row in rows]
    members = frappe.get_all('ASOUD Communication Recipient', filters={
        'parent': ['in', names], 'parenttype': COMMUNICATION, 'parentfield': 'recipients'},
        fields=['parent', 'user', 'recipient_type', 'directive_state'], limit_page_length=0) if names else []
    instances = [row.workflow_instance for row in rows if row.workflow_instance]
    tasks = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': ['in', instances],
        'directive_kind': ['in', ['Report', 'Review', 'Close']]},
        fields=['name', 'workflow_instance', 'directive_kind', 'directive_subject_task', 'status', 'action'],
        limit_page_length=0) if instances else []
    eligibility = {}
    result = []
    for row in rows:
        row.recipients = [member for member in members if member.parent == row.name]
        if row.sender not in eligibility:
            eligibility[row.sender] = not _orphan(row)
        pending = missing_tasks(row, [task for task in tasks if task.workflow_instance == row.workflow_instance])
        if row.workflow_instance and (not eligibility[row.sender] or pending):
            result.append({'id': row.name, 'manager': row.sender, 'version': row.directive_version,
                           'due_date': str(row.due_date or '')})
    return {'available': True, 'items': result, 'next_cursor': next_cursor(offset, len(rows), 50)}


def _candidate(doc, user):
    from asoud_erp.api.v1.directives import _employee

    if user in {frappe.session.user} | {r.user for r in doc.recipients}:
        return False
    try:
        employee = _employee(doc.company, user)
    except frappe.PermissionError:
        return False
    if not has_execution_grant(user, doc.company) or not {'Review', 'Close'}.issubset(task_kinds(user, doc.company)):
        return False
    # Official substitute must be a current manager or designated system admin.
    return is_system_admin(user) or bool(employee.name and frappe.db.exists('Employee', {
        'company': doc.company, 'reports_to': employee.name, 'status': 'Active'}))


def managers(company, directive, query='', start=0, page_length=50):
    doc = _document(company, directive)
    if not isinstance(query, str) or len(query) > 200:
        frappe.throw('عبارت جست‌وجو معتبر نیست.')
    offset, size = max(0, int(start)), min(100, max(1, int(page_length)))
    result = []
    while True:
        rows = frappe.db.sql("""
            SELECT DISTINCT e.user_id AS id, e.employee_name AS name, e.department, e.designation AS position
            FROM `tabEmployee` e JOIN `tabUser` u ON u.name=e.user_id AND u.enabled=1
            WHERE e.company=%s AND e.status='Active'
              AND LOCATE(%s, CONCAT_WS(' ',e.employee_name,e.department,e.designation,e.user_id))>0
            ORDER BY e.employee_name, e.user_id LIMIT 100 OFFSET %s
        """, (company, query.strip(), offset), as_dict=True)
        for row in rows:
            if _candidate(doc, row.id):
                if len(result) == size:
                    return {'items': result, 'next_cursor': str(offset)}
                result.append(row)
            offset += 1
        if len(rows) < 100:
            return {'items': result, 'next_cursor': None}


def recover(company, directive, substitute, version, reason, request_key):
    from asoud_erp.api.v1 import directives as api

    _require(company)
    reason = reason_text(reason)

    def run():
        doc = _document(company, directive, lock=True)
        if not matching_revision(version, doc.directive_version):
            frappe.throw('دستور تغییر کرده است؛ فهرست را تازه کنید.')
        if not isinstance(substitute, str) or not _candidate(doc, substitute):
            frappe.throw('جانشین باید مدیر فعال و مجاز و غیر از مجریان این دستور باشد.', frappe.PermissionError)
        instance = frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance, for_update=True)
        if instance.status != 'Running':
            frappe.throw('گردش کار دستور دیگر باز نیست.')
        previous = doc.sender
        # The original issuer remains on instance.started_by. Only open
        # manager tasks move; completed tasks, original reports and dates stay.
        doc.sender = substitute
        doc.directive_version += 1
        doc.save(ignore_permissions=True)
        for task_id in frappe.get_all('ASOUD Workflow Task', filters={
                'workflow_instance': doc.workflow_instance, 'status': 'Open',
                'directive_kind': ['in', ['Review', 'Close']]}, pluck='name', order_by='name'):
            task = frappe.get_doc('ASOUD Workflow Task', task_id, for_update=True)
            task.assigned_to = substitute
            task.save(ignore_permissions=True)
        restore_tasks(doc)
        api._audit(doc, 'تعیین مدیر جانشین', f'{previous} → {substitute}: {reason}')
        api._notify(doc, substitute, 'دستور برای تعیین تکلیف به شما واگذار شد')
        for row in api._active(doc):
            api._notify(doc, row.user, 'مدیر مسئول دستور تغییر کرد')
        return {'completed': True}, doc

    return api._mutation('recover', dict(company=company, directive=directive, substitute=substitute,
        version=version, reason=reason), request_key, run)
