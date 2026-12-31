"""Transactional operations on the existing communication document."""

import hashlib
import html
import json
import re

import frappe
from frappe.model.naming import getseries
from frappe.utils import get_system_timezone, getdate, now_datetime, strip_html

from asoud_erp.services import secretariat_letter_access as access
from asoud_erp.services.action_permissions import atomic
from asoud_erp.services.correspondence import valid_recipient
from asoud_erp.services.secretariat_numbering import _known_period, _row
from asoud_erp.services.secretariat_numbering_rules import MAX_START, samples

DT = access.COMMUNICATION
PAGE = 30
STATES = ('Draft', 'Review', 'Approved', 'Registered', 'Voided', 'Archived')


def document(company, name, *, lock=False):
    access.require(company, 'registration.read')
    if not isinstance(name, str) or not frappe.db.exists(DT, {'name': name, 'company': company}):
        frappe.throw(access.DENIED, frappe.PermissionError)
    doc = frappe.get_doc(DT, name)
    if not access.readable(doc) or not doc.has_permission('read'):
        frappe.throw(access.DENIED, frappe.PermissionError)
    if lock:
        doc = frappe.get_doc(DT, name, for_update=True)
        if doc.company != company or not access.readable(doc):
            frappe.throw(access.DENIED, frappe.PermissionError)
    return doc


def revision(doc, expected):
    if not isinstance(expected, str) or str(doc.modified) != expected:
        frappe.throw('نامه تغییر کرده است؛ اطلاعات تازه را دریافت کنید.', frappe.TimestampMismatchError)


def _save(doc):
    with access.writing(doc):
        # Explicit action and record checks precede this service-only write.
        # No additional native role is granted to the caller.
        doc.save(ignore_permissions=True)


def event(doc, text):
    from asoud_erp.services.correspondence_history import writing

    with writing(doc.name):
        doc.add_comment('Info', html.escape(text))


def mutate(company, action, key, payload, perform):
    access.require(company, action)
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', key):
        frappe.throw('شناسه درخواست معتبر نیست.')
    actor = frappe.session.user
    name = 'letter-' + hashlib.sha256(f'{actor}:{key}'.encode()).hexdigest()
    digest = hashlib.sha256(json.dumps([company, action, payload], sort_keys=True).encode()).hexdigest()
    with atomic('asoud_letter_mutation'):
        # This is also the first lock used by numbering configuration.
        frappe.db.get_value('Company', company, 'name', for_update=True)
        access.require(company, action)
        receipt = frappe.db.get_value('ASOUD API Request', name,
            ['method', 'payload_hash', 'response_json'], as_dict=True, for_update=True)
        if receipt:
            if receipt.method != 'secretariat.' + action or receipt.payload_hash != digest:
                frappe.throw('شناسه درخواست با اطلاعات متفاوت تکرار شده است.')
            return detail(company, json.loads(receipt.response_json)['id'])
        doc = perform()
        frappe.get_doc(dict(doctype='ASOUD API Request', request_key=name, method='secretariat.' + action,
            payload_hash=digest, status='Completed', response_json=json.dumps({'id': doc.name}))).insert(ignore_permissions=True)
        return detail(company, doc.name)


def _destination(company, secretariat, register, direction, unit=None):
    parent = frappe.db.get_value('ASOUD Secretariat', {'name': secretariat, 'company': company},
        ['name', 'active', 'coverage'], as_dict=True, for_update=True) if isinstance(secretariat, str) else None
    target = frappe.db.get_value('ASOUD Secretariat Register', {'name': register, 'secretariat': secretariat},
        ['name', 'is_active', 'register_type'], as_dict=True, for_update=True) if isinstance(register, str) else None
    if not parent or not parent.active or not target or not target.is_active or target.register_type != direction:
        frappe.throw('دبیرخانه و دفتر ثبت فعال و متناسب با جهت نامه انتخاب کنید.')
    if unit and (not isinstance(unit, str) or not frappe.get_list('Department', filters={
            'name': unit, 'company': company, 'disabled': 0}, pluck='name')):
        frappe.throw('واحد سازمانی معتبر در همین دفتر انتخاب کنید.')
    if parent.coverage != 'Company' and (not unit or not frappe.db.exists('ASOUD Secretariat Coverage', {
            'parent': secretariat, 'parenttype': 'ASOUD Secretariat', 'department': unit})):
        frappe.throw('واحد مسئول در حوزه فعالیت این دبیرخانه نیست.')


def _text(value, label, maximum, optional=False):
    if optional and value in (None, ''):
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        frappe.throw(label + ' معتبر نیست.')
    return value.strip()


