"""Pure helpers for presenting an HRMS employee schedule."""
from datetime import date, timedelta

from asoud_erp.services.digits import to_persian_digits
from asoud_erp.services.jalali import gregorian_to_jalali

SOURCE_LABELS = {
    "assignment": "تخصیص شیفت",
    "attendance": "شیفت ثبت‌شده حضور",
    "ambiguous": "نیازمند بررسی",
    "default": "شیفت پیش‌فرض",
    "holiday": "تعطیل",
    "none": "بدون برنامه",
}
MAX_DAYS = 62


def parse_range(from_date, to_date):
    try:
        start = date.fromisoformat(str(from_date))
        end = date.fromisoformat(str(to_date))
    except (TypeError, ValueError):
        raise ValueError("بازه تاریخ معتبر نیست.") from None
    days = (end - start).days + 1
    if days < 1:
        raise ValueError("تاریخ پایان نباید قبل از تاریخ شروع باشد.")
    if days > MAX_DAYS:
        raise ValueError("بازه برنامه شیفت نمی‌تواند بیشتر از ۶۲ روز باشد.")
    return start, end, days


def date_label(value):
    year, month, day = gregorian_to_jalali(value)
    return to_persian_digits(f"{year:04d}/{month:02d}/{day:02d}")


def covers(row, day):
    """An assignment without end_date is open-ended."""
    return row["start_date"] <= day and (row.get("end_date") is None or day <= row["end_date"])


def holiday_for_day(day, shift, employee_list, default_list, ranges, holidays):
    """Same precedence and coverage as native personnel work calculations."""
    holiday_list = (shift or {}).get("holiday_list") or employee_list or default_list
    bounds = ranges.get(holiday_list)
    known = bool(bounds and bounds.get("from_date") and bounds.get("to_date")
                 and bounds["from_date"] <= day <= bounds["to_date"])
    return holiday_list, known, bool(known and (holiday_list, day) in holidays)


def clock_text(value):
    if value is None:
        return None
    text = str(value)
    return "0" + text if len(text.split(":", 1)[0]) == 1 else text


def build_schedule(start, end, assignments, default_shift, holidays, shifts, *,
                   ranges=None, employee_list=None, company_list=None, native_by_day=None,
                   joining=None, relieving=None, employment_issue=False):
    """One day per effective plan; unknown coverage is not a working-day assertion."""
    from asoud_erp.services.attendance_work import clock_minutes

    result = []
    current = start
    while current <= end:
        if (joining and current < joining) or (relieving and current > relieving):
            result.append({"date": current.isoformat(), "date_label": date_label(current),
                           "shift_type": None, "start_time": None, "end_time": None,
                           "source": "none", "source_label": "خارج از دوره همکاری",
                           "calendar_known": False, "holiday": False, "holiday_list": None,
                           "scheduled_minutes": None, "ambiguous": False, "within_employment": False})
            current += timedelta(days=1)
            continue
        covering = [row for row in assignments if covers(row, current)]
        native = (native_by_day or {}).get(current, [])
        assignment = covering[-1] if covering else None
        if len(native) == 1 and native[0]:
            shift_type, source = native[0], "attendance"
        elif assignment:
            shift_type, source = assignment["shift_type"], "assignment"
        elif default_shift:
            shift_type, source = default_shift, "default"
        else:
            shift_type, source = None, "none"
        times = shifts.get(shift_type, {}) if shift_type else {}
        if ranges is None:  # Existing pure callers already supply a covered set of dates.
            holiday_list, known, holiday = None, True, current in holidays
        else:
            holiday_list, known, holiday = holiday_for_day(
                current, times, employee_list, company_list, ranges, holidays)
        minutes = None
        ambiguous = len(covering) > 1 or len(native) > 1 or employment_issue
        if not ambiguous and times.get("start_time") is not None and times.get("end_time") is not None:
            try:
                first, last = clock_minutes(clock_text(times["start_time"])), clock_minutes(clock_text(times["end_time"]))
                if last < first:
                    last += 1440
                if last > first:
                    minutes = last - first
            except (TypeError, ValueError):
                pass
        if holiday:
            minutes = 0
            source = "holiday"
        if ambiguous:
            source, minutes = "ambiguous", None
        if not known:
            minutes = None
        result.append({
            "date": current.isoformat(), "date_label": date_label(current),
            "shift_type": None if holiday else shift_type,
            "start_time": None if holiday else clock_text(times.get("start_time")),
            "end_time": None if holiday else clock_text(times.get("end_time")),
            "source": source, "source_label": SOURCE_LABELS[source],
            "calendar_known": known, "holiday": holiday, "holiday_list": holiday_list,
            "scheduled_minutes": minutes, "ambiguous": ambiguous, "within_employment": True,
        })
        current += timedelta(days=1)
    return result


