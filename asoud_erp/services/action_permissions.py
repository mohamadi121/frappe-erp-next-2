"""Strict storage contracts for shared office-scoped business action permissions."""

import json
import re
from contextlib import contextmanager
from hashlib import sha256

from asoud_erp.services.business_permissions import KEYS as BUSINESS_ACTIONS
from asoud_erp.services.directive_action_grants import CONTROL
from asoud_erp.services.directive_action_grants import GRANTABLE as DIRECTIVE_ACTIONS
from asoud_erp.services.secretariat_permission_contract import GRANTABLE_ACTIONS

OMITTED = object()
FIELD = 'action_permissions_json'
ASSIGNMENT = 'ASOUD Access Assignment'
FORM_ACTION = re.compile(r'form\.([0-9a-f]{32})\.(read|submit)\Z')


def keys(value):
    if (not isinstance(value, list) or len(value) > 4096
            or any(not isinstance(item, str) or (item not in GRANTABLE_ACTIONS and item not in DIRECTIVE_ACTIONS
                and item not in BUSINESS_ACTIONS and not FORM_ACTION.fullmatch(item)) for item in value)
            or len(set(value)) != len(value)):
        raise ValueError('فهرست مجوزهای تخصصی نامعتبر، ناشناخته یا تکراری است.')
    if set(value) & DIRECTIVE_ACTIONS and CONTROL not in value:
        raise ValueError('برای تخصیص اقدامات دستورات، کنترل اختصاصی دستورات را نیز انتخاب کنید.')
    return sorted(value)


def operational(company, action):
    """Resolve live form identity; syntax alone never authorizes an action."""
    import frappe

    if action.startswith('secretariat.'):
        from asoud_erp.services.secretariat_letter_access import action_ready

        return action_ready(action) and bool(frappe.db.exists(
            'ASOUD Company Setup', {'name': company, 'office_saved': 1}))
    if action in DIRECTIVE_ACTIONS or action in BUSINESS_ACTIONS:
        return frappe.db.has_column(ASSIGNMENT, FIELD) and bool(frappe.db.exists(
            'ASOUD Company Setup', {'name': company, 'office_saved': 1}))
    match = FORM_ACTION.fullmatch(action)
    if not match or not frappe.db.has_column('ASOUD Form', 'explicit_access'):
        return False
    doc = frappe.db.get_value('ASOUD Form', match[1],
        ['company', 'explicit_access', 'active_revision', 'disabled', 'kind'], as_dict=True)
    return bool(doc and doc.company == company and doc.explicit_access and doc.active_revision
        and not doc.disabled and doc.kind in {'Request', 'Document'})


def validate_additions(company, before, after):
    import frappe

    previous, current = set(before), set(after)
    if any(not operational(company, key) for key in current - previous):
        frappe.throw('مجوز جدید باید متعلق به قابلیت عملیاتی و فرم فعال همین دفتر باشد.', frappe.PermissionError)
    for key in current:
        match = FORM_ACTION.fullmatch(key)
        if match and match[2] == 'submit':
            read = f'form.{match[1]}.read'
            if read not in current and (key not in previous or read in previous):
                frappe.throw('مجوز ارسال فرم به مجوز مشاهده همان فرم نیاز دارد.', frappe.PermissionError)


def form_allowed(doc, action='read', user=None):
    """New custom forms require an explicit account grant in the existing store.

    Existing forms retain their original schema ACL; publication never migrates
    old permissions implicitly. Business eligibility is checked by the caller.
    """
    import frappe

    from asoud_erp.services.office_permission_scope import has_action_permission

    if not doc.get('explicit_access'):
        return True
    user = user or frappe.session.user
    prefix = f'form.{doc.name}'
    return has_action_permission(user, doc.company, f'{prefix}.{action}') and (
        action != 'submit' or has_action_permission(user, doc.company, f'{prefix}.read'))


def form_groups(company, can_edit=False, *, include_legacy=False):
    import frappe

    if not frappe.db.has_column('ASOUD Form', 'explicit_access'):
        return []
    filters = {'company': company, 'kind': ['in', ['Request', 'Document']]}
    if not include_legacy:
        filters['explicit_access'] = 1
    rows = frappe.get_all('ASOUD Form', filters=filters,
        fields=['name', 'title', 'module_key', 'active_revision', 'disabled', 'explicit_access'], order_by='title', limit_page_length=0)
    groups = []
    for row in rows:
        active = bool(row.active_revision and not row.disabled)
        for group, operation, label in [('access', 'read', 'مشاهده فرم'), ('operations', 'submit', 'ارسال فرم')]:
            item = dict(title=f'{row.title} · {label}', action_keys=[f'form.{row.name}.{operation}'], grantable=active and bool(row.explicit_access),
                legacy=not bool(row.explicit_access),
                requires_grants={'ASOUD Form': ['read']} if include_legacy else {},
                requires=[f'form.{row.name}.read'] if operation == 'submit' else [],
                revocable=can_edit,
                editable=active and can_edit and bool(row.explicit_access), operational=active, state='operational' if active else 'inactive',
                status='تابع شرایط فرم، سند و گردش کار' if active else 'فرم منتشر نشده یا غیرفعال است.')
            groups.append(dict(key=f'form.{row.name}.{group}', title=f'{row.title} — {label}',
                module=row.module_key, group=group, scope='company', status=item['status'],
                items=[label], permissions=[item]))
    return groups


