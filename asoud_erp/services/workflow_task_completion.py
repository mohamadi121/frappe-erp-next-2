"""Idempotent completion of a workflow task (network-retry safety).

A client that loses the connection after the server has already applied a decision
re-sends the same ``request_id``. Instead of failing on the already-completed task,
the server returns the original outcome. The ``request_id`` is stored on the
completion activity so a retry can find it.
"""
import json
from hashlib import sha256

import frappe


def completion_fingerprint(action, comment=None, response=None, assignee=None, supplementary_values=None):
    # JSON strings and objects are transport variants, not different decisions.
    # Missing response remains distinct: it means "use the saved draft".
    def object_value(value):
        return json.loads(value) if isinstance(value, str) else value

    values = [action, (comment or '').strip(), object_value(response),
              assignee or None, object_value(supplementary_values)]
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return sha256(payload.encode()).hexdigest()


def receipt_name(task, request_id):
    return 'task-' + sha256(f'{frappe.session.user}|{task}|{request_id}'.encode()).hexdigest()[:40]


def completion_change_json(request_id, *, fingerprint=None):
    """The completion activity's ``change_json``; a ``request_id`` makes a retry idempotent."""
    if not request_id:
        return None
    data = {"request_id": request_id}
    if fingerprint:
        data['fingerprint'] = fingerprint
    return json.dumps(data, ensure_ascii=False)


def previous_completion(task_name, request_id, *, fingerprint=None):
    """The stored result of an earlier completion made with the same ``request_id``, or None.

    Only activities written for this exact task are considered, so a ``request_id``
    reused on a different task never returns a foreign result.
    """
    if not request_id:
        return None
    # A locking/current read sees a receipt committed while this transaction
    # waited for the instance lock (ordinary reads may retain an older snapshot).
    stored = frappe.db.get_value('ASOUD Workflow Activity', receipt_name(task_name, request_id),
        ['workflow_instance', 'change_json', 'created_on'], as_dict=True, for_update=True)
    rows = [stored] if stored else frappe.get_all(
        "ASOUD Workflow Activity",
        filters={"workflow_task": task_name, "actor": frappe.session.user},
        fields=["workflow_instance", "change_json", "created_on"],
        order_by="created_on desc",
        limit_page_length=0,
    )
    for row in rows:
        try:
            data = json.loads(row.change_json or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("request_id") == request_id:
            if fingerprint and data.get('fingerprint') != fingerprint:
                frappe.throw('این شناسه قبلاً برای محتوای دیگری ثبت شده است.')
            if isinstance(data.get('result'), dict):
                return data['result']
            frappe.throw('نتیجهٔ ثبت‌شدهٔ این درخواست قدیمی کامل نیست؛ وضعیت وظیفه و سوابق را تازه کنید.')

    return None


def completion_result(receipt, result):
    if receipt and receipt.change_json:
        data = json.loads(receipt.change_json)
        data['result'] = result
        receipt.change_json = json.dumps(data, ensure_ascii=False)
        receipt.save(ignore_permissions=True)
    return result
