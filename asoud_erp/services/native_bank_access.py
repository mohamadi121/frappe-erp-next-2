"""Protect bank fields on native documents while retaining native payment processing."""

import json

import frappe

from asoud_erp.services.request_access import company_access

BANK_LEVEL = 9
DENIED = "مجوز دسترسی به اطلاعات کامل بانکی در این دفتر وجود ندارد."
PERSONNEL_FIELDS = {
    "Employee": ("bank_name", "bank_ac_no", "iban", "asoud_card_number", "asoud_account_holder",
                 "ifsc_code", "micr_code"),
    "Salary Slip": ("bank_name", "bank_account_no"),
    "ASOUD Party Profile": ("bank_name", "iban", "account_number", "card_number", "account_holder",
                            "credit_limit", "opening_balance", "balance_type"),
}
PAYMENT_FIELDS = {
    "Bank Account": ("bank_account_no", "iban"),
    "Bank Transaction": ("bank_party_name", "bank_party_iban", "bank_party_account_number"),
    "Payment Entry": ("bank_account_no",),
    "Payment Request": ("bank_account_no", "iban"),
}
PAYMENT_ROLES = ("Accounts User", "Accounts Manager")
BANK_FIELDS_BY_DOCTYPE = {**PERSONNEL_FIELDS, **PAYMENT_FIELDS}


def ensure_native_bank_permissions():
    """Set property metadata only. Site installs and migrations call this idempotently."""
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter
    from frappe.permissions import add_permission, update_permission_property

    for doctype, fields in BANK_FIELDS_BY_DOCTYPE.items():
        if not frappe.db.exists("DocType", doctype):
            continue
        meta = frappe.get_meta(doctype)
        if doctype in PERSONNEL_FIELDS and any(
                int(row.permlevel or 0) == BANK_LEVEL and (row.read or row.write) for row in meta.permissions):
            frappe.throw("سطح دسترسی ۹ در پروندهٔ پرسنلی یا فیش حقوقی برای اطلاعات بانکی رزرو است.")
        for field in fields:
            df = meta.get_field(field)
            if not df:
                continue
            if int(df.permlevel or 0) != BANK_LEVEL:
                make_property_setter(doctype, field, "permlevel", BANK_LEVEL, "Int", is_system_generated=True)
            if doctype in PERSONNEL_FIELDS and not df.get("report_hide"):
                make_property_setter(doctype, field, "report_hide", 1, "Check", is_system_generated=True)
            if doctype in PERSONNEL_FIELDS and not df.get("no_copy"):
                make_property_setter(doctype, field, "no_copy", 1, "Check", is_system_generated=True)
        if doctype not in PAYMENT_FIELDS:
            continue
        # Preserve whichever level-zero payment permissions the site already grants.
        for role in PAYMENT_ROLES:
            permitted = [row for row in meta.permissions
                         if row.role == role and not row.permlevel and row.read and not row.if_owner]
            if not permitted:
                continue
            existing = frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": role,
                "permlevel": BANK_LEVEL, "if_owner": 0}, ["name", "read", "write"], as_dict=True)
            if not existing:
                add_permission(doctype, role, permlevel=BANK_LEVEL)
            elif not existing.read:
                update_permission_property(doctype, role, BANK_LEVEL, "read", 1)
            write = any(row.write for row in permitted)
            if write and (not existing or not existing.write):
                update_permission_property(doctype, role, BANK_LEVEL, "write", 1)
        frappe.clear_cache(doctype=doctype)


def bank_account_company(doc):
    if doc.party_type != "Employee":
        return doc.company
    employee_company = frappe.db.get_value("Employee", doc.party, "company") if doc.party else None
    if not employee_company or (doc.company and doc.company != employee_company):
        frappe.throw(DENIED, frappe.PermissionError)
    return employee_company


def require_payment_scope(doc, user):
    """A personnel bank account share cannot confer finance or company rights."""
    company = bank_account_company(doc) if doc.doctype == "Bank Account" else doc.company
    if company and not company_access(company, user):
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.doctype != "Bank Account" and doc.get("party_type") == "Employee" and doc.get("party"):
        if frappe.db.get_value("Employee", doc.party, "company") != company:
            frappe.throw(DENIED, frappe.PermissionError)
    if doc.doctype in {"Payment Entry", "Payment Request", "Bank Transaction"} and doc.get("bank_account"):
        bank = frappe.get_doc("Bank Account", doc.bank_account)
        bank_company = bank_account_company(bank)
        if bank_company and bank_company != company:
            frappe.throw(DENIED, frappe.PermissionError)
    if doc.doctype != "Bank Account" or doc.party_type != "Employee":
        return
    if user == "Administrator":
        return
    from asoud_erp.services.office_permission_scope import has_grant, managed

    if (not set(PAYMENT_ROLES).intersection(frappe.get_roles(user))
            or (managed(user) and not has_grant(user, company, "Bank Account", "read"))):
        frappe.throw(DENIED, frappe.PermissionError)


