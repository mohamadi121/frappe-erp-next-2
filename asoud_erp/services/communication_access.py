"""Record ACL for ordinary internal correspondence. Directive keeps its own policy."""

import frappe

from asoud_erp.services.directive_access import COMMUNICATION, active_user
from asoud_erp.services.office_permission_scope import has_grant

KINDS = {'Internal Letter', 'Request', 'Announcement', 'Report', 'Suggestion'}
SENT = {'Sent', 'Closed', 'Archived'}
DENIED = 'مجوز دسترسی به این مکاتبه احراز نشد.'
TABLE = '`tabASOUD Internal Communication`'


def office(user, *, confidential=False):
    if not active_user(user):
        return None
    values = set(frappe.db.sql("select defvalue from `tabDefaultValue` where parent=%s and defkey='company'",
                               user, pluck=True))
    if len(values) == 1 and all(values):
        return next(iter(values))
    if values or confidential:
        return None
    # Preserve legacy single-office employee access before an office was ever
    # selected. An explicit empty/mismatched selection never falls back.
    companies = set(frappe.get_all('Employee', filters={'user_id': user, 'status': 'Active'},
                                  pluck='company', limit_page_length=0))
    return next(iter(companies)) if len(companies) == 1 else None


def participant(doc, user, action='read', *, for_creation=False):
    from asoud_erp.services.secretariat_letter_access import formal, readable

    if formal(doc):
        return action == 'read' and readable(doc, user, for_creation=for_creation)
    if (doc.communication_type not in KINDS or not active_user(user)
            or (not for_creation and office(user, confidential=bool(doc.confidential)) != doc.company)
            or not doc.company or not has_grant(user, doc.company, COMMUNICATION, action)):
        return False
    from asoud_erp.services.system_admin import is_system_admin
    if action == 'read' and is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        if doc.confidential:
            from asoud_erp.services.security_audit import admin_read
            admin_read(COMMUNICATION, doc.name, company=doc.company, user=user)
        return True
    return doc.sender == user or (action == 'read' and doc.status in SENT and any(
        row.user == user for row in doc.recipients))


def permission(doc, user=None, permission_type=None, ptype=None, **kwargs):
    from asoud_erp.services import secretariat_letter_access as letters

    if letters.formal(doc):
        user = user or frappe.session.user
        action = ptype or permission_type or 'read'
        if action in ('create', 'write') and doc.letter_state == 'Draft' and letters.service_write(doc):
            letters.operation(doc, 'draft.create' if action == 'create' else 'draft.update', user)
            # None preserves native role, User Permission and record restrictions.
            return None
        allowed = letters.readable(doc, user)
        if action in ('write', 'create'):
            allowed = allowed and letters.allowed(doc.company, 'registration.' + doc.letter_direction.lower(), user)
        elif action in ('print', 'report', 'export'):
            allowed = allowed and letters.allowed(doc.company, 'correspondence.' + action, user)
            if action == 'export':
                allowed = allowed and letters.allowed(doc.company, 'correspondence.report', user)
        elif action not in ('read', 'select', 'print', 'report', 'export'):
            allowed = False
        return None if allowed else False
    if doc.communication_type == 'Directive':
        from asoud_erp.services.directive_access import communication_permission

        return communication_permission(doc, user, ptype or permission_type)
    user = user or frappe.session.user
    ptype = ptype or permission_type or 'read'
    if ptype == 'create':
        return None  # Controller validates scope, sender and recipients before insert.
    return None if ptype in ('read', 'select', 'write', 'delete') and participant(
        doc, user, 'read' if ptype == 'select' else ptype) else False


def query(user):
    company = office(user)
    if not company or not has_grant(user, company, COMMUNICATION, 'read'):
        return '1=0'
    safe_user, safe_company = frappe.db.escape(user), frappe.db.escape(company)
    ordinary = ','.join(frappe.db.escape(kind) for kind in sorted(KINDS))
    confidential = '' if office(user, confidential=True) == company else f' AND COALESCE({TABLE}.confidential,0)=0'
    internal = f" AND COALESCE({TABLE}.letter_direction,'')=''" if frappe.db.has_column(COMMUNICATION, 'letter_direction') else ''
    from asoud_erp.services.system_admin import is_system_admin
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        from asoud_erp.services.security_audit import admin_read
        admin_read(COMMUNICATION, company=company, user=user)
        return f"({TABLE}.company={safe_company} AND {TABLE}.communication_type IN ({ordinary}){internal})"
    return (f"({TABLE}.company={safe_company} AND {TABLE}.communication_type IN ({ordinary}){confidential}{internal} AND "
            f"({TABLE}.sender={safe_user} OR ({TABLE}.status IN ('Sent','Closed','Archived') AND EXISTS "
            f"(SELECT 1 FROM `tabASOUD Communication Recipient` cr WHERE cr.parent={TABLE}.name "
            f"AND cr.parenttype='{COMMUNICATION}' AND cr.parentfield='recipients' AND cr.user={safe_user}))))")


