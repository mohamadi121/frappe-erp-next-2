"""Bind formal letters to the existing snapshot-based workflow engine."""

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

import frappe

from asoud_erp.services import secretariat_letter_access as access
from asoud_erp.services import workflow_graph_snapshot

_runtime = ContextVar('formal_letter_runtime', default=False)
_starting = ContextVar('formal_letter_starting', default=None)


def runtime(function):
    @wraps(function)
    def run(*args, **kwargs):
        token = _runtime.set(True)
        try:
            return function(*args, **kwargs)
        finally:
            _runtime.reset(token)
    return run


@contextmanager
def starting(name):
    token = _starting.set(name)
    try:
        yield
    finally:
        _starting.reset(token)


def guard(doc, method=None):
    if doc.doctype not in ('ASOUD Workflow Instance', 'ASOUD Workflow Task', 'ASOUD Workflow Activity'):
        return
    source, _ = access.workflow_source(doc)
    before = doc.get_doc_before_save()
    previous, _ = access.workflow_source(before) if before else (None, None)
    if source is None and previous is None:
        return
    if method == 'on_trash' or not _runtime.get():
        frappe.throw('تغییر گردش نامه فقط از موتور گردش کار مجاز است.', frappe.PermissionError)
    if previous and (source is None or previous.name != source.name):
        frappe.throw(access.DENIED, frappe.PermissionError)
    if doc.doctype == 'ASOUD Workflow Instance' and doc.is_new() and _starting.get() != source.name:
        frappe.throw('گردش نامه باید از عملیات ارجاع همان نامه شروع شود.', frappe.PermissionError)


def eligible_definition(doc, workflow, stages=None):
    """Match the native manual-start policy before advertising or accepting a route."""
    if (workflow.company != doc.company or workflow.target_doctype != access.COMMUNICATION
            or workflow.status != 'Active' or workflow.readiness_status != 'Ready'
            or workflow.get('source_form') or not workflow.has_permission('read')):
        return False
    if doc.letter_state not in ('Draft', 'Registered') or doc.status == 'Cancelled' or doc.void_reason:
        return False
    if doc.letter_direction == 'Incoming' and not doc.official_number:
        return False
    if doc.workflow_instance and frappe.db.get_value('ASOUD Workflow Instance', doc.workflow_instance, 'status') not in (
            'Failed', 'Rejected', 'Cancelled'):
        return False
    stages = stages if stages is not None else frappe.get_all('ASOUD Workflow Stage',
        filters={'workflow_definition': workflow.name}, fields=['stage_type', 'config_json'], limit_page_length=0)
    from asoud_erp.services.secretariat_workflow_guard import KEY

    try:
        configs = [(row.stage_type, json.loads(row.config_json or '{}')) for row in stages]
    except (ValueError, TypeError):
        return False
    if any(not isinstance(config, dict) or KEY in config for _, config in configs):
        return False
    if (doc.letter_direction == 'Outgoing' and not doc.official_number
            and not any(kind == 'Approval' for kind, _ in configs)):
        return False
    start = next((config for kind, config in configs if kind == 'Start'), {})
    roles = set(frappe.get_roles())
    prior = frappe.db.get_value('ASOUD Workflow Instance', {
        'reference_doctype': access.COMMUNICATION, 'reference_name': doc.name,
        'workflow_definition': workflow.name}, 'status', order_by='creation desc')
    if prior and prior not in ('Failed', 'Rejected', 'Cancelled'):
        return False
    if start.get('start_settings_version') == 1:
        restart = bool(prior)
        manager = bool(roles & {'System Manager', 'Accounts Manager'} and workflow.has_permission('write'))
        if start.get('trigger_type') != 'Manual' or (restart and not (manager and start.get('allow_manager_restart'))):
            return False
        return bool(roles.intersection(start.get('initiator_roles', [])) or (restart and manager))
    # Legacy starts cannot restart the same definition and require a native manager role.
    return not prior and bool(roles & {'System Manager', 'HR Manager', 'Accounts Manager',
        'Accounts User', 'Purchase Manager', 'Purchase User'})


def eligible_definitions(doc, search=''):
    if not access.allowed(doc.company, 'correspondence.route') or not access.active_membership(doc.company, doc.secretariat):
        return []
    from asoud_erp.services.office_permission_scope import has_grant

    if not has_grant(frappe.session.user, doc.company, 'ASOUD Workflow Definition', 'read'):
        return []
    rows = frappe.get_list('ASOUD Workflow Definition', filters={'company': doc.company, 'status': 'Active',
        'readiness_status': 'Ready', 'target_doctype': access.COMMUNICATION,
        'workflow_title': ['like', '%' + search + '%']}, fields=['name as id', 'workflow_title as title'],
        order_by='workflow_title,name', limit_page_length=0)
    return [row for row in rows if eligible_definition(doc, frappe.get_doc('ASOUD Workflow Definition', row.id))]


