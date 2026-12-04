"""Read-only labels over the existing settlement workflow and its native result."""

import json

import frappe

from asoud_erp.services.secretariat_workflow_guard import KEY as SECRETARIAT
from asoud_erp.services.workflow_graph_snapshot import load


def _unit(config, stage_type):
    if SECRETARIAT in config:
        return ''
    rule = config.get('assignment_rule')
    if isinstance(rule, dict) and rule.get('basis') == 'Unit' and isinstance(rule.get('department'), str):
        return rule['department']
    if not rule and config.get('assignment_type') == 'Department':
        from asoud_erp.services.workflow_assignment import assignment_values

        _, units = assignment_values(config, stage_type)
        if len(units) == 1:
            return units[0]
    return ''


def clearance(instance, company):
    """The caller must be the entry owner and authorised for this instance.

    Count only materialised tasks explicitly routed to a matching unit in the
    frozen workflow. A task count is not clearance or a forecast of future steps.
    """
    graph = load(instance)
    if not graph:
        return []
    stages = {}
    for row in graph['stages']:
        if not isinstance(row, dict) or not row.get('name'):
            continue
        try:
            config = json.loads(row.get('config_json') or '{}')
        except (ValueError, TypeError):
            continue
        unit = _unit(config, row.get('stage_type')) if isinstance(config, dict) else ''
        if unit:
            stages[row['name']] = unit
    if not stages:
        return []
    units = {row.name: row.department_name for row in frappe.get_all('Department', filters={
        'name': ['in', sorted(set(stages.values()))], 'company': company,
    }, fields=['name', 'department_name'])}
    tasks = frappe.get_all('ASOUD Workflow Task', filters={
        'workflow_instance': instance.name, 'workflow_stage': ['in', list(stages)],
        'status': ['in', ['Open', 'Completed', 'Rejected']],
    }, fields=['workflow_stage', 'status'], order_by='assigned_on asc, name asc', limit_page_length=201)
    if len(tasks) > 200:
        return []
    by_unit = {}
    for task in tasks:
        unit = stages[task.workflow_stage]
        if unit in units:
            by_unit.setdefault(unit, set()).add(task.status)
    return [
        {'name': units[unit], 'status': 'Open' if 'Open' in statuses
         else 'Rejected' if 'Rejected' in statuses else 'Completed'}
        for unit, statuses in by_unit.items()
    ]


def reviewer_view(instance, company, stage, config, values):
    """Existing original-access and task checks precede this presentation hook."""
    is_hr = bool({'HR Manager', 'HR User'}.intersection(frappe.get_roles()))
    unit = _unit(config, stage.stage_type)
    label = frappe.db.get_value('Department', {'company': company, 'name': unit}, 'department_name') if unit else None
    visible = values if is_hr else {
        key: value for key, value in values.items() if key not in {'reason_description', 'additional_notes'}
    }
    employee = values.get('applicant_employee')
    return {
        'settlement_viewer': 'hr' if is_hr else 'unit' if label else 'reviewer',
        'settlement_unit': label or '',
        'applicant_name': frappe.db.get_value('Employee', {'name': employee, 'company': company}, 'employee_name')
        if isinstance(employee, str) and employee else '',
        'settlement_statement': final_statement(instance, company, employee) if is_hr else None,
        'values': visible,
    }


def final_statement(instance, company, employee):
    """Only the linked, submitted ERPNext statement, with its native read permission."""
    from asoud_erp.services.request_void_actions import EFFECTS, _change, _latest

    if not isinstance(employee, str) or not employee:
        return None
    row = _latest(instance.name, EFFECTS)
    name = (_change(row).get('after') or {}).get('statement')
    doctype = 'Full and Final Statement'
    if not name or not frappe.db.exists(doctype, {
        'name': name, 'employee': employee, 'company': company, 'docstatus': 1,
    }):
        return None
    return name if frappe.has_permission(doctype, 'read', name) else None
