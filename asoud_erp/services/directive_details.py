"""Batch projections over the existing directive tasks and recipients."""

import frappe

from asoud_erp.services.directive_progress import average_progress, progress_for


def progress(doc, user):
    from asoud_erp.services.directive_access import oversight
    observer = oversight(doc.company, user)
    active = [r for r in doc.recipients if r.recipient_type == 'To' and r.directive_state != 'Transferred']
    visible = [r for r in doc.recipients if r.recipient_type == 'To' and (user == doc.sender or observer or r.user == user)]
    rows = frappe.db.sql("""
        SELECT assigned_to, response_json, completed_on FROM (
            SELECT assigned_to, response_json, completed_on,
                ROW_NUMBER() OVER (PARTITION BY assigned_to ORDER BY completed_on DESC, name DESC) AS row_no
            FROM `tabASOUD Workflow Task`
            WHERE workflow_instance=%s AND directive_kind='Report'
                AND action IN ('Report','Progress') AND assigned_to IN %s
        ) latest WHERE row_no=1
    """, (doc.workflow_instance, tuple(r.user for r in visible)), as_dict=True) if doc.workflow_instance and visible else []
    latest = {row.assigned_to: row for row in rows}
    values = {row.user: progress_for(row.directive_state,
        latest[row.user].response_json if row.user in latest else None) for row in visible}
    starts = frappe.db.sql("""
        SELECT actor, MIN(created_on) AS started_at FROM `tabASOUD Workflow Activity`
        WHERE workflow_instance=%s AND action=%s AND actor IN %s GROUP BY actor
    """, (doc.workflow_instance, 'شروع کار', tuple(r.user for r in visible)), as_dict=True) if doc.workflow_instance and visible else []
    start_times = {row.actor: row.started_at for row in starts}
    returned = tuple(r.user for r in visible if r.directive_state == 'Returned')
    reviews = frappe.db.sql("""
        SELECT author, comment FROM (
            SELECT rp.assigned_to AS author, rv.comment,
                ROW_NUMBER() OVER (PARTITION BY rp.assigned_to ORDER BY rv.completed_on DESC, rv.name DESC) AS row_no
            FROM `tabASOUD Workflow Task` rv JOIN `tabASOUD Workflow Task` rp
                ON rv.directive_subject_task=rp.name AND rv.workflow_instance=rp.workflow_instance
            WHERE rv.workflow_instance=%s AND rv.directive_kind='Review'
                AND rv.status='Completed' AND rv.action='Return'
                AND rp.assigned_to IN %s
        ) latest WHERE row_no=1
    """, (doc.workflow_instance, returned), as_dict=True) if doc.workflow_instance and returned else []
    notes = {row.author: row.comment for row in reviews}
    activity = {row.user: {'started_at': start_times.get(row.user),
        'last_report_at': latest[row.user].completed_on if row.user in latest else None,
        'review_note': notes.get(row.user) or ''} for row in visible}
    overall = average_progress(values.get(row.user) for row in active) if user == doc.sender or observer else None
    return values, overall, activity
