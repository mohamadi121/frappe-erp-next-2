"""Directive authorization shared by RPC, REST, private downloads and controllers."""
from contextlib import contextmanager
from contextvars import ContextVar

import frappe

COMMUNICATION = "ASOUD Internal Communication"
_writing = ContextVar("directive_service_write", default=False)
ADAPTER_PREFIX = "ASOUD-DIRECTIVE-"


@contextmanager
def service_write():
    token = _writing.set(True)
    try:
        yield
    finally:
        _writing.reset(token)


def active_user(user):
    """An enabled account. ``Administrator`` counts: a system administrator must be able to
    issue and receive directives (it used to be excluded, which locked the admin out)."""
    return user not in (None, "Guest") and bool(frappe.db.get_value("User", user, "enabled"))


def _admin_in_company(user, company):
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.system_admin import is_system_admin

    return is_system_admin(user) and company_access(company, user)


def oversight(company, user=None):
    """Corporate read oversight only; this never assigns or approves a task."""
    from asoud_erp.services.office_permission_scope import has_grant
    user = user or frappe.session.user
    return (not getattr(frappe.local, 'asoud_personnel_representation', None)
            and _admin_in_company(user, company) and has_grant(user, company, COMMUNICATION, 'read'))


def has_execution_grant(user, company):
    """Assignments require both native read and write in the source office."""
    from asoud_erp.services.office_permission_scope import has_grant

    return all(has_grant(user, company, COMMUNICATION, action) for action in ('read', 'write'))


def action_task_allowed(status, sender, members, task, user):
    """The lifecycle predicate shared by cards, detail and the task counter.

    This is additional to current company/record/read/write authorization.
    Review/Close only belong to the issuer; Report belongs to the active executor.
    """
    if status != 'Sent' or task.status != 'Open' or task.assigned_to != user:
        return False
    active = [row for row in members if row.recipient_type == 'To'
              and row.directive_state != 'Transferred']
    if task.directive_kind == 'Report':
        return any(row.user == user and row.directive_state in ('Pending', 'In Progress', 'Returned')
                   for row in active)
    if user != sender:
        return False
    if task.directive_kind == 'Review':
        return any(row.directive_state == 'Awaiting Review' for row in active)
    if task.directive_kind == 'Close':
        return bool(active) and all(row.directive_state == 'Approved' for row in active)
    return False


def _read_context(company, user):
    """The common company/eligibility gate; None means denied."""
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.request_access import company_access

    if (not active_user(user) or not company_access(company, user)
            or not has_grant(user, company, COMMUNICATION, 'read')):
        return None
    if oversight(company, user):
        return True
    employees = set(frappe.get_all('Employee', filters={
        'user_id': user, 'company': company, 'status': 'Active'}, pluck='name'))
    if not (employees - ended_employees(company, employees) or _admin_in_company(user, company)):
        return None
    return False


def _read_participant(doc, user, context, recipient):
    if context is None:
        return False
    if context:
        if doc.confidential:
            from asoud_erp.services.security_audit import admin_read
            admin_read(COMMUNICATION, doc.name, company=doc.company, user=user)
        return True
    return doc.sender == user or (not doc.get('directive_discarded') and doc.status != "Draft" and recipient())


def can_read(doc, user=None):
    """Participant reading, or audited site oversight with actual native read rights."""
    user = user or frappe.session.user
    return _read_participant(doc, user, _read_context(doc.company, user),
                             lambda: any(row.user == user for row in doc.recipients))


def notification_readable(docs, company, user):
    """Resolve directive participants using the same read gate, in a bounded batch.

    Return readable sources and the corporate oversight flag for task projection.
    The native communication document permission remains a separate check.
    """
    if not docs:
        return set(), False
    context = _read_context(company, user)
    if context is None:
        return set(), False
    recipients = set()
    if not context:
        recipients = set(frappe.get_all("ASOUD Communication Recipient",
            filters={"parent": ["in", list(docs)], "parenttype": COMMUNICATION,
                     "parentfield": "recipients", "user": user},
            pluck="parent", limit_page_length=0))
    return {name for name, doc in docs.items() if doc.company == company and
            _read_participant(doc, user, context, lambda: name in recipients)}, bool(context)