def submit(company, name, revision, definition, request_key, reason=''):
    from asoud_erp.services import secretariat_letters as letters

    def perform():
        # Native runtime locks the definition before creating instance/task rows.
        workflow = frappe.get_doc('ASOUD Workflow Definition', definition, for_update=True)
        if (workflow.company != company or workflow.target_doctype != letters.DT or workflow.status != 'Active'
                or workflow.readiness_status != 'Ready' or not workflow.has_permission('read')):
            frappe.throw('گردش کار فعال و سازگار با مکاتبات این دفتر انتخاب کنید.')
        doc = letters.document(company, name, lock=True)
        letters.revision(doc, revision)
        access.operation(doc, 'correspondence.route')
        if doc.letter_state not in ('Draft', 'Registered') or doc.status == 'Cancelled' or doc.void_reason:
            frappe.throw('نامه در این وضعیت قابل ارسال به گردش کار نیست.')
        letters.validate_recipients(doc)
        if doc.letter_direction == 'Incoming' and not doc.official_number:
            frappe.throw('نامه وارده را پیش از ارجاع ثبت قطعی کنید.')
        if doc.workflow_instance and frappe.db.get_value('ASOUD Workflow Instance', doc.workflow_instance, 'status') == 'Running':
            frappe.throw('نامه هم‌اکنون گردش کار باز دارد.')
        stages = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': definition},
            fields=['stage_type', 'config_json'], limit_page_length=0)
        from asoud_erp.services.secretariat_workflow_guard import forbid_run

        forbid_run(stages)  # Legacy inert links remain inert.
        if not eligible_definition(doc, workflow, stages):
            frappe.throw('گردش کار برای وضعیت نامه یا صلاحیت شروع و شروع مجدد معتبر نیست.', frappe.PermissionError)
        if doc.letter_direction == 'Outgoing' and not doc.official_number and not any(row.stage_type == 'Approval' for row in stages):
            frappe.throw('نامه صادره به گردش کار دارای مرحله تأیید نیاز دارد.')
        from asoud_erp.api.v1.workflow_runtime import start_workflow_instance

        prior = frappe.db.get_value('ASOUD Workflow Instance', {
            'reference_doctype': letters.DT, 'reference_name': doc.name, 'workflow_definition': definition},
            ['name', 'status'], as_dict=True, order_by='creation desc')
        if prior and prior.status not in ('Failed', 'Rejected', 'Cancelled'):
            frappe.throw('اجرای قبلی همین گردش کار هنوز باز است یا با موفقیت خاتمه یافته است.')
        start_config = next((json.loads(row.config_json or '{}') for row in stages if row.stage_type == 'Start'), {})
        restarting = bool(prior and start_config.get('start_settings_version') == 1)
        if doc.workflow_instance and (not isinstance(reason, str) or not reason.strip()):
            frappe.throw('علت شروع مجدد گردش کار را ثبت کنید.')
        note = letters._text(reason, 'علت ارجاع مجدد', 1000, True) or 'ارجاع نامه دبیرخانه'
        # The existing runtime has a 64-character request-id contract. The letter
        # receipt additionally binds the actor, office and complete payload.
        request_id = hashlib.sha256(f'{company}:{frappe.session.user}:{request_key}'.encode()).hexdigest()
        with starting(doc.name):
            result = start_workflow_instance(definition, doc.subject, reference_doctype=letters.DT,
                reference_name=doc.name, reason=note, restart=int(restarting), request_id=request_id)['data']
        if prior and result['name'] == prior.name:
            frappe.throw('گردش کار قبلی قابل شروع مجدد نیست.')
        doc.workflow_instance = result['name']
        if not doc.official_number:
            doc.letter_state = 'Review'
        letters._save(doc)
        letters.event(doc, 'ارجاع به گردش کار')
        on_update(frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance))
        doc.reload()
        return doc

    return letters.mutate(company, 'correspondence.route', request_key, [name, revision, definition] + ([reason] if reason else []), perform)


def require_approved(doc):
    instance = frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance) if doc.workflow_instance else None
    snapshot = workflow_graph_snapshot.load(instance) if instance else None
    if (not instance or not snapshot or instance.status != 'Completed' or instance.reference_doctype != access.COMMUNICATION
            or instance.reference_name != doc.name):
        frappe.throw('تأیید معتبر و تکمیل‌شده برای این نسخه نامه وجود ندارد.')
    approvals = {row['name'] for row in snapshot['stages'] if row['stage_type'] == 'Approval'}
    decisions = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': instance.name,
        'workflow_stage': ['in', list(approvals) or ['']], 'status': 'Completed', 'action': 'Approve'},
        fields=['assigned_to', 'workflow_stage'], limit_page_length=0)
    terminal = frappe.db.get_value('ASOUD Workflow Activity', {'workflow_instance': instance.name,
        'action': 'پایان عملیات'}, 'change_json', order_by='creation desc')
    try:
        ended = json.loads(terminal or '{}').get('end_context', {}).get('outcome') == 'Completed'
    except (ValueError, TypeError, AttributeError):
        ended = False
    if not approvals or not decisions or any(row.assigned_to == doc.sender for row in decisions) or not ended:
        frappe.throw('تأیید مستقل نامه یا سابقه معتبر پایان گردش کار احراز نشد.')


