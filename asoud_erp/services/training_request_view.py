"""Read-only projection of an authorised training request and its native enrolment."""

import frappe

from asoud_erp.services.workflow_assignment import assignment_values


def enrollment(request, values, *, require_native_read=False):
    """Only the effect linked to this request, not enrolments from other requests."""
    event = values.get('training_course')
    employee = values.get('applicant_employee')
    if (values.get('request_type') != 'existing_course' or not isinstance(event, str)
            or not event or not isinstance(employee, str) or not employee):
        return {}
    if request.native_status == 'Needs Review':
        return {'registration': 'needs_review'}
    if (request.native_status != 'Created' or request.native_doctype != 'Training Event'
            or request.native_name != event):
        return {}
    if require_native_read and not frappe.has_permission('Training Event', 'read', event):
        return {}
    if not frappe.db.exists('Employee', {'name': employee, 'company': request.company}):
        return {}
    row = frappe.db.get_value('Training Event', {
        'name': event, 'company': request.company, 'docstatus': ['<', 2],
        'event_status': ['!=', 'Cancelled'],
    }, ['docstatus', 'event_name'], as_dict=True)
    if not row or not frappe.db.exists('Training Event Employee', {
        'parent': event, 'parenttype': 'Training Event', 'parentfield': 'employees', 'employee': employee,
    }):
        return {}
    outcome = {'registration': 'listed' if row.docstatus == 0 else 'enrolled', 'course_name': row.event_name}
    if row.docstatus == 1 and _has_result(event, employee, require_native_read):
        outcome['result_recorded'] = True
    return outcome


def _has_result(event, employee, require_native_read):
    results = frappe.get_all('Training Result', filters={
        'training_event': event, 'docstatus': 1,
    }, pluck='name', order_by='modified desc', limit_page_length=30)
    if not results:
        return False
    rows = frappe.get_all('Training Result Employee', filters={
        'parent': ['in', results], 'parenttype': 'Training Result', 'parentfield': 'employees', 'employee': employee,
    }, pluck='parent', limit_page_length=30)
    return any(not require_native_read or frappe.has_permission('Training Result', 'read', name) for name in rows)


def reviewer_view(stage, config, snapshot, request):
    """Labels only: the existing task API decides access and permitted actions."""
    rule = config.get('assignment_rule')
    if not isinstance(rule, dict):
        rule = {}
    basis = rule.get('basis')
    try:
        assignment, targets = assignment_values(config, stage.stage_type)
    except ValueError:
        assignment, targets = '', []
    employee = snapshot['values'].get('applicant_employee')
    current_roles = set(frappe.get_roles())
    routed_roles = {rule.get('role')} if basis == 'Role' else set(targets) if assignment == 'Role' else set()
    training_responsible = bool(routed_roles & current_roles & {'Training Manager', 'HR Manager', 'HR User'})
    if basis == 'Manager' or (not basis and assignment == 'Direct Manager'):
        viewer = 'manager'
    elif training_responsible:
        viewer = 'training'
    else:
        viewer = 'reviewer'
    values = snapshot['values']
    return {
        'training_viewer': viewer,
        'applicant_name': frappe.db.get_value('Employee', {
            'name': employee, 'company': snapshot['company'],
        }, 'employee_name') if isinstance(employee, str) and employee else '',
        'training_outcome': enrollment(request, values, require_native_read=True) if request else {},
    }
