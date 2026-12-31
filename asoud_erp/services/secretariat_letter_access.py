"""Formal-letter boundaries over the existing communication and action grants."""

from contextlib import contextmanager
from contextvars import ContextVar

import frappe

from asoud_erp.services.communication_access import COMMUNICATION, DENIED, active_user, office
from asoud_erp.services.office_permission_scope import has_action_permission, has_grant
from asoud_erp.services.request_access import company_access
from asoud_erp.services.secretariat_permission_contract import GRANTABLE_ACTIONS, LETTER_ACTIONS
from asoud_erp.services.system_admin import is_system_admin

TABLE = '`tabASOUD Internal Communication`'
DIRECTIONS = ('Incoming', 'Outgoing')
ACTIONS = GRANTABLE_ACTIONS - {'secretariat.task.reassign'}
_writing = ContextVar('asoud_formal_letter_write', default=None)


def ready():
    return frappe.db.has_column(COMMUNICATION, 'letter_direction')


def action_ready(key):
    if key == 'secretariat.task.reassign':
        from asoud_erp.services.workflow_task_recovery import _enabled

        return _enabled()
    return key in ACTIONS and ready()


def formal(doc):
    return doc and doc.get('letter_direction') in DIRECTIONS


def allowed(company, action, user=None):
    user = user or frappe.session.user
    return bool('secretariat.' + action in LETTER_ACTIONS and ready() and active_user(user) and office(user, confidential=True) == company
        and company_access(company, user) and has_grant(user, company, COMMUNICATION, 'read')
        and has_action_permission(user, company, 'secretariat.' + action))


def require(company, action, user=None):
    if not allowed(company, action, user):
        frappe.throw(DENIED, frappe.PermissionError)


def readable(doc, user=None, content=True):
    visible = bool(formal(doc) and allowed(doc.company, 'registration.read', user)
        and (not content or allowed(doc.company, 'correspondence.read', user))
        and (allowed(doc.company, 'correspondence.confidential.read', user) or (
            not doc.confidential and (not doc.get('reply_to') or not frappe.db.exists(COMMUNICATION, {
                'name': doc.reply_to, 'company': doc.company, 'letter_direction': 'Incoming', 'confidential': 1,
            })))))
    if visible and content and doc.confidential:
        from asoud_erp.services.security_audit import admin_read
        admin_read(COMMUNICATION, doc.name, company=doc.company, user=user)
    return visible


def member(company, secretariat, user=None):
    from asoud_erp.services.form_execution.exit import ended_employees

    user = user or frappe.session.user
    if is_system_admin(user):
        return not getattr(frappe.local, 'asoud_personnel_representation', None)
    employees = frappe.db.sql(
        "SELECT e.name FROM `tabASOUD Secretariat Member` m JOIN `tabEmployee` e ON e.name=m.employee "
        "WHERE m.secretariat=%s AND m.status='Active' AND e.company=%s AND e.user_id=%s AND e.status='Active'",
        (secretariat, company, user), pluck=True)
    return bool(set(employees) - ended_employees(company, employees))


def active_membership(company, secretariat, user=None):
    return bool(secretariat and member(company, secretariat, user)
        and frappe.db.exists('ASOUD Secretariat', {'name': secretariat, 'company': company, 'active': 1}))


def registration_allowed(company, direction, mode, user=None):
    user = user or frappe.session.user
    return allowed(company, 'registration.' + direction.lower(), user) and has_grant(user, company, COMMUNICATION, mode)


def require_registration(company, direction, mode):
    if not registration_allowed(company, direction, mode):
        frappe.throw(DENIED, frappe.PermissionError)


def require_member(doc, user=None):
    if not member(doc.company, doc.secretariat, user):
        frappe.throw('عضویت فعال و صلاحیت اقدام در این دبیرخانه احراز نشد.', frappe.PermissionError)


def capabilities(company, secretariat):
    """One live assignment and membership lookup for display. Writes re-evaluate operation()."""
    from asoud_erp.services.office_permission_scope import assigned_actions

    user = frappe.session.user
    checked = assigned_actions(user, company)
    actions = {key.removeprefix('secretariat.'): (checked is None or key in checked)
               for key in LETTER_ACTIONS}
    # The caller already checked registration.read; never turn that assumption into authority.
    if not allowed(company, 'registration.read'):
        return {}
    if not actions['correspondence.read']:
        return {'registration.read': True, 'correspondence.read': False}
    if not active_membership(company, secretariat, user):
        for action in ('registration.incoming', 'registration.outgoing', 'correspondence.route',
                       'delivery.receive', 'delivery.send', 'registration.void', 'correspondence.archive'):
            actions[action] = False
    actions['attachments.read'] &= has_grant(user, company, 'File', 'read')
    actions['attachments.download'] &= actions['attachments.read']
    actions['correspondence.export'] &= actions['correspondence.report']
    return actions


def operation(doc, action, user=None):
    require(doc.company, action, user)
    if not readable(doc, user):
        frappe.throw(DENIED, frappe.PermissionError)
    require_member(doc, user)
    if not frappe.db.exists('ASOUD Secretariat', {'name': doc.secretariat, 'company': doc.company, 'active': 1}):
        frappe.throw('دبیرخانه غیرفعال یا خارج از دفتر جاری است.')


