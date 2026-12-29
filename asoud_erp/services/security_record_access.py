"""Deny raw access to secretariat and specialized-permission technical records."""

import frappe

AUDIT = 'ASOUD Security Audit'
RECEIPT = 'ASOUD API Request'
AUDIT_ACTIONS = (
    'access.action_template_change', 'access.action_assignment_change',
    'workflow.recovery_policy_change', 'workflow.secretariat_task_recovery',
)
RECEIPT_METHODS = (
    'asoud_erp.api.v1.access_profiles.save_profile',
    'asoud_erp.api.v1.access_profiles.save_account_access',
    'asoud_erp.api.v1.secretariat_registers.create_secretariat_register',
    'asoud_erp.api.v1.secretariat_registers.update_secretariat_register',
    'asoud_erp.api.v1.secretariat_registers.save_numbering',
    'secretariat_workflows.save_link', 'workflow.recover_secretariat_task',
)
RECEIPT_PREFIXES = ('action-permissions-', 'secretariat-', 'calendar-')
RECEIPT_METHOD_PREFIXES = ('workflow:', 'forms-xlsx-workflow:')
DENIED = 'دسترسی به این سابقهٔ فنی مجاز نیست.'


def _rule(doctype, table):
    if doctype == AUDIT:
        keys = ','.join(frappe.db.escape(key) for key in AUDIT_ACTIONS)
        return (f"(COALESCE({table}.action,'') IN ({keys}) "
                f"OR LEFT(COALESCE({table}.action,''),12)='secretariat.')")
    keys = ','.join(frappe.db.escape(key) for key in RECEIPT_METHODS)
    prefixes = ' OR '.join(
        f"LEFT(LOWER(COALESCE({table}.name,'')),{len(prefix)})={frappe.db.escape(prefix)}"
        for prefix in RECEIPT_PREFIXES)
    method_prefixes = ' OR '.join(
        f"LEFT(LOWER(COALESCE({table}.method,'')),{len(prefix)})={frappe.db.escape(prefix)}"
        for prefix in RECEIPT_METHOD_PREFIXES)
    return f"(COALESCE({table}.method,'') IN ({keys}) OR {prefixes} OR {method_prefixes})"


def receipt_visibility(user, table='`tabASOUD API Request`'):
    return '1=1' if user == 'Administrator' else 'NOT ' + _rule(RECEIPT, table)


def _protected(doc):
    if doc.doctype == AUDIT:
        action = (doc.get('action') or '').lower()
        return action in AUDIT_ACTIONS or action.startswith('secretariat.')
    method = (doc.get('method') or '').lower()
    key = (doc.get('name') or doc.get('request_key') or '').lower()
    return (method in RECEIPT_METHODS or method.startswith(RECEIPT_METHOD_PREFIXES)
            or key.startswith(RECEIPT_PREFIXES))


def permission(doc, user=None, **kwargs):
    user = user or frappe.session.user
    if user != 'Administrator' and _protected(doc):
        # A false return value would permit Frappe to fall back to DocShare.
        frappe.throw(DENIED, frappe.PermissionError)
    return None


def _query(doctype, user):
    user = user or frappe.session.user
    if user == 'Administrator':
        return ''
    table = f'`tab{doctype}`'
    rule = _rule(doctype, table)
    # A legacy share must not bypass the list condition through Frappe's OR.
    # Deny the technical list for this principal until that share is reviewed.
    if frappe.db.sql(
        f"select 1 from `tabDocShare` s join {table} on {table}.name=s.share_name "
        f"where s.share_doctype=%s and (s.user=%s or s.everyone=1) and {rule} limit 1", (doctype, user),
    ):
        frappe.throw(DENIED, frappe.PermissionError)
    return 'NOT ' + rule


def audit_query(user=None):
    return _query(AUDIT, user)


def receipt_query(user=None):
    return _query(RECEIPT, user)


def guard_share(doc, method=None):
    if doc.share_doctype in {AUDIT, RECEIPT} and frappe.db.exists(doc.share_doctype, doc.share_name):
        if _protected(frappe.get_doc(doc.share_doctype, doc.share_name)):
            frappe.throw(DENIED, frappe.PermissionError)
