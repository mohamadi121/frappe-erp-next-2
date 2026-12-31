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


def metadata(doc):
    """List authorized File metadata without granting or requiring byte download."""
    access.require(doc.company, 'attachments.read')
    if not access.readable(doc):
        frappe.throw(access.DENIED, frappe.PermissionError)
    user = frappe.session.user
    all_files = access.is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None)
    clause = '' if all_files else (" AND (f.owner=%(user)s OR EXISTS (SELECT 1 FROM `tabDocShare` share "
        "WHERE share.share_doctype='File' AND share.share_name=f.name AND share.user=%(user)s "
        "AND share.read=1 AND share.everyone=0))")
    return frappe.db.sql("SELECT f.name,f.file_name,f.file_size FROM `tabFile` f "
        "WHERE f.attached_to_doctype=%(doctype)s AND f.attached_to_name=%(name)s AND f.is_private=1" + clause +
        " ORDER BY f.creation,f.name LIMIT 100", {'doctype': letters.DT, 'name': doc.name, 'user': user}, as_dict=True)


def upload(company, name, filename, content_base64, key, purpose='attachment', delivery_kind=None):
    access.require(company, 'attachments.upload')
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
    action = 'draft.update'
    if purpose == 'delivery':
        # Older callers omit the event: derive the only valid successful event
        # from the document direction, never from whichever grant is present.
        delivery_kind = delivery_kind or ('Received' if initial.letter_direction == 'Incoming' else 'Sent')
        action = access.delivery_action(initial, delivery_kind)
    elif delivery_kind is not None:
        frappe.throw('نوع رویداد فقط برای مدرک تحویل مجاز است.')

    def perform():
        doc = letters.document(company, name, lock=True)
        if purpose == 'delivery':
            access.delivery_action(doc, delivery_kind)
        access.operation(doc, action)
        access.require(company, 'attachments.read')
        access.require(company, 'attachments.upload')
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

    return letters.mutate(company, action, key, ['upload', purpose, delivery_kind, name, safe,
        hashlib.sha256(content).hexdigest()], perform)


def download(company, name, attachment):
    doc = letters.document(company, name)
    file = frappe.get_doc('File', attachment) if frappe.db.exists('File', attachment) else None
    if (not file or file.attached_to_doctype != letters.DT or file.attached_to_name != name
            or not file.is_private or not access.file_access(file, doc, frappe.session.user)
            or not file.has_permission('read') or not file.is_downloadable()):
        frappe.throw(access.DENIED, frappe.PermissionError)
    root = Path(frappe.get_site_path('private', 'files')).resolve()
    path = Path(file.get_full_path()).resolve()
    if (not str(file.file_url or '').startswith('/private/files/') or not path.is_relative_to(root)
            or not path.is_file()):
        frappe.throw('محل ذخیره فایل خصوصی معتبر نیست.')
    if path.stat().st_size > MAX_BYTES:
        frappe.throw('حجم فایل بیش از حد مجاز دریافت است.')
    with path.open('rb') as source:
        content = source.read(MAX_BYTES + 1)
    if not content or len(content) > MAX_BYTES:
        frappe.throw('محتوای فایل خالی یا بیش از حد مجاز دریافت است.')
    from asoud_erp.services import security_audit

    security_audit.record('file.download', target_type='File', target=file.name, company=company)
    return dict(company=company, filename=file.file_name, content_base64=base64.b64encode(content).decode())
