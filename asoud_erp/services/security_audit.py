"""Append-only security audit trail (ASOUD Security Audit).

Every row carries actor, action, time, source and result. Secrets never enter it:
``redact`` drops any key that looks like a password/token/secret and truncates values,
and callers pass identifiers, never credentials.
"""

import json
import re

SECRET_KEY = re.compile(r"pass(word|wd)?|pwd|token|secret|otp|code_hash|salt|authorization|api_key|sid|cookie|csrf",
                        re.IGNORECASE)
MAX_VALUE = 500
MAX_DEPTH = 4

RESULTS = ("success", "failure", "denied")


def redact(value, depth: int = 0):
    """A JSON-safe copy of ``value`` without secret-looking keys and with bounded size."""
    if depth > MAX_DEPTH:
        return "…"
    if isinstance(value, dict):
        return {str(k)[:80]: ("[حذف‌شده]" if SECRET_KEY.search(str(k)) else redact(v, depth + 1))
                for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple, set)):
        return [redact(v, depth + 1) for v in list(value)[:50]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"


def build_row(*, actor, action, result="success", source="", target_type="", target="", company="",
              details=None, occurred_on=None, agent=None) -> dict:
    if result not in RESULTS:
        raise ValueError("invalid audit result")
    row = {
        "doctype": "ASOUD Security Audit",
        "occurred_on": occurred_on,
        "actor": str(actor or "")[:140],
        "action": str(action)[:140],
        "result": result,
        "source": str(source or "")[:300],
        "target_type": str(target_type or "")[:140],
        "target": str(target or "")[:140],
        "company": str(company or "")[:140],
        "details": json.dumps(redact(details or {}), ensure_ascii=False),
    }
    # ``agent`` names the acting agent (B-WP3). ``actor`` stays the principal.
    # The key is added only when a non-empty agent is given, so the default
    # path is byte-identical to the pre-change row.
    if agent:
        row["agent"] = str(agent)[:140]
    return row


def request_source() -> str:
    """``ip | method`` of the current request, empty outside a request."""
    import frappe

    parts = []
    ip = getattr(frappe.local, "request_ip", None)
    if ip:
        parts.append(str(ip))
    form = getattr(frappe.local, "form_dict", None) or {}
    cmd = form.get("cmd") if hasattr(form, "get") else None
    if cmd:
        parts.append(str(cmd))
    return " | ".join(parts)


def record(action, *, result="success", actor=None, target_type="", target="", company="",
           details=None, source=None, commit=False, agent=None, strict=False) -> None:
    """Write one audit row. Strict callers include the write in their transaction.

    ``commit=True`` is for failures/denials where the caller is about to raise (which
    rolls the transaction back); the row is kept.

    ``agent`` optionally names the acting agent (B-WP3); ``actor`` stays the
    principal. Without it the row is identical to the pre-change behaviour.
    """
    import frappe
    from frappe.utils import now_datetime

    if strict and commit:
        raise ValueError("Strict audit must not commit independently.")
    try:
        row = build_row(
            actor=actor if actor is not None else frappe.session.user, action=action, result=result,
            source=source if source is not None else request_source(), target_type=target_type,
            target=target, company=company, details=details, occurred_on=now_datetime(),
            agent=agent)
        frappe.get_doc(row).insert(ignore_permissions=True)
        if commit and not frappe.flags.in_test:
            # keeps the row when the caller is about to raise (which rolls the request back)
            frappe.db.commit()
    except Exception:
        if strict:
            raise
        frappe.log_error(title="ASOUD Security Audit write failed")


def admin_read(doctype, name='', *, company='', user=None, category='confidential'):
    """Record authorized site-manager oversight, without committing mid-transaction."""
    import frappe
    from asoud_erp.services.system_admin import is_system_admin

    user = user or frappe.session.user
    if (user != frappe.session.user or not is_system_admin(user)
            or getattr(frappe.local, 'asoud_personnel_representation', None)):
        return
    seen = frappe.flags.setdefault('asoud_admin_read_audits', set())
    key = (doctype, name or '', company or '', category)
    if key in seen:
        return
    record('system_admin.sensitive_read', actor=user, target_type=doctype, target=name or '',
           company=company or '', details={'category': category, 'access': 'record' if name else 'collection'}, strict=True)
    seen.add(key)
    # Native Frappe v15 sync_database commits successful GETs only with this flag.
    # Failed requests still roll back; there is no independent commit here.
    request = getattr(frappe.local, 'request', None)
    if request and request.method in ('GET', 'HEAD'):
        frappe.local.flags.commit = True


def sensitive_document_read(doc, method=None, *args, **kwargs):
    """Audit authorized native sensitive-document reads without copying their content."""
    import frappe

    doctype = doc.get('doctype')
    if doctype not in {'Employee', 'ASOUD Party Profile', 'Salary Slip', 'Salary Structure Assignment',
                       'Bank Account', 'Bank Transaction', 'Payment Entry', 'Payment Request'}:
        return
    company = doc.get('company')
    if not company and doc.get('employee'):
        company = frappe.db.get_value('Employee', doc.get('employee'), 'company')
    admin_read(doctype, doc.get('name'), company=company, category='personnel_or_financial')
