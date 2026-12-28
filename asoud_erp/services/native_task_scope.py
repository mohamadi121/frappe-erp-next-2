"""Office and employment checks layered over native Task / ToDo assignments."""

import frappe

from asoud_erp.services.form_execution.exit import ended_employees
from asoud_erp.services.office_permission_scope import has_grant, managed
from asoud_erp.services.request_access import require_company
from asoud_erp.services.system_admin import is_system_admin


def actor(company, *, needs_employee=False, action='read'):
    user = frappe.session.user
    if not company:
        frappe.throw('دفتر فعال مشخص نیست.', frappe.PermissionError)
    require_company(company)
    if user == 'Guest' or not frappe.db.get_value('User', user, 'enabled'):
        frappe.throw('حساب فعال لازم است.', frappe.PermissionError)
    personnel = frappe.get_all('Employee', filters={'company': company, 'user_id': user},
        fields=['name', 'status'])
    employees = {row.name for row in personnel if row.status == 'Active'}
    ended = ended_employees(company, employees)
    if not is_system_admin(user) and ((personnel and not employees - ended) or (needs_employee and not employees)):
        frappe.throw('پرسنل فعال این دفتر به حساب متصل نیست.', frappe.PermissionError)
    if managed(user) and not has_grant(user, company, 'Task', action):
        frappe.throw('مجوز وظایف این دفتر را ندارید.', frappe.PermissionError)
    return company


def document(doc, *, is_manager):
    project_company = frappe.db.get_value('Project', doc.project, 'company') if doc.project else None
    company = doc.get('company') or project_company
    if not company or (project_company and project_company != company):
        frappe.throw('دفتر وظیفه مشخص نیست یا با پروژه تطابق ندارد.', frappe.PermissionError)
    return actor(company, needs_employee=not is_manager, action='write' if is_manager else 'read')
