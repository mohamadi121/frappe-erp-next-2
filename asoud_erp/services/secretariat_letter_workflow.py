"""Bind formal letters to the existing snapshot-based workflow engine."""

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


def submit(company, name, revision, definition, request_key):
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
        if doc.letter_state not in ('Draft', 'Registered'):
            frappe.throw('نامه در این وضعیت قابل ارسال به گردش کار نیست.')
        if doc.letter_direction == 'Incoming' and not doc.official_number:
            frappe.throw('نامه وارده را پیش از ارجاع ثبت قطعی کنید.')
        if doc.workflow_instance and frappe.db.get_value('ASOUD Workflow Instance', doc.workflow_instance, 'status') == 'Running':
            frappe.throw('نامه هم‌اکنون گردش کار باز دارد.')
        stages = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': definition},
            fields=['stage_type', 'config_json'], limit_page_length=0)
        from asoud_erp.services.secretariat_workflow_guard import forbid_run

        forbid_run(stages)  # Legacy inert links remain inert.
        if doc.letter_direction == 'Outgoing' and not doc.official_number and not any(row.stage_type == 'Approval' for row in stages):
            frappe.throw('نامه صادره به گردش کار دارای مرحله تأیید نیاز دارد.')
        from asoud_erp.api.v1.workflow_runtime import start_workflow_instance

        with starting(doc.name):
            result = start_workflow_instance(definition, doc.subject, reference_doctype=letters.DT,
                reference_name=doc.name, reason='ارجاع نامه دبیرخانه', request_id=request_key)['data']
        doc.workflow_instance = result['name']
        if not doc.official_number:
            doc.letter_state = 'Review'
        letters._save(doc)
        letters.event(doc, 'ارجاع به گردش کار')
        on_update(frappe.get_doc('ASOUD Workflow Instance', doc.workflow_instance))
        doc.reload()
        return doc

    return letters.mutate(company, 'correspondence.route', request_key, [name, revision, definition], perform)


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
