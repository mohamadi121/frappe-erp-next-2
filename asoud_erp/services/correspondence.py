"""Ordinary correspondence on the existing HR document and recipient table."""

import hashlib
import json
import re

import frappe
from frappe.utils import now_datetime, strip_html

from asoud_erp.services import communication_access as access
from asoud_erp.services.form_execution.exit import ended_employees
from asoud_erp.services.office_permission_scope import has_grant
from asoud_erp.services.request_access import company_access

DOCTYPE = access.COMMUNICATION
PAGE = 30


def office(company, action='read'):
    user = frappe.session.user
    if (not isinstance(company, str) or not company or not access.active_user(user)
            or access.office(user, confidential=True) != company
            or not company_access(company, user) or not has_grant(user, company, DOCTYPE, action)):
        frappe.throw(access.DENIED, frappe.PermissionError)
    return user


def document(company, name, *, action='read', lock=False):
    user = office(company, action)
    if not isinstance(name, str) or not name or not frappe.db.exists(DOCTYPE, {'name': name, 'company': company}):
        frappe.throw(access.DENIED, frappe.PermissionError)
    doc = frappe.get_doc(DOCTYPE, name)
    # Formal correspondence has a distinct projection and action checks on the same DocType.
    if doc.get('letter_direction') or not access.participant(doc, user, action) or not doc.has_permission(action):
        frappe.throw(access.DENIED, frappe.PermissionError)
    if lock:
        doc = frappe.get_doc(DOCTYPE, name, for_update=True)
        if (doc.company != company or doc.get('letter_direction') or not access.participant(doc, user, action)
                or not doc.has_permission(action)):
            frappe.throw(access.DENIED, frappe.PermissionError)
    return doc


def listing(company, box='inbox', search='', start=0):
    user = office(company)
    if box not in ('inbox', 'sent', 'drafts', 'archive') or not isinstance(search, str) or len(search) > 120 or not 0 <= start <= 1000000:
        frappe.throw('فیلتر مکاتبات معتبر نیست.')
    clause = access.query(user)
    table = access.TABLE
    clauses = {
        'inbox': f"{table}.status='Sent' AND EXISTS (SELECT 1 FROM `tabASOUD Communication Recipient` r "
                 f"WHERE r.parent={table}.name AND r.parenttype=%(doctype)s AND r.parentfield='recipients' AND r.user=%(user)s)",
        'sent': f"{table}.sender=%(user)s AND {table}.status IN ('Sent','Closed')",
        'drafts': f"{table}.sender=%(user)s AND {table}.status='Draft'",
        'archive': f"{table}.status='Archived'",
    }
    from asoud_erp.services.system_admin import is_system_admin
    if is_system_admin(user):
        clauses.update(inbox=f"{table}.status='Sent'", sent=f"{table}.status IN ('Sent','Closed')", drafts=f"{table}.status='Draft'")
    where = f"({clause}) AND ({clauses[box]}) AND LOCATE(%(search)s,{table}.subject)>0"
    values = dict(user=user, doctype=DOCTYPE, search=search, start=start, size=PAGE)
    total = frappe.db.sql(f'SELECT COUNT(*) FROM {table} WHERE {where}', values)[0][0]
    rows = frappe.db.sql(f"SELECT {table}.name AS id,{table}.subject,{table}.priority,{table}.confidential,"
        f"{table}.status,{table}.modified,COALESCE(u.full_name,'') AS sender,"
        f"EXISTS(SELECT 1 FROM `tabASOUD Communication Recipient` r WHERE r.parent={table}.name "
        "AND r.parenttype=%(doctype)s AND r.parentfield='recipients' AND r.user=%(user)s AND r.read_at IS NULL) AS unread "
        f"FROM {table} LEFT JOIN `tabUser` u ON u.name={table}.sender WHERE {where} "
        f"ORDER BY {table}.modified DESC,{table}.name DESC LIMIT %(size)s OFFSET %(start)s", values, as_dict=True)
    can_create = has_grant(user, company, DOCTYPE, 'create') and access.ordinary_action(company, 'compose')
    return dict(company=company, items=rows, total=total,
                next_start=start + PAGE if start + PAGE < total else None,
                can_create=can_create, can_send=can_create and access.ordinary_action(company, 'send'))


