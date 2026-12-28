"""Batch projections over the existing directive tasks and recipients."""

import frappe

from asoud_erp.services.directive_progress import average_progress, progress_for


def progress(doc, user):
    active = [r for r in doc.recipients if r.recipient_type == 'To' and r.directive_state != 'Transferred']
    visible = active if user == doc.sender else [r for r in active if r.user == user]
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
    return values, average_progress(values.values()) if user == doc.sender else None
