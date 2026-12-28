from datetime import date

import frappe
from frappe import _

from asoud_erp.api.v1.responses import success
from asoud_erp.services.erp_documents import has_roles
from asoud_erp.services.office_permission_scope import has_grant, managed
from asoud_erp.services.reporting_service import running_balance
from asoud_erp.services.request_access import company_access, require_company

REPORT_ROLES = ("System Manager", "Accounts Manager", "Accounts User")


MAX_LEDGER_ROWS = 5000


def _validate_period(from_date: str, to_date: str):
    try:
        start = date.fromisoformat(str(from_date))
        end = date.fromisoformat(str(to_date))
    except ValueError:
        frappe.throw(_("تاریخ ابتدا و انتهای گزارش معتبر نیست."))
    if start > end:
        frappe.throw(_("تاریخ ابتدا نباید پس از تاریخ انتها باشد."))
    return start, end


def may_read_reports(company):
    user = frappe.session.user
    if not company_access(company, user):
        return False
    scoped = managed(user)
    if not scoped and not has_roles(REPORT_ROLES, company):
        return False
    return all(frappe.has_permission(doctype, action) and
               (not scoped or has_grant(user, company, doctype, action))
               for doctype, action in (("Account", "read"), ("GL Entry", "read"), ("GL Entry", "report")))


def _require_report(company):
    require_company(company)
    if not may_read_reports(company):
        frappe.throw(_("مجوز مشاهده گزارش مالی این دفتر را ندارید."), frappe.PermissionError)


def _account_scope(company: str, account: str | None) -> list[str]:
    filters = {"company": company}
    if account:
        rows = frappe.get_list("Account", filters={**filters, "name": account},
                               fields=["lft", "rgt"], limit_page_length=1)
        if not rows:
            frappe.throw(_("حساب انتخاب‌شده در این دفتر قابل مشاهده نیست."))
        filters.update({"lft": [">=", rows[0].lft], "rgt": ["<=", rows[0].rgt]})
    return frappe.get_list("Account", filters=filters, pluck="name", limit_page_length=0)


def _base_filters(company: str, accounts: list[str]) -> dict:
    return {"company": company, "is_cancelled": 0, "account": ["in", accounts]}


def _totals(filters, group=False):
    if not filters["account"][1]:
        return []
    fields = ["sum(debit) as debit", "sum(credit) as credit", "count(name) as total_rows"]
    if group:
        fields.insert(0, "account")
    return frappe.get_list("GL Entry", filters=filters, fields=fields,
                           group_by="account" if group else None,
                           order_by="account asc" if group else "", limit_page_length=0)


@frappe.whitelist()
def trial_balance(company: str, from_date: str, to_date: str, account: str | None = None) -> dict:
    _require_report(company)
    start, end = _validate_period(from_date, to_date)
    filters = _base_filters(company, _account_scope(company, account))
    opening_rows = _totals({**filters, "posting_date": ["<", start]}, group=True)
    period_rows = _totals({**filters, "posting_date": ["between", [start, end]]}, group=True)
    opening_by_account = {row.account: float(row.debit or 0) - float(row.credit or 0)
                          for row in opening_rows}
    period_by_account = {row.account: (float(row.debit or 0), float(row.credit or 0))
                         for row in period_rows}
    opening_debit_total = opening_credit_total = 0.0
    total_debit = total_credit = 0.0
    closing_debit_total = closing_credit_total = 0.0
    result = []
    for name in sorted(opening_by_account.keys() | period_by_account.keys()):
        opening = opening_by_account.get(name, 0.0)
        debit, credit = period_by_account.get(name, (0.0, 0.0))
        closing = opening + debit - credit
        opening_debit_total += max(opening, 0)
        opening_credit_total += max(-opening, 0)
        total_debit += debit
        total_credit += credit
        closing_debit_total += max(closing, 0)
        closing_credit_total += max(-closing, 0)
        result.append(
            {
                "account": name,
                "opening_debit": max(opening, 0),
                "opening_credit": max(-opening, 0),
                "period_debit": debit,
                "period_credit": credit,
                "closing_debit": max(closing, 0),
                "closing_credit": max(-closing, 0),
            }
        )
    return success(
        {
            "rows": result,
            "currency": frappe.get_cached_value("Company", company, "default_currency"),
            "totals": {
                "opening_debit": opening_debit_total,
                "opening_credit": opening_credit_total,
                "period_debit": total_debit,
                "period_credit": total_credit,
                "closing_debit": closing_debit_total,
                "closing_credit": closing_credit_total,
            },
        }
    )


@frappe.whitelist()
def general_ledger(
    company: str,
    from_date: str,
    to_date: str,
    account: str,
    party_type: str | None = None,
    party: str | None = None,
) -> dict:
    _require_report(company)
    start, end = _validate_period(from_date, to_date)
    if not account or not account.strip():
        frappe.throw(_("حساب را مشخص کنید."))
    accounts = _account_scope(company, account)
    filters = _base_filters(company, accounts)
    if party_type:
        if party_type not in {"Customer", "Supplier", "Employee"}:
            frappe.throw(_("نوع طرف حساب معتبر نیست."))
        filters["party_type"] = party_type
    if party:
        if not party_type or not frappe.get_list(party_type, filters={"name": party}, pluck="name",
                                                 limit_page_length=1):
            frappe.throw(_("طرف حساب معتبر و قابل مشاهده را مشخص کنید."))
        filters["party"] = party
    opening_rows = _totals({**filters, "posting_date": ["<", start]})
    opening = (float(opening_rows[0].debit or 0) - float(opening_rows[0].credit or 0)
               if opening_rows else 0.0)
    filters["posting_date"] = ["between", [start, end]]
    totals = _totals(filters)
    debit = float(totals[0].debit or 0) if totals else 0.0
    credit = float(totals[0].credit or 0) if totals else 0.0
    total_rows = int(totals[0].total_rows or 0) if totals else 0
    rows = frappe.get_list(
        "GL Entry",
        filters=filters,
        fields=[
            "name",
            "posting_date",
            "account",
            "party_type",
            "party",
            "voucher_type",
            "voucher_no",
            "against",
            "remarks",
            "debit",
            "credit",
            "cost_center",
            "project",
        ],
        order_by="posting_date asc, creation asc, name asc",
        limit_page_length=MAX_LEDGER_ROWS,
    ) if accounts else []
    serialized = running_balance(opening, [dict(row) for row in rows])
    for row in serialized:
        row["posting_date"] = str(row["posting_date"])
        row["debit"] = float(row.get("debit") or 0)
        row["credit"] = float(row.get("credit") or 0)
        row["balance"] = float(row["balance"])
    return success(
        {
            "opening_balance": opening,
            "entries": serialized,
            "total_debit": debit,
            "total_credit": credit,
            "closing_balance": opening + debit - credit,
            "total_rows": total_rows,
            "truncated": total_rows > len(serialized),
            "currency": frappe.get_cached_value("Company", company, "default_currency"),
        }
    )