def query(user=None, content=True, *, table=TABLE):
    user = user or frappe.session.user
    company = office(user, confidential=True)
    if not company or not allowed(company, 'registration.read', user) or (
            content and not allowed(company, 'correspondence.read', user)):
        return '1=0'
    from asoud_erp.services.security_audit import admin_read
    if content:
        admin_read(COMMUNICATION, company=company, user=user)
    confidential = ''
    if not allowed(company, 'correspondence.confidential.read', user):
        # A reply identifies its original letter, including through native document reads.
        confidential = (f' AND COALESCE({table}.confidential,0)=0 AND NOT EXISTS (SELECT 1 FROM {TABLE} original '
                        f'WHERE original.name={table}.reply_to AND original.company={table}.company '
                        "AND original.letter_direction='Incoming' AND original.confidential=1)")
    return (f"({table}.company={frappe.db.escape(company)} AND {table}.letter_direction IN ('Incoming','Outgoing')"
            + confidential + ')')


@contextmanager
def writing(doc):
    token = _writing.set(doc)
    try:
        yield
    finally:
        _writing.reset(token)


def service_write(doc):
    return _writing.get() is doc and formal(doc)


def guard(doc, previous, action):
    if action == 'delete' or _writing.get() is not doc:
        frappe.throw('تغییر نامه رسمی فقط از عملیات مجاز دبیرخانه انجام می‌شود.', frappe.PermissionError)
    if previous and (doc.company != previous.company or doc.sender != previous.sender
                     or doc.letter_direction != previous.letter_direction):
        frappe.throw(DENIED, frappe.PermissionError)
    if previous and previous.status == 'Cancelled':
        frappe.throw('پیش‌نویس کنارگذاشته‌شده قابل تغییر نیست.', frappe.PermissionError)
    if previous and previous.get('void_reason') and doc.get('void_reason') != previous.get('void_reason'):
        frappe.throw('دلیل ابطال ثبت رسمی قابل بازنویسی نیست.', frappe.PermissionError)
    if previous and previous.get('official_number'):
        immutable = ('official_number', 'registration_year', 'registered_on', 'registered_by',
                     'letter_register', 'secretariat', 'letter_unit', 'subject', 'content', 'party_type',
                     'party_name', 'reference_number', 'reference_date', 'confidential', 'priority')
        if any(doc.get(field) != previous.get(field) for field in immutable):
            frappe.throw('اطلاعات ثبت قطعی قابل بازنویسی نیست.')


def workflow_source(doc):
    instance = doc if doc.doctype == 'ASOUD Workflow Instance' else (
        frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance) if doc.get('workflow_instance') else None)
    if not instance or instance.reference_doctype != COMMUNICATION or not instance.reference_name:
        return None, None
    source = frappe.get_doc(COMMUNICATION, instance.reference_name)
    return (source, instance) if formal(source) else (None, None)


def workflow_permission(doc, user, raw=False):
    source, instance = workflow_source(doc)
    if source is None:
        return None
    from asoud_erp.services import request_access, request_access_policy

    levels = (request_access_policy.FULL,) if raw else (request_access_policy.FULL, request_access_policy.MASKED)
    return readable(source, user) and request_access.instance_level(instance, user, raw=raw) in levels


def workflow_clause(user):
    if not ready():
        return '1=1'
    from asoud_erp.services.request_access import unlinked_instance_query

    instance = '`tabASOUD Workflow Instance`'
    return (f"({instance}.reference_doctype!='{COMMUNICATION}' OR {instance}.reference_name NOT IN "
        f"(SELECT name FROM {TABLE} WHERE letter_direction IN ('Incoming','Outgoing')) OR "
        f"({instance}.reference_name IN (SELECT name FROM {TABLE} WHERE {query(user)}) "
        f"AND ({unlinked_instance_query(user)})))")


def task_candidate(source, stage, user):
    from asoud_erp.services.secretariat_letters import valid_recipient

    return bool(source.letter_state not in ('Voided', 'Archived') and source.status != 'Cancelled'
        and not source.void_reason and valid_recipient(source.company, user)
        and allowed(source.company, 'correspondence.route', user)
        and readable(source, user) and member(source.company, source.secretariat, user)
        and frappe.db.exists('ASOUD Secretariat', {'name': source.secretariat, 'company': source.company, 'active': 1})
        and (stage.stage_type != 'Approval' or user != source.sender))


def eligible_task_users(instance, stage, users):
    source, _ = workflow_source(instance)
    return [user for user in users if not source or (task_candidate(source, stage, user)
        and (stage.stage_type != 'Approval' or user != instance.started_by))]


def check_task_actor(task):
    source, instance = workflow_source(task)
    if source:
        from asoud_erp.services.workflow_graph_snapshot import require_stage

        if not eligible_task_users(instance, require_stage(instance, task.workflow_stage), [frappe.session.user]):
            frappe.throw('صلاحیت اقدام یا تأیید مستقل نامه احراز نشد.', frappe.PermissionError)


def file_access(file, source, user):
    return (readable(source, user) and allowed(source.company, 'attachments.read', user)
            and allowed(source.company, 'attachments.download', user) and file_visible(file, user))


def file_visible(file, user):
    company = office(user, confidential=True)
    if not company or not has_grant(user, company, 'File', 'read'):
        return False
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        from asoud_erp.services.security_audit import admin_read
        admin_read('File', file.name, company=company, user=user, category='corporate_attachment')
        return True
    return (
        file.owner == user or bool(frappe.db.exists('DocShare', {
            'share_doctype': 'File', 'share_name': file.name, 'user': user, 'read': 1, 'everyone': 0})))
