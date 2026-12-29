"""Native HR Holiday Lists: scoped reads and explicit future-only date changes."""
from datetime import timedelta

import frappe
from frappe.utils import getdate

from asoud_erp.services.calendar_access import require_office
from asoud_erp.services.hr_operations import can, require
from asoud_erp.services.security_audit import record


def _shift_names(company):
    names = set(frappe.get_all("Employee", filters={"company": company}, pluck="default_shift",
                              limit_page_length=0))
    names.update(frappe.get_all("Shift Assignment", filters={"company": company, "docstatus": 1},
                                pluck="shift_type", limit_page_length=0))
    return names - {None, ""}


def _bound_lists(company):
    names = set(frappe.get_all("Employee", filters={"company": company}, pluck="holiday_list",
                              limit_page_length=0))
    default = frappe.db.get_value("Company", company, "default_holiday_list")
    shifts = _shift_names(company)
    if shifts:
        names.update(frappe.get_all("Shift Type", filters={"name": ["in", sorted(shifts)]},
                                    pluck="holiday_list", limit_page_length=0))
    names.add(default)
    return names - {None, ""}, default, shifts


def _exclusive(company, name, shifts):
    """Do not edit shared/global lists, even from a permitted company."""
    if frappe.db.exists("Company", {"name": ["!=", company], "default_holiday_list": name}):
        return False
    if frappe.db.exists("Employee", {"company": ["!=", company], "holiday_list": name}):
        return False
    referenced = set(frappe.get_all("Shift Type", filters={"holiday_list": name}, pluck="name",
                                    limit_page_length=0))
    if referenced - shifts:
        return False  # An unbound/global shift may be reused elsewhere.
    if referenced and (
        frappe.db.exists("Employee", {"company": ["!=", company], "default_shift": ["in", sorted(referenced)]})
        or frappe.db.exists("Shift Assignment", {"company": ["!=", company], "docstatus": 1,
                                                "shift_type": ["in", sorted(referenced)]})
    ):
        return False
    return True


def _authorize(company):
    require_office(company)
    require(company, "Holiday List")
    if getattr(frappe.local, "asoud_personnel_representation", None):
        frappe.throw("مدیریت تقویم کاری در نمایندگی مجاز نیست.", frappe.PermissionError)


def details(company, start, end, holiday_list=None):
    _authorize(company)
    if end < start or end - start > timedelta(days=62):
        frappe.throw("بازه تقویم کاری حداکثر ۶۳ روز است.")
    names, default, shifts = _bound_lists(company)
    lists = frappe.get_list("Holiday List", filters={"name": ["in", sorted(names)]},
        fields=["name", "from_date", "to_date", "modified"], order_by="name asc",
        limit_page_length=0) if names else []
    available = {row.name: row for row in lists}
    if holiday_list is not None and holiday_list not in available:
        frappe.throw("این تقویم کاری در دفتر قابل دسترسی نیست.", frappe.PermissionError)
    selected = holiday_list or (default if default in available else next(iter(available), None))
    result = {"lists": [{"name": row.name, "from_date": str(row.from_date or ""),
                         "to_date": str(row.to_date or ""), "default": row.name == default} for row in lists],
              "selected": selected, "today": str(getdate()), "rows": [], "can_write": False,
              "from_date": None, "to_date": None, "version": None, "shared": False}
    if selected is None:
        return result
    doc = frappe.get_doc("Holiday List", selected)
    doc.check_permission("read")
    exclusive = _exclusive(company, selected, shifts)
    result.update(from_date=str(doc.from_date or ""), to_date=str(doc.to_date or ""),
                  version=str(doc.modified), shared=not exclusive,
                  can_write=bool(exclusive and can(company, "Holiday List", "write")
                                 and frappe.has_permission("Holiday List", "write", doc=doc)))
    result["rows"] = sorted([
        {"date": str(row.holiday_date), "description": row.description or "",
         "weekly_off": bool(row.get("weekly_off"))}
        for row in doc.holidays if row.holiday_date and start <= getdate(row.holiday_date) <= end
    ], key=lambda row: row["date"])
    return result


