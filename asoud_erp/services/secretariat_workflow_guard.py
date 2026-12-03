"""Inert stage metadata. It must never become an executable action in phase 6.2."""

import json
from contextlib import contextmanager
from contextvars import ContextVar

import frappe

KEY = 'asoud_secretariat_link'
BLOCKED = 'ارتباط دبیرخانه صرفاً تنظیم غیرعملیاتی است و این گردش‌کار قابل فعال‌سازی یا اجرا نیست.'
_writer = ContextVar('secretariat_link_writer', default=None)
RECOVERY_ACTION = 'Managerial Reassignment'
_recovery_activity = ContextVar('secretariat_recovery_activity', default=None)


@contextmanager
def writing(stage):
    token = _writer.set(stage)
    try:
        yield
    finally:
        _writer.reset(token)


@contextmanager
def writing_recovery_activity(task_name):
    token = _recovery_activity.set(task_name)
    try:
        yield
    finally:
        _recovery_activity.reset(token)


def guard_recovery_activity(doc, *, deleting=False):
    before = doc.get_doc_before_save()
    if doc.action != RECOVERY_ACTION and (not before or before.action != RECOVERY_ACTION):
        return
    if deleting or not doc.is_new() or not doc.workflow_task or _recovery_activity.get() != doc.workflow_task:
        frappe.throw('تاریخچه تعیین تکلیف فقط از مسیر معتبر موتور قابل ثبت است.', frappe.PermissionError)


def guard_stage(doc, config, previous):
    old = json.loads(previous.config_json or '{}') if previous else {}
    if KEY not in old and KEY not in config:
        return
    if _writer.get() is not doc:
        if (not previous or KEY not in old or KEY not in config or old[KEY] != config[KEY]
                or previous.workflow_definition != doc.workflow_definition or previous.stage_type != doc.stage_type):
            frappe.throw('ارتباط دبیرخانه فقط از مسیر تنظیمات دبیرخانه قابل تغییر است.', frappe.PermissionError)


def forbid_run(stages):
    for stage in stages:
        try:
            config = json.loads(stage.get('config_json') or '{}')
        except (TypeError, ValueError):
            continue  # the existing graph validation handles malformed ordinary stages
        if isinstance(config, dict) and KEY in config:
            frappe.throw(BLOCKED, title='SECRETARIAT_WORKFLOW_NOT_OPERATIONAL')