def related_file(file):
    if file.attached_to_doctype != COMMUNICATION:
        return None
    if not file.attached_to_name or not frappe.db.exists(COMMUNICATION, file.attached_to_name):
        return False
    doc = frappe.get_doc(COMMUNICATION, file.attached_to_name)
    return None if doc.communication_type == 'Directive' else doc


def file_access(file, user=None, action=None):
    doc = related_file(file)
    if doc is None or doc is False:
        return doc
    user = user or frappe.session.user
    from asoud_erp.services import secretariat_letter_access as letters

    if letters.formal(doc):
        return action in (None, 'read', 'select') and file.is_private and letters.file_access(file, doc, user)
    if action not in (None, 'read', 'select') or not file.is_private or not participant(doc, user):
        return False
    from asoud_erp.services.system_admin import is_system_admin
    if is_system_admin(user) and has_grant(user, doc.company, 'File', 'read'):
        from asoud_erp.services.security_audit import admin_read
        admin_read('File', file.name, company=doc.company, user=user, category='corporate_attachment')
        return True
    # A safe parent grants no implicit attachment right. Use the existing
    # File owner or individual native File share; no share is generated here.
    return file.owner == user or bool(frappe.db.exists('DocShare', {
        'share_doctype': 'File', 'share_name': file.name, 'user': user, 'read': 1, 'everyone': 0,
    }))


def file_query(user):
    file = '`tabFile`'
    uid = frappe.db.escape(user)
    from asoud_erp.services import secretariat_letter_access as letters

    company = office(user, confidential=True)
    scope = query(user)
    if letters.ready() and letters.allowed(company, 'attachments.read', user):
        scope = f'({scope}) OR ({letters.query(user)})'
    from asoud_erp.services.system_admin import is_system_admin
    overseer = is_system_admin(user) and has_grant(user, company, 'File', 'read') and not getattr(frappe.local, 'asoud_personnel_representation', None)
    return (f"(COALESCE({file}.attached_to_doctype,'')!='{COMMUNICATION}' OR "
            f"{file}.attached_to_name IN (SELECT name FROM {TABLE} WHERE communication_type='Directive') OR "
            f"({file}.is_private=1 AND {file}.attached_to_name IN (SELECT name FROM {TABLE} WHERE {scope}) AND "
            f"({int(overseer)}=1 OR {file}.owner={uid} OR EXISTS (SELECT 1 FROM `tabDocShare` sh WHERE "
            f"sh.share_doctype='File' AND sh.share_name={file}.name AND sh.user={uid} AND sh.read=1 AND sh.everyone=0))))")


def ordinary_action(company, action, *, require=False):
    """Additional action gate for managed senders after the existing native and record ACL."""
    from asoud_erp.services import business_permissions
    from asoud_erp.services.office_permission_scope import managed

    if not managed(frappe.session.user):
        return True
    key = 'correspondence.' + action
    if require:
        business_permissions.require(company, key)
        return True
    return business_permissions.allowed(company, key)


def _guard_ordinary_change(doc, previous, action):
    # This gate also covers the legacy HR method and writes through Desk / native REST.
    if doc.status == 'Archived':
        from asoud_erp.services.office_permission_scope import managed

        if managed(frappe.session.user) and (not previous or previous.status not in SENT):
            frappe.throw(DENIED, frappe.PermissionError)
        ordinary_action(doc.company, 'archive', require=True)
    elif action == 'delete' or doc.status == 'Draft':
        ordinary_action(doc.company, 'compose', require=True)
    else:
        ordinary_action(doc.company, 'send', require=True)


