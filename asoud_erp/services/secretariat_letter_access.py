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


def allowed(company, action, user=None, *, for_creation=False):
    user = user or frappe.session.user
    native = {'draft.create': 'create', 'draft.update': 'write'}.get(action, 'read')
    if action == 'draft.update' and not (
            allowed(company, 'registration.read', user) and allowed(company, 'correspondence.read', user)):
        return False
    return bool('secretariat.' + action in LETTER_ACTIONS and ready() and active_user(user) and (for_creation or office(user, confidential=True) == company)
        and company_access(company, user) and has_grant(user, company, COMMUNICATION, native)
        and has_action_permission(user, company, 'secretariat.' + action))


def require(company, action, user=None):
    if not allowed(company, action, user):
        frappe.throw(DENIED, frappe.PermissionError)


def delivery_action(doc, kind):
    if doc.letter_direction == 'Incoming' and kind == 'Received':
        return 'delivery.receive'
    if doc.letter_direction == 'Outgoing' and kind in ('Sent', 'Failed'):
        return 'delivery.send'
    frappe.throw('نوع رویداد تحویل با جهت نامه مطابقت ندارد.', frappe.PermissionError)


def readable(doc, user=None, content=True, *, for_creation=False):
    visible = bool(formal(doc) and allowed(doc.company, 'registration.read', user, for_creation=for_creation)
        and covered(doc)
        and record_scope(doc, user)
        and (not content or allowed(doc.company, 'correspondence.read', user, for_creation=for_creation))
        and confidential_allowed(doc, user, for_creation=for_creation))
    if visible and content and doc.confidential:
        from asoud_erp.services.security_audit import admin_read
        admin_read(COMMUNICATION, doc.name, company=doc.company, user=user)
    return visible


def confidential_allowed(doc, user=None, *, for_creation=False):
    return bool(allowed(doc.company, 'correspondence.confidential.read', user, for_creation=for_creation) or (
        not doc.confidential and (not doc.get('reply_to') or not frappe.db.exists(COMMUNICATION, {
            'name': doc.reply_to, 'company': doc.company, 'letter_direction': 'Incoming', 'confidential': 1,
        }))))


def member(company, secretariat=None, user=None):
    from asoud_erp.services.form_execution.exit import ended_employees

    user = user or frappe.session.user
    if is_system_admin(user):
        return not getattr(frappe.local, 'asoud_personnel_representation', None)
    employees = frappe.db.sql(
        "SELECT e.name FROM `tabASOUD Secretariat Member` m JOIN `tabEmployee` e ON e.name=m.employee "
        "JOIN `tabASOUD Secretariat` s ON s.name=m.secretariat AND s.company=e.company AND s.active=1 "
        "WHERE m.status='Active' AND e.company=%s AND e.user_id=%s AND e.status='Active'"
        + (" AND m.secretariat=%s" if secretariat else ''),
        (company, user, secretariat) if secretariat else (company, user), pluck=True)
    return bool(set(employees) - ended_employees(company, employees))


def record_scope(doc, user=None):
    """Existing personal recipient/sender scope or active secretariat membership."""
    user = user or frappe.session.user
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return True
    return bool(doc.sender == user or any(row.user == user for row in doc.get('recipients', []))
                or member(doc.company, doc.secretariat, user))


def scope_clause(company, user, table, *, record_scope_exact=False):
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return '1=1'
    from asoud_erp.services.form_execution.exit import ended_employees

    candidates = frappe.get_all('Employee', filters={'company': company, 'user_id': user,
        'status': 'Active'}, pluck='name', limit_page_length=0)
    eligible = sorted(set(candidates) - ended_employees(company, candidates))
    if record_scope_exact and is_system_admin(user):
        # Represented site administrators do not inherit secretariat membership in member().
        eligible = []
    employees = ','.join(frappe.db.escape(name) for name in eligible) or "''"
    actor = frappe.db.escape(user)
    return (f"({table}.sender={actor} OR EXISTS (SELECT 1 FROM `tabASOUD Communication Recipient` recipient "
        f"WHERE recipient.parent={table}.name AND recipient.parenttype='{COMMUNICATION}' "
        f"AND recipient.parentfield='recipients' AND recipient.user={actor}) OR EXISTS "
        "(SELECT 1 FROM `tabASOUD Secretariat Member` member JOIN `tabASOUD Secretariat` secretary "
        f"ON secretary.name=member.secretariat WHERE member.secretariat={table}.secretariat "
        f"AND secretary.company={table}.company AND secretary.active=1 AND member.status='Active' "
        f"AND member.employee IN ({employees})))")


