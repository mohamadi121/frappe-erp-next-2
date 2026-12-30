"""Current-record authorization over native immutable correspondence events."""

from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.utils import get_system_timezone, strip_html

from asoud_erp.services.communication_access import COMMUNICATION, ordinary_action
from asoud_erp.services.directive_paging import site_iso_datetime

_writing = ContextVar('correspondence_history_write', default=None)


@contextmanager
def writing(name):
    token = _writing.set(name)
    try:
        yield
    finally:
        _writing.reset(token)


def guard(doc, method=None):
    if doc.comment_type not in ('Info', 'Comment'):
        return  # Native attachment logs are excluded from this history projection.
    if doc.reference_doctype != COMMUNICATION or not doc.reference_name:
        return
    kind = frappe.db.get_value(COMMUNICATION, doc.reference_name, 'communication_type')
    if kind == 'Directive':
        return  # The existing directive audit writer owns this path.
    if method == 'on_trash' or not doc.is_new() or _writing.get() != doc.reference_name:
        frappe.throw('رویداد مکاتبه فقط از عملیات همان نامه ثبت می‌شود.', frappe.PermissionError)


def history(company, name, start=0):
    from asoud_erp.services import correspondence, secretariat_letter_access, secretariat_letters

    if type(start) is not int or not 0 <= start <= 1000000:
        frappe.throw('شماره صفحه معتبر نیست.')
    raw = frappe.get_doc(COMMUNICATION, name) if frappe.db.exists(COMMUNICATION, name) else None
    if raw and secretariat_letter_access.formal(raw):
        secretariat_letters.document(company, name)
        secretariat_letter_access.require(company, 'correspondence.history.read')
    else:
        correspondence.document(company, name)
    rows = frappe.db.sql("""
        SELECT name, creation, owner, content, event_kind FROM (
            SELECT name, creation, owner, content, 'comment' AS event_kind FROM `tabComment`
            WHERE reference_doctype=%(dt)s AND reference_name=%(name)s AND comment_type IN ('Info','Comment')
            UNION ALL
            SELECT name, creation, owner, '' AS content, 'version' AS event_kind FROM `tabVersion`
            WHERE ref_doctype=%(dt)s AND docname=%(name)s
        ) events ORDER BY creation DESC, name DESC LIMIT 31 OFFSET %(start)s
    """, {'dt': COMMUNICATION, 'name': name, 'start': start}, as_dict=True)
    users = {r.name: r.full_name for r in frappe.get_all('User', filters={
        'name': ['in', list({row.owner for row in rows}) or ['']]}, fields=['name', 'full_name'])}
    return {'company': company, 'items': [{'id': row.name, 'at': site_iso_datetime(row.creation, get_system_timezone()),
        'actor': users.get(row.owner) or 'کاربر', 'kind': row.event_kind,
        'text': 'ویرایش نامه' if row.event_kind == 'version' else strip_html(row.content or '')} for row in rows[:30]],
        'next_start': start + 30 if len(rows) > 30 else None}


def reply(company, name, text, request_key):
    import hashlib
    import html
    import json
    import re

    from asoud_erp.services import correspondence
    from asoud_erp.services.action_permissions import atomic

    actor = correspondence.office(company, 'write')
    if not isinstance(text, str) or not text.strip() or len(text) > 10000:
        frappe.throw('پاسخ باید متن حداکثر ده هزار نویسه باشد.')
    if not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', request_key):
        frappe.throw('شناسه درخواست معتبر نیست.')
    key = 'reply-' + hashlib.sha256(f'{actor}:{request_key}'.encode()).hexdigest()
    digest = hashlib.sha256(json.dumps([company, name, text]).encode()).hexdigest()
    with atomic('correspondence_reply'):
        frappe.db.sql('SELECT name FROM tabUser WHERE name=%s FOR UPDATE', actor)
        doc = correspondence.document(company, name, lock=True)
        ordinary_action(company, 'reply', require=True)
        existing = frappe.db.get_value('ASOUD API Request', key, ['method', 'payload_hash'], as_dict=True)
        if existing:
            if existing.method != 'correspondence.reply' or existing.payload_hash != digest:
                frappe.throw('شناسه درخواست با اطلاعات متفاوت تکرار شده است.')
            return {'company': company, 'id': name}
        if doc.status not in ('Sent', 'Closed'):
            frappe.throw('پاسخ فقط برای مکاتبه ارسال‌شده و بایگانی‌نشده مجاز است.')
        with writing(name):
            doc.add_comment('Comment', html.escape(text.strip()))
        frappe.get_doc(dict(doctype='ASOUD API Request', request_key=key, method='correspondence.reply',
            payload_hash=digest, status='Completed', response_json=json.dumps({'id': name}))).insert(ignore_permissions=True)
        return {'company': company, 'id': name}