def guard_communication(doc, *, action='write'):
    previous = doc.get_doc_before_save()
    from asoud_erp.services import secretariat_letter_access as letters

    if letters.formal(doc) or letters.formal(previous):
        letters.guard(doc, previous, action)
        return
    if any(doc.get(field) for field in ('official_number', 'registered_on', 'letter_state', 'secretariat', 'letter_register')):
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.communication_type == 'Directive' or (previous and previous.communication_type == 'Directive'):
        return  # Existing directive controller hooks own this path.
    user = frappe.session.user
    if action == 'delete' and doc.status in SENT:
        frappe.throw(DENIED, frappe.PermissionError)
    if not participant(doc, user, 'create' if doc.is_new() else action):
        frappe.throw(DENIED, frappe.PermissionError)
    if previous and (previous.sender != doc.sender or previous.company != doc.company
                     or not participant(previous, user, action)):
        frappe.throw(DENIED, frappe.PermissionError)
    _guard_ordinary_change(doc, previous, action)
    if action != 'delete' and any(doc.get(key) != (previous.get(key) if previous else None)
            for key in ('workflow_instance', 'primary_executor', 'issued_on', 'closed_on') if doc.get(key)):
        frappe.throw(DENIED, frappe.PermissionError)
    if previous and previous.status in SENT and (
        action == 'delete' or doc.status not in SENT
        or any(previous.get(field) != doc.get(field) for field in
               ('subject', 'content', 'priority', 'due_date', 'confidential', 'communication_type'))
        or {(row.user, row.recipient_type) for row in previous.recipients}
           != {(row.user, row.recipient_type) for row in doc.recipients}
    ):
        frappe.throw(DENIED, frappe.PermissionError)
    if action != 'delete':
        from asoud_erp.services.request_access import company_access

        old_reads = {row.name: row.read_at for row in previous.recipients} if previous else {}
        if any(row.read_at != old_reads.get(row.name) for row in doc.recipients):
            frappe.throw(DENIED, frappe.PermissionError)
        if any(not active_user(row.user) or not company_access(doc.company, row.user) for row in doc.recipients):
            frappe.throw(DENIED, frappe.PermissionError)


def guard_file(doc, method=None):
    if doc.attached_to_doctype != COMMUNICATION and doc.is_new():
        return
    previous = doc.get_doc_before_save()
    old = related_file(previous) if previous else None
    target = related_file(doc)
    from asoud_erp.services import secretariat_letter_access as letters

    if letters.formal(target):
        from asoud_erp.services.secretariat_letter_files import uploading

        action = uploading(doc)
        if not doc.is_new() or not action:
            frappe.throw('پیوست نامه را از عملیات مجاز همان نامه بارگذاری کنید.', frappe.PermissionError)
        letters.operation(target, action)
        expected = 'Registered' if action.startswith('delivery.') else 'Draft'
        if target.letter_state != expected or not doc.is_private or method == 'on_trash':
            frappe.throw(DENIED, frappe.PermissionError)
        if old and any(previous.get(field) != doc.get(field) for field in
                       ('attached_to_doctype', 'attached_to_name', 'file_url', 'is_private', 'owner')):
            frappe.throw(DENIED, frappe.PermissionError)
        return
    if old:
        fields = ('attached_to_doctype', 'attached_to_name', 'file_url', 'is_private', 'owner')
        if method != 'on_trash' and any(previous.get(field) != doc.get(field) for field in fields):
            frappe.throw(DENIED, frappe.PermissionError)
    if target is False or (target and (not doc.is_private or not participant(target, frappe.session.user, 'write'))):
        frappe.throw(DENIED, frappe.PermissionError)
    if target:
        ordinary_action(target.company, 'compose' if target.status == 'Draft' else 'send', require=True)


def guard_share(doc, method=None):
    if doc.share_doctype in ('ASOUD Workflow Instance', 'ASOUD Workflow Task', 'ASOUD Workflow Activity'):
        from asoud_erp.services.secretariat_letter_access import workflow_source

        if doc.share_name and workflow_source(frappe.get_doc(doc.share_doctype, doc.share_name))[0]:
            frappe.throw(DENIED, frappe.PermissionError)
    from asoud_erp.services.directive_history_access import protected

    if protected(doc.share_doctype, doc.share_name):
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.share_doctype == "Notification Log":
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.share_doctype == "Note":
        from asoud_erp.services.announcement_access import PREFIX

        if frappe.db.has_column("Note", PREFIX) and frappe.db.get_value("Note", doc.share_name, PREFIX):
            frappe.throw(DENIED, frappe.PermissionError)
    if doc.share_doctype != COMMUNICATION:
        return
    kind = frappe.db.get_value(COMMUNICATION, doc.share_name, 'communication_type')
    if kind in KINDS:
        # Frappe may fall back to DocShare *after* a controller permission denies.
        # It is not the audience contract for ordinary letters.
        frappe.throw(DENIED, frappe.PermissionError)


def linked_notification(doc):
    if doc.document_type != COMMUNICATION:
        return False
    kind = frappe.db.get_value(COMMUNICATION, doc.document_name, 'communication_type')
    return kind != 'Directive'


