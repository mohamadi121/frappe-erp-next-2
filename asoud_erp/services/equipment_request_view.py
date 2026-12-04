"""Read-only projection of an authorised equipment request and native movement."""

import frappe

from asoud_erp.services.workflow_assignment import assignment_values


def movement(request, values, *, require_native_read=False):
    returning = values.get('equipment_request_type') == 'return_equipment'
    if not returning and values.get('equipment_request_type') != 'receive_equipment':
        return {}
    employee = values.get('applicant_employee')
    if not employee or not frappe.db.exists('Employee', {'name': employee, 'company': request.company}):
        return {}
    doctype = 'Asset Movement'
    if request.native_status != 'Created' or request.native_doctype != doctype or not request.native_name:
        return {}
    name = request.native_name
    status = frappe.db.get_value(doctype, {
        'name': name, 'company': request.company, 'reference_doctype': request.doctype,
        'reference_name': request.name, 'purpose': 'Receipt' if returning else 'Issue',
    }, 'docstatus')
    if status not in (0, 1):
        return {}
    if require_native_read and not frappe.has_permission(doctype, 'read', name):
        return {}
    outcome = {'state': 'draft' if status == 0 else 'submitted'}
    if status == 0:
        return outcome
    party_field = 'from_employee' if returning else 'to_employee'
    assets = frappe.get_all('Asset Movement Item', filters={
        'parent': name, 'parenttype': doctype, 'parentfield': 'assets', party_field: employee,
    }, pluck='asset', limit_page_length=101)
    if not assets or len(assets) > 100:
        return outcome
    # There is no per-line allocation for a pooled item or a grouped asset.
    # Only independently identifiable single assets count towards a row.
    records = frappe.get_all('Asset', filters={
        'name': ['in', list(set(assets))], 'company': request.company, 'asset_quantity': 1,
    }, fields=['name', 'item_code'], limit_page_length=100)
    key = 'equipment_reference' if returning else 'item'
    rows = values.get('returnable_equipment' if returning else 'requested_equipment')
    if not isinstance(rows, list):
        return outcome
    references = [row.get(key) if isinstance(row, dict) else None for row in rows]
    matches = [row.name if returning else row.item_code for row in records]
    outcome['rows'] = [
        {'index': index, 'quantity': matches.count(ref)}
        for index, ref in enumerate(references)
        if isinstance(ref, str) and ref and references.count(ref) == 1 and ref in matches
    ]
    return outcome


def reviewer_view(stage, config, snapshot, request):
    rule = config.get('assignment_rule')
    rule = rule if isinstance(rule, dict) else {}
    try:
        assignment, targets = assignment_values(config, stage.stage_type)
    except ValueError:
        assignment, targets = '', []
    roles = {rule.get('role')} if rule.get('basis') == 'Role' else set(targets) if not rule and assignment == 'Role' else set()
    if rule.get('basis') == 'Manager' or (not rule and assignment == 'Direct Manager'):
        viewer = 'manager'
    elif roles & set(frappe.get_roles()) & {'Stock User', 'Stock Manager', 'Asset Manager'}:
        viewer = 'inventory'
    else:
        viewer = 'reviewer'
    values = snapshot['values']
    return {
        'equipment_viewer': viewer,
        'equipment_movement': movement(request, values, require_native_read=True) if request else {},
    }
