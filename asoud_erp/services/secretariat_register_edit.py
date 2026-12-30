"""Scoped settings changes and a projection of native Frappe Version history."""

import json

import frappe
from frappe.utils import get_datetime

from asoud_erp.asoud_erp.doctype.asoud_secretariat_register.asoud_secretariat_register import register_edit
from asoud_erp.services.secretariat_register_codes import canonical
from asoud_erp.services.secretariat_register_create import _code_taken, _codes, _validated_values
from asoud_erp.services.secretariat_registers import REGISTER, _detail_data, _register, _writable_parent
from asoud_erp.services.secretariat_scope import current_office

SAVEPOINT = "asoud_edit_secretariat_register"
FIELDS = ("register_name", "register_code", "register_type", "is_active")
PAGE, LIMIT = 20, 200


def _state(doc):
    return {field: _value(field, doc.get(field)) for field in FIELDS}


def _value(field, value):
    if field == "is_active":
        if value not in (0, 1, "0", "1"):
            raise ValueError("invalid register status")
        return value in (1, "1")
    if not isinstance(value, str):
        raise ValueError("invalid register value")
    return value


def _changes(raw):
    changes = {}
    for field, before, after in json.loads(raw).get("changed", []):
        if field not in FIELDS:
            continue
        if field in changes:
            raise ValueError("duplicate field in Version")
        changes[field] = (_value(field, before), _value(field, after))
    return changes


def _versions(doc, limit):
    # Frappe reads its own Version insert in the same transaction. The parent
    # lock already serializes edits; don't take a range lock on shared Version.
    return frappe.db.sql(
        "select name, data, owner, creation from `tabVersion` "
        "where ref_doctype=%s and docname=%s order by creation desc, name desc limit %s",
        (REGISTER, doc.name, limit), as_dict=True)


def update(company, secretariat_id, register_id, revision, register_name, register_code, register_type, active):
    frappe.db.savepoint(SAVEPOINT)
    try:
        # Same order as create: parent first, then the register. Different
        # registers under this parent cannot concurrently choose the same code.
        parent = _writable_parent(company, secretariat_id, lock=True)
        doc = _register(parent, register_id, lock=True)
        current_office(parent.company, "write", capability="registers.manage")
        if str(doc.modified) != revision:
            frappe.throw("مشخصات این دفتر ثبت تغییر کرده است. اطلاعات جدید را دریافت و تغییرات خود را بررسی کنید.",
                         title="SECRETARIAT_REGISTER_CONFLICT")
        title, code = _validated_values(register_name, register_code, register_type, current_code=doc.register_code)
        before = _state(doc)
        after = dict(zip(FIELDS, (title, code, register_type, active), strict=True))
        expected = {key: (before[key], value) for key, value in after.items() if before[key] != value}
        if not expected:
            return _detail_data(parent, doc)
        if {'register_code', 'register_type'} & expected.keys():
            from asoud_erp.services.secretariat_letter_access import COMMUNICATION, ready

            if ready() and frappe.db.exists(COMMUNICATION, {'letter_register': doc.name, 'official_number': ['is', 'set']}):
                frappe.throw('کد و نوع دفتر پس از نخستین ثبت رسمی قابل تغییر نیست.')
        if (doc.is_active and not active) or 'register_type' in expected:
            from asoud_erp.services.secretariat_dependencies import require_unused

            require_unused(parent.name, doc.name)
        if "register_code" in expected and any(
            canonical(code) == canonical(other) for other in _codes(parent.name, lock=True, excluding=doc.name)
        ):
            _code_taken()
        if not doc.meta.track_changes:
            frappe.throw("ثبت تاریخچهٔ دفتر در این محیط فعال نیست. تغییری ذخیره نشد.",
                         title="SECRETARIAT_REGISTER_VERSION_UNAVAILABLE")
        # Native Version is written by Document.save; refuse partial success.
        doc.update(after)
        with register_edit(doc):
            doc.save(ignore_permissions=True, ignore_version=False)
        versions = _versions(doc, 1)
        try:
            version = versions[0]
            verified = (version.owner == frappe.session.user and version.creation >= get_datetime(doc.modified)
                        and _changes(version.data) == expected)
        except (IndexError, KeyError, TypeError, ValueError):
            verified = False
        if not verified:
            frappe.throw("تاریخچهٔ معتبر ذخیره نشد؛ تغییرات دفتر ثبت بازگردانده شد.",
                         title="SECRETARIAT_REGISTER_VERSION_UNAVAILABLE")
        return _detail_data(parent, doc)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except frappe.UniqueValidationError:
        frappe.db.rollback(save_point=SAVEPOINT)
        _code_taken()
    except Exception:
        frappe.db.rollback(save_point=SAVEPOINT)
        raise


def _actor(user):
    # Never substitute the User name (which can be an email address).
    if not user:
        return "نامشخص"
    name = frappe.db.get_value("User", user, "full_name")
    return name if name and not (name == user and "@" in name) else "کاربر ثبت‌شده"


def history(company, secretariat_id, register_id, start):
    if not 0 <= start <= LIMIT:
        frappe.throw("شمارهٔ صفحهٔ تاریخچه معتبر نیست.")
    parent = _writable_parent(company, secretariat_id)
    doc = _register(parent, register_id)
    versions = _versions(doc, LIMIT + 1)
    partial = (not doc.meta.track_changes or len(versions) > LIMIT
               or (doc.modified != doc.creation and (not versions or versions[0].creation < doc.modified)))
    state = _state(doc)
    events = []
    for version in versions[:LIMIT]:
        try:
            changes = _changes(version.data)
            if not changes or any(state[field] != new for field, (_, new) in changes.items()):
                raise ValueError("history gap")
        except (AttributeError, KeyError, TypeError, ValueError):
            partial = True
            break
        state.update({field: old for field, (old, _) in changes.items()})
        event = ("activated" if changes["is_active"][1] else "deactivated") if (
            tuple(changes) == ("is_active",)) else "edited"
        # Resolve the names only for this response's page, not all 200 rows.
        events.append(dict(kind=event, at=str(version.creation), user=version.owner,
                           changes=[dict(field=field, before=old, after=new) for field, (old, new) in changes.items()]))
    if doc.creation:
        events.append(dict(kind="created", at=str(doc.creation), user=doc.owner, changes=[]))
    else:
        partial = True
    page = events[start:start + PAGE]
    for event in page:
        event["actor"] = _actor(event.pop("user"))
    return dict(_detail_data(parent, doc), events=page, partial=partial,
                next_start=start + PAGE if start + PAGE < len(events) else None)
