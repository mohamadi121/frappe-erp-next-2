"""Read-only management reports over authorized existing HR records."""
from collections import defaultdict
from datetime import timedelta
import json

import frappe
from frappe.utils import getdate

from asoud_erp.services.employment_periods import collaboration_status
from asoud_erp.services.hr_operations import can, iso_day, reviewer_pool, direct_reports
from asoud_erp.services.office_permission_scope import hr_subject_access
from asoud_erp.services.request_access import require_company
from asoud_erp.services.transaction_lines import paging

REPORTS = (
    {"key": "headcount", "title": "آمار و ترکیب پرسنل", "description": "وضعیت همکاری، واحد، سمت و ورود و خروج در بازه"},
    {"key": "contract_expiry", "title": "سررسید قراردادها", "description": "قراردادهای نهایی دارای تاریخ پایان در بازه"},
    {"key": "document_expiry", "title": "سررسید مدارک پرسنلی", "description": "مدارک غیرمالی دارای تاریخ انقضا در بازه"},
)
GROUPS = {"status": "وضعیت همکاری", "department": "واحد سازمانی", "designation": "سمت"}


def catalog(company):
    from asoud_erp.api.v1.personnel import _manager

    require_company(company)
    from asoud_erp.services.secretariat_routing import office_matches

    if not office_matches(company, frappe.session.user):
        frappe.throw("دفتر فعال تغییر کرده است؛ گزارش‌های دفتر جاری را باز کنید.", frappe.PermissionError)
    if getattr(frappe.local, "asoud_personnel_representation", None):
        return {"reports": [], "operations": {}, "today": str(getdate())}
    manager = _manager(company, "read")
    employee = manager and can(company, "Employee")
    keys = set()
    if employee:
        keys.add("headcount")
        if can(company, "Contract"):
            keys.add("contract_expiry")
        if can(company, "ASOUD Party Profile") and can(company, "ASOUD Personnel Record"):
            keys.add("document_expiry")
    attendance = bool(employee and all(hr_subject_access(company, None, dt)
                     and frappe.has_permission(dt, "read") for dt in ("Attendance", "Employee Checkin")))
    leave = bool(can(company, "Employee") and all(can(company, dt) for dt in ("Leave Type", "Leave Allocation", "Leave Application")))
    reviews = bool(can(company, "ASOUD Work Report") and can(company, "ASOUD Work Report", "write")
                   and (reviewer_pool(company) or direct_reports(company)))
    today = getdate()
    return {"reports": [report for report in REPORTS if report["key"] in keys],
            "operations": {"attendance": attendance, "leave": leave, "reviews": reviews},
            "today": str(today)}


def _employees(company):
    # Native list permissions, including record rules, must be applied BEFORE aggregation.
    return frappe.get_list("Employee", filters={"company": company},
        fields=["name", "employee_name", "status", "department", "designation",
                "date_of_joining", "relieving_date"],
        order_by="name asc", limit_page_length=0)


def _headcount(company, employees, first, last, group_by):
    from asoud_erp.services.form_execution.exit import ended_employees

    ended = ended_employees(company, [row.name for row in employees])
    grouped = defaultdict(lambda: {"count": 0, "active": 0})
    totals = {"total": len(employees), "active": 0, "joined": 0, "ended": 0}
    for employee in employees:
        state = collaboration_status(employee.status, exit_ended=employee.name in ended)
        label = state["label"] if group_by == "status" else (employee.get(group_by) or "ثبت نشده")
        active = state["code"] == "active"
        grouped[label]["count"] += 1
        grouped[label]["active"] += int(active)
        totals["active"] += int(active)
        if employee.date_of_joining and first <= getdate(employee.date_of_joining) <= last:
            totals["joined"] += 1
        if state["code"] in ("left", "retired", "ended") and employee.relieving_date:
            totals["ended"] += int(first <= getdate(employee.relieving_date) <= last)
    rows = [{"label": label, **counts} for label, counts in sorted(grouped.items())]
    return rows, totals