def on_update(instance, method=None):
    source, _ = access.workflow_source(instance)
    if not source or source.workflow_instance != instance.name or source.letter_state != 'Review':
        return
    if instance.status not in ('Completed', 'Rejected', 'Cancelled', 'Failed'):
        return
    from asoud_erp.services import secretariat_letters as letters

    doc = frappe.get_doc(letters.DT, source.name, for_update=True)
    if instance.status == 'Completed':
        # workflow_end.finish inserts its terminal evidence before instance.save.
        require_approved(doc)
        doc.letter_state = 'Approved'
        letters.event(doc, 'تکمیل تأیید نامه؛ شماره رسمی هنوز تخصیص نیافته است.')
    else:
        doc.letter_state = 'Draft'
        letters.event(doc, 'گردش تأیید خاتمه یافت؛ نامه برای بازبینی به پیش‌نویس بازگشت.')
    letters._save(doc)


def blocked_human_workflow(doc, instance=None, *, lock=False):
    """Use the existing frozen human stage and current action eligibility.

    Never stop a waiting/automatic execution: those have their own retry and
    scheduling receipts. No new task engine or legacy marker activation.
    """
    from asoud_erp.services.system_admin import is_system_admin
    from asoud_erp.services.open_tasks import actionable_rows

    if not (doc.workflow_instance and doc.letter_state in ('Review', 'Registered')
            and not doc.void_reason and is_system_admin()
            and not getattr(frappe.local, 'asoud_personnel_representation', None)
            and access.allowed(doc.company, 'correspondence.route')
            and access.readable(doc)
            and access.active_membership(doc.company, doc.secretariat)):
        return False
    instance = instance or frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance)
    if (instance.name != doc.workflow_instance or instance.reference_doctype != access.COMMUNICATION
            or instance.reference_name != doc.name or instance.status != 'Running'
            or not instance.current_stage):
        return False
    definition = frappe.get_doc('ASOUD Workflow Definition', instance.workflow_definition)
    if definition.company != doc.company or not definition.has_permission('write'):
        return False
    stage = workflow_graph_snapshot.require_stage(instance, instance.current_stage)
    if stage.stage_type not in ('User Task', 'Approval'):
        return False
    rows = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': instance.name, 'status': 'Open'},
        fields=['name', 'workflow_instance', 'workflow_stage', 'assigned_to'], limit_page_length=0)
    if lock:
        rows = [frappe.get_doc('ASOUD Workflow Task', row.name, for_update=True) for row in rows]
    for row in rows:
        # Exactly the same record, stage, transfer and current-actor checks as the cartable.
        if actionable_rows([row], row.assigned_to):
            return False
    return True


@runtime
def stop_blocked(company, name, revision, reason, request_key):
    from asoud_erp.services import secretariat_letters as letters
    from frappe.utils import now_datetime

    def perform():
        initial = letters.document(company, name)
        if not initial.workflow_instance:
            frappe.throw('گردش کار باز وجود ندارد.')
        # Workflow task completion locks instance first, then its formal source.
        instance = frappe.get_doc('ASOUD Workflow Instance', initial.workflow_instance, for_update=True)
        doc = letters.document(company, name, lock=True)
        letters.revision(doc, revision)
        access.operation(doc, 'correspondence.route')
        if not blocked_human_workflow(doc, instance, lock=True):
            frappe.throw('توقف فقط برای گردش کار انسانی بلاتکلیف و با مجوز مدیریت مجاز است.', frappe.PermissionError)
        note = letters._text(reason, 'علت توقف', 1000)
        ended = now_datetime()
        frappe.db.set_value('ASOUD Workflow Task', {'workflow_instance': instance.name, 'status': 'Open'},
                            {'status': 'Cancelled', 'completed_on': ended}, update_modified=False)
        frappe.get_doc(dict(doctype='ASOUD Workflow Activity', workflow_instance=instance.name,
            workflow_stage=instance.current_stage, actor=frappe.session.user, action='توقف گردش نامه',
            comment=note, created_on=ended)).insert(ignore_permissions=True)
        instance.status, instance.completed_on = 'Cancelled', ended
        instance.save(ignore_permissions=True)
        on_update(instance)
        doc.reload()
        letters.event(doc, 'توقف گردش کار بلاتکلیف: ' + note)
        return doc

    return letters.mutate(company, 'correspondence.route', request_key, ['stop_blocked', name, revision, reason], perform)
