"""Bounded candidate scans with authoritative eligibility before page filling."""

import frappe

from asoud_erp.services.form_execution.exit import ended_employees
from asoud_erp.services.directive_access import has_execution_grant
from asoud_erp.services.directive_action_grants import permits


def page(company, *, sender, manager=None, excluded=(), query='', start=0, page_length=50):
    try:
        offset, size = int(start), int(page_length)
    except (TypeError, ValueError):
        frappe.throw('صفحه انتخاب مجریان معتبر نیست.')
    if offset < 0 or not 1 <= size <= 100 or not isinstance(query, str) or len(query) > 200:
        frappe.throw('صفحه انتخاب مجریان معتبر نیست.')
    blocked = set(excluded) | {sender, frappe.session.user}
    conditions = ['e.company=%s', "e.status='Active'", 'u.enabled=1']
    values = [company]
    if manager:
        conditions.append('e.reports_to=%s')
        values.append(manager)
    if query.strip():
        conditions.append("CONCAT_WS(' ',e.employee_name,e.department,e.designation) LIKE %s")
        values.append('%' + query.strip() + '%')
    result = []
    grants = {}
    while True:
        # A scan chunk is not an output cap: keep scanning until the authorized
        # page is full plus a lookahead, or the source is exhausted.
        rows = frappe.db.sql(f"""
            SELECT e.name, e.user_id, e.employee_name, e.department, e.designation
            FROM `tabEmployee` e JOIN `tabUser` u ON u.name=e.user_id
            WHERE {' AND '.join(conditions)}
            ORDER BY e.employee_name ASC, e.name ASC LIMIT 100 OFFSET %s
        """, (*values, offset), as_dict=True)
        ended = ended_employees(company, [row.name for row in rows])
        for row in rows:
            if row.name not in ended and row.user_id not in blocked:
                if row.user_id not in grants:
                    grants[row.user_id] = has_execution_grant(row.user_id, company) and permits(row.user_id, company, 'report')
                if not grants[row.user_id]:
                    offset += 1
                    continue
                if len(result) == size:
                    return {'items': result, 'next_cursor': str(offset)}
                result.append({'id': row.user_id, 'name': row.employee_name,
                    'department': row.department or '', 'position': row.designation or ''})
            offset += 1
        if len(rows) < 100:
            return {'items': result, 'next_cursor': None}
