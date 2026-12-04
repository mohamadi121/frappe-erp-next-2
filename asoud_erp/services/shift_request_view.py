"""Read-only comparison for the built-in shift-change request."""

import frappe


def _employee(company, name):
    if not isinstance(name, str) or not name:
        return None
    return frappe.db.get_value(
        'Employee', {'name': name, 'company': company},
        ['name', 'employee_name', 'user_id', 'status'], as_dict=True,
    )


def _schedule(company, employee, start, end, *, form=None, field=None):
    if not employee or employee.status != 'Active' or not start or not end:
        return []
    from asoud_erp.api.v1.forms import _may_read_schedule, current_employee, employee_schedule
    from asoud_erp.services.employee_schedule import parse_range

    try:
        parse_range(start, end)
        if employee.name != current_employee(company) and not _may_read_schedule(company, form, field):
            return []
        return employee_schedule(
            company, start, end, employee=employee.name, form=form, field=field,
        )['data']
    except (ValueError, frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
        # A previously accessible schedule may no longer be readable. Do not
        # retry under another user or substitute a plan that was never stored.
        return []


def comparison(company, values, *, owner_form=None, task_assignee=None):
    """Values must already be filtered by the entry/task caller's policy."""
    applicant = _employee(company, values.get('applicant_employee'))
    is_swap = values.get('change_type') == 'swap_with_colleague'
    colleague = _employee(company, values.get('exchange_colleague')) if is_swap else None
    single = values.get('duration_mode') == 'single_day'
    start = values.get('change_date') if single else values.get('start_date')
    end = values.get('change_date') if single else values.get('end_date')
    active_peer = colleague and colleague.status == 'Active' and colleague.user_id
    viewer_is_peer = bool(active_peer and colleague.user_id == frappe.session.user)
    if owner_form:
        viewer = 'applicant'
    elif task_assignee == frappe.session.user and viewer_is_peer:
        viewer = 'colleague'
    elif task_assignee == frappe.session.user and applicant and applicant.user_id == frappe.session.user:
        viewer = 'applicant'
    elif task_assignee == frappe.session.user:
        viewer = 'reviewer'
    else:
        viewer = 'observer'

    proposals = values.get('requested_shifts')
    requested = [
        {'date': row['date'], 'shift_type': row['shift_type']}
        for row in proposals
        if isinstance(row, dict) and row.get('date') and row.get('shift_type')
    ] if isinstance(proposals, list) else []
    peer_shift = values.get('colleague_shift_type') if colleague else None
    peer_requested = [{'date': start, 'shift_type': peer_shift}] if peer_shift and single and start else []
    names = {row['shift_type'] for row in [*requested, *peer_requested]}
    times = {row.name: row for row in frappe.get_all(
        'Shift Type', filters={'name': ['in', list(names)]},
        fields=['name', 'start_time', 'end_time'], limit_page_length=62,
    )} if names else {}
    for row in [*requested, *peer_requested]:
        shift = times.get(row['shift_type'])
        if shift:
            row['start_time'] = str(shift.start_time or '')
            row['end_time'] = str(shift.end_time or '')

    return {
        'viewer': viewer,
        'applicant_name': applicant.employee_name if applicant else '',
        'colleague_name': colleague.employee_name if colleague else '',
        'applicant_current': _schedule(company, applicant, start, end),
        'colleague_current': _schedule(
            company, colleague, start, end, form=owner_form, field='exchange_colleague',
        ),
        'applicant_proposed': requested,
        'colleague_proposed': peer_requested,
    }


def pending_colleague(instance, company, values):
    if instance.status != 'Running' or not instance.current_stage or values.get('change_type') != 'swap_with_colleague':
        return False
    colleague = _employee(company, values.get('exchange_colleague'))
    if not colleague or colleague.status != 'Active' or not colleague.user_id:
        return False
    if not frappe.db.get_value('User', colleague.user_id, 'enabled'):
        return False
    return bool(frappe.db.exists('ASOUD Workflow Task', {
        'workflow_instance': instance.name, 'workflow_stage': instance.current_stage,
        'assigned_to': colleague.user_id, 'status': 'Open',
    }))