def detail(company, name):
    doc = document(company, name)
    users = {doc.sender, *(row.user for row in doc.recipients)}
    names = {row.name: row.full_name for row in frappe.get_all('User', filters={'name': ['in', list(users)]},
        fields=['name', 'full_name'], limit_page_length=0)}
    files = frappe.get_list('File', filters={'attached_to_doctype': DOCTYPE, 'attached_to_name': doc.name,
        'is_private': 1}, fields=['name', 'file_name', 'file_url', 'file_size', 'owner']) if frappe.has_permission('File', 'read') else []
    # Native File visibility is independent of permission to read the letter.
    user = frappe.session.user
    editable = access.participant(doc, user, 'write') and doc.has_permission('write')
    draft = doc.status == 'Draft' and editable and access.ordinary_action(company, 'compose')
    sent = doc.status in ('Sent', 'Closed')
    files = [dict(name=file.name, file_name=file.file_name, file_size=file.file_size, file_url=file.file_url,
                  can_remove=draft and file.owner == user and has_grant(user, company, 'File', 'delete'))
        for file in files if access.file_access(frappe.get_doc('File', file.name), user, 'read')]
    return dict(company=company, id=doc.name, revision=str(doc.modified), subject=doc.subject,
        content=doc.content, content_text=strip_html(doc.content or ''), priority=doc.priority,
        confidential=bool(doc.confidential), status=doc.status,
        due_date=doc.due_date, sender=names.get(doc.sender) or 'فرستنده', attachments=files,
        recipients=[dict(user=row.user, title=names.get(row.user) or 'گیرنده', kind=row.recipient_type,
                         read_at=row.read_at) for row in doc.recipients],
        can_reply=sent and has_grant(user, company, DOCTYPE, 'write') and access.ordinary_action(company, 'reply'),
        can_edit=draft, can_send=draft and access.ordinary_action(company, 'send'),
        can_upload=draft and has_grant(user, company, 'File', 'create'),
        can_archive=sent and editable and access.ordinary_action(company, 'archive'))


def recipients(company, search='', start=0):
    user = office(company)
    if not any(has_grant(user, company, DOCTYPE, mode) for mode in ('create', 'write')):
        frappe.throw(access.DENIED, frappe.PermissionError)
    access.ordinary_action(company, 'compose', require=True)
    return recipient_options(company, search, start)


def valid_recipient(company, user):
    from asoud_erp.services.form_execution.exit import ended_employees

    if not access.active_user(user) or not company_access(company, user):
        return False
    people = frappe.get_all('Employee', filters={'company': company, 'user_id': user,
        'status': 'Active'}, pluck='name', limit_page_length=0)
    return bool(set(people) - ended_employees(company, people))


def recipient_options(company, search='', start=0):
    """Caller has authorized its own correspondence action before this shared query."""
    if not isinstance(search, str) or len(search) > 120 or not 0 <= start <= 1000000:
        frappe.throw('جست‌وجوی گیرنده معتبر نیست.')
    # Batch account/employment eligibility before pagination. These identifiers
    # are not output: native Employee permissions still filter the final query.
    candidates = frappe.db.sql(
        "SELECT e.name FROM `tabEmployee` e JOIN `tabUser` u ON u.name=e.user_id "
        "WHERE e.company=%s AND e.status='Active' AND u.enabled=1 AND u.name!='Guest'",
        company, pluck=True)
    eligible = sorted(set(candidates) - ended_employees(company, candidates))
    accounts = frappe.get_all('Employee', filters={'name': ['in', eligible or ['']]},
        fields=['name', 'user_id'], limit_page_length=0)
    eligible = [row.name for row in accounts if company_access(company, row.user_id)]
    rows = frappe.get_list('Employee', filters={'company': company, 'status': 'Active',
        'name': ['in', eligible or ['']],
        'user_id': ['is', 'set'], 'employee_name': ['like', '%' + search + '%']},
        fields=['name', 'user_id', 'employee_name'], order_by='employee_name,name',
        limit_page_length=0)
    unique = {}
    for row in rows:
        unique.setdefault(row.user_id, row.employee_name)
    items = list(unique.items())
    return dict(company=company, items=[dict(id=user, title=title)
        for user, title in items[start:start + PAGE]],
        next_start=start + PAGE if len(items) > start + PAGE else None)


