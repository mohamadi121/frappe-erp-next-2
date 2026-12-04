"""Presentation of existing mission/overtime execution without making decisions."""

import frappe


def result_state(request, kind, values, *, require_native_read=False):
    if request.native_status == 'Needs Review':
        return 'needs_review'
    if request.native_status in {'Failed', 'Voided'}:
        return request.native_status.lower()
    if kind != 'mission' or request.native_status != 'Created' or request.native_doctype != 'Attendance Request':
        return ''
    employee = values.get('applicant_employee')
    if not isinstance(employee, str) or not employee or not request.native_name:
        return ''
    if require_native_read and not frappe.has_permission('Attendance Request', 'read', request.native_name):
        return ''
    status = frappe.db.get_value('Attendance Request', {
        'name': request.native_name, 'company': request.company, 'employee': employee,
    }, 'docstatus')
    return {0: 'draft', 1: 'submitted'}.get(status, '')


def reviewer_view(config, snapshot, request):
    """Only describes the current authorised task; takes no role from the client."""
    rule = config.get('assignment_rule') or {}
    basis = rule.get('basis') if isinstance(rule, dict) else None
    direct_manager = basis == 'Manager' or (not basis and config.get('assignment_type') == 'Direct Manager')
    values = snapshot['values']
    employee = values.get('applicant_employee')
    return {
        'period_viewer': 'manager' if direct_manager else 'reviewer',
        'applicant_name': frappe.db.get_value('Employee', {'name': employee, 'company': snapshot['company']},
                                              'employee_name') if isinstance(employee, str) and employee else '',
        'period_result': result_state(request, snapshot['builtin_key'], values, require_native_read=True)
        if request else '',
    }