def notification_creation_target(row, user):
    """Creation is independent of the selected office; opening remains office-scoped."""
    if row.document_type not in {'ASOUD Workflow Instance', 'ASOUD Workflow Task'}:
        return None
    if not row.document_name or not frappe.db.exists(row.document_type, row.document_name):
        return None
    source = frappe.get_doc(row.document_type, row.document_name)
    directive = directive_for(source)
    if not directive or not can_read(directive, user):
        return None
    if source.doctype == 'ASOUD Workflow Task' and user not in (directive.sender, source.assigned_to):
        return None
    return {'doctype': source.doctype, 'name': source.name, 'company': directive.company,
            'full': not bool(directive.confidential)}


def communication_permission(doc, user=None, permission_type=None):
    if doc.communication_type != "Directive":
        return None
    # The native document serializes the whole recipient child table and
    # primary_executor. Recipients must use the dedicated projected API.
    if (permission_type not in (None, "read", "select") or not can_read(doc, user)
            or (doc.sender != (user or frappe.session.user) and not oversight(doc.company, user))):
        frappe.throw('اجازه دسترسی به این دستور را ندارید.', frappe.PermissionError)
    return True


def directive_for(doc):
    if doc.doctype == "Comment" and doc.reference_doctype == COMMUNICATION and doc.reference_name:
        return directive_for(frappe.get_doc(COMMUNICATION, doc.reference_name))
    if doc.doctype == COMMUNICATION:
        return doc if doc.communication_type == "Directive" else None
    if doc.doctype == "File":
        if doc.attached_to_doctype not in (COMMUNICATION, "ASOUD Workflow Task") or not doc.attached_to_name:
            return None
        return directive_for(frappe.get_doc(doc.attached_to_doctype, doc.attached_to_name))
    if doc.doctype in ("ASOUD Workflow Task", "ASOUD Workflow Activity"):
        if not doc.workflow_instance:
            return None
        doc = frappe.get_doc("ASOUD Workflow Instance", doc.workflow_instance)
    if doc.doctype == "ASOUD Workflow Instance" and doc.reference_doctype == COMMUNICATION and doc.reference_name:
        return directive_for(frappe.get_doc(COMMUNICATION, doc.reference_name))
    return None


def workflow_permission(doc, user=None, permission_type=None):
    directive = directive_for(doc)
    if not directive:
        return None
    user = user or frappe.session.user
    if permission_type not in (None, "read", "select") or not can_read(directive, user):
        return False
    if oversight(directive.company, user):
        return True
    if doc.doctype == "ASOUD Workflow Task":
        return user in (directive.sender, doc.assigned_to)
    if doc.doctype == "ASOUD Workflow Activity":
        return user == directive.sender or doc.actor == user
    return True


def file_permission(doc, user=None, permission_type=None):
    directive = directive_for(doc)
    if not directive:
        return None
    user = user or frappe.session.user
    if permission_type not in (None, "read", "select") or not doc.is_private or not can_read(directive, user):
        return False
    from asoud_erp.services.request_access import company_access

    if not company_access(directive.company, user) or not selected_file_office(directive.company, user):
        return False
    if oversight(directive.company, user) and doc.attached_to_field not in ('directive_pending', 'directive_retired'):
        from asoud_erp.services.security_audit import admin_read
        admin_read('File', doc.name, company=directive.company, user=user, category='corporate_attachment')
    if doc.attached_to_doctype == "ASOUD Workflow Task":
        return workflow_permission(frappe.get_doc(doc.attached_to_doctype, doc.attached_to_name), user, "read")
    if doc.attached_to_field == "directive":
        return True
    # Retired staging is excluded from active list/attach/download RPCs. Keep
    # its original owner-only native ACL so legacy same-byte aliases do not
    # lose an otherwise valid read merely because staging was retired.
    return doc.owner == user  # staging is private even from the issuer


def selected_file_office(company, user, *, lock=False):
    if not company or user in (None, "Guest"):
        return False
    offices = frappe.db.sql(
        "select defvalue from `tabDefaultValue` where parent=%s and defkey='company'"
        + (" for update" if lock else ""), user, pluck=True,
    )
    return set(offices) == {company}


def _protected(doc):
    if doc.doctype == "ASOUD Directive Receipt":
        return True
    if doc.doctype in ("ASOUD Workflow Definition", "ASOUD Workflow Stage", "ASOUD Workflow Transition"):
        name = (doc.get("workflow_code") or doc.name) if doc.doctype == "ASOUD Workflow Definition" else doc.workflow_definition
        return str(name or "").startswith(ADAPTER_PREFIX)
    return bool(directive_for(doc))


