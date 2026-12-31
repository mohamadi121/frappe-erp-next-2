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
_removing = ContextVar('formal_letter_file_remove', default=None)
MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.docx', '.xlsx'}


def uploading(file):
    current = _creating.get()
    return current[1] if current and current[0] is file else None


def _proof_marker(file_name):
    import html

    return '<span data-delivery-file="' + html.escape(file_name, quote=True) + '">افزودن مدرک تحویل خصوصی</span>'


def is_delivery_proof(name, file_name):
    if frappe.db.exists('Comment', {'reference_doctype': letters.DT,
            'reference_name': name, 'comment_type': 'Info', 'content': _proof_marker(file_name)}):
        return True
    # Backward compatibility: the old guarded upload path allowed only delivery
    # files after registration, but did not tag them. Never accept pre-registration files.
    registered = frappe.db.get_value(letters.DT, name, 'registered_on')
    created = frappe.db.get_value('File', {'name': file_name, 'attached_to_doctype': letters.DT,
        'attached_to_name': name, 'is_private': 1}, 'creation')
    return bool(registered and created and created >= registered)


def can_upload(doc, purpose):
    from asoud_erp.services.office_permission_scope import has_grant

    user = frappe.session.user
    if not (access.active_membership(doc.company, doc.secretariat, user)
            and access.readable(doc, user) and access.allowed(doc.company, 'attachments.read', user)
            and has_grant(user, doc.company, 'File', 'read')
            and has_grant(user, doc.company, 'File', 'create')):
        return False
    if purpose == 'attachment':
        return letters.editable_draft(doc) and access.registration_allowed(doc.company, doc.letter_direction, 'write', user)
    return any(access.allowed(doc.company, 'delivery.receive' if kind == 'Received' else 'delivery.send', user)
               for kind in letters.delivery_kinds(doc))


def can_remove(doc, file):
    from asoud_erp.services.office_permission_scope import has_grant

    return bool(letters.editable_draft(doc) and access.active_membership(doc.company, doc.secretariat)
        and access.registration_allowed(doc.company, doc.letter_direction, 'write')
        and access.allowed(doc.company, 'attachments.read') and has_grant(frappe.session.user, doc.company, 'File', 'read')
        and has_grant(frappe.session.user, doc.company, 'File', 'delete')
        and file.is_private and file.owner == frappe.session.user
        and not is_delivery_proof(doc.name, file.name))


def removing(file):
    return _removing.get() == file.name


def remove(company, name, attachment, expected, key):
    initial = letters.document(company, name)
    action = 'registration.' + initial.letter_direction.lower()

    def perform():
        doc = letters.document(company, name, lock=True)
        letters.revision(doc, expected)
        access.operation(doc, action)
        file = frappe.get_doc('File', attachment, for_update=True)
        if (file.attached_to_doctype != letters.DT or file.attached_to_name != name
                or not can_remove(doc, file)):
            frappe.throw(access.DENIED, frappe.PermissionError)
        token = _removing.set(file.name)
        try:
            frappe.delete_doc('File', file.name, ignore_permissions=True)
        finally:
            _removing.reset(token)
        letters._save(doc)
        letters.event(doc, 'حذف پیوست پیش‌نویس')
        return doc

    return letters.mutate(company, action, key, ['remove_attachment', name, attachment, expected], perform)


def validated_content(filename, content_base64):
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
    return safe, content


def upload(company, name, filename, content_base64, key, purpose='attachment', expected=None):
    if purpose not in ('attachment', 'delivery'):
        frappe.throw('نوع پیوست معتبر نیست.')
    safe, content = validated_content(filename, content_base64)
    initial = letters.document(company, name)
    action = 'registration.' + initial.letter_direction.lower()
    if purpose == 'delivery':
        kinds = letters.delivery_kinds(initial)
        action = 'delivery.send' if any(k != 'Received' for k in kinds) and access.allowed(company, 'delivery.send') else 'delivery.receive'

    def perform():
        doc = letters.document(company, name, lock=True)
        access.operation(doc, action)
        if expected is not None:
            letters.revision(doc, expected)
        if not can_upload(doc, purpose):
            frappe.throw(access.DENIED, frappe.PermissionError)
        if ((purpose == 'attachment' and not letters.editable_draft(doc))
                or (purpose == 'delivery' and not any(
                    action == ('delivery.receive' if kind == 'Received' else 'delivery.send')
                    for kind in letters.delivery_kinds(doc)))):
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
        if purpose == 'delivery':
            from asoud_erp.services.correspondence_history import writing

            with writing(doc.name):
                doc.add_comment('Info', _proof_marker(file.name))
            letters._save(doc)
        else:
            letters._save(doc)
            letters.event(doc, 'افزودن پیوست خصوصی')
        return doc

    return letters.mutate(company, action, key, ['upload', purpose, name, safe,
        hashlib.sha256(content).hexdigest()] + ([expected] if expected is not None else []), perform)


def download(company, name, attachment):
    doc = letters.document(company, name)
    file = frappe.get_doc('File', attachment) if frappe.db.exists('File', attachment) else None
    if (not file or file.attached_to_doctype != letters.DT or file.attached_to_name != name
            or not file.is_private or not access.file_access(file, doc, frappe.session.user)):
        frappe.throw(access.DENIED, frappe.PermissionError)
    content = file.get_content()
    if isinstance(content, str):
        content = content.encode('utf-8')
    if len(content) > MAX_BYTES:
        frappe.throw('حجم فایل بیش از حد مجاز دریافت است.')
    return dict(company=company, filename=file.file_name, content_base64=base64.b64encode(content).decode())
