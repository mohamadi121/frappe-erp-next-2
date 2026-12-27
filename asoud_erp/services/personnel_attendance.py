"""Manual HR entry on native Employee Checkin with an atomic audit receipt."""

import json
import re
from datetime import date, datetime, time, timedelta
from uuid import UUID

import frappe
from frappe.utils import getdate, now_datetime

from asoud_erp.services import security_audit
from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.office_permission_scope import hr_subject_access
from asoud_erp.services.personnel_native import fingerprint

REASONS = {
    "forgotten": "فراموشی ثبت تردد",
    "device": "خرابی یا در دسترس نبودن دستگاه",
    "administrative": "ثبت طبق مستند اداری",
    "other": "سایر موارد",
}
AUDIT_ACTION = "attendance.manual"
DEVICE = "ASOUD HR manual"


def can_create(employee):
    from asoud_erp.api.v1.personnel import _manager

    return (_manager(employee.company, "write")
            and hr_subject_access(employee.company, employee.name, "Employee Checkin", "create")
            and frappe.has_permission("Employee Checkin", "create"))


def _clock(day, value):
    if not isinstance(value, str):
        raise ValueError
    raw = normalize_numeric_text(value) or ""
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", raw):
        raise ValueError
    return datetime.combine(day, time.fromisoformat(raw))


def create(employee, values, request_id):
    if not can_create(employee):
        frappe.throw("مجوز ثبت دستی تردد ندارید.", frappe.PermissionError)
    if isinstance(values, str):
        values = frappe.parse_json(values)
    allowed = {"date", "direction", "in_time", "out_time", "next_day", "reason", "notes"}
    if not isinstance(values, dict) or set(values) - allowed:
        frappe.throw("اطلاعات تردد دستی معتبر نیست.")
    direction = values.get("direction")
    reason = values.get("reason")
    notes = values.get("notes") or ""
    overnight = values.get("next_day", False)
    if (direction not in ("both", "in", "out") or not isinstance(reason, str) or reason not in REASONS
            or not isinstance(notes, str) or len(notes) > 400
            or not isinstance(overnight, bool) or (overnight and direction != "both")
            or (reason == "other" and not notes.strip())):
        frappe.throw("نوع تردد، دلیل و توضیحات را بررسی کنید.")
    try:
        day = date.fromisoformat(values.get("date") or "")
        request = str(UUID(request_id))
        end = day + timedelta(days=int(overnight))
        events = []
        if direction != "out":
            events.append((_clock(day, values.get("in_time")), "IN"))
        if direction != "in":
            events.append((_clock(end, values.get("out_time")), "OUT"))
    except (TypeError, ValueError, AttributeError, OverflowError):
        frappe.throw("تاریخ، ساعت یا شناسهٔ ثبت معتبر نیست.")
    if (len(events) == 2 and (events[1][0] <= events[0][0]
                             or events[1][0] - events[0][0] > timedelta(days=1))):
        frappe.throw("خروج باید بعد از ورود و در یک بازهٔ حداکثر ۲۴ ساعته باشد.")

    key = fingerprint([AUDIT_ACTION, frappe.session.user, request])
    digest = fingerprint([employee.company, employee.name, [(str(ts), kind) for ts, kind in events],
                          reason, notes.strip()])
    receipt = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": key},
                                   ["employee", "action", "fingerprint"], as_dict=True, for_update=True)
    if receipt:
        if receipt.employee != employee.name or receipt.action != AUDIT_ACTION or receipt.fingerprint != digest:
            frappe.throw("این شناسه برای ثبت دیگری استفاده شده است.")
        return {"saved": True, "replayed": True}

    for timestamp, _kind in events:
        if (timestamp > now_datetime()
                or (employee.date_of_joining and timestamp.date() < getdate(employee.date_of_joining))
                or (employee.relieving_date and timestamp.date() > getdate(employee.relieving_date))):
            frappe.throw("تردد باید در دورهٔ همکاری و تا زمان جاری باشد.")

    existing = frappe.get_all(
        "Employee Checkin",
        filters=[["employee", "=", employee.name], ["time", ">=", day],
                 ["time", "<", end + timedelta(days=1)]],
        fields=["time", "log_type", "attendance"], order_by="time asc", limit_page_length=0,
    )
    existing_times = {row.time for row in existing}
    if any(timestamp in existing_times for timestamp, _kind in events):
        frappe.throw("تردد هم‌زمان در این تاریخ ثبت شده است.")
    if len(events) == 2 and any(events[0][0] < row.time < events[-1][0] for row in existing):
        frappe.throw("بین ورود و خروج پیشنهادی تردد دیگری ثبت شده است. ترددها را جداگانه بررسی کنید.")
    timeline = sorted([*((row.time, row.log_type, False) for row in existing),
                       *((timestamp, kind, True) for timestamp, kind in events)])
    for (before, previous, new_before), (after, following, new_after) in zip(timeline, timeline[1:], strict=False):
        if ((new_before or new_after) and before.date() == after.date()
                and previous == following and previous in ("IN", "OUT")):
            frappe.throw("دو تردد هم‌نوع پشت سر هم ثبت می‌شوند. ترتیب ترددهای روز را بررسی کنید.")

    # Native HRMS resolves the exact shift, including a shift crossing midnight.
    # Validate that shift's attendance date in addition to the selected calendar days.
    attendance_dates = {timestamp.date() for timestamp, _kind in events} | {day}
    docs = []
    for timestamp, kind in events:
        doc = frappe.get_doc({"doctype": "Employee Checkin", "employee": employee.name,
                              "time": timestamp, "log_type": kind, "device_id": DEVICE})
        doc.fetch_shift()
        if doc.get("shift_start"):
            attendance_dates.add(getdate(doc.shift_start))
        docs.append(doc)
    if frappe.db.exists("Attendance", {"employee": employee.name, "company": employee.company, "docstatus": 1,
                                       "attendance_date": ["in", sorted(attendance_dates)]}):
        frappe.throw("حضور این روز پردازش شده است. درخواست اصلاح تردد را از گردش کار ثبت کنید.")
    # A processing worker may have claimed a neighbouring log even though its
    # Attendance uses a different calendar date for the overnight shift.
    if any(row.attendance and row.time.date() in attendance_dates for row in existing):
        frappe.throw("تردد پردازش شده است. درخواست اصلاح تردد را از گردش کار ثبت کنید.")
    if frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking"):
        frappe.throw("این دفتر به مختصات واقعی دستگاه نیاز دارد. برای تردد گذشته درخواست اصلاح ثبت کنید.")

    for doc in docs:
        doc.insert()
        security_audit.record(
            AUDIT_ACTION, target_type="Employee Checkin", target=doc.name, company=employee.company,
            source=DEVICE, details={"reason": reason, "notes": notes.strip()}, strict=True,
        )
    frappe.get_doc({"doctype": "ASOUD Personnel Operation", "request_id": key, "employee": employee.name,
                    "action": AUDIT_ACTION, "fingerprint": digest}).insert(ignore_permissions=True)
    return {"saved": True, "replayed": False}