def payment_query_scope(doctype, user, companies, scope):
    table = f"`tab{doctype}`"
    office_values = ",".join(frappe.db.escape(company) for company in companies)
    employee = (f"EXISTS (SELECT 1 FROM `tabEmployee` AS bank_party "
                f"WHERE bank_party.name = {table}.party AND bank_party.company IN ({office_values}) "
                f"AND bank_party.company = COALESCE(NULLIF({table}.company, ''), bank_party.company))")
    if doctype == "Bank Account":
        if not set(PAYMENT_ROLES).intersection(frappe.get_roles(user)):
            employee = "1=0"
        # A personnel Bank Account can inherit its office from its Employee link.
        return (f"(({scope}) AND COALESCE({table}.party_type, '') != 'Employee' OR "
                f"{table}.party_type = 'Employee' AND {employee})")
    account = (f"(COALESCE({table}.bank_account, '') = '' OR EXISTS ("
               f"SELECT 1 FROM `tabBank Account` AS payment_bank WHERE payment_bank.name = {table}.bank_account "
               f"AND COALESCE(NULLIF(payment_bank.company, ''), {table}.company) = {table}.company "
               f"AND (COALESCE(payment_bank.party_type, '') != 'Employee' OR EXISTS ("
               f"SELECT 1 FROM `tabEmployee` AS account_holder WHERE account_holder.name = payment_bank.party "
               f"AND account_holder.company = {table}.company))))")
    return f"({scope}) AND (COALESCE({table}.party_type, '') != 'Employee' OR {employee}) AND {account}"


def require_bank_filter_permissions(doctype, user, filters=None):
    fields = BANK_FIELDS_BY_DOCTYPE.get(doctype)
    if not fields or user == "Administrator":
        return
    if filters is None:
        local = getattr(frappe, "local", None)
        if not getattr(local, "request", None):
            return
        form = getattr(local, "form_dict", None) or {}
        criteria_set = (form.get("filters"), form.get("or_filters"))
    else:
        criteria_set = (filters,)
    queried = set()
    for criteria in criteria_set:
        if isinstance(criteria, str):
            try:
                criteria = json.loads(criteria)
            except ValueError:
                continue  # The native request parser handles malformed input.
        if isinstance(criteria, dict):
            queried.update(criteria)
        elif isinstance(criteria, (list, tuple)):
            for clause in criteria:
                if isinstance(clause, (list, tuple)) and len(clause) >= 2:
                    queried.add(str(clause[1] if len(clause) == 4 else clause[0]))
    sensitive = {key.rsplit(".", 1)[-1].strip('`" ') for key in queried if isinstance(key, str)} & set(fields)
    if sensitive:
        from frappe.model import get_permitted_fields

        if sensitive - set(get_permitted_fields(doctype, user=user)):
            frappe.throw(DENIED, frappe.PermissionError)


@frappe.whitelist()
def get_document(doctype, name=None, filters=None, parent=None):
    from frappe.client import get

    if not name and filters:
        require_bank_filter_permissions(doctype, frappe.session.user, filters)
    result = get(doctype, name=name, filters=filters, parent=parent)
    from asoud_erp.services.security_audit import sensitive_document_read

    sensitive_document_read(result)
    return result


@frappe.whitelist()
def get_bank_account_details(bank_account):
    """Keep the ERPNext Desk contract for authorized payments."""
    from erpnext.accounts.doctype.bank_account.bank_account import get_bank_account_details as native_details

    account = frappe.get_doc("Bank Account", bank_account)
    require_payment_scope(account, frappe.session.user)
    account.check_permission("read")
    if frappe.session.user != "Administrator":
        account.apply_fieldlevel_read_permissions()
        # Native handler reads columns straight from the DB, so honor the field boundary here.
        if not account.get("bank_account_no"):
            return {"account": account.account, "bank": account.bank, "bank_account_no": None}
    from asoud_erp.services.security_audit import sensitive_document_read

    sensitive_document_read(account)
    return native_details(bank_account)


def _payment_source(doctype, name):
    if not isinstance(doctype, str) or not doctype or not isinstance(name, str) or not name:
        frappe.throw("سند مرجع پرداخت معتبر نیست.")
    source = frappe.get_doc(doctype, name)
    source.check_permission("read")
    if not company_access(source.get("company"), frappe.session.user):
        frappe.throw(DENIED, frappe.PermissionError)
    return source


