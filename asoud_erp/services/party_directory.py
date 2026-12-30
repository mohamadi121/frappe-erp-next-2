"""Permission-filtered party directory, shared by list and detail APIs."""

from contextlib import contextmanager
from contextvars import ContextVar

import frappe

from asoud_erp.services.digits import to_ascii_digits

PARTY = "ASOUD Party Profile"
FINANCE_FIELDS = ("credit_limit", "opening_balance", "balance_type")
_CREATED = ContextVar("asoud_created_party", default=None)


@contextmanager
def registration_scope(doc, creating):
    token = _CREATED.set((doc.company, doc.name) if creating else None)
    try:
        yield
    finally:
        _CREATED.reset(token)


def is_registration(doc):
    return _CREATED.get() == (doc.company, doc.name)


def page_bounds(start=0, page_length=30):
    try:
        start, page_length = int(start), int(page_length)
    except (TypeError, ValueError):
        frappe.throw("شماره صفحه و تعداد رکورد باید عدد باشند.")
    if start < 0 or not 1 <= page_length <= 100:
        frappe.throw("شماره صفحه نامعتبر است؛ تعداد رکورد باید بین ۱ تا ۱۰۰ باشد.")
    return start, page_length


def options(filters, *, status="active", kind=None, review=None):
    if status not in ("active", "inactive", "all"):
        frappe.throw("وضعیت انتخاب‌شده معتبر نیست.")
    if status != "all":
        filters["disabled"] = int(status == "inactive")
    if kind:
        if kind not in ("Individual", "Organization"):
            frappe.throw("نوع شخص معتبر نیست.")
        filters["party_type"] = kind
    if review not in (None, "all", "identity", "missing_code", "incomplete"):
        frappe.throw("فیلتر بررسی پرونده معتبر نیست.")
    if review == "identity":
        filters["identity_review_required"] = 1
    elif review == "incomplete":
        filters["national_id"] = ["is", "not set"]
        filters["foreign_identifier"] = ["is", "not set"]
    elif review == "missing_code":
        # Native permissions apply to both sides. A hidden accounting link is
        # never exposed through this filter or its count.
        if not frappe.has_permission("ASOUD Floating Detail", "read"):
            frappe.throw("مجوز بررسی کدهای تفصیلی را ندارید.", frappe.PermissionError)
        active_groups = frappe.get_list("ASOUD Detail Group", filters={"disabled": 0},
            pluck="name", limit_page_length=0)
        linked = frappe.get_list(
            "ASOUD Floating Detail", filters={"linked_doctype": PARTY, "disabled": 0,
                "detail_group": ["in", active_groups or [""]]},
            pluck="linked_document", limit_page_length=0,
        )
        linked = [name for name in linked if name]
        identities = frappe.get_list(PARTY, filters={"name": ["in", linked or [""]],
            "person_identity": ["is", "set"]}, pluck="person_identity", limit_page_length=0)
        if identities:
            linked.extend(frappe.get_list(PARTY, filters={"company": filters["company"],
                "person_identity": ["in", identities]}, pluck="name", limit_page_length=0))
        filters["name"] = ["not in", linked or [""]]
    return filters


def search_terms(value):
    if not value:
        return []
    if not isinstance(value, str) or len(value) > 160:
        frappe.throw("متن جست‌وجو معتبر نیست یا بیش از حد طولانی است.")
    clean = to_ascii_digits(value.strip()).replace("ي", "ی").replace("ك", "ک")
    return list(dict.fromkeys((clean, clean.replace("ی", "ي").replace("ک", "ك"))))


def actions(company, doc=None, *, writable=None):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    result = {}
    for action in ("read", "create", "write", "export", "print", "share", "import"):
        result[action] = bool(
            frappe.has_permission(PARTY, action, doc=None if action == "create" else doc)
            and (not managed(user) or has_grant(user, company, PARTY, action))
        )
    if writable is None:
        from asoud_erp.services.business_permissions import allowed

        writable = allowed(company, 'party.manage')
    if not writable:
        result.update(create=False, write=False, share=False, **{'import': False})
    result["change_status"] = result["write"] and bool(
        {"System Manager", "Accounts Manager"}.intersection(frappe.get_roles()))
    result["read_codes"] = bool(frappe.has_permission("ASOUD Floating Detail", "read"))
    result["manage_codes"] = result["write"] and bool(frappe.has_permission("ASOUD Floating Detail", "write"))
    return result


def authorized_names(filters, or_filters, start, page_length):
    # get_list (not get_all) applies shares, owner/user permissions and the
    # central office query hook before SQL count and pagination.
    query = dict(filters=filters, or_filters=or_filters)
    totals = frappe.get_list(PARTY, fields=["count(name) as total"], **query)
    names = frappe.get_list(
        PARTY, pluck="name", order_by="modified desc, name asc",
        limit_start=start, limit_page_length=page_length, **query,
    )
    return names, int(totals[0].total) if totals else 0


def prepare_organization(company, request_id, payload):
    """Use the existing profile receipt, without assigning a person identity."""
    from asoud_erp.services import person_identity

    try:
        key = person_identity.request_key(frappe.session.user, request_id)
    except (ValueError, TypeError, AttributeError):
        frappe.throw("شناسه درخواست ثبت شرکت معتبر نیست.")
    digest = person_identity.fingerprint(payload)
    frappe.db.get_value("Company", company, "name", for_update=True)
    person_identity._lock_series(person_identity.SERIES)
    existing = frappe.db.get_value(PARTY, {"identity_request_key": key},
        ["name", "company", "party_type", "identity_request_hash"], as_dict=True, for_update=True)
    if existing and (existing.company != company or existing.party_type != "Organization"
                     or existing.identity_request_hash != digest):
        frappe.throw("این شناسه درخواست قبلاً با اطلاعات دیگری ثبت شده است.")
    return existing and existing.name, {"identity_request_key": key, "identity_request_hash": digest}


def store_credit(doc, value, action="write"):
    """Explicit authorized projection, analogous to the existing bank writer."""
    from asoud_erp.api.v1.party import _may_read_bank_details
    from asoud_erp.services.party_validation import financial_amount
    from asoud_erp.services.security_audit import record

    stored = financial_amount(frappe.db.get_value(PARTY, doc.name, "credit_limit", for_update=True))
    if value == stored:
        return
    if not _may_read_bank_details(doc.company, action):
        frappe.throw("مجوز تغییر سقف اعتبار را ندارید.", frappe.PermissionError)
    frappe.db.set_value(PARTY, doc.name, "credit_limit", value)
    doc.credit_limit = value
    record("party.credit_change", strict=True, company=doc.company, target_type=PARTY,
           target=doc.name, details={"changed_fields": ["credit_limit"]})
