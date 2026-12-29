"""Raw audit payloads are not the participant-scoped directive history API."""

import frappe

from asoud_erp.services.directive_access import COMMUNICATION, directive_for

DENIED = 'سوابق دستور را از صفحه مجاز همان دستور مشاهده کنید.'
LINKED = {COMMUNICATION, 'ASOUD Workflow Instance', 'ASOUD Workflow Task', 'ASOUD Workflow Activity'}


def protected(doctype, name):
    if doctype not in LINKED or not name or not frappe.db.exists(doctype, name):
        return False
    doc = frappe.get_doc(doctype, name)
    if doctype == COMMUNICATION:
        return True
    from asoud_erp.services.secretariat_letter_access import workflow_source

    return bool(directive_for(doc) or workflow_source(doc)[0])


def denied_clause(table, type_field, name_field):
    kind, name = f'`tab{table}`.`{type_field}`', f'`tab{table}`.`{name_field}`'
    letters = "SELECT name FROM `tabASOUD Internal Communication`"
    instances = ("SELECT name FROM `tabASOUD Workflow Instance` WHERE "
                 f"reference_doctype='{COMMUNICATION}' AND reference_name IN ({letters})")
    return '(' + ' OR '.join([
        f"({kind}='{COMMUNICATION}' AND {name} IN ({letters}))",
        f"({kind}='ASOUD Workflow Instance' AND {name} IN ({instances}))",
        *(f"({kind}='{dt}' AND {name} IN (SELECT name FROM `tab{dt}` WHERE workflow_instance IN ({instances})))"
          for dt in ('ASOUD Workflow Task', 'ASOUD Workflow Activity')),
    ]) + ')'


def comment_permission(doc, **kwargs):
    if protected(doc.reference_doctype, doc.reference_name):
        frappe.throw(DENIED, frappe.PermissionError)


def comment_query(user=None):
    from asoud_erp.services.request_access import _deny_shared_protected_list

    denied = denied_clause('Comment', 'reference_doctype', 'reference_name')
    _deny_shared_protected_list('Comment', user or frappe.session.user, denied)
    return 'NOT ' + denied


def redact_docinfo(info):
    if protected(info.get('doctype'), info.get('name')):
        # The dedicated history/report endpoints apply actor visibility before paging.
        for key in ('versions', 'comments', 'communications', 'automated_messages'):
            if key in info:
                info[key] = []