def _contracts(company, employees, first, last):
    names = {row.name: row.employee_name for row in employees}
    if not names:
        return []
    contracts = frappe.get_list("Contract", filters={"party_type": "Employee", "party_name": ["in", sorted(names)],
        "docstatus": 1, "end_date": ["between", [first, last]]},
        fields=["name", "party_name", "start_date", "end_date"], order_by="end_date asc, name asc",
        limit_page_length=5001)
    if len(contracts) > 5000:
        frappe.throw("تعداد قراردادهای این بازه زیاد است؛ بازه کوچک‌تری انتخاب کنید.")
    offices, addenda = defaultdict(set), set()
    if contracts:
        for entry in frappe.get_all("ASOUD Form Entry", filters={
            "reference_doctype": "Contract", "reference_name": ["in", [row.name for row in contracts]]},
                fields=["company", "reference_name", "values_json"], limit_page_length=0):
            offices[entry.reference_name].add(entry.company)
            try:
                values = json.loads(entry.values_json or "{}")
                if isinstance(values, dict) and values.get("addendum"):
                    addenda.add(entry.reference_name)
            except (TypeError, ValueError):
                # An invalid snapshot is not a trusted contract classification.
                addenda.add(entry.reference_name)
    return [{"employee_name": names[row.party_name] or "پرسنل منتسب",
             "start_date": str(row.start_date or ""), "end_date": str(row.end_date)}
            for row in contracts if offices.get(row.name, {company}) == {company} and row.name not in addenda]


def _documents(company, employees, first, last):
    names = {row.name: row.employee_name for row in employees}
    if not names:
        return []
    profiles = {row.name: row.employee for row in frappe.get_list("ASOUD Party Profile",
        filters={"company": company, "employee": ["in", sorted(names)]},
        fields=["name", "employee"], limit_page_length=0)}
    if not profiles:
        return []
    rows = frappe.get_list("ASOUD Personnel Record", filters={"company": company,
        "party": ["in", sorted(profiles)], "kind": "document", "document_category": ["!=", "Financial"],
        "expiry_date": ["between", [first, last]]},
        fields=["name", "party", "document_type", "expiry_date"], order_by="expiry_date asc, name asc",
        limit_page_length=5001)
    if len(rows) > 5000:
        frappe.throw("تعداد مدارک این بازه زیاد است؛ بازه کوچک‌تری انتخاب کنید.")
    # Only non-financial expiry metadata, never file paths, notes, identifiers or document contents.
    return [{"employee_name": names[profiles[row.party]] or "پرسنل منتسب",
             "document_type": row.document_type or "مدرک پرسنلی", "end_date": str(row.expiry_date)}
            for row in rows]


def report(company, key=None, from_date=None, to_date=None, group_by="department", start=0, length=20):
    available = catalog(company)
    if key is None:
        return available
    if key not in {row["key"] for row in available["reports"]}:
        frappe.throw("مجوز مشاهده این گزارش در دفتر وجود ندارد.", frappe.PermissionError)
    if group_by not in GROUPS:
        frappe.throw("گروه‌بندی معتبر نیست.")
    today = getdate()
    first = iso_day(from_date) if from_date else (today - timedelta(days=30) if key == "headcount" else today)
    last = iso_day(to_date) if to_date else (today if key == "headcount" else today + timedelta(days=30))
    if first > last or (last - first).days > 366:
        frappe.throw("بازه گزارش حداکثر ۳۶۶ روز است و ترتیب تاریخ‌ها باید معتبر باشد.")
    start, length = paging(start, length, maximum=100)
    employees = _employees(company)
    if key == "headcount":
        rows, totals = _headcount(company, employees, first, last, group_by)
    else:
        rows = (_contracts if key == "contract_expiry" else _documents)(company, employees, first, last)
        totals = {"total": len(rows)}
    return {"rows": rows[start:start + length], "totals": totals, "total_rows": len(rows),
            "has_more": start + length < len(rows), "from_date": str(first), "to_date": str(last),
            "group_by": group_by, "today": str(today)}