def _assert_no_processed(company, value):
    # Do not silently rewrite processed future attendance or leave.
    if frappe.db.exists("Attendance", {"company": company, "attendance_date": value, "docstatus": 1}):
        frappe.throw("برای این روز حضور ثبت قطعی دارد؛ اصلاح تقویم نیازمند بررسی جداگانه است.")
    if frappe.db.exists("Leave Application", {"company": company, "docstatus": 1, "status": "Approved",
                                             "from_date": ["<=", value], "to_date": [">=", value]}):
        frappe.throw("برای این روز مرخصی قطعی وجود دارد؛ ابتدا آثار تغییر را بررسی کنید.")
    # Hourly leave is posted directly to the native ledger, not Leave Application.
    # A submitted debit is sufficient evidence to block calendar changes, even
    # if its workflow snapshot is incomplete or cannot be decoded.
    if frappe.db.exists("Leave Ledger Entry", {
        "company": company, "docstatus": 1, "transaction_type": "ASOUD Workflow Request",
        "leaves": ["<", 0], "from_date": ["<=", value], "to_date": [">=", value],
    }):
        frappe.throw("برای این روز مرخصی ساعتی ثبت قطعی دارد؛ ابتدا آثار تغییر را بررسی کنید.")


def change(company, holiday_list, value, description, expected_version, remove):
    _authorize(company)
    require(company, "Holiday List", "write")
    if value <= getdate():
        frappe.throw("تغییر روز جاری و روزهای گذشته از این مسیر مجاز نیست.")
    names, _, shifts = _bound_lists(company)
    if not holiday_list or holiday_list not in names:
        frappe.throw("این تقویم کاری در دفتر قابل دسترسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc("Holiday List", holiday_list)
    doc.check_permission("read")
    doc.check_permission("write")
    doc = frappe.get_doc("Holiday List", holiday_list, for_update=True)
    doc.check_permission("write")
    names, _, shifts = _bound_lists(company)
    if holiday_list not in names or not _exclusive(company, holiday_list, shifts):
        frappe.throw("تقویم مشترک است یا انتساب آن تغییر کرده؛ ویرایش فقط برای تقویم اختصاصی این دفتر مجاز است.")
    if str(doc.modified) != expected_version:
        frappe.throw("تقویم تغییر کرده است؛ اطلاعات را دوباره دریافت کنید.")
    if not doc.from_date or not doc.to_date or not getdate(doc.from_date) <= value <= getdate(doc.to_date):
        frappe.throw("تاریخ خارج از دوره معتبر تقویم کاری است.")
    _assert_no_processed(company, value)
    matches = [row for row in doc.holidays if row.holiday_date and getdate(row.holiday_date) == value]
    if len(matches) > 1:
        frappe.throw("چند تعطیلی برای این روز ثبت شده است؛ ابتدا رکورد بومی را بررسی کنید.")
    prior = matches[0] if matches else None
    if prior and prior.get("weekly_off"):
        frappe.throw("روز تعطیل هفتگی از این مسیر تغییر نمی‌کند؛ تقویم اصلی را بررسی کنید.")
    old = prior.description if prior else None
    if remove:
        if prior is None:
            frappe.throw("تعطیلی موردنظر دیگر وجود ندارد.")
        doc.remove(prior)
    else:
        if prior is not None:
            prior.description = description
        else:
            doc.append("holidays", {"holiday_date": value, "description": description, "weekly_off": 0})
    doc.save()
    record("hr.working_calendar.change", company=company, target_type="Holiday List", target=doc.name,
           details={"date": str(value), "removed": remove, "previous": old,
                    "description": None if remove else description}, strict=True)
    return {"saved": True, "version": str(doc.modified)}