@frappe.whitelist()
def get_payment_entry(dt, dn, party_amount=None, bank_account=None, bank_amount=None, party_type=None,
                      payment_type=None, reference_date=None, ignore_permissions=False,
                      created_from_payment_request=False):
    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry as native_payment_entry

    _payment_source(dt, dn)
    result = native_payment_entry(
        dt, dn, party_amount=party_amount, bank_account=bank_account, bank_amount=bank_amount,
        party_type=party_type, payment_type=payment_type, reference_date=reference_date,
        ignore_permissions=False, created_from_payment_request=created_from_payment_request,
    )
    return _payment_result("Payment Entry", result)


def _payment_result(doctype, result):
    if not result:
        return result
    doc = frappe.get_doc({**result, "doctype": doctype}) if isinstance(result, dict) else result
    require_payment_scope(doc, frappe.session.user)
    doc.apply_fieldlevel_read_permissions()
    return doc.as_dict() if isinstance(result, dict) else doc


@frappe.whitelist()
def make_payment_entry_from_request(docname):
    from erpnext.accounts.doctype.payment_request.payment_request import make_payment_entry

    source = _payment_source("Payment Request", docname)
    require_payment_scope(source, frappe.session.user)
    return _payment_result("Payment Entry", make_payment_entry(docname))


def redact_bank_print(doc, method=None, *args, **kwargs):
    fields = BANK_FIELDS_BY_DOCTYPE.get(doc.doctype)
    if fields and frappe.session.user != "Administrator":
        for field in fields:
            df = doc.meta.get_field(field)
            if df and not doc.has_permlevel_access_to(field, df):
                doc.set(field, None)
    from asoud_erp.services.security_audit import sensitive_document_read

    sensitive_document_read(doc)



def redact_versions(docinfo):
    fields = BANK_FIELDS_BY_DOCTYPE.get(docinfo.get("doctype"))
    if not fields:
        return
    for version in docinfo.get("versions") or []:
        try:
            raw = version.get("data")
            data = raw if isinstance(raw, (dict, list)) else json.loads(raw or "{}")
        except (ValueError, TypeError):
            data = {}
        version["data"] = json.dumps(_redact_fields(data, set(fields)), ensure_ascii=False)


def _redact_fields(value, fields):
    if isinstance(value, dict):
        return {key: _redact_fields(item, fields) for key, item in value.items() if key not in fields}
    if isinstance(value, list):
        if value and isinstance(value[0], str) and value[0] in fields:
            return [value[0], "••••", "••••"]
        return [_redact_fields(item, fields) for item in value]
    return value


def protect_bank_version(doc, user=None, **kwargs):
    from asoud_erp.services.directive_history_access import protected
    from asoud_erp.services.personnel_insurer_scope import guard_insurer_version

    if protected(doc.ref_doctype, doc.docname):
        frappe.throw('سوابق دستور را از صفحه مجاز همان دستور مشاهده کنید.', frappe.PermissionError)
    user = user or frappe.session.user
    guard_insurer_version(doc, user)
    fields = BANK_FIELDS_BY_DOCTYPE.get(doc.ref_doctype)
    if user != "Administrator" and fields:
        try:
            data = json.loads(doc.data or "{}")
        except (ValueError, TypeError):
            frappe.throw(DENIED, frappe.PermissionError)
        if _redact_fields(data, set(fields)) != data:
            frappe.throw(DENIED, frappe.PermissionError)


def bank_version_query(user=None):
    from asoud_erp.services.directive_history_access import denied_clause
    from asoud_erp.services.personnel_insurer_scope import insurer_version_denials
    from asoud_erp.services.request_access import _deny_shared_protected_list

    user = user or frappe.session.user
    directive_denied = denied_clause('Version', 'ref_doctype', 'docname')
    if user == "Administrator":
        return 'NOT ' + directive_denied
    protected = insurer_version_denials(user)
    protected.append(directive_denied)
    for doctype, fields in BANK_FIELDS_BY_DOCTYPE.items():
        field_terms = " OR ".join(
            f"LOCATE({frappe.db.escape(json.dumps(field))}, `tabVersion`.data) > 0" for field in fields
        )
        protected.append(f"(`tabVersion`.ref_doctype = {frappe.db.escape(doctype)} AND ({field_terms}))")
    condition = " OR ".join(protected)
    _deny_shared_protected_list("Version", user, condition)
    return f"NOT ({condition})"


@frappe.whitelist()
def make_payment_request(**values):
    from erpnext.accounts.doctype.payment_request.payment_request import (
        make_payment_request as native_payment_request,
    )

    source = _payment_source(values.get("dt"), values.get("dn"))
    if values.get("ref_doc") or (values.get("company") and values["company"] != source.company):
        frappe.throw(DENIED, frappe.PermissionError)
    if values.get("party_type") == "Employee":
        employee = values.get("party") or source.get("customer")
        if not employee or frappe.db.get_value("Employee", employee, "company") != source.company:
            frappe.throw(DENIED, frappe.PermissionError)
    return _payment_result("Payment Request", native_payment_request(**values))