def notification_query(user=None):
    """Raw logs cannot use recipient ownership to bypass the referenced record ACL."""
    from asoud_erp.services import request_access
    from asoud_erp.services.announcement_access import query as announcement_query
    from asoud_erp.services.open_tasks import instance_office_clause

    user = user or frappe.session.user
    if not active_user(user):
        return "1=0"
    company = office(user)
    actor = frappe.db.escape(user)
    sources = {"Note": announcement_query(user, company)}
    if company and request_access.company_access(company, user):
        selected = frappe.db.escape(company)
        params = {}
        scoped_instance = instance_office_clause(user, params, company).replace("%(company)s", selected)
        instance = (request_access.instance_query(user) or "1=1") + " AND " + scoped_instance
        sources.update({
            "ASOUD Workflow Instance": instance,
            "ASOUD Workflow Task": (request_access.task_query(user) or "1=1") +
                " AND workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE " + scoped_instance + ")",
            "ASOUD Workflow Request": (request_access.request_query(user) or "1=1") + " AND company=" + selected,
            "ASOUD Form Entry": (request_access.form_entry_query(user) or "1=1") + " AND company=" + selected,
            "Event": "owner=" + actor + " AND status!='Cancelled' AND name IN "
                "(SELECT event FROM `tabASOUD Calendar Scope` WHERE user=" + actor +
                " AND company=" + selected + " AND active=1)",
        })
    table = "`tabNotification Log`"
    branches = [f"({table}.document_type={frappe.db.escape(kind)} AND {table}.document_name IN "
                f"(SELECT name FROM `tab{kind}` WHERE {clause}))" for kind, clause in sources.items()]
    # Correspondence and other document types use the checked app projection.
    # In particular, legacy correspondence subjects must never reach raw REST.
    clause = f"({table}.for_user={actor} AND (" + " OR ".join(branches) + "))"
    request_access._deny_shared_protected_list("Notification Log", user, "NOT " + clause)
    return clause


def notification_permission(doc, user=None, permission_type=None, ptype=None):
    action = ptype or permission_type or 'read'
    user = user or frappe.session.user
    if action in ('read', 'select', 'print', 'email', 'export', 'report', 'write', 'delete'):
        from asoud_erp.services.daily_work import notification_target

        if linked_notification(doc):
            frappe.throw(DENIED, frappe.PermissionError)
        try:
            target = notification_target(doc, user)
        except (frappe.DoesNotExistError, frappe.PermissionError):
            target = None
        if not target or not target['full']:
            frappe.throw(DENIED, frappe.PermissionError)
        return None
    return None


def notification_guard(doc, method=None):
    kind = doc.document_type or ""
    scoped = kind.startswith("ASOUD ") or kind == "Note" or (kind == "Event" and frappe.db.exists(
        "ASOUD Calendar Scope", {"event": doc.document_name}))
    if scoped:
        from asoud_erp.services.daily_work import notification_target
        from asoud_erp.services.directive_access import notification_creation_target

        target = notification_creation_target(doc, doc.for_user) or notification_target(doc, doc.for_user, for_creation=True)
        if not target:
            frappe.throw("گیرنده به مقصد اعلان دسترسی ندارد.", frappe.PermissionError)
        if not target['full']:
            doc.subject = doc.title = "رویداد جدید"
            doc.email_content = doc.description = doc.link = None
    if linked_notification(doc):
        if (not frappe.db.exists(COMMUNICATION, doc.document_name)
                or not participant(frappe.get_doc(COMMUNICATION, doc.document_name), doc.for_user, for_creation=True)):
            frappe.throw(DENIED, frappe.PermissionError)
        doc.subject = doc.title = 'یک مکاتبه برای شما در دسترس است.'
        doc.email_content = doc.description = None
        # Keep record IDs on the server for rechecking access. This hook does
        # not emit a new push, email, SMS or post-commit event.


def notify_communication(doc, method=None):
    """One native notice per recipient on the initial sent transition."""
    previous = doc.get_doc_before_save()
    if doc.communication_type not in KINDS or doc.status not in SENT or (previous and previous.status in SENT):
        return
    from asoud_erp.services.daily_work import insert_notification

    for user in sorted({row.user for row in doc.recipients if row.user and row.user != doc.sender}):
        insert_notification({
            "doctype": "Notification Log", "type": "Alert", "for_user": user,
            "from_user": doc.sender, "document_type": COMMUNICATION, "document_name": doc.name,
            "subject": "یک مکاتبه برای شما در دسترس است.",
        })
