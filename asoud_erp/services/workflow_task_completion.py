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
    if comment is not None and not isinstance(comment, str):
        frappe.throw('توضیح اقدام باید متن باشد.')
    def object_value(value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                frappe.throw('محتوای درخواست معتبر نیست.')
        if value is not None and not isinstance(value, dict):
            frappe.throw('محتوای درخواست باید یک شیء باشد.')
        return value

    values = (action, (comment or '').strip(), object_value(response), assignee,
              object_value(supplementary_values))
    return payload_fingerprint(values)


def payload_fingerprint(values):
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return sha256(payload.encode()).hexdigest()


def completion_change_json(request_id, *, fingerprint=None, result=None):
    """The completion activity's ``change_json``; a ``request_id`` makes a retry idempotent."""
    if not request_id:
        return None
    data = {"request_id": request_id}
    if fingerprint:
        data['fingerprint'] = fingerprint
    if result is not None:
        data['result'] = result
    return json.dumps(data, ensure_ascii=False)


def previous_completion(task_name, request_id, *, fingerprint=None):
    """The stored result of an earlier completion made with the same ``request_id``, or None.

    Only activities written for this exact task are considered, so a ``request_id``
    reused on a different task never returns a foreign result.
    """
    if not request_id:
        return None
    rows = frappe.db.get_values(
        "ASOUD Workflow Activity",
        filters={"workflow_task": task_name, "actor": frappe.session.user},
        fieldname=["workflow_instance", "change_json", "created_on"],
        as_dict=True,
        order_by="created_on desc",
        for_update=True,
    )
    for row in rows:
        try:
            data = json.loads(row.change_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if data.get("request_id") == request_id:
            if not fingerprint or data.get('fingerprint') != fingerprint:
                frappe.throw('این شناسه قبلاً برای محتوای دیگری ثبت شده است.')
            if isinstance(data.get('result'), dict):
                return data['result']
            instance_status = frappe.db.get_value(
                "ASOUD Workflow Instance", row.workflow_instance, "status"
            )
            return {"task": task_name, "instance_status": instance_status}
    return None