def shift_assignments(employee, first, last):
    if not frappe.db.exists("DocType", "Shift Assignment"):
        return []
    shift_meta = frappe.get_meta("Shift Assignment")
    fields = ["shift_type", "start_date", "end_date"]
    if shift_meta.has_field("shift_location"):
        fields.append("shift_location")
    rows = frappe.get_all("Shift Assignment", filters={
        "employee": employee.name, "company": employee.company, "docstatus": 1,
        "status": "Active", "start_date": ["<=", last],
    }, or_filters=[["end_date", ">=", first], ["end_date", "is", "not set"]],
        fields=fields, order_by="start_date desc", limit_page_length=0)
    return [{
        "shift": row.shift_type, "location": row.get("shift_location"),
        "from_date": str(row.start_date), "to_date": str(row.end_date) if row.end_date else None,
    } for row in rows]


def audit_for(employee, checkins):
    names = [row.name for row in checkins if row.device_id == DEVICE]
    if not names:
        return {}
    rows = frappe.get_all("ASOUD Security Audit", filters={
        "action": AUDIT_ACTION, "company": employee.company, "result": "success",
        "target_type": "Employee Checkin", "target": ["in", names],
    }, fields=["target", "actor", "details"], limit_page_length=0)
    if not can_create(employee):
        return {row.target: {} for row in rows}
    result = {}
    for row in rows:
        details = json.loads(row.details or "{}")
        result[row.target] = {
            "actor": row.actor, "reason": REASONS.get(details.get("reason")),
            "notes": details.get("notes"),
        }
    return result