def assigned(raw):
    if raw is None or raw == '':
        return []
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or set(doc) != {'schema_version', 'action_permissions'}
            or type(doc['schema_version']) is not int or doc['schema_version'] != 1):
        raise ValueError('ساختار مجوز تخصیص‌یافته معتبر نیست.')
    return keys(doc['action_permissions'])


def template(raw):
    doc = json.loads(raw or '{}')
    if not isinstance(doc, dict):
        raise ValueError('ساختار الگوی مجوز معتبر نیست.')
    if 'schema_version' not in doc:
        return doc, []
    if (set(doc) != {'schema_version', 'native_permissions', 'action_permissions'}
            or type(doc['schema_version']) is not int or doc['schema_version'] != 2
            or not isinstance(doc['native_permissions'], dict)):
        raise ValueError('نسخه الگوی مجوز پشتیبانی نمی‌شود.')
    return doc['native_permissions'], keys(doc['action_permissions'])


def assignment_json(value):
    return json.dumps({'schema_version': 1, 'action_permissions': keys(value)}, sort_keys=True)


def template_json(native, actions):
    return json.dumps({
        'schema_version': 2, 'native_permissions': native, 'action_permissions': keys(actions),
    }, sort_keys=True)


def field_ready():
    import frappe

    return frappe.db.has_column(ASSIGNMENT, FIELD)


def office_authority(company, *, lock=False):
    import frappe

    from asoud_erp.services.secretariat_routing import office_matches

    # Existing unrestricted administrator identity, not a role which can be
    # granted via a profile. Even this identity is bound to the active office.
    from asoud_erp.services.system_admin import is_system_admin

    if (not is_system_admin()
            or getattr(frappe.local, 'asoud_personnel_representation', None)
            or not field_ready()):
        return False
    office = frappe.db.get_value('ASOUD Company Setup', company, 'office_saved', for_update=lock)
    return bool(office and office_matches(company, frappe.session.user, lock=lock))


def require_authority(company, *, target=None):
    import frappe

    if target == frappe.session.user or not office_authority(company, lock=True):
        frappe.throw('برای تغییر مجوز تخصصی، اختیار مستقل و دفتر جاری معتبر لازم است.', frappe.PermissionError)


def validate_assignment_write(doc):
    import frappe

    before = doc.get_doc_before_save()
    raw = doc.get(FIELD)
    if (raw or '') == ((before.get(FIELD) if before else None) or ''):
        return
    if not before or frappe.flags.get('asoud_action_assignment_write') != (doc.name, raw):
        frappe.throw('تغییر مستقیم مجوز تخصصی تخصیص مجاز نیست.', frappe.PermissionError)
    assigned(raw)


@contextmanager
def writing(doc, raw):
    import frappe

    previous = frappe.flags.get('asoud_action_assignment_write')
    frappe.flags.asoud_action_assignment_write = (doc.name, raw)
    try:
        doc.set(FIELD, raw)
        yield
    finally:
        frappe.flags.asoud_action_assignment_write = previous


@contextmanager
def atomic(point='asoud_action_permissions_write'):
    import frappe

    frappe.db.savepoint(point)
    try:
        yield
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise  # The outer Frappe request rolls back the transaction.
    except Exception:
        frappe.db.rollback(save_point=point)
        raise


def delta(before, after):
    return {'added': sorted(set(after) - set(before)), 'removed': sorted(set(before) - set(after))}


def online_request(company, method, request_key, payload, perform, read, *, target=None):
    """Deduplicate explicitly keyed online mutations without replaying stale access."""
    import frappe

    if not isinstance(request_key, str) or not re.fullmatch(r'[0-9A-Za-z_-]{16,100}', request_key):
        frappe.throw('شناسهٔ درخواست ذخیره معتبر نیست.')
    require_authority(company, target=target)
    actor = frappe.session.user
    key = 'action-permissions-' + sha256(json.dumps([actor, request_key]).encode()).hexdigest()
    fingerprint = sha256(json.dumps([company, payload], sort_keys=True).encode()).hexdigest()
    with atomic('asoud_action_permissions_receipt'):
        receipt = frappe.db.get_value('ASOUD API Request', key,
            ['status', 'owner', 'method', 'payload_hash', 'response_json'], as_dict=True, for_update=True)
        if receipt:
            if (receipt.owner != actor or receipt.method != method or receipt.payload_hash != fingerprint
                    or receipt.status != 'Completed'):
                frappe.throw('شناسهٔ درخواست قبلاً استفاده شده است.', frappe.TimestampMismatchError)
            saved = json.loads(receipt.response_json)
            result = read(saved)
            if (result.get('modified') or result.get('token')) != saved['revision']:
                frappe.throw('دسترسی پس از این درخواست تغییر کرده است؛ نسخه جاری را بازبینی کنید.',
                             frappe.TimestampMismatchError)
            return result
        previous = frappe.flags.get('asoud_action_receipt')
        frappe.flags.asoud_action_receipt = key
        try:
            result = perform()
        finally:
            frappe.flags.asoud_action_receipt = previous
        frappe.get_doc({'doctype': 'ASOUD API Request', 'request_key': key, 'method': method,
            'payload_hash': fingerprint, 'status': 'Completed', 'response_json': json.dumps({
                'name': result.get('name'), 'revision': result.get('modified') or result.get('token'),
            })}).insert(ignore_permissions=True)
        return result
