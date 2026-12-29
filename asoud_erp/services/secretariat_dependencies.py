"""Dependency checks run while the existing parent/register locks are held."""

import frappe

from asoud_erp.services.secretariat_workflow_guard import KEY


def require_unused(secretariat, register=None):
    from asoud_erp.services.secretariat_letter_access import COMMUNICATION, ready

    filters = {'secretariat': secretariat, 'letter_state': ['in', ['Draft', 'Review', 'Approved', 'Registered']]}
    if register:
        filters['letter_register'] = register
    if ready() and frappe.db.exists(COMMUNICATION, filters):
        frappe.throw('این مورد دارای مکاتبه باز است؛ ابتدا مکاتبات را تعیین تکلیف کنید.')
    path = '$.' + KEY
    # Configuration writers lock the same secretariat before changing a link.
    rows = frappe.db.sql(
        "SELECT s.name FROM `tabASOUD Workflow Stage` s "
        "JOIN `tabASOUD Workflow Definition` d ON d.name=s.workflow_definition "
        "WHERE (d.status='Active' OR EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` i "
        "WHERE i.workflow_definition=d.name AND i.status='Running')) "
        "AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(s.config_json),s.config_json,'{}'),%s))=%s "
        + ("AND (JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(s.config_json),s.config_json,'{}'),%s))=%s "
           "OR JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(s.config_json),s.config_json,'{}'),"
           "'$.asoud_secretariat_link.policy'))='DuringAction') "
           if register else '') + "LIMIT 1 FOR UPDATE",
        (path + '.secretariat', secretariat, path + '.register', register) if register
        else (path + '.secretariat', secretariat))
    if rows:
        frappe.throw('این مورد به گردش کار فعال یا در حال اجرا وابسته است؛ ابتدا وابستگی را تعیین تکلیف کنید.',
                     title='SECRETARIAT_DEPENDENCY_EXISTS')
    if not register and frappe.db.exists('ASOUD Secretariat Register',
                                         {'secretariat': secretariat, 'is_active': 1}):
        frappe.throw('ابتدا دفاتر ثبت فعال این دبیرخانه را تعیین تکلیف کنید.',
                     title='SECRETARIAT_ACTIVE_REGISTERS_EXIST')