def save(company, payload, request_key):
    point = 'asoud_correspondence_save'
    frappe.db.savepoint(point)
    try:
        return _save(company, payload, request_key)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except Exception:
        frappe.db.rollback(save_point=point)
        raise


def _save(company, payload, request_key):
    user = office(company, 'create' if not payload.get('id') else 'write')
    access.ordinary_action(company, 'send' if payload.get('send') else 'compose', require=True)
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', str(request_key or '')):
        frappe.throw('شناسه درخواست معتبر نیست.')
    if set(payload) - {'id', 'revision', 'subject', 'content', 'priority', 'confidential', 'recipients', 'send'}:
        frappe.throw('فیلد مکاتبه معتبر نیست.')
    subject, content = payload.get('subject'), payload.get('content')
    rows = payload.get('recipients')
    if (not isinstance(subject, str) or not subject.strip() or len(subject) > 200
            or not isinstance(content, str) or not content.strip() or len(content) > 100000
            or not isinstance(rows, list) or not 1 <= len(rows) <= 100
            or payload.get('priority', 'Medium') not in ('Low', 'Medium', 'High', 'Urgent')
            or type(payload.get('confidential', False)) is not bool
            or type(payload.get('send', False)) is not bool):
        frappe.throw('موضوع، متن، اولویت و گیرندگان مکاتبه را بررسی کنید.')
    users = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'user', 'kind'}
                or not isinstance(row['user'], str) or row['kind'] not in ('To', 'CC')
                or row['user'] in users or not valid_recipient(company, row['user'])):
            frappe.throw('گیرنده یا رونوشت در دفتر جاری معتبر نیست.')
        users.add(row['user'])
    if not any(row['kind'] == 'To' for row in rows):
        frappe.throw('حداقل یک گیرنده اصلی انتخاب کنید.')
    # Existing API receipt table; actor lock serializes absent receipt races.
    frappe.db.sql('SELECT name FROM `tabUser` WHERE name=%s FOR UPDATE', user)
    key = 'correspondence-' + hashlib.sha256(f'{user}:{request_key}'.encode()).hexdigest()
    fingerprint = hashlib.sha256(json.dumps([company, payload], sort_keys=True).encode()).hexdigest()
    if frappe.db.exists('ASOUD API Request', key):
        receipt = frappe.get_doc('ASOUD API Request', key)
        if receipt.method != 'correspondence.save' or receipt.payload_hash != fingerprint:
            frappe.throw('شناسه درخواست با اطلاعات متفاوت تکرار شده است.')
        stored = json.loads(receipt.response_json)
        return detail(company, stored['id'])  # Re-authorize replay with current access.
    doc = document(company, payload['id'], action='write', lock=True) if payload.get('id') else frappe.new_doc(DOCTYPE)
    if not doc.is_new() and (doc.status != 'Draft' or str(doc.modified) != payload.get('revision')):
        frappe.throw('مکاتبه تغییر کرده یا ارسال شده است؛ اطلاعات تازه را دریافت کنید.')
    doc.company, doc.sender = company, user
    if doc.is_new():
        doc.communication_type = 'Internal Letter'
    doc.subject, doc.content = subject.strip(), content.strip()
    doc.priority, doc.confidential = payload.get('priority', 'Medium'), int(payload.get('confidential', False))
    doc.status = 'Sent' if payload.get('send') else 'Draft'
    doc.set('recipients', [dict(user=row['user'], recipient_type=row['kind']) for row in rows])
    doc.save()
    frappe.get_doc(dict(doctype='ASOUD API Request', name=key, request_key=key, method='correspondence.save',
        payload_hash=fingerprint, status='Completed', response_json=json.dumps({'id': doc.name}))).insert(ignore_permissions=True)
    return detail(company, doc.name)


def mark_read(company, name):
    doc = document(company, name, lock=True)
    for row in doc.recipients:
        if row.user == frappe.session.user and not row.read_at and doc.status in access.SENT:
            frappe.db.set_value(row.doctype, row.name, 'read_at', now_datetime(), update_modified=False)
    return dict(company=company, id=doc.name)


