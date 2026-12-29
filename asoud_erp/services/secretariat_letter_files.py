"""Private native File uploads, with content checks before storage."""

import base64
import hashlib
from contextvars import ContextVar
from pathlib import Path

import frappe

from asoud_erp.services import secretariat_letter_access as access
from asoud_erp.services import secretariat_letters as letters
from asoud_erp.services.workflow_attachment_content import content_matches_extension

_creating = ContextVar('formal_letter_file', default=None)
MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.docx', '.xlsx'}


def uploading(file):
    current = _creating.get()
    return current[1] if current and current[0] is file else None


def upload(company, name, filename, content_base64, key, purpose='attachment'):
    if purpose not in ('attachment', 'delivery'):
        frappe.throw('نوع پیوست معتبر نیست.')
    if not isinstance(filename, str) or not isinstance(content_base64, str):
        frappe.throw('نام و محتوای فایل معتبر نیست.')
    safe = Path(filename.replace('\\', '/')).name
    if not safe or len(safe) > 140:
        frappe.throw('نام فایل معتبر نیست یا بیش از حد طولانی است.')
    extension = Path(safe).suffix.lower()
    if extension not in EXTENSIONS or len(content_base64) > MAX_BYTES * 4 // 3 + 4:
        frappe.throw('نوع یا حجم فایل مجاز نیست.')
    try:
        content = base64.b64decode(content_base64, validate=True)
    except (ValueError, TypeError):
        frappe.throw('محتوای فایل معتبر نیست.')
    if not content or len(content) > MAX_BYTES or not content_matches_extension(content, extension):
        frappe.throw('محتوای فایل با نوع یا حجم مجاز مطابقت ندارد.')
    initial = letters.document(company, name)
    action = 'registration.' + initial.letter_direction.lower()
    if purpose == 'delivery':
        action = 'delivery.receive' if access.allowed(company, 'delivery.receive') else 'delivery.send'

    def perform():
        doc = letters.document(company, name, lock=True)
        access.operation(doc, action)
        access.require(company, 'attachments.read')
        if doc.letter_state != ('Draft' if purpose == 'attachment' else 'Registered'):
            frappe.throw('وضعیت نامه برای افزودن این نوع پیوست معتبر نیست.')
        count = frappe.db.count('File', {'attached_to_doctype': letters.DT, 'attached_to_name': name})
        maximum = frappe.get_meta(letters.DT).max_attachments or 10
        if count >= maximum:
            frappe.throw('تعداد پیوست‌ها بیش از حد مجاز است.')
        file = frappe.get_doc(dict(doctype='File', file_name=safe, content=content, is_private=1,
            attached_to_doctype=letters.DT, attached_to_name=name))
        token = _creating.set((file, action))
        try:
            file.insert(ignore_permissions=True)
        finally:
            _creating.reset(token)
        if (not file.is_private or not (file.file_url or '').startswith('/private/files/')
                or frappe.db.get_value('File', {'file_url': file.file_url, 'name': ['!=', file.name]},
                                       'name', for_update=True)):
            frappe.throw('محل ذخیره پیوست اختصاصی و خصوصی نیست.')
        letters.event(doc, 'افزودن پیوست خصوصی')
        return doc

    return letters.mutate(company, action, key, ['upload', purpose, name, safe,
        hashlib.sha256(content).hexdigest()], perform)


def download(company, name, attachment):
    doc = letters.document(company, name)
    file = frappe.get_doc('File', attachment) if frappe.db.exists('File', attachment) else None
    if (not file or file.attached_to_doctype != letters.DT or file.attached_to_name != name
            or not file.is_private or not access.file_access(file, doc, frappe.session.user)):
        frappe.throw(access.DENIED, frappe.PermissionError)
    from asoud_erp.services.attachment_retention import aliases_denied, read_content

    if aliases_denied(file):
        frappe.throw(access.DENIED, frappe.PermissionError)
    content = read_content(file, MAX_BYTES)
    if len(content) > MAX_BYTES:
        frappe.throw('حجم فایل بیش از حد مجاز دریافت است.')
    return dict(company=company, filename=file.file_name, content_base64=base64.b64encode(content).decode())