def work_reports(company, employees, first, last):
    """Batch native facts once for the whole authorized employee set.

    No stored totals: cancellation, correction and shift changes are reflected on
    the next read. Native Attendance owns processed working hours and break policy.
    """
    from collections import defaultdict

    from asoud_erp.services.attendance_work import (
        calculate_day,
        clock_minutes,
        minutes,
        overlap,
        summarize,
        timestamp_work_date,
    )
    from asoud_erp.services.employee_schedule import covers
    from asoud_erp.services.employment_periods import employee_periods
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.personnel_file import ATTENDANCE_LABELS, LOG_TYPE_LABELS

    if not employees:
        return {}
    names = [e.name for e in employees]
    ended = ended_employees(company, names)
    scope = {'employee': ['in', names], 'company': company}
    attendance = frappe.get_all('Attendance', filters={**scope, 'docstatus': 1,
        'attendance_date': ['between', [first, last]]}, fields=['name', 'employee', 'attendance_date',
        'status', 'shift', 'working_hours', 'in_time', 'out_time', 'late_entry', 'early_exit',
        'leave_application', 'attendance_request'], limit_page_length=0)
    by_day, by_id, logs = defaultdict(list), {}, defaultdict(list)
    for row in attendance:
        by_day[row.employee, getdate(row.attendance_date)].append(row)
        by_id[row.name] = row
    checkins = frappe.get_all('Employee Checkin', filters=[['employee', 'in', names],
        ['time', '>=', first - timedelta(days=1)], ['time', '<', last + timedelta(days=2)]],
        fields=['name', 'employee', 'time', 'log_type', 'shift', 'shift_start', 'attendance',
                'skip_auto_attendance', 'device_id', 'creation'], order_by='time asc', limit_page_length=0)
    assignments = frappe.get_all('Shift Assignment', filters={**scope, 'docstatus': 1,
        'status': 'Active', 'start_date': ['<=', last]},
        or_filters=[['end_date', '>=', first - timedelta(days=1)], ['end_date', 'is', 'not set']],
        fields=['employee', 'shift_type', 'start_date', 'end_date'],
        order_by='start_date asc, creation asc', limit_page_length=0)
    assigned = defaultdict(list)
    for row in assignments:
        assigned[row.employee].append(dict(row, start_date=getdate(row.start_date),
            end_date=getdate(row.end_date) if row.end_date else None))
    shift_names = {r.shift_type for r in assignments} | {e.default_shift for e in employees} | {r.shift for r in attendance}
    shift_names.discard(None)
    shift_names.discard('')
    shifts = {r.name: r for r in frappe.get_all('Shift Type', filters={'name': ['in', sorted(shift_names)]},
        fields=['name', 'start_time', 'end_time', 'holiday_list', 'working_hours_calculation_based_on',
                'determine_check_in_and_check_out', 'begin_check_in_before_shift_start_time',
                'allow_check_out_after_shift_end_time'], limit_page_length=0)} if shift_names else {}
    employee_map = {employee.name: employee for employee in employees}
    for row in checkins:
        native = by_id.get(row.attendance)
        work_day = getdate(native.attendance_date if native else row.shift_start) if native or row.shift_start else (
            timestamp_work_date(row.time, assigned[row.employee], employee_map[row.employee].default_shift, shifts)
            or getdate(row.time))
        if first <= work_day <= last:
            logs[row.employee, work_day].append(row)
    default_holiday = frappe.db.get_value('Company', company, 'default_holiday_list')
    lists = {e.holiday_list for e in employees} | {s.holiday_list for s in shifts.values()} | {default_holiday}
    lists -= {None, ''}
    calendar_ranges = {r.name: r for r in frappe.get_all('Holiday List',
        filters={'name': ['in', sorted(lists)]}, fields=['name', 'from_date', 'to_date'],
        limit_page_length=0)} if lists else {}
    holidays = {(r.parent, getdate(r.holiday_date)) for r in frappe.get_all('Holiday',
        filters={'parent': ['in', sorted(lists)], 'parenttype': 'Holiday List',
                 'holiday_date': ['between', [first, last]]}, fields=['parent', 'holiday_date'],
        limit_page_length=0)} if lists else set()
    leaves = frappe.get_all('Leave Application', filters={**scope, 'docstatus': 1, 'status': 'Approved',
        'from_date': ['<=', last], 'to_date': ['>=', first]},
        fields=['name', 'employee', 'from_date', 'to_date', 'half_day', 'half_day_date'], limit_page_length=0)
    leave_by_employee = defaultdict(list)
    for row in leaves:
        leave_by_employee[row.employee].append(row)
    approvals, request_issues = _approved_periods(company, employees, first, last)
    hourly_leaves = defaultdict(list)
    for (employee_name, calendar_day), records in _hourly_leaves(company, names, first, last + timedelta(days=1)).items():
        for record in records:
            interval = record['interval']
            work_day = None
            if interval:
                origin = datetime.combine(calendar_day, time.min)
                start_stamp, end_stamp = (origin + timedelta(minutes=value) for value in interval)
                work_day = timestamp_work_date(start_stamp, assigned[employee_name],
                    employee_map[employee_name].default_shift, shifts)
                end_day = timestamp_work_date(end_stamp - timedelta(microseconds=1), assigned[employee_name],
                    employee_map[employee_name].default_shift, shifts)
                if work_day is None or end_day != work_day:
                    interval = None
                else:
                    offset = (calendar_day - work_day).days * 1440
                    interval = (interval[0] + offset, interval[1] + offset)
            target = work_day or calendar_day
            if first <= target <= last:
                hourly_leaves[employee_name, target].append({**record, 'interval': interval})
    travel = defaultdict(list)
    if frappe.db.exists('DocType', 'Travel Request'):
        for leg in frappe.db.sql('''
            select t.name, t.employee, d.departure_date, d.arrival_date
            from `tabTravel Request` t join `tabTravel Itinerary` d
              on d.parent=t.name and d.parenttype='Travel Request'
            where t.company=%(company)s and t.employee in %(names)s and t.docstatus=1
              and d.departure_date < %(end)s
              and (d.arrival_date >= %(first)s or d.arrival_date is null)
        ''', {'company': company, 'names': names, 'first': first, 'end': last + timedelta(days=1)}, as_dict=True):
            travel[leg.employee].append(leg)
    reviews = defaultdict(list)
    if frappe.db.exists('DocType', 'ASOUD Checkin Review'):
        from asoud_erp.services.attendance_capture import _site_time, parse_device_time

        # Device timestamps are normalized UTC strings, not native date fields.
        for review in frappe.get_all('ASOUD Checkin Review', filters=[
            ['company', '=', company], ['employee', 'in', names],
            ['status', 'in', ['pending_review', 'rejected']],
            ['occurred_at', '>=', str(first - timedelta(days=1))],
            ['occurred_at', '<', str(last + timedelta(days=2))]],
            fields=['employee', 'occurred_at', 'status', 'log_type'], limit_page_length=0):
            try:
                stamp = _site_time(parse_device_time(review.occurred_at))
            except ValueError:
                continue
            work_day = timestamp_work_date(stamp, assigned[review.employee],
                employee_map[review.employee].default_shift, shifts)
            review['ambiguous_shift'] = work_day is None
            reviews[review.employee, work_day or stamp.date()].append((review, stamp))
    output = {}
    today = getdate()
    for employee in employees:
        days = []
        periods, employment_issue = employee_periods(employee.date_of_joining, employee.relieving_date,
                                                       employee.status, today, exit_ended=employee.name in ended)
        current = first
        while current <= min(last, today):
            if periods and not any(p['start'] <= current and (p['end'] is None or current <= p['end']) for p in periods):
                current += timedelta(days=1)
                continue
            native = by_day[employee.name, current]
            events = logs[employee.name, current]
            active = [r for r in assigned[employee.name] if covers(r, current)]
            shift_name = native[0].shift if len(native) == 1 and native[0].shift else (
                active[-1]['shift_type'] if active else employee.default_shift)
            shift = shifts.get(shift_name)
            issues = list(request_issues.get((employee.name, current), []))
            pending = reviews[employee.name, current]
            if any(r.status == 'pending_review' for r, _ in pending):
                issues.append('تردد در انتظار بررسی منابع انسانی است و در کارکرد قطعی محاسبه نمی‌شود.')
            if any(r.get('ambiguous_shift') for r, _ in pending):
                issues.append('روز کاری تردد بدون شیفت معتبر قابل تعیین نیست.')
            if employment_issue:
                issues.append('بازهٔ همکاری نیازمند بررسی است.')
            if len(active) > 1 or len(native) > 1:
                issues.append('تداخل شیفت یا چند رکورد حضور در یک روز نیازمند بررسی است.')
            required, window = None, None
            holiday_list = (shift and shift.holiday_list) or employee.holiday_list or default_holiday
            calendar = calendar_ranges.get(holiday_list)
            calendar_known = bool(calendar and calendar.from_date and calendar.to_date
                and getdate(calendar.from_date) <= current <= getdate(calendar.to_date))
            holiday = calendar_known and (holiday_list, current) in holidays
            if shift and shift.start_time is not None and shift.end_time is not None and len(active) <= 1:
                start, end = clock_minutes(shift.start_time), clock_minutes(shift.end_time)
                if end < start:
                    end += 1440
                if end > start:
                    window = (start, end)
                    required = end - start
            if holiday:
                required = 0
            if not calendar_known:
                issues.append('تقویم تعطیلات این روز مشخص نیست یا خارج از بازهٔ پوشش است.')
                required = None
            if employment_issue or len(native) > 1:
                required = None
            related = []
            for leg in travel[employee.name]:
                if getdate(leg.departure_date) <= current <= getdate(leg.arrival_date or last):
                    related.append({'doctype': 'Travel Request', 'name': leg.name, 'label': 'مأموریت ثبت‌شده'})
                    issues.append('سیاست اعتبار ساعات مأموریت نیازمند تنظیمات است؛ سند مأموریت به‌تنهایی کارکرد نیست.')
                    required = None
            leave_fraction = 0
            for leave in leave_by_employee[employee.name]:
                if getdate(leave.from_date) <= current <= getdate(leave.to_date):
                    related.append({'doctype': 'Leave Application', 'name': leave.name, 'label': 'مرخصی تأییدشده'})
                    half = leave.half_day and getdate(leave.half_day_date or leave.from_date) == current
                    leave_fraction = max(leave_fraction, .5 if half else 1)
            if required is not None:
                required = int(required * (1 - leave_fraction))
            hourly = hourly_leaves.get((employee.name, current), [])
            related.extend({'doctype': 'ASOUD Workflow Request', 'name': r['name'],
                            'label': 'مرخصی ساعتی تأییدشده'} for r in hourly)
            if any(r['interval'] is None for r in hourly):
                required = None
                issues.append('بازهٔ مرخصی ساعتی نیازمند بررسی است.')
            elif hourly and leave_fraction == .5:
                required = None
                issues.append('تطبیق مرخصی ساعتی با بازهٔ نیم‌روز نیازمند بررسی است.')
            elif hourly and window and required is not None and leave_fraction == 0:
                required = max(0, required - overlap([window], [r['interval'] for r in hourly]))
            actual, worked, rest = None, [], None
            row = native[0] if len(native) == 1 else None
            if row:
                if row.status in ('Absent', 'On Leave'):
                    actual = minutes(row.working_hours)
                elif row.in_time and row.out_time and row.out_time > row.in_time:
                    actual = minutes(row.working_hours)
                    origin = datetime.combine(current, time.min)
                    def offset(value):
                        return int((value - origin).total_seconds() // 60)
                    # HRMS owns the choice between first/last and every valid pair.
                    if shift and shift.working_hours_calculation_based_on == 'Every Valid Check-in and Check-out':
                        pair_in = None
                        valid = [e for e in events if e.attendance == row.name and not e.skip_auto_attendance]
                        alternating = shift.determine_check_in_and_check_out == 'Alternating entries as IN and OUT during the same shift'
                        for index, event in enumerate(valid):
                            kind = ('IN' if index % 2 == 0 else 'OUT') if alternating else event.log_type
                            if kind == 'IN':
                                if pair_in is not None:
                                    issues.append('تردد تکراری نیازمند بررسی است.')
                                pair_in = event.time
                            elif kind == 'OUT' and pair_in is not None:
                                worked.append((offset(pair_in), offset(event.time)))
                                pair_in = None
                        if pair_in is not None:
                            issues.append('تردد ناقص نیازمند بررسی است.')
                        if actual is not None and abs(sum(b-a for a, b in worked) - actual) > 1:
                            issues.append('جزئیات تردد با کارکرد پردازش‌شده تطبیق ندارد.')
                            worked = []
                    else:
                        worked = [(offset(row.in_time), offset(row.out_time))]
                    if actual is not None:
                        rest = max(0, offset(row.out_time) - offset(row.in_time) - actual)
                if row.attendance_request:
                    related.append({'doctype': 'Attendance Request', 'name': row.attendance_request,
                                    'label': 'درخواست حضور یا مأموریت'})
                    if actual is None:
                        issues.append('کارکرد مأموریت باید طبق سند حضور و سیاست شرکت بررسی شود.')
            if any(not e.attendance and not e.skip_auto_attendance for e in events):
                in_progress = bool(window and datetime.combine(current, time.min)
                    + timedelta(minutes=window[1]) > now_datetime())
                issues.append('شیفت هنوز در جریان است.' if in_progress else 'تردد پردازش‌نشده در این روز وجود دارد.')
                actual = None
                worked = []
            if holiday and not row and not events and not any(r.status == 'pending_review' for r, _ in pending):
                actual = 0
            approved = approvals.get((employee.name, current), [])
            related.extend({'doctype': 'ASOUD Workflow Request', 'name': r['name'], 'label': r['label']} for r in approved)
            values = calculate_day(day=current, required=required, actual=actual, worked=worked,
                                   approved=[r['interval'] for r in approved if r['kind'] == 'overtime'], issues=issues,
                                   approvals_known=not request_issues.get((employee.name, current)))
            days.append({**values, 'status': row.status if row else None,
                'status_label': ATTENDANCE_LABELS.get(row.status, 'نیازمند بررسی') if row else (
                    'تعطیل' if holiday and actual == 0 else 'پردازش‌نشده'),
                'in_time': str(row.in_time) if row and row.in_time else None,
                'out_time': str(row.out_time) if row and row.out_time else None,
                'working_hours': row.working_hours if row and actual is not None else None,
                'late_entry': bool(row and row.late_entry), 'early_exit': bool(row and row.early_exit),
                'shift': shift_name, 'break_minutes': rest, 'holiday': holiday, 'requests': related,
                'checkins': [{'time': str(e.time), 'log_type': e.log_type,
                    'log_type_label': LOG_TYPE_LABELS.get(e.log_type, 'تردد'), 'shift': e.shift,
                    'recorded_at': str(e.creation), 'source': 'ثبت دستی' if e.device_id == DEVICE else '',
                    'processed': bool(e.attendance), 'excluded': bool(e.skip_auto_attendance)} for e in events] + [
                    {'time': str(stamp), 'log_type': r.log_type, 'log_type_label': LOG_TYPE_LABELS.get(r.log_type, 'تردد'),
                     'shift': shift_name, 'source': 'در انتظار بررسی' if r.status == 'pending_review' else 'رد شده',
                     'processed': False, 'excluded': True, 'review_status': r.status} for r, stamp in pending]})
            current += timedelta(days=1)
        output[employee.name] = {'rows': list(reversed(days)), 'work_summary': summarize(days),
            'request_warnings': request_issues.get((employee.name, None), [])}
    return output


def _approved_periods(company, employees, first, last):
    """Resolve existing immutable form mappings in batches; never infer approval from a title."""
    from collections import defaultdict

    from asoud_erp.services.attendance_work import approved_request_values
    from asoud_erp.services.form_execution.parameters import collect_parameters
    from asoud_erp.services.form_execution.period import clock_minutes

    names = {e.name for e in employees}
    results, issues = defaultdict(list), defaultdict(list)
    cursor = entry_cursor = ''
    # Effective dates can be corrected in completed stage responses. Do not
    # discard those requests using creation dates or mutable/original fields.
    # Keyset batches bound memory and task queries to the selected employees.
    while names:
        entries = frappe.db.sql('''
            select r.name, e.name as entry_name, r.requester_employee, r.owner, r.workflow_instance,
                   e.values_json, r.values_json as request_values, v.schema_json, i.graph_snapshot_json
            from `tabASOUD Workflow Request` r
            join `tabASOUD Workflow Instance` i on i.name=r.workflow_instance
                 and i.reference_doctype='ASOUD Workflow Request' and i.reference_name=r.name
            join `tabASOUD Form Entry` e on e.reference_doctype='ASOUD Workflow Request'
                 and e.reference_name=r.name and e.company=r.company
            join `tabASOUD Form Revision` v on v.name=e.revision and v.form=e.form
            where r.company=%(company)s and r.status='Completed' and i.status='Completed'
              and (r.requester_employee in %(names)s or
                   (coalesce(r.requester_employee, '')='' and exists
                     (select 1 from `tabEmployee` p where p.company=r.company and p.user_id=r.owner
                      and p.name in %(names)s)))
              and (r.name > %(cursor)s or (r.name=%(cursor)s and e.name > %(entry_cursor)s))
              and r.native_status in ('Created', 'Needs Review')
              and json_value(v.schema_json, '$.execution.kind')='overtime'
            order by r.name, e.name limit 500
        ''', {'company': company, 'names': sorted(names), 'cursor': cursor,
              'entry_cursor': entry_cursor}, as_dict=True)
        if not entries:
            break
        cursor, entry_cursor = entries[-1].name, entries[-1].entry_name
        instances = sorted({r.workflow_instance for r in entries})
        tasks = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': ['in', instances],
            'status': 'Completed'}, fields=['name', 'workflow_instance', 'workflow_stage', 'status',
                'completed_on', 'response_json'], order_by='completed_on asc, name asc', limit_page_length=0) if instances else []
        grouped = defaultdict(list)
        for task in tasks:
            grouped[task.workflow_instance].append(task)
        for entry in entries:
            try:
                schema, values = json.loads(entry.schema_json), json.loads(entry.values_json or '{}')
                if not isinstance(schema, dict) or not isinstance(values, dict):
                    raise ValueError('invalid_request_shape')
            except (ValueError, TypeError):
                if entry.requester_employee in names:
                    issues[entry.requester_employee, None].append({'name': entry.name,
                        'label': 'نسخه و تاریخ درخواست قدیمی نیازمند بررسی است.'})
                continue
            employee = entry.requester_employee or values.get('applicant_employee')
            if employee not in names:
                continue
            work_day = None
            try:
                sections = schema.get('sections', [])
                if not isinstance(sections, list) or any(not isinstance(section, dict) or
                        not isinstance(section.get('fields', []), list) for section in sections):
                    raise ValueError('invalid_schema')
                fields = [f for section in sections for f in section.get('fields', [])]
                if any(not isinstance(field, dict) for field in fields):
                    raise ValueError('invalid_fields')
                original = collect_parameters(fields, values, [])
                if original.get('work_date'):
                    try:
                        work_day = date.fromisoformat(original['work_date'])
                    except (ValueError, TypeError):
                        pass  # The completed response may carry the corrected date.
                snapshot = json.loads(entry.graph_snapshot_json or '{}')
                if not isinstance(snapshot, dict) or not isinstance(snapshot.get('stages'), list):
                    raise ValueError('invalid_snapshot')
                if any(not isinstance(stage, dict) for stage in snapshot['stages']):
                    raise ValueError('invalid_stages')
                configs = {s['name']: json.loads(s.get('config_json') or '{}') for s in snapshot['stages']}
                if any(not isinstance(config, dict) for config in configs.values()):
                    raise ValueError('invalid_stage_config')
                if not configs:
                    raise ValueError('missing_snapshot')
                effective = approved_request_values(entry.request_values, snapshot, grouped[entry.workflow_instance])
                for field in fields:
                    source = field.get('workflow_key')
                    if source in effective:
                        values[field['key']] = effective[source]
                        if f'{source}__next_day' in effective:
                            values[f"{field['key']}__next_day"] = effective[f'{source}__next_day']
                params = collect_parameters(fields, values, [dict(t,
                    fields=configs[t.workflow_stage].get('form_fields', []),
                    values=json.loads(t.response_json or '{}')) for t in grouped[entry.workflow_instance]])
                work_day = date.fromisoformat(params['work_date'])
                if not first <= work_day <= last:
                    continue
                start = clock_minutes(params['start_time'], 'ساعت نامعتبر') + (1440 if params.get('start_time__next_day') else 0)
                end = clock_minutes(params['end_time'], 'ساعت نامعتبر') + (1440 if params.get('end_time__next_day') else 0)
                if not 0 < end - start <= 1440:
                    raise ValueError('invalid_interval')
                results[employee, work_day].append({'name': entry.name, 'kind': 'overtime',
                    'label': 'اضافه‌کاری تأییدشده؛ مستقل از پرداخت', 'interval': (start, end)})
            except (ValueError, KeyError, TypeError):
                if work_day is None:
                    issues[employee, None].append({'name': entry.name,
                        'label': 'تاریخ یا نسخهٔ درخواست اضافه‌کاری قدیمی نیازمند بررسی است.'})
                elif first <= work_day <= last:
                    issues[employee, work_day].append('اطلاعات درخواست اضافه‌کاری این روز نیازمند بررسی است.')
                    results[employee, work_day].append({'name': entry.name, 'kind': 'invalid',
                        'label': 'درخواست اضافه‌کاری نیازمند بررسی', 'interval': None})
    return results, issues