def require_member(doc, user=None):
    if not member(doc.company, doc.secretariat, user):
        frappe.throw('عضویت فعال و صلاحیت اقدام در این دبیرخانه احراز نشد.', frappe.PermissionError)


def coverage_clause(table):
    # Letters have a Department reference, but no authoritative Branch reference.
    # Legacy branch coverage cannot be inferred from sender or current employee.
    return ("EXISTS (SELECT 1 FROM `tabASOUD Secretariat` coverage_secretary "
        f"WHERE coverage_secretary.name={table}.secretariat AND coverage_secretary.company={table}.company "
        "AND coverage_secretary.active=1 AND (coverage_secretary.coverage='Company' OR "
        "(coverage_secretary.coverage='Selected' AND EXISTS (SELECT 1 FROM `tabDepartment` unit "
        f"WHERE unit.name={table}.letter_unit AND unit.company={table}.company AND unit.disabled=0) "
        "AND EXISTS (SELECT 1 FROM `tabASOUD Secretariat Coverage` coverage_unit "
        "WHERE coverage_unit.parent=coverage_secretary.name AND coverage_unit.parenttype='ASOUD Secretariat' "
        f"AND coverage_unit.department={table}.letter_unit AND COALESCE(coverage_unit.branch,'')=''))))")


def scope_issue(company, secretariat):
    if not secretariat or frappe.db.get_value('ASOUD Secretariat',
            {'name': secretariat, 'company': company}, 'coverage') != 'Selected':
        return None
    rows = frappe.get_all('ASOUD Secretariat Coverage', filters={
        'parent': secretariat, 'parenttype': 'ASOUD Secretariat'}, fields=['department', 'branch'])
    if any(row.branch for row in rows) and not any(row.department and not row.branch for row in rows):
        return 'پوشش این دبیرخانه فقط به شعبه قدیمی وابسته است؛ نامه مرجع شعبه معتبر ندارد و این محدوده نیازمند بررسی است.'
    return None


def covered(doc):
    # Use the same predicate for unsaved drafts, detail and list/count boundaries.
    return bool(frappe.db.sql('SELECT 1 FROM (SELECT %s AS company, %s AS secretariat, '
        '%s AS letter_unit) current_letter WHERE ' + coverage_clause('current_letter'),
        (doc.company, doc.secretariat, doc.get('letter_unit'))))


def capabilities(company, secretariat):
    """Display requires the same native and action gates as the live operations."""
    user = frappe.session.user
    actions = {key.removeprefix('secretariat.'): allowed(company, key.removeprefix('secretariat.'), user)
               for key in LETTER_ACTIONS}
    if scope_issue(company, secretariat):
        return {key: False for key in actions}
    if not allowed(company, 'registration.read') or not allowed(company, 'correspondence.read'):
        actions = {key: value if key in ('draft.create', 'draft.update') else False for key, value in actions.items()}
        actions['registration.read'] = allowed(company, 'registration.read')
    if not (member(company, secretariat, user) and (not secretariat or frappe.db.exists(
            'ASOUD Secretariat', {'name': secretariat, 'company': company, 'active': 1}))):
        for action in ('registration.incoming', 'registration.outgoing', 'correspondence.route',
                       'delivery.receive', 'delivery.send', 'registration.void', 'correspondence.archive',
                       'draft.create', 'draft.update', 'attachments.upload'):
            actions[action] = False
    actions['attachments.download'] &= actions['attachments.read']
    actions['correspondence.export'] &= actions['correspondence.report']
    return actions


def operation(doc, action, user=None):
    require(doc.company, action, user)
    if not covered(doc):
        frappe.throw('حوزه فعالیت معتبر این نامه احراز نشد؛ پوشش شعبه قدیمی نیازمند بررسی است.', frappe.PermissionError)
    user = user or frappe.session.user
    draft = action in ('draft.create', 'draft.update')
    if draft:
        if (doc.letter_state != 'Draft' or (doc.sender != user and not is_system_admin(user))
                or (action == 'draft.update' and not readable(doc, user))
                or not confidential_allowed(doc, user)):
            frappe.throw(DENIED, frappe.PermissionError)
    elif not readable(doc, user):
        frappe.throw(DENIED, frappe.PermissionError)
    require_member(doc, user)
    if not frappe.db.exists('ASOUD Secretariat', {'name': doc.secretariat, 'company': doc.company, 'active': 1}):
        frappe.throw('دبیرخانه غیرفعال یا خارج از دفتر جاری است.')