def guard_write(doc, method=None):
    """Check old AND new relationships: changing type/parent cannot detach protection."""
    if _writing.get() or doc.doctype not in {
        COMMUNICATION, "Comment", "File", "ASOUD Directive Receipt",
        "ASOUD Workflow Definition", "ASOUD Workflow Stage", "ASOUD Workflow Transition",
        "ASOUD Workflow Instance", "ASOUD Workflow Task", "ASOUD Workflow Activity",
    }:
        return
    old = doc.get_doc_before_save()
    if not old and not doc.is_new() and frappe.db.exists(doc.doctype, doc.name):
        old = frappe.get_doc(doc.doctype, doc.name)
    if _protected(doc) or (old and _protected(old)):
        frappe.throw("از API اختصاصی دستور استفاده کنید.", frappe.PermissionError)


def reject_generic(doc):
    if directive_for(doc):
        frappe.throw("این وظیفه فقط از API دستورات قابل اقدام است.", frappe.PermissionError)
    from asoud_erp.services.request_followup import followup_of

    if doc.doctype == "ASOUD Workflow Task" and followup_of(doc.get("draft_json")):
        frappe.throw("این وظیفه فقط با تأیید یا عدم دریافت تجهیز قابل اقدام است.", frappe.PermissionError)


def communication_query(user=None, *, enforce_share=True):
    from asoud_erp.services.communication_access import query
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.secretariat_letter_access import query as letter_query
    from asoud_erp.services.system_admin import is_system_admin

    raw_user = user or frappe.session.user
    user = frappe.db.escape(raw_user)
    table = "`tabASOUD Internal Communication`"
    personnel = frappe.get_all('Employee', filters={'user_id': raw_user, 'status': 'Active'},
        fields=['name', 'company'])
    companies = set(frappe.get_all('Company', pluck='name')) if is_system_admin(raw_user) else {r.company for r in personnel}
    visible = []
    for company in sorted(companies):
        employees = {row.name for row in personnel if row.company == company}
        if (company_access(company, raw_user) and has_grant(raw_user, company, COMMUNICATION, 'read')
                and (is_system_admin(raw_user) or employees - ended_employees(company, employees))):
            visible.append(frappe.db.escape(company))
    employee_clause = f"{table}.company IN ({','.join(visible) or 'NULL'})"
    if is_system_admin(raw_user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        from asoud_erp.services.security_audit import admin_read
        admin_read(COMMUNICATION, user=raw_user, category='corporate_directives')
        return f"({query(raw_user)} OR ({letter_query(raw_user)}) OR ({table}.communication_type='Directive' AND {employee_clause}))"
    clause = (f"({query(raw_user)} OR ({letter_query(raw_user)}) OR ({table}.communication_type='Directive' AND "
        f"EXISTS (SELECT 1 FROM `tabUser` du WHERE du.name={user} AND du.enabled=1) AND "
        f"{employee_clause} AND "
        f"({table}.sender={user} OR (COALESCE({table}.directive_discarded,0)=0 AND {table}.status!='Draft' AND EXISTS (SELECT 1 FROM "
        f"`tabASOUD Communication Recipient` dr WHERE dr.parent={table}.name AND dr.parenttype='{COMMUNICATION}' AND dr.user={user})))))")
    from asoud_erp.services.request_access import _deny_shared_protected_list

    if enforce_share:
        _deny_shared_protected_list(COMMUNICATION, raw_user, f"{table}.communication_type='Directive' AND NOT {clause}")
    return clause


def raw_communication_query(user=None):
    """Native list/export must not expose recipient rows or the primary executor."""
    actor = user or frappe.session.user
    table = "`tabASOUD Internal Communication`"
    from asoud_erp.services.system_admin import is_system_admin
    if is_system_admin(actor) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return communication_query(actor)
    issuer_only = f"({table}.communication_type!='Directive' OR {table}.sender={frappe.db.escape(actor)})"
    from asoud_erp.services.request_access import _deny_shared_protected_list

    _deny_shared_protected_list(COMMUNICATION, actor, f"NOT {issuer_only}")
    return f"({communication_query(actor)}) AND {issuer_only}"


def recipient_permission(doc, user=None, permission_type=None, ptype=None):
    if doc.parenttype != COMMUNICATION or not doc.parent:
        return None
    if not frappe.db.exists(COMMUNICATION, doc.parent):
        frappe.throw('گیرنده سند معتبر نیست.', frappe.PermissionError)
    parent = frappe.get_doc(COMMUNICATION, doc.parent)
    if parent.communication_type == 'Directive':
        return communication_permission(parent, user, ptype or permission_type)
    return None


def recipient_query(user=None):
    """Deny raw child rows of directives unless the native parent is readable."""
    actor = user or frappe.session.user
    table = '`tabASOUD Communication Recipient`'
    parent = '`tabASOUD Internal Communication`'
    allowed = communication_query(actor, enforce_share=False)
    from asoud_erp.services.system_admin import is_system_admin
    if is_system_admin(actor) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return f"({table}.parenttype!='{COMMUNICATION}' OR {table}.parent IN (SELECT name FROM {parent} WHERE {allowed}))"
    denied = (f"{table}.parenttype='{COMMUNICATION}' AND {table}.parent IN "
              f"(SELECT name FROM {parent} WHERE communication_type='Directive' AND "
              f"(sender!={frappe.db.escape(actor)} OR NOT ({allowed})))")
    from asoud_erp.services.request_access import _deny_shared_protected_list

    _deny_shared_protected_list('ASOUD Communication Recipient', actor, denied)
    return f'NOT ({denied})'


def instance_clause(user=None):
    return ("(COALESCE(`tabASOUD Workflow Instance`.reference_doctype,'') != 'ASOUD Internal Communication' OR "
        "`tabASOUD Workflow Instance`.reference_name IN (SELECT name FROM `tabASOUD Internal Communication` WHERE "
        + communication_query(user) + "))")


def task_clause(user=None):
    from asoud_erp.services.system_admin import is_system_admin
    actor = user or frappe.session.user
    if is_system_admin(actor) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return ("(COALESCE(`tabASOUD Workflow Task`.directive_kind,'')='' OR `tabASOUD Workflow Task`.workflow_instance IN "
                "(SELECT workflow_instance FROM `tabASOUD Internal Communication` WHERE communication_type='Directive' AND "
                + communication_query(actor) + "))")
    user = frappe.db.escape(actor)
    return ("(COALESCE(`tabASOUD Workflow Task`.directive_kind,'')='' OR "
        f"`tabASOUD Workflow Task`.assigned_to={user} OR `tabASOUD Workflow Task`.workflow_instance IN "
        "(SELECT workflow_instance FROM `tabASOUD Internal Communication` WHERE communication_type='Directive' "
        f"AND sender={user}))")


def file_clause(user=None):
    raw_user = user or frappe.session.user
    user = frappe.db.escape(raw_user)
    office = (f"(SELECT CASE WHEN COUNT(DISTINCT defvalue)=1 THEN MIN(defvalue) ELSE NULL END "
              f"FROM `tabDefaultValue` WHERE parent={user} AND defkey='company')")
    scoped = (
        "NOT EXISTS (SELECT 1 FROM `tabASOUD Internal Communication` d WHERE d.communication_type='Directive'"
        " AND ((`tabFile`.attached_to_doctype='ASOUD Internal Communication' AND d.name=`tabFile`.attached_to_name)"
        " OR (`tabFile`.attached_to_doctype='ASOUD Workflow Task' AND d.workflow_instance IN"
        " (SELECT workflow_instance FROM `tabASOUD Workflow Task` WHERE name=`tabFile`.attached_to_name)))"
        f" AND `tabFile`.is_private=1 AND NOT (d.company <=> {office}))"
    )
    return ("(COALESCE(`tabFile`.attached_to_doctype,'') != 'ASOUD Internal Communication' OR "
        "`tabFile`.attached_to_name IN (SELECT name FROM `tabASOUD Internal Communication` WHERE "
        + communication_query(raw_user) + ")) AND (COALESCE(`tabFile`.attached_to_doctype,'') != 'ASOUD Workflow Task' OR "
        "`tabFile`.attached_to_name IN (SELECT name FROM `tabASOUD Workflow Task` WHERE "
        + task_clause(raw_user) + " AND workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE "
        + instance_clause(raw_user) + "))) AND (COALESCE(`tabFile`.attached_to_field,'') != 'directive_pending' OR "
        f"`tabFile`.owner={user}) AND COALESCE(`tabFile`.attached_to_field,'') != 'directive_retired' AND ({scoped})")
