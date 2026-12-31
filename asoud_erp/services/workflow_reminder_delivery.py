"""Bounded retry bookkeeping for the two existing workflow reminder schedulers."""

from datetime import timedelta

import frappe
from frappe.utils import get_datetime, now_datetime

MAX_ATTEMPTS = 5


def filters(current):
    return {"reminder_attempts": ["<", MAX_ATTEMPTS]}, [
        ["reminder_retry_after", "is", "not set"],
        ["reminder_retry_after", "<=", current],
    ]


def ready(task, current):
    return (task.status == "Open" and not task.reminder_sent_on and task.reminder_on and task.due_on
            and get_datetime(task.reminder_on) <= current < get_datetime(task.due_on)
            and int(task.get("reminder_attempts") or 0) < MAX_ATTEMPTS
            and (not task.get("reminder_retry_after") or get_datetime(task.reminder_retry_after) <= current))


def failure(task, current):
    """The caller holds the task lock. Do not write a success timestamp."""
    if not ready(task, current):
        return
    attempts = int(task.get("reminder_attempts") or 0) + 1
    task.db_set({"reminder_attempts": attempts,
                 "reminder_retry_after": current + timedelta(minutes=min(60, 2 ** attempts))},
                update_modified=False)


def failure_after_rollback(name):
    """A failed insert was rolled back; re-lock and count only a still-due attempt."""
    frappe.db.savepoint("workflow_reminder_retry")
    try:
        task = frappe.get_doc("ASOUD Workflow Task", name, for_update=True)
        failure(task, now_datetime())
    except Exception:
        frappe.db.rollback(save_point="workflow_reminder_retry")
        frappe.log_error(title=f"Workflow reminder retry bookkeeping failed for task {name}")