def _hourly_leaves(company, names, first, last):
    """Only submitted native ledger entries, never an unapproved form duration."""
    from collections import defaultdict

    from asoud_erp.services.attendance_work import approved_request_values, clock_minutes

    rows = frappe.db.sql('''
        select r.name, r.values_json, r.workflow_instance, i.graph_snapshot_json, l.employee, l.from_date, l.to_date
        from `tabLeave Ledger Entry` l
        join `tabASOUD Workflow Request` r on r.name=l.transaction_name
        join `tabASOUD Workflow Instance` i on i.name=r.workflow_instance
             and i.reference_doctype='ASOUD Workflow Request' and i.reference_name=r.name
        where l.company=%(company)s and l.employee in %(names)s and l.docstatus=1
          and l.transaction_type='ASOUD Workflow Request' and l.leaves<0
          and r.company=l.company and r.status='Completed' and i.status='Completed'
          and r.native_status='Created' and r.native_doctype='Leave Ledger Entry'
          and l.from_date >= %(first)s and l.from_date <= %(last)s
    ''',
        {'company': company, 'names': names, 'first': first, 'last': last}, as_dict=True)
    result = defaultdict(list)
    instances = sorted({row.workflow_instance for row in rows})
    tasks = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': ['in', instances],
        'status': 'Completed'}, fields=['name', 'workflow_instance', 'workflow_stage', 'status',
            'completed_on', 'response_json'], limit_page_length=0) if instances else []
    grouped = defaultdict(list)
    for task in tasks:
        grouped[task.workflow_instance].append(task)
    for row in rows:
        try:
            values = approved_request_values(row.values_json, json.loads(row.graph_snapshot_json or '{}'),
                                               grouped[row.workflow_instance])
        except (ValueError, KeyError, TypeError):
            result[row.employee, getdate(row.from_date)].append({'name': row.name, 'interval': None})
            continue
        # A ledger from an older ambiguous format is not converted using today's
        # company hours. Only the explicit, same-day approved clock interval is used.
        if values.get('request_kind') != 'Hourly' or row.from_date != row.to_date:
            result[row.employee, getdate(row.from_date)].append({'name': row.name, 'interval': None})
            continue
        try:
            start, end = clock_minutes(values['start_time']), clock_minutes(values['end_time'])
        except (KeyError, ValueError, TypeError):
            result[row.employee, getdate(row.from_date)].append({'name': row.name, 'interval': None})
            continue
        if end > start:
            result[row.employee, getdate(row.from_date)].append({'name': row.name, 'interval': (start, end)})
        else:
            result[row.employee, getdate(row.from_date)].append({'name': row.name, 'interval': None})
    return result