def native_schedule(company, employee, start, end):
    """Read the existing HRMS shift/attendance/holiday data after caller authorization."""
    import frappe
    from frappe.utils import getdate

    rows = frappe.get_all("Shift Assignment", filters={
        "employee": employee.name, "company": company, "docstatus": 1, "status": "Active",
        "start_date": ["<=", end]},
        or_filters=[["end_date", ">=", start], ["end_date", "is", "not set"]],
        fields=["shift_type", "start_date", "end_date"],
        order_by="start_date asc, creation asc", limit_page_length=0)
    assignments = [{"shift_type": row.shift_type, "start_date": getdate(row.start_date),
                    "end_date": getdate(row.end_date) if row.end_date else None} for row in rows]
    attendance = frappe.get_all("Attendance", filters={
        "company": company, "employee": employee.name, "docstatus": 1,
        "attendance_date": ["between", [start, min(end, getdate())]]},
        fields=["attendance_date", "shift"], limit_page_length=0) if start <= getdate() else []
    native = {}
    for row in attendance:
        native.setdefault(getdate(row.attendance_date), []).append(row.shift)
    names = {row.shift_type for row in rows} | {employee.default_shift} | {row.shift for row in attendance}
    names -= {None, ""}
    shifts = {row.name: dict(row) for row in frappe.get_all("Shift Type", filters={"name": ["in", sorted(names)]},
        fields=["name", "start_time", "end_time", "holiday_list"], limit_page_length=0)} if names else {}
    default_list = frappe.db.get_value("Company", company, "default_holiday_list")
    lists = {row.get("holiday_list") for row in shifts.values()} | {employee.holiday_list, default_list}
    lists -= {None, ""}
    ranges = {row.name: {"from_date": getdate(row.from_date) if row.from_date else None,
                        "to_date": getdate(row.to_date) if row.to_date else None}
              for row in frappe.get_all("Holiday List", filters={"name": ["in", sorted(lists)]},
                    fields=["name", "from_date", "to_date"], limit_page_length=0)} if lists else {}
    holidays = {(row.parent, getdate(row.holiday_date)) for row in frappe.get_all("Holiday",
        filters={"parent": ["in", sorted(lists)], "parenttype": "Holiday List",
                 "holiday_date": ["between", [start, end]]},
        fields=["parent", "holiday_date"], limit_page_length=0)} if lists else set()
    from asoud_erp.services.employment_periods import employee_periods
    from asoud_erp.services.form_execution.exit import ended_employees

    periods, issue = employee_periods(employee.date_of_joining, employee.relieving_date,
        employee.status, getdate(), exit_ended=employee.name in ended_employees(company, [employee.name]))
    return build_schedule(start, end, assignments, employee.default_shift, holidays, shifts,
        ranges=ranges, employee_list=employee.holiday_list, company_list=default_list, native_by_day=native,
        joining=periods[0]["start"] if periods else None,
        relieving=periods[0]["end"] if periods else None, employment_issue=bool(issue))
