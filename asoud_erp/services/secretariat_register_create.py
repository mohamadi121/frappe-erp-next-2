"""Create a register and its retry receipt in one Frappe transaction."""

import hashlib
import json
import re

import frappe
from frappe.utils import now_datetime

from asoud_erp.asoud_erp.doctype.asoud_secretariat_register.asoud_secretariat_register import register_insert
from asoud_erp.services.secretariat_register_codes import (
    PREFIX,
    SPACE,
    canonical,
    suggest,
    valid_code,
    valid_name,
)
from asoud_erp.services.secretariat_registers import BASE, FIELDS, REGISTER, _header, _writable_parent
from asoud_erp.services.secretariat_scope import current_office

METHOD = "asoud_erp.api.v1.secretariat_registers.create_secretariat_register"
RECEIPT = "ASOUD API Request"
SAVEPOINT = "asoud_create_secretariat_register"


def _digest(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def _type(value):
    if value not in PREFIX:
        frappe.throw("نوع دفتر ثبت باید وارده یا صادره باشد.", title="SECRETARIAT_REGISTER_TYPE_INVALID")


def context(company, secretariat_id):
    parent = _writable_parent(company, secretariat_id)
    return dict(company=parent.company, secretariat=_header(parent))


def _codes(parent_id, *, lock=False, excluding=None):
    query = "select r.register_code" + BASE
    if excluding is not None:
        query += " and r.name<>%(excluding)s"
    return [row[0] for row in frappe.db.sql(query + (" for update" if lock else ""),
                                          {"secretariat": parent_id, "excluding": excluding}) if row[0]]


def suggestion(company, secretariat_id, register_type):
    parent = _writable_parent(company, secretariat_id)
    _type(register_type)
    return dict(company=parent.company, secretariat=_header(parent), type=register_type,
                code=suggest(register_type, _codes(parent.name)))


def _code_taken():
    frappe.throw("این کد قبلاً در همین دبیرخانه استفاده شده است. لطفاً کد دیگری انتخاب کنید.",
                 title="SECRETARIAT_REGISTER_CODE_TAKEN")


def _claim(key, fingerprint, actor):
    # Reuse the existing receipt table without going through the offline API.
    # A no-op on duplicate avoids racing on a gap lock for an absent receipt.
    now = now_datetime()
    frappe.db.sql("""
        insert into `tabASOUD API Request`
        (name, request_key, method, payload_hash, status, owner, modified_by, creation, modified, docstatus, idx)
        values (%s,%s,%s,%s,'Processing',%s,%s,%s,%s,0,0)
        on duplicate key update name=name
    """, (key, key, METHOD, fingerprint, actor, actor, now, now))
    return frappe.db.get_value(RECEIPT, key, ["method", "payload_hash", "status", "response_json"],
                               as_dict=True, for_update=True)


def _validated_values(register_name, register_code, register_type, *, current_code=None):
    _type(register_type)
    title = register_name.strip(SPACE)
    if not valid_name(title):
        frappe.throw("نام دفتر ثبت باید قابل‌نمایش و حداکثر ۱۴۰ نویسه باشد.",
                     title="SECRETARIAT_REGISTER_NAME_INVALID")
    code = canonical(register_code)
    if not valid_code(code):
        frappe.throw("کد دفتر ثبت باید از حروف فارسی یا لاتین، عدد یا خط تیره تشکیل شود؛ حداکثر ۱۴۰ نویسه.",
                     title="SECRETARIAT_REGISTER_CODE_INVALID")
    return title, current_code if current_code is not None and canonical(current_code) == code else code


def create(company, secretariat_id, register_name, register_code, register_type, active, request_key):
    title, code = _validated_values(register_name, register_code, register_type)
    if not re.fullmatch(r"[0-9A-Za-z_-]{16,100}", request_key):
        frappe.throw("شناسه درخواست ذخیره معتبر نیست.")
    actor = frappe.session.user
    key = "secretariat-register-" + _digest(actor, request_key)
    frappe.db.savepoint(SAVEPOINT)
    try:
        parent = _writable_parent(company, secretariat_id, lock=True)
        current_office(parent.company, "write", capability="registers.manage")
        fingerprint = _digest(parent.company, parent.name, title, code, register_type, active)
        receipt = _claim(key, fingerprint, actor)
        if receipt.method != METHOD or receipt.payload_hash != fingerprint:
            frappe.throw("این شناسهٔ ذخیره قبلاً برای درخواست دیگری استفاده شده است.",
                         title="SECRETARIAT_REGISTER_REQUEST_KEY_REUSED")
        if receipt.status == "Completed":
            stored = json.loads(receipt.response_json)
            rows = frappe.db.sql(FIELDS + BASE + " and r.name=%(id)s for update",
                                 {"secretariat": parent.name, "id": stored["id"]}, as_dict=True)
            if not rows:
                frappe.throw("دفتر ثبت در این دبیرخانه یافت نشد.", title="SECRETARIAT_REGISTER_NOT_FOUND")
            # The verified original request is the receipt, not the mutable
            # current values. No copy of business data is stored in the receipt.
            register_id = stored["id"]
        else:
            if any(code == canonical(existing) for existing in _codes(parent.name, lock=True)):
                _code_taken()
            doc = frappe.get_doc(doctype=REGISTER, secretariat=parent.name, register_name=title,
                                 register_code=code, register_type=register_type, is_active=int(active))
            with register_insert(doc):
                doc.insert(ignore_permissions=True)
            register_id = doc.name
            # The shared receipt table must not contain other offices' register content.
            frappe.db.set_value(RECEIPT, key, {"status": "Completed", "response_json": json.dumps({"id": doc.name})})
        return dict(company=parent.company, secretariat=_header(parent),
                    register=dict(id=register_id, title=title, code=code, type=register_type, active=active))
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        # The HTTP request handler rolls the whole transaction back.
        raise
    except frappe.UniqueValidationError:
        frappe.db.rollback(save_point=SAVEPOINT)
        _code_taken()
    except Exception:
        frappe.db.rollback(save_point=SAVEPOINT)
        raise