def attendance_directory(company, first, last, start, length, query=None, department=None, review_only=False,
                         include_summary=True):
    from asoud_erp.api.v1 import personnel
    from asoud_erp.services.attendance_work import MINUTE_KEYS
    from asoud_erp.services.digits import normalize_numeric_text
    from asoud_erp.services.employment_periods import employee_periods
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.personnel_directory import directory_page, page_lookups

    personnel._company(company)
    if not personnel._manager(company, 'read') or not all(
        hr_subject_access(company, None, dt) for dt in ('Employee', 'Attendance', 'Employee Checkin')
    ) or not all(frappe.has_permission(dt, 'read') for dt in ('Attendance', 'Employee Checkin')):
        frappe.throw('مجوز مدیریت حضور و کارکرد این دفتر را ندارید.', frappe.PermissionError)
    if any(v is not None and (not isinstance(v, str) or len(v) > 140) for v in (query, department)):
        frappe.throw('فیلترهای حضور و کارکرد معتبر نیستند.')
    all_people, cursor = [], None
    while True:
        people, cursor = directory_page(company, 200, cursor, search=normalize_numeric_text(query or ''), branch=None,
            status=None, department=department, manager=True, native_manager=True, admin_profiles=[], own=[])
        all_people.extend(item for item in people if item[3])
        if not cursor or cursor.startswith('legacy:'):
            break
    names = [e.name for _, _, _, e in all_people]
    employees = frappe.get_all('Employee', filters={'company': company, 'name': ['in', names]},
        fields=['name', 'company', 'default_shift', 'holiday_list', 'date_of_joining', 'relieving_date', 'status'],
        limit_page_length=0) if names else []
    # Subsequent pages can reuse the totals already displayed by the client.
    # Review filtering still requires all reports; never paginate before it.
    if not include_summary and not review_only:
        ended = ended_employees(company, names)
        eligible = set()
        for employee in employees:
            periods, issue = employee_periods(employee.date_of_joining, employee.relieving_date,
                employee.status, getdate(), exit_ended=employee.name in ended)
            if first <= min(last, getdate()) and (issue or any(
                p['start'] <= min(last, getdate()) and (p['end'] is None or p['end'] >= first) for p in periods
            )):
                eligible.add(employee.name)
        selected = [item for item in all_people if item[3].name in eligible]
        page = selected[start:start + length]
        page_names = {item[3].name for item in page}
        reports = work_reports(company, [e for e in employees if e.name in page_names], first, last)
        context = page_lookups(company, page)
        return {'state': 'ok' if selected else 'not_recorded', 'company': company, 'today': str(getdate()),
            'from_date': str(first), 'to_date': str(last), 'total': len(selected), 'start': start,
            'page_length': length, 'rows': [dict(personnel._row(person, employee=employee, page_context=context),
                work_summary=reports[employee.name]['work_summary']) for _, _, person, employee in page]}
    reports = work_reports(company, employees, first, last)
    selected = [item for item in all_people if reports.get(item[3].name, {}).get('rows')]
    if review_only:
        selected = [item for item in selected if reports[item[3].name]['work_summary']['review_days']]
    totals = [reports[item[3].name]['work_summary'] for item in selected]
    summary = {k: sum(s[k] for s in totals if s[k] is not None)
               if any(s[k] is not None for s in totals) else None for k in MINUTE_KEYS}
    summary.update(review_days=sum(s['review_days'] for s in totals),
        unprocessed_days=sum(s['unprocessed_days'] for s in totals), partial=any(s['partial'] for s in totals),
        partial_metrics={k: any(s['partial_metrics'][k] for s in totals) for k in MINUTE_KEYS})
    page = selected[start:start + length]
    context = page_lookups(company, page)
    rows = [dict(personnel._row(person, employee=employee, page_context=context),
                 work_summary=reports[employee.name]['work_summary']) for _, _, person, employee in page]
    return {'state': 'ok' if selected else 'not_recorded', 'company': company,
        'today': str(getdate()),
        'from_date': str(first), 'to_date': str(last), 'rows': rows, 'total': len(selected),
        'start': start, 'page_length': length, 'work_summary': summary,
        'departments': frappe.get_list('Department', filters={'company': company, 'disabled': 0},
            fields=['name', 'department_name'], order_by='department_name asc', limit_page_length=0)}