def _date(value, label, timestamp=False):
    if value in (None, ''):
        return None
    try:
        if not isinstance(value, str):
            raise ValueError
        if timestamp:
            from asoud_erp.services.directive_paging import site_naive_datetime

            return site_naive_datetime(value, get_system_timezone())
        return getdate(value)
    except (ValueError, TypeError, OverflowError):
        frappe.throw(label + ' معتبر نیست.')


def validate_recipients(doc):
    if (not doc.recipients or not any(row.recipient_type == 'To' for row in doc.recipients)
            or any(not valid_recipient(doc.company, row.user) for row in doc.recipients)):
        frappe.throw('گیرنده یا رونوشت فعال در همین دفتر انتخاب کنید.')


def editable_draft(doc):
    return doc.letter_state == 'Draft' and doc.status != 'Cancelled' and not doc.official_number


def can_discard(doc):
    from asoud_erp.services.office_permission_scope import has_grant

    return (editable_draft(doc) and not doc.workflow_instance
            and has_grant(frappe.session.user, doc.company, DT, 'delete')
            and access.active_membership(doc.company, doc.secretariat)
            and access.allowed(doc.company, 'registration.' + doc.letter_direction.lower()))


def delivery_kinds(doc):
    if doc.letter_state != 'Registered' or doc.status == 'Cancelled' or doc.void_reason:
        return ()
    state = doc.delivery_status or 'Pending'
    if doc.letter_direction == 'Incoming':
        return ('Received',) if state == 'Pending' else ()
    return {'Pending': ('Sent', 'Failed'), 'Failed': ('Sent', 'Failed'),
            'Sent': ('Received', 'Failed')}.get(state, ())


def save(company, payload, request_key):
    if not isinstance(payload, dict) or payload.get('direction') not in access.DIRECTIONS:
        frappe.throw('جهت نامه معتبر نیست.')
    direction = payload['direction']
    action = 'registration.' + direction.lower()

    def perform():
        allowed = {'id', 'revision', 'direction', 'subject', 'content', 'secretariat', 'register', 'unit',
                   'party_type', 'party_name', 'reference_number', 'reference_date', 'received_on',
                   'priority', 'confidential', 'due_date', 'recipients', 'reply_to'}
        if set(payload) - allowed:
            frappe.throw('یکی از فیلدهای نامه مجاز نیست.')
        _destination(company, payload.get('secretariat'), payload.get('register'), direction, payload.get('unit'))
        doc = document(company, payload['id'], lock=True) if payload.get('id') else frappe.new_doc(DT)
        access.require_registration(company, direction, 'create' if doc.is_new() else 'write')
        if not doc.is_new():
            access.operation(doc, action)  # Check the original secretariat before changing the destination.
            revision(doc, payload.get('revision'))
            if not editable_draft(doc) or doc.letter_direction != direction:
                frappe.throw('فقط پیش‌نویس نامه قابل ویرایش است.')
        else:
            doc.company, doc.sender = company, frappe.session.user
            doc.letter_direction, doc.letter_state = direction, 'Draft'
            doc.communication_type, doc.status = 'Internal Letter', 'Draft'
        doc.secretariat, doc.letter_register, doc.letter_unit = payload['secretariat'], payload['register'], payload.get('unit')
        access.operation(doc, action)
        doc.subject = _text(payload.get('subject'), 'موضوع', 140)
        if len(doc.subject) < 3:
            frappe.throw('موضوع نامه باید حداقل ۳ نویسه باشد.')
        doc.content = _text(payload.get('content'), 'متن', 100000)
        if payload.get('priority', 'Medium') not in ('Low', 'Medium', 'High', 'Urgent') or type(payload.get('confidential', False)) is not bool:
            frappe.throw('اولویت یا محرمانگی معتبر نیست.')
        doc.priority, doc.confidential = payload.get('priority', 'Medium'), int(payload.get('confidential', False))
        if doc.confidential:
            access.require(company, 'correspondence.confidential.read')
        party_type, party_name = payload.get('party_type'), payload.get('party_name')
        if party_type not in ('Customer', 'Supplier', 'Contact') or not isinstance(party_name, str) or not frappe.db.exists(party_type, party_name):
            frappe.throw('فرستنده یا گیرنده را از اطلاعات پایه انتخاب کنید.')
        party = frappe.get_doc(party_type, party_name)
        if not party.has_permission('read') or (party.get('company') and party.company != company):
            frappe.throw(access.DENIED, frappe.PermissionError)
        doc.party_type, doc.party_name = party_type, party_name
        doc.reference_number = _text(payload.get('reference_number'), 'شماره مرجع', 140, True)
        doc.reference_date = _date(payload.get('reference_date'), 'تاریخ مرجع')
        doc.received_on = _date(payload.get('received_on'), 'تاریخ دریافت', True)
        if direction == 'Incoming' and not doc.received_on:
            frappe.throw('تاریخ دریافت نامه وارده را وارد کنید.')
        if doc.received_on and doc.received_on > now_datetime():
            frappe.throw('تاریخ دریافت نمی‌تواند در آینده باشد.')
        doc.due_date = _date(payload.get('due_date'), 'مهلت پاسخ')
        rows = payload.get('recipients')
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            frappe.throw('حداقل یک گیرنده اصلی انتخاب کنید.')
        seen = set()
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {'user', 'kind'} or not isinstance(row['user'], str)
                    or row['kind'] not in ('To', 'CC') or row['user'] in seen
                    or not valid_recipient(company, row['user'])):
                frappe.throw('گیرنده یا رونوشت در دفتر جاری معتبر نیست.')
            seen.add(row['user'])
        if not any(row['kind'] == 'To' for row in rows):
            frappe.throw('حداقل یک گیرنده اصلی انتخاب کنید.')
        doc.set('recipients', [dict(user=row['user'], recipient_type=row['kind']) for row in rows])
        if payload.get('reply_to'):
            original = document(company, payload['reply_to'])
            if (original.name == doc.name or original.letter_direction != 'Incoming' or direction != 'Outgoing'
                    or original.letter_state != 'Registered' or original.void_reason):
                frappe.throw('فقط نامه وارده ثبت‌شده و معتبر قابل پاسخ است.')
            if original.confidential and not doc.confidential:
                frappe.throw('پاسخ نامه محرمانه باید محرمانه باقی بماند.')
        doc.reply_to = payload.get('reply_to') or None
        _save(doc)
        return doc

    return mutate(company, action, request_key, payload, perform)


