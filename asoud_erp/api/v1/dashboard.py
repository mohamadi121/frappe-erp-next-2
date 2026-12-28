"""Home and settings dashboard figures, read from ERPNext and Frappe records.

A figure the current user may not read is returned as ``null`` (never ``0``), so
the client can show "no data" instead of a false zero.
"""

import frappe
from frappe.utils import add_to_date, flt, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import open_tasks
from asoud_erp.services.office_permission_scope import has_grant, managed
from asoud_erp.services.request_access import require_company
from asoud_erp.services.system_admin import is_system_admin

ONLINE_MINUTES = 15
STUCK_SYNC_MINUTES = 10


def _can_read(doctype: str, company: str) -> bool:
    user = frappe.session.user
    return bool(frappe.has_permission(doctype, "read") and
                (not managed(user) or has_grant(user, company, doctype, "read")))


def _sum(doctype: str, field: str, filters: dict) -> float | None:
    if not _can_read(doctype, filters['company']):
        return None
    rows = frappe.get_list(doctype, filters=filters, fields=[f"sum({field}) as total"])
    return flt(rows[0].total if rows else 0)


def _count(doctype: str, filters: dict) -> int | None:
    if not _can_read(doctype, filters['company']):
        return None
    rows = frappe.get_list(doctype, filters=filters, fields=["count(name) as total"])
    return int(rows[0].total or 0) if rows else 0


def _bank_and_cash(company: str) -> dict | None:
    if not _can_read("Account", company) or not _can_read("GL Entry", company):
        return None
    accounts = frappe.get_list(
        "Account",
        filters={"company": company, "is_group": 0, "disabled": 0,
                 "account_type": ["in", ["Bank", "Cash"]]},
        fields=["name", "account_name", "account_type"],
        order_by="account_type asc, account_name asc",
        limit_page_length=0,
    )
    balances = {}
    if accounts:
        totals = frappe.get_list("GL Entry", filters={
            "company": company, "is_cancelled": 0, "posting_date": ["<=", nowdate()],
            "account": ["in", [row.name for row in accounts]],
        }, fields=["account", "sum(debit) as debit", "sum(credit) as credit"],
            group_by="account", order_by="account asc", limit_page_length=0)
        balances = {row.account: flt(row.debit) - flt(row.credit) for row in totals}
    rows = [
        {
            "account": row.name,
            "account_name": row.account_name,
            "account_type": row.account_type,
            "balance": balances.get(row.name, 0.0),
        }
        for row in accounts
    ]
    return {"total": flt(sum(row["balance"] for row in rows)), "accounts": rows}


def _open_documents(company: str) -> dict:
    counts = {
        "unpaid_sales_invoices": _count("Sales Invoice", {
            "company": company, "docstatus": 1, "outstanding_amount": [">", 0]}),
        "unpaid_purchase_invoices": _count("Purchase Invoice", {
            "company": company, "docstatus": 1, "outstanding_amount": [">", 0]}),
        "draft_sales_invoices": _count("Sales Invoice", {"company": company, "docstatus": 0}),
        "draft_payment_entries": _count("Payment Entry", {"company": company, "docstatus": 0}),
        "draft_journal_entries": _count("Journal Entry", {"company": company, "docstatus": 0}),
        "pending_material_requests": _count("Material Request", {
            "company": company, "docstatus": 1, "status": ["in", ["Pending", "Partially Ordered"]]}),
        # The shared open-task rule (office scope, directive access, actionability),
        # so the home counter always agrees with the cartable list.
        "my_open_tasks": open_tasks.count(frappe.session.user, company=company),
    }
    known = [value for value in counts.values() if value is not None]
    return {**counts, "total": sum(known)}


@frappe.whitelist()
def get_home_summary(company: str) -> dict:
    """Figures of the home dashboard for one company, for today."""
    require_company(company)
    today = nowdate()
    return success({
        "company": company,
        "date": today,
        "currency": frappe.get_cached_value("Company", company, "default_currency"),
        "today_receipts": _sum("Payment Entry", "base_received_amount", {
            "company": company, "docstatus": 1, "payment_type": "Receive", "posting_date": today}),
        "today_payments": _sum("Payment Entry", "base_paid_amount", {
            "company": company, "docstatus": 1, "payment_type": "Pay", "posting_date": today}),
        # Credit notes are negative, so this is net sales.
        "today_sales": _sum("Sales Invoice", "base_grand_total", {
            "company": company, "docstatus": 1, "posting_date": today}),
        "bank_and_cash": _bank_and_cash(company),
        "open_documents": _open_documents(company),
    })


def _storage() -> dict:
    files = frappe.db.sql("select coalesce(sum(file_size), 0) from `tabFile` where is_folder = 0")[0][0]
    database = frappe.db.sql(
        "select coalesce(sum(data_length + index_length), 0) from information_schema.tables"
        " where table_schema = %s", frappe.conf.db_name)[0][0]
    limits = frappe.conf.get("limits") or {}
    quota_gb = limits.get("space")
    return {
        "files_bytes": int(files),
        "database_bytes": int(database),
        "used_bytes": int(files) + int(database),
        "quota_bytes": int(flt(quota_gb) * 1024**3) if quota_gb else None,
    }


@frappe.whitelist()
def get_system_summary() -> dict:
    """Site health for the settings dashboard. Designated site administrator only."""
    if not is_system_admin():
        frappe.throw("مشاهده وضعیت کل سامانه نیازمند مجوز مدیر کل است.", frappe.PermissionError)
    from frappe.utils.scheduler import is_scheduler_disabled

    from asoud_erp.services.security_record_access import receipt_visibility
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause

    system_users = {"user_type": "System User", "name": ["not in", frappe.STANDARD_USERS]}
    since_online = add_to_date(now_datetime(), minutes=-ONLINE_MINUTES)
    since_day = add_to_date(now_datetime(), hours=-24)
    stuck_before = add_to_date(now_datetime(), minutes=-STUCK_SYNC_MINUTES)
    user = frappe.session.user
    receipt_scope = receipt_visibility(user)
    last_sync = frappe.db.sql(
        "select modified from `tabASOUD API Request` where status=%s and " + receipt_scope
        + " order by modified desc limit 1", ("Completed",), as_dict=True,
    )
    stuck_requests = frappe.db.sql(
        "select count(*) from `tabASOUD API Request` where status=%s and modified<%s and " + receipt_scope,
        ("Processing", stuck_before),
    )[0][0]
    if user == "Administrator":
        pending = frappe.db.count("ASOUD Workflow Task", {"status": "Open"})
    else:
        pending = frappe.db.sql(
            "select count(*) from `tabASOUD Workflow Task` where status=%s and workflow_instance in "
            "(select name from `tabASOUD Workflow Instance` where " + guarded_instance_clause() + ")",
            ("Open",),
        )[0][0]
    return success({
        "users": {
            "total": frappe.db.count("User", system_users),
            "active": frappe.db.count("User", {**system_users, "enabled": 1}),
            "online": frappe.db.count("User", {**system_users, "enabled": 1,
                                               "last_active": [">=", since_online]}),
            "online_window_minutes": ONLINE_MINUTES,
        },
        "storage": _storage(),
        "pending_workflow_tasks": pending,
        "errors_last_24h": frappe.db.count("Error Log", {"creation": [">=", since_day]}),
        "sync": {
            "last_completed_on": str(last_sync[0].modified) if last_sync else None,
            "stuck_requests": stuck_requests,
        },
        "scheduler_enabled": not is_scheduler_disabled(verbose=False),
    })