def archive(company, name, revision):
    doc = document(company, name, action='write', lock=True)
    access.ordinary_action(company, 'archive', require=True)
    if doc.status == 'Archived':
        return detail(company, name)
    if doc.status not in ('Sent', 'Closed') or str(doc.modified) != revision:
        frappe.throw('مکاتبه تغییر کرده یا قابل بایگانی نیست؛ اطلاعات تازه را دریافت کنید.')
    doc.status = 'Archived'
    doc.save()
    return detail(company, name)


def attachment_change(company, name, key, *, filename=None, content_base64=None, attachment=None, revision=None):
    from asoud_erp.services.action_permissions import atomic
    from asoud_erp.services.secretariat_letter_files import validated_content

    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', key):
        frappe.throw('شناسه درخواست معتبر نیست.')
    user = office(company, 'write')
    action = 'delete' if attachment else 'create'
    if not has_grant(user, company, 'File', action):
        frappe.throw(access.DENIED, frappe.PermissionError)
    if action == 'create':
        safe, content = validated_content(filename, content_base64)
        payload = [safe, hashlib.sha256(content).hexdigest()]
    else:
        payload = [attachment]
    receipt_name = 'correspondence-file-' + hashlib.sha256(f'{user}:{key}'.encode()).hexdigest()
    digest = hashlib.sha256(json.dumps([company, name, action, payload] + ([revision] if revision is not None else [])).encode()).hexdigest()
    with atomic('asoud_correspondence_file'):
        doc = document(company, name, action='write', lock=True)
        access.ordinary_action(company, 'compose', require=True)
        if doc.status != 'Draft' or doc.sender != user:
            frappe.throw('پیوست فقط در پیش‌نویس خودتان قابل تغییر است.')
        receipt = frappe.db.get_value('ASOUD API Request', receipt_name, ['method', 'payload_hash'], as_dict=True, for_update=True)
        if receipt:
            if receipt.method != 'correspondence.file' or receipt.payload_hash != digest:
                frappe.throw('شناسه درخواست با اطلاعات متفاوت تکرار شده است.')
            return detail(company, name)
        if revision is not None and str(doc.modified) != revision:
            frappe.throw('مکاتبه تغییر کرده است؛ اطلاعات تازه را دریافت کنید.', frappe.TimestampMismatchError)
        if action == 'delete':
            file = frappe.get_doc('File', attachment, for_update=True)
            if (file.attached_to_doctype != DOCTYPE or file.attached_to_name != name
                    or file.owner != user or not file.is_private):
                frappe.throw(access.DENIED, frappe.PermissionError)
            frappe.delete_doc('File', file.name, ignore_permissions=True)
        else:
            if frappe.db.count('File', {'attached_to_doctype': DOCTYPE, 'attached_to_name': name}) >= (frappe.get_meta(DOCTYPE).max_attachments or 10):
                frappe.throw('تعداد پیوست‌ها بیش از حد مجاز است.')
            file = frappe.get_doc(dict(doctype='File', file_name=safe, content=content, is_private=1,
                attached_to_doctype=DOCTYPE, attached_to_name=name)).insert(ignore_permissions=True)
            if (not file.is_private or not (file.file_url or '').startswith('/private/files/')
                    or frappe.db.get_value('File', {'file_url': file.file_url, 'name': ['!=', file.name]},
                                           'name', for_update=True)):
                frappe.throw('محل ذخیره پیوست اختصاصی و خصوصی نیست.')
        doc.save()
        frappe.get_doc(dict(doctype='ASOUD API Request', request_key=receipt_name,
            method='correspondence.file', payload_hash=digest, status='Completed',
            response_json=json.dumps({'id': name}))).insert(ignore_permissions=True)
        return detail(company, name)


def download_attachment(company, name, attachment):
    import base64
    from asoud_erp.services.secretariat_letter_files import MAX_BYTES

    doc = document(company, name)
    file = frappe.get_doc('File', attachment)
    if (file.attached_to_doctype != DOCTYPE or file.attached_to_name != doc.name or not file.is_private
            or not access.file_access(file, frappe.session.user, 'read') or not file.has_permission('read')):
        frappe.throw(access.DENIED, frappe.PermissionError)
    content = file.get_content()
    if isinstance(content, str):
        content = content.encode()
    if len(content) > MAX_BYTES:
        frappe.throw('حجم فایل بیش از حد مجاز دریافت است.')
    return dict(company=company, filename=file.file_name, content_base64=base64.b64encode(content).decode())