def detail(company, name):
    doc = document(company, name)
    labels = {row.name: row.full_name for row in frappe.get_all('User', filters={
        'name': ['in', list({doc.sender, *(row.user for row in doc.recipients)})]}, fields=['name', 'full_name'])}
    fields = ('subject', 'content', 'priority', 'due_date', 'letter_direction', 'letter_state',
              'secretariat', 'letter_register', 'letter_unit', 'party_type', 'party_name', 'reference_number',
              'reference_date', 'received_on', 'official_number', 'registration_year', 'registered_on',
              'delivery_status', 'delivered_on', 'void_reason', 'workflow_instance', 'reply_to')
    result = {field: doc.get(field) for field in fields}
    capabilities = access.capabilities(company, doc.secretariat)
    running = bool(doc.workflow_instance and frappe.db.get_value(
        'ASOUD Workflow Instance', doc.workflow_instance, 'status') == 'Running')
    if running:
        for key in ('registration.void', 'correspondence.archive', 'correspondence.route'):
            capabilities[key] = False
    discarded = doc.status == 'Cancelled' and doc.letter_state == 'Draft'
    if discarded:
        for key in ('registration.incoming', 'registration.outgoing', 'correspondence.route',
                    'delivery.receive', 'delivery.send', 'registration.void', 'correspondence.archive'):
            capabilities[key] = False
    from asoud_erp.services import secretariat_letter_files as file_service

    files = []
    if capabilities.get('attachments.read'):
        for file in frappe.get_all('File', filters={'attached_to_doctype': DT, 'attached_to_name': name, 'is_private': 1},
                                   fields=['name', 'file_name', 'file_size', 'owner', 'is_private'], limit_page_length=100):
            if not access.file_visible(file, frappe.session.user):
                continue
            files.append(dict(name=file.name, file_name=file.file_name, file_size=file.file_size,
                can_remove=file_service.can_remove(doc, file),
                delivery_proof=file_service.is_delivery_proof(doc.name, file.name)))
    result.update(company=company, id=doc.name, revision=str(doc.modified), confidential=bool(doc.confidential),
        sender=labels.get(doc.sender) or 'فرستنده', content_text=strip_html(doc.content),
        recipients=[dict(user=row.user, title=labels.get(row.user) or 'گیرنده', kind=row.recipient_type,
                         read_at=row.read_at) for row in doc.recipients], attachments=files, capabilities=capabilities)
    from asoud_erp.services.directive_paging import site_iso_datetime

    for field in ('received_on', 'registered_on', 'delivered_on'):
        result[field] = site_iso_datetime(doc.get(field), get_system_timezone())
    for field, doctype, label in (
        ('secretariat', 'ASOUD Secretariat', 'title'), ('letter_register', 'ASOUD Secretariat Register', 'register_name'),
        ('letter_unit', 'Department', 'department_name'),
    ):
        result[field + '_title'] = frappe.db.get_value(doctype, doc.get(field), label) if doc.get(field) else None
    result['party_title'] = frappe.db.get_value(doc.party_type, doc.party_name,
        {'Customer': 'customer_name', 'Supplier': 'supplier_name', 'Contact': 'full_name'}[doc.party_type])
    registration = 'registration.' + doc.letter_direction.lower()
    result['can_edit'] = bool(editable_draft(doc) and capabilities.get(registration)
        and access.registration_allowed(company, doc.letter_direction, 'write'))
    result['can_register'] = bool(capabilities.get(registration) and not doc.official_number
        and not discarded and access.registration_allowed(company, doc.letter_direction, 'write')
        and (doc.letter_state == 'Approved' or (doc.letter_direction == 'Incoming' and editable_draft(doc))))
    result['can_upload'] = file_service.can_upload(doc, 'attachment')
    result['can_upload_proof'] = file_service.can_upload(doc, 'delivery')
    result['can_reply'] = (doc.letter_direction == 'Incoming' and doc.letter_state == 'Registered'
                           and not doc.void_reason and capabilities.get('registration.outgoing', False)
                           and access.registration_allowed(company, 'Outgoing', 'create'))
    result['voided'] = bool(doc.void_reason) or doc.letter_state == 'Voided'
    result['discarded'] = discarded
    if discarded:
        result['letter_state'] = 'Discarded'
    result['can_discard'] = not discarded and can_discard(doc)
    result['workflow_running'] = running
    from asoud_erp.services.secretariat_letter_workflow import blocked_human_workflow, eligible_definitions

    result['can_stop_workflow'] = bool(running and blocked_human_workflow(doc))
    result['can_route'] = bool(not running and not discarded and capabilities.get('correspondence.route')
        and eligible_definitions(doc))
    result['can_retry_workflow'] = bool(doc.workflow_instance and result['can_route'])
    result['confidential_reply'] = bool(doc.reply_to and frappe.db.get_value(DT, doc.reply_to, 'confidential'))
    result['delivery_kinds'] = [kind for kind in delivery_kinds(doc)
        if capabilities.get('delivery.receive' if kind == 'Received' else 'delivery.send')]
    return result