def query(user=None, content=True, *, table=TABLE, record_scope_exact=False):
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
            + confidential + ' AND ' + coverage_clause(table) + ' AND ' + scope_clause(company, user, table, record_scope_exact=record_scope_exact) + ')')


def notification_readable_names(names, company, user):
    """Batch the same live coverage, record scope and confidential reply rules as readable()."""
    if not names or not company or not ready():
        return set()
    rows = frappe.db.sql("SELECT name, confidential FROM " + TABLE
        + " WHERE name IN %s AND company=%s AND (" + query(user, record_scope_exact=True) + ")",
        (tuple(names), company), as_dict=True)
    from asoud_erp.services.security_audit import admin_read
    for row in rows:
        if row.confidential:
            admin_read(COMMUNICATION, row.name, company=company, user=user)
    return {row.name for row in rows}


@contextmanager
def writing(doc):
    token = _writing.set(doc)
    try:
        yield
    finally:
        _writing.reset(token)


def service_write(doc):
    return _writing.get() is doc and formal(doc)


def check_draft_permission(doc, action):
    """Keep Frappe role and record User Permission checks on bounded draft paths."""
    if action not in ('draft.create', 'draft.update'):
        frappe.throw(DENIED, frappe.PermissionError)
    operation(doc, action)
    previous = doc.flags.get('ignore_permissions')
    try:
        doc.flags.ignore_permissions = False
        with writing(doc):
            doc.check_permission('create' if action == 'draft.create' else 'write')
    finally:
        doc.flags.ignore_permissions = previous


def guard(doc, previous, action):
    if action == 'delete' or _writing.get() is not doc:
        frappe.throw('تغییر نامه رسمی فقط از عملیات مجاز دبیرخانه انجام می‌شود.', frappe.PermissionError)
    if previous and (doc.company != previous.company or doc.sender != previous.sender
                     or doc.letter_direction != previous.letter_direction):
        frappe.throw(DENIED, frappe.PermissionError)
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


def workflow_permission(doc, user, raw=False, *, for_creation=False):
    source, instance = workflow_source(doc)
    if source is None:
        return None
    from asoud_erp.services import request_access, request_access_policy

    levels = (request_access_policy.FULL,) if raw else (request_access_policy.FULL, request_access_policy.MASKED)
    return readable(source, user, for_creation=for_creation) and request_access.instance_level(instance, user, raw=raw) in levels


def workflow_clause(user):
    if not ready():
        return '1=1'
    from asoud_erp.services.request_access import unlinked_instance_query

    instance = '`tabASOUD Workflow Instance`'
    return (f"({instance}.reference_doctype!='{COMMUNICATION}' OR {instance}.reference_name NOT IN "
        f"(SELECT name FROM {TABLE} WHERE letter_direction IN ('Incoming','Outgoing')) OR "
        f"({instance}.reference_name IN (SELECT name FROM {TABLE} WHERE {query(user)}) "
        f"AND ({unlinked_instance_query(user)})))")


def check_task_actor(task):
    source, instance = workflow_source(task)
    if source:
        operation(source, 'correspondence.route')
        if source.letter_state in ('Voided', 'Archived'):
            frappe.throw('این نامه دیگر قابل اقدام نیست.')
        from asoud_erp.services.workflow_graph_snapshot import require_stage

        if source.sender == frappe.session.user and require_stage(instance, task.workflow_stage).stage_type == 'Approval':
            frappe.throw('تأیید نامه توسط ایجادکننده آن مجاز نیست.', frappe.PermissionError)


def file_access(file, source, user):
    return (readable(source, user) and allowed(source.company, 'attachments.read', user)
            and allowed(source.company, 'attachments.download', user) and file_visible(file, user))


def file_visible(file, user):
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        company = office(user, confidential=True)
        if company and has_grant(user, company, 'File', 'read'):
            from asoud_erp.services.security_audit import admin_read
            admin_read('File', file.name, company=company, user=user, category='corporate_attachment')
            return True
    return (
        file.owner == user or bool(frappe.db.exists('DocShare', {
            'share_doctype': 'File', 'share_name': file.name, 'user': user, 'read': 1, 'everyone': 0})))