def register(company, name, expected, key):
    initial = document(company, name)
    action = 'registration.' + initial.letter_direction.lower()

    def perform():
        _destination(company, initial.secretariat, initial.letter_register, initial.letter_direction, initial.letter_unit)
        year, _, _ = _known_period(company)
        period = _row(initial.letter_register, year, lock=True)
        doc = document(company, name, lock=True)
        revision(doc, expected)
        access.operation(doc, action)
        access.require_registration(company, doc.letter_direction, 'write')
        if doc.official_number or doc.status == 'Cancelled':
            frappe.throw('نامه قبلاً ثبت قطعی شده یا کنار گذاشته شده است.')
        validate_recipients(doc)
        if doc.reply_to:
            original = document(company, doc.reply_to)
            if original.letter_state != 'Registered' or original.void_reason:
                frappe.throw('نامه مرجع دیگر برای ثبت پاسخ معتبر نیست.')
        if doc.letter_direction == 'Outgoing':
            from asoud_erp.services.secretariat_letter_workflow import require_approved

            require_approved(doc)
        elif doc.letter_state != 'Draft':
            frappe.throw('وضعیت نامه برای ثبت قطعی معتبر نیست.')
        if not period:
            frappe.throw('تنظیمات شماره‌گذاری دوره جاری تکمیل نشده است.')
        series = 'ASOUD-LETTER-' + hashlib.sha256(f'{company}:{doc.letter_register}:{year}'.encode()).hexdigest()
        count = int(getseries(series, 1)) + int(period.start_number) - 1
        if count > MAX_START:
            frappe.throw('ظرفیت شماره‌گذاری این دوره پایان یافته است.')
        doc.official_number = samples(year, period.secretariat_abbreviation, period.register_abbreviation,
                                     period.separator, period.digit_width, count)[0]
        doc.registration_year, doc.registered_on, doc.registered_by = year, now_datetime(), frappe.session.user
        doc.letter_state, doc.status, doc.delivery_status = 'Registered', 'Sent', 'Pending'
        _save(doc)
        event(doc, 'ثبت قطعی نامه با شماره ' + doc.official_number)
        return doc

    return mutate(company, action, key, [name, expected], perform)


def discard(company, name, expected, key):
    initial = document(company, name)
    action = 'registration.' + initial.letter_direction.lower()

    def perform():
        doc = document(company, name, lock=True)
        revision(doc, expected)
        access.operation(doc, action)
        if not can_discard(doc):
            frappe.throw('فقط پیش‌نویس بدون شماره، گردش کار و دارای مجوز حذف قابل کنارگذاری است.', frappe.PermissionError)
        # Keep the immutable audit and idempotency receipt; remove it from actionable lists.
        doc.status = 'Cancelled'
        _save(doc)
        event(doc, 'کنارگذاری پیش‌نویس بدون شماره رسمی')
        return doc

    return mutate(company, action, key, ['discard', name, expected], perform)


def change_state(company, name, expected, action, key, reason=''):
    if action not in ('registration.void', 'correspondence.archive'):
        frappe.throw('عملیات نامه معتبر نیست.')

    def perform():
        doc = document(company, name, lock=True)
        revision(doc, expected)
        access.operation(doc, action)
        if doc.workflow_instance and frappe.db.get_value('ASOUD Workflow Instance', doc.workflow_instance, 'status') == 'Running':
            frappe.throw('ابتدا گردش کار باز نامه را تعیین تکلیف کنید.')
        if doc.letter_state not in ('Registered', 'Voided') or (
                action == 'registration.void' and (doc.letter_state != 'Registered' or doc.void_reason)):
            frappe.throw('وضعیت نامه برای این اقدام معتبر نیست.')
        if action == 'registration.void':
            doc.void_reason = _text(reason, 'دلیل ابطال', 2000)
            doc.letter_state = 'Voided'
            event(doc, 'ابطال ثبت: ' + doc.void_reason)
        else:
            doc.letter_state, doc.status = 'Archived', 'Archived'
            event(doc, 'بایگانی نامه')
        _save(doc)
        return doc

    return mutate(company, action, key, [name, expected, reason], perform)


def delivery(company, name, expected, kind, method, occurred_at, note, proof_file, key):
    if kind not in ('Sent', 'Received', 'Failed'):
        frappe.throw('وضعیت دریافت یا ارسال معتبر نیست.')
    action = 'delivery.receive' if kind == 'Received' else 'delivery.send'

    def perform():
        doc = document(company, name, lock=True)
        revision(doc, expected)
        access.operation(doc, action)
        if kind not in delivery_kinds(doc):
            frappe.throw('ترتیب یا جهت رویداد ارسال و دریافت معتبر نیست.')
        channel = _text(method, 'روش ارسال یا دریافت', 100)
        description = _text(note, 'توضیح', 2000, True)
        at = _date(occurred_at, 'زمان رویداد', True)
        earliest = doc.delivered_on or (doc.received_on if doc.letter_direction == 'Incoming' else doc.registered_on)
        if at is None or at > now_datetime() or (earliest and at < earliest):
            frappe.throw('زمان رویداد باید بعد از رویداد قبلی و حداکثر زمان جاری باشد.')
        if kind == 'Failed' and not description:
            frappe.throw('دلیل عدم تحویل را وارد کنید.')
        if proof_file:
            from asoud_erp.services.secretariat_letter_files import is_delivery_proof

            file = frappe.get_doc('File', proof_file)
            if (file.attached_to_doctype != DT or file.attached_to_name != name or not file.is_private
                    or not access.allowed(company, 'attachments.read')
                    or not access.file_visible(file, frappe.session.user)
                    or not is_delivery_proof(name, proof_file)):
                frappe.throw(access.DENIED, frappe.PermissionError)
        label = {'Sent': 'ارسال', 'Received': 'دریافت', 'Failed': 'عدم تحویل'}[kind]
        event(doc, f'{label} — {channel} — {at}: {description or ""}' + ('؛ مدرک تحویل پیوست شد.' if proof_file else ''))
        if proof_file:
            # Native immutable event metadata retains the association; public
            # history strips HTML, so it never reveals private File identifiers.
            from asoud_erp.services.correspondence_history import writing

            with writing(doc.name):
                doc.add_comment('Info', '<span data-proof-file="' + html.escape(proof_file, quote=True)
                    + '">ثبت مدرک تحویل خصوصی</span>')
        doc.delivery_status, doc.delivered_on = kind, at
        _save(doc)
        return doc

    return mutate(company, action, key, [name, expected, kind, method, occurred_at, note, proof_file], perform)
