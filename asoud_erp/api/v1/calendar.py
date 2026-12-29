"""Personal Event calendar; calendar-only holidays never alter HR Holiday Lists."""
import hashlib
import json
import re
from datetime import datetime, time, timedelta, timezone
from html import escape
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, now_datetime

from asoud_erp.api.v1.responses import success
from asoud_erp.services import calendar_payload
from asoud_erp.services.calendar_access import require_office
from asoud_erp.services.request_access import company_access

SCOPE = 'ASOUD Calendar Scope'
HOLIDAY = 'ASOUD Calendar Holiday'


def fail(message):
    frappe.throw(message, frappe.ValidationError)


def parse_payload(value):
    try:
        return calendar_payload.payload(value)
    except ValueError as error:
        fail(str(error))


def day(value):
    try:
        return calendar_payload.day(value)
    except ValueError as error:
        fail(str(error))


def title(value):
    try:
        return calendar_payload.title(value)
    except ValueError as error:
        fail(str(error))


def manager(company):
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.system_admin import is_system_admin

    return bool(not getattr(frappe.local, 'asoud_personnel_representation', None)
                and (is_system_admin() or has_grant(frappe.session.user, company, 'Holiday List', 'write')))


def store(doc):
    doc.flags.calendar_service = True
    is_new = doc.is_new() or not doc.name or not frappe.db.exists(doc.doctype, doc.name)
    return doc.insert(ignore_permissions=True, set_name=doc.name) if is_new else doc.save(ignore_permissions=True)


def guard(doc):
    if not doc.flags.calendar_service:
        frappe.throw('از API تقویم استفاده کنید.', frappe.PermissionError)


def _receipt(company, operation, mutation, payload):
    # Caller holds the user/company lock and has rechecked current authority.
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    key = 'calendar-' + hashlib.sha256(json.dumps(
        [frappe.session.user, company, operation, mutation or fingerprint]).encode()).hexdigest()
    saved = frappe.db.get_value('ASOUD API Request', key, ['payload_hash', 'status'], as_dict=True)
    if saved and (saved.payload_hash != fingerprint or saved.status != 'Completed'):
        fail('شناسه ارسال تکراری با محتوای متفاوت است.')
    return key, fingerprint, bool(saved)


def _remember_receipt(key, fingerprint, operation):
    frappe.get_doc(dict(doctype='ASOUD API Request', request_key=key,
        method='asoud_erp.api.v1.calendar.' + operation, payload_hash=fingerprint,
        status='Completed', response_json='{"saved":true}')).insert(ignore_permissions=True)


def personal_row(scope, event):
    start = get_datetime(event.starts_on)
    end = get_datetime(event.ends_on or event.starts_on)
    return dict(id=scope.client_id, kind=scope.kind, title=event.subject,
                date=str(start.date()), end_date=str((end - timedelta(seconds=1)).date()) if event.all_day else str(start.date()),
                time=start.strftime('%H:%M'), end_time=end.strftime('%H:%M'),
                all_day=bool(event.all_day),
                starts_at=None if event.all_day else _instant(start),
                ends_at=None if event.all_day else _instant(end),
                done=event.status == 'Completed', version=str(event.modified),
                server_reminder_minutes=int(scope.get('reminder_minutes') or 0))


def _instant(value):
    clock = get_datetime(value)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=ZoneInfo(get_system_timezone()))
    return clock.astimezone(timezone.utc).isoformat()


def _native_items(company, start, end, *, source=None):
    """Native calendar expansion + existing HR sources, strictly office/personal scoped."""
    from frappe.desk.doctype.event.event import get_events

    items = []
    # No office may be guessed for a global Event. Native reference binds it to Company.
    if source in (None, 'Event') and frappe.has_permission("Event", "read") and frappe.get_meta("Event").has_field("reference_doctype"):
        events = get_events(str(start), str(end), filters={
            "reference_doctype": "Company", "reference_docname": company})
        completed = frappe.get_list("Event", filters={
            "reference_doctype": "Company", "reference_docname": company,
            "status": "Completed", "starts_on": ["<", str(end + timedelta(days=1))],
            "ends_on": [">=", str(start)]}, pluck="name", limit_page_length=2001)
        events.extend(frappe.get_doc("Event", name) for name in completed)
        if len(events) > 2000:
            fail("تعداد برنامه‌ها زیاد است؛ بازه کوچک‌تری انتخاب کنید.")
        scoped_events = set(frappe.get_all(SCOPE, filters={'company': company, 'user': frappe.session.user,
            'event': ['in', sorted({event.name for event in events}) or ['']], 'active': 1},
            pluck='event', limit_page_length=0))
        for event in events:
            if event.name in scoped_events:
                continue
            original = frappe.get_cached_doc("Event", event.name)
            if original.owner != frappe.session.user and not any(
                    p.email == frappe.session.user and p.attending != "No"
                    for p in original.event_participants):
                continue
            if not frappe.has_permission("Event", "read", original):
                continue
            began = get_datetime(event.starts_on)
            ended = get_datetime(event.ends_on or event.starts_on)
            items.append(dict(id="event:" + event.name + ":" + began.isoformat(),
                source_type="Event", source_id=event.name,
                kind="Meeting" if original.event_category == "Meeting" else "Event",
                title=event.subject, date=str(began.date()), end_date=str(ended.date()),
                time="" if event.all_day else began.strftime("%H:%M"),
                end_time="" if event.all_day else ended.strftime("%H:%M"),
                all_day=bool(event.all_day), starts_at=None if event.all_day else _instant(began),
                ends_at=None if event.all_day else _instant(ended), done=original.status == "Completed",
                detail=original.location or ""))
    if source == 'Event':
        return items
    employees = frappe.get_all("Employee", filters={
        "company": company, "user_id": frappe.session.user, "status": "Active"}, pluck="name")
    if not employees:
        return items
    if source == 'Leave Application' and frappe.db.exists('DocType', 'Leave Application'):
        leaves = frappe.get_all('Leave Application', filters={
            'company': company, 'employee': ['in', employees], 'docstatus': 1, 'status': 'Approved',
            'from_date': ['<=', end], 'to_date': ['>=', start]},
            fields=['name', 'from_date', 'to_date', 'half_day', 'half_day_date'], limit_page_length=2001)
        if len(leaves) > 2000:
            fail('تعداد مرخصی‌ها زیاد است؛ بازه کوچک‌تری انتخاب کنید.')
        for leave in leaves:
            items.append(dict(id='leave:' + leave.name, source_type='Leave Application', source_id=leave.name,
                kind='Leave', title='مرخصی تأییدشده', date=str(leave.from_date), end_date=str(leave.to_date),
                all_day=True, done=False, half_day=bool(leave.half_day),
                half_day_date=str(leave.half_day_date) if leave.half_day_date else None,
                record_status='تأییدشده', detail=''))
        return items
    # Same self-service boundary as hr_self_service._mine, additionally office-filtered.
    if source in (None, 'Attendance Request') and frappe.db.exists("DocType", "Attendance Request"):
        missions = frappe.get_all("Attendance Request", filters={
            "company": company, "employee": ["in", employees], "reason": "On Duty",
            "docstatus": ["!=", 2], "from_date": ["<=", end], "to_date": [">=", start]},
            fields=["name", "from_date", "to_date", "docstatus", "explanation"],
            limit_page_length=2001)
        if len(missions) > 2000:
            fail("تعداد مأموریت‌ها زیاد است؛ بازه کوچک‌تری انتخاب کنید.")
        for mission in missions:
            items.append(dict(id="mission:" + mission.name, source_type="Attendance Request",
                source_id=mission.name, kind="Mission", title="مأموریت",
                date=str(mission.from_date), end_date=str(mission.to_date),
                all_day=True, done=False, detail=mission.explanation or "",
                record_status="ثبت‌شده" if mission.docstatus == 1 else "پیش‌نویس"))
    if source in (None, 'Travel Request') and frappe.db.exists("DocType", "Travel Request"):
        # Filter the native itinerary in SQL before reading documents, never fetch years of records.
        names = frappe.db.sql_list("""select distinct t.name from `tabTravel Request` t
            inner join `tabTravel Itinerary` i on i.parent=t.name and i.parenttype='Travel Request'
            where t.company=%(company)s and t.employee in %(employees)s and t.docstatus!=2
            and i.departure_date<=%(end)s
            and coalesce(i.arrival_date,i.departure_date)>=%(start)s limit 2001""",
            dict(company=company, employees=employees, start=start, end=end))
        if len(names) > 2000:
            fail("تعداد مأموریت‌ها زیاد است؛ بازه کوچک‌تری انتخاب کنید.")
        for name in names:
            mission = frappe.get_doc("Travel Request", name)
            for leg in mission.itinerary:
                if not leg.departure_date:
                    continue
                began, ended = day(str(leg.departure_date)), day(str(leg.arrival_date or leg.departure_date))
                if began > end or ended < start:
                    continue
                items.append(dict(id="travel:" + name + ":" + leg.name,
                    source_type="Travel Request", source_id=name, kind="Mission",
                    title="مأموریت", date=str(began), end_date=str(ended), all_day=True,
                    done=False, detail=(leg.travel_from or "") + " ← " + (leg.travel_to or ""),
                    record_status="ثبت‌شده" if mission.docstatus == 1 else "پیش‌نویس"))
    return items


def _working_items(company, start, end, source):
    from asoud_erp.services.employee_schedule import native_schedule
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.personnel_attendance import _hourly_leaves

    links = live_employee_links(frappe.session.user, company)
    if not links:
        return []
    if len(links) != 1:
        fail("پروندهٔ فعال یکتایی برای برنامه کاری در این دفتر مشخص نیست.")
    employee = frappe.db.get_value("Employee", links[0].name,
        ["name", "status", "default_shift", "holiday_list", "date_of_joining", "relieving_date"], as_dict=True)
    if not employee:
        return []
    if source == "Hourly Leave":
        items = []
        seen = set()
        for (_, value), records in _hourly_leaves(company, [employee.name], start, end).items():
            for row in records:
                if row["name"] in seen:
                    continue
                seen.add(row["name"])
                interval = row["interval"]
                began = datetime.combine(value, time()) + timedelta(minutes=interval[0]) if interval else None
                ended = datetime.combine(value, time()) + timedelta(minutes=interval[1]) if interval else None
                items.append(dict(id="hourly-leave:" + row["name"], source_type=source,
                    source_id=row['name'], record_doctype='ASOUD Workflow Request',
                    kind="HourlyLeave", title="مرخصی ساعتی تأییدشده", date=str(value),
                    end_date=str(ended.date()) if ended else str(value),
                    time=began.strftime('%H:%M') if began else "",
                    end_time=ended.strftime('%H:%M') if ended else "",
                    starts_at=_instant(began) if began else None, ends_at=_instant(ended) if ended else None,
                    record_status="تأییدشده" if interval else "بازه ساعتی نیازمند بررسی",
                    all_day=False, done=False))
        return items
    items = []
    # Include the previous work date when its overnight shift crosses into the range.
    for row in native_schedule(company, employee, start - timedelta(days=1), end):
        if not row["within_employment"]:
            continue
        kind = "WorkHoliday" if row["holiday"] and not row["ambiguous"] else "WorkShift"
        status = ("نیازمند بررسی" if row["ambiguous"] else
                  "پوشش تقویم کاری مشخص نیست" if not row["calendar_known"] else
                  "روز غیرکاری" if row["holiday"] else
                  "برنامه شیفت مشخص نیست" if row["scheduled_minutes"] is None else row["source_label"])
        began = ended = None
        if not row['ambiguous'] and row['start_time'] and row['end_time']:
            began, ended = calendar_payload.shift_bounds(row['date'], row['start_time'], row['end_time'])
        if day(row['date']) < start and (ended is None or ended <= datetime.combine(start, time())):
            continue
        items.append(dict(id="working-day:" + row["date"], source_type=source, kind=kind,
            source_id=row['holiday_list'] if kind == 'WorkHoliday' else row['shift_type'],
            record_doctype='Holiday List' if kind == 'WorkHoliday' else 'Shift Type',
            title="تعطیل کاری" if kind == "WorkHoliday" else (row["shift_type"] or "برنامه کاری"),
            date=row["date"], end_date=str(ended.date()) if ended else row["date"],
            work_date=row['date'], starts_at=_instant(began) if began else None,
            ends_at=_instant(ended) if ended else None,
            time=began.strftime('%H:%M') if began else "",
            end_time=ended.strftime('%H:%M') if ended else "", all_day=kind == "WorkHoliday", done=False,
            record_status=status, scheduled_minutes=row["scheduled_minutes"]))
    return items


@frappe.whitelist()
def get_work_holidays(company, start, end, holiday_list=None):
    from asoud_erp.services.working_calendar import details

    return success(details(company, day(start), day(end), holiday_list))


@frappe.whitelist(methods=["POST"])
def save_work_holiday(company, holiday_list, date, expected_version, description=None, remove=0,
                      preview=0, revision=None):
    from asoud_erp.services.working_calendar import change

    if str(remove) not in ("0", "1") or str(preview) not in ("0", "1"):
        fail("نوع تغییر تعطیلی معتبر نیست.")
    removing = str(remove) == "1"
    if not isinstance(expected_version, str) or not expected_version:
        fail("نسخه تقویم مشخص نیست؛ دوباره دریافت کنید.")
    return success(change(company, holiday_list, day(date), None if removing else title(description),
                          expected_version, removing, preview=str(preview) == "1", revision=revision))


def _action_items(company, start, end, *, only_range=False):
    """Read the existing personal inbox; never create calendar copies of tasks."""
    from asoud_erp.api.v1.workflow_runtime import (
        _instance_level_of,
        list_my_workflow_tasks,
    )
    from asoud_erp.services.request_access_policy import FULL
    from asoud_erp.services.request_link_values import workflow_company

    counts = dict(waiting=0, overdue=0, high_priority=0)
    items, scopes, references = [], {}, {}
    cursor = 0
    clock = now_datetime()
    while True:
        page = list_my_workflow_tasks(status="Any" if only_range else "Open", start=cursor, paged=1, company=company,
            filters={'due_from': str(start), 'due_to': str(end)} if only_range else None)["data"]
        instance_names = sorted({row.get('workflow_instance') for row in page['items'] if row.get('workflow_instance')})
        headers = frappe.get_all('ASOUD Workflow Instance', filters={'name': ['in', instance_names]},
            fields=['name', 'reference_doctype', 'reference_name'], limit_page_length=0) if instance_names else []
        communication_names = sorted({row.reference_name for row in headers
            if row.reference_doctype == 'ASOUD Internal Communication' and row.reference_name})
        directives = set(frappe.get_all('ASOUD Internal Communication', filters={
            'name': ['in', communication_names], 'company': company, 'communication_type': 'Directive'},
            pluck='name', limit_page_length=0)) if communication_names else set()
        for task in page["items"]:
            due = get_datetime(task["due_on"]) if task.get("due_on") else None
            if only_range and (not due or not start <= due.date() <= end):
                continue
            instance_id = task.get("workflow_instance")
            if not instance_id:
                continue  # No provable office: never infer from a user's other offices.
            # list_my_workflow_tasks applies authoritative visibility before
            # pagination. Do not fetch/check the same task a second time here.
            if task.get('status') == 'Open' and not task.get('can_act'):
                continue
            if instance_id not in scopes:
                scopes[instance_id] = workflow_company(instance_id)
            if scopes[instance_id] != company:
                continue
            if instance_id not in references:
                instance = frappe.get_doc('ASOUD Workflow Instance', instance_id)
                references[instance_id] = (instance, _instance_level_of(instance) == FULL)
            instance, full = references[instance_id]
            priority = task.get('priority', '') if full else ''
            if not instance:
                continue
            completed = task.get('status') == 'Completed'
            overdue = bool(task.get('status') == 'Open' and due and due < clock)
            counts["waiting"] += int(task.get('status') == 'Open')
            counts["overdue"] += int(overdue)
            counts["high_priority"] += int(priority in ("High", "Urgent"))
            if due and start <= due.date() <= end:
                items.append(dict(id="task:" + task["name"], source_type="Task",
                    source_id=task["name"], kind="Deadline", title=task["task_title"] if full else 'وظیفه مجاز',
                    date=str(due.date()), end_date=str(due.date()), time=due.strftime("%H:%M"),
                    deadline=True, overdue=overdue, done=completed, priority=priority,
                    task_status=task.get('status'),
                    record_status={'Open': 'باز', 'Completed': 'تکمیل‌شده', 'Rejected': 'ردشده',
                                   'Cancelled': 'لغوشده'}.get(task.get('status'), ''),
                    task_kind='Directive' if instance.reference_doctype == 'ASOUD Internal Communication'
                    and instance.reference_name in directives else 'Task'))
        next_cursor = page.get("next_cursor")
        if next_cursor is None:
            break
        if int(next_cursor) <= cursor:
            fail("دریافت کامل کارتابل انجام نشد؛ دوباره تلاش کنید.")
        cursor = int(next_cursor)
    return counts, items



def _personal_items(company, start, end):
    # Scope is a private binding to native Event, not a duplicate task ledger.
    if not frappe.has_permission('Event', 'read'):
        frappe.throw('مجوز مشاهده رویداد شخصی وجود ندارد.', frappe.PermissionError)
    records = frappe.db.sql('''select s.client_id, s.kind, s.reminder_minutes, e.subject, e.starts_on, e.ends_on,
        e.all_day, e.status, e.modified from `tabASOUD Calendar Scope` s
        inner join `tabEvent` e on e.name=s.event
        where s.company=%s and s.user=%s and s.active=1 and e.owner=%s and e.status!='Cancelled'
        and e.starts_on < %s and coalesce(e.ends_on,e.starts_on) >= %s
        order by e.starts_on limit 2001''',
        (company, frappe.session.user, frappe.session.user, str(end + timedelta(days=1)), str(start)), as_dict=True)
    if len(records) > 2000:
        fail('تعداد موارد زیاد است؛ بازه کوچک‌تری انتخاب کنید.')
    return [personal_row(record, record) for record in records]


@frappe.whitelist()
def get_calendar(company, start, end, summary_only=0):
    require_office(company)
    if str(summary_only) not in ('0', '1'):
        fail('گزینه خلاصه تقویم معتبر نیست.')
    start, end = day(start), day(end)
    if end < start or (end - start).days > 62:
        fail('بازه تقویم حداکثر ۶۳ روز است.')
    source_warnings = []
    source_status = {'Task': 'ok', 'Event': 'ok', 'Attendance Request': 'ok', 'Travel Request': 'ok',
                     'Leave Application': 'ok', 'Work Schedule': 'ok', 'Hourly Leave': 'ok',
                     'Reminder': 'ok', 'PersonalDay': 'ok', 'Organization': 'ok', 'Official': 'ok'}
    if str(summary_only) == "1":
        counts, _ = _action_items(company, start, end)
        return success(dict(action_counts=counts, timezone=get_system_timezone()))
    counts, action_items = None, []
    try:
        _, action_items = _action_items(company, start, end, only_range=True)
    except frappe.PermissionError:
        source_status['Task'] = 'denied'
        source_warnings.append("دسترسی به برنامه‌های کارتابل تأیید نشد.")
    except Exception:
        source_status['Task'] = 'error'
        frappe.log_error(title="Calendar inbox adapter")
        source_warnings.append("برنامه‌های کارتابل دریافت نشد؛ دوباره تلاش کنید.")
    native_items = []
    for source in ('Event', 'Attendance Request', 'Travel Request', 'Leave Application', 'Work Schedule', 'Hourly Leave'):
        try:
            if source == 'Event' and not frappe.has_permission('Event', 'read'):
                source_status[source] = 'denied'
                continue
            if source in ('Event', 'Attendance Request', 'Travel Request', 'Leave Application') and not frappe.db.exists('DocType', source):
                source_status[source] = 'unavailable'
                continue
            if source == 'Event' and not frappe.get_meta('Event').has_field('reference_doctype'):
                source_status[source] = 'unavailable'
                continue
            native_items.extend(_working_items(company, start, end, source) if source in ('Work Schedule', 'Hourly Leave')
                                else _native_items(company, start, end, source=source))
        except frappe.PermissionError:
            source_status[source] = 'denied'
            source_warnings.append('دسترسی به یکی از منابع برنامه تأیید نشد.')
        except Exception:
            source_status[source] = 'error'
            frappe.log_error(title='Calendar source: ' + source)
            source_warnings.append('یکی از منابع برنامه دریافت نشد؛ اطلاعات قبلی ممکن است قدیمی باشد.')
    items = [*action_items, *native_items]
    try:
        items.extend(_personal_items(company, start, end))
    except frappe.PermissionError:
        source_status.update(Reminder='denied', PersonalDay='denied')
    except Exception:
        source_status.update(Reminder='error', PersonalDay='error')
        frappe.log_error(title='Calendar personal source')
    official_metadata = dict(status='missing', dates=0, source_urls=[], last_reviewed=None,
                             requested_start=str(start), requested_end=str(end))
    for kind, filters in [('Organization', {'company': company}), ('Official', {'kind': 'Official'})]:
        try:
            filters.update(kind=kind, start_date=['<=', end], end_date=['>=', start], active=1)
            holidays = frappe.get_all(HOLIDAY, filters=filters,
                fields=['name', 'title', 'start_date', 'end_date', 'modified', 'source_url', 'reviewed_on'],
                limit_page_length=2001)
            if len(holidays) > 2000:
                fail('تعداد تعطیلات بیش از حد مجاز است.')
            if kind == 'Official' and holidays:
                reviews = [str(row.reviewed_on) for row in holidays if row.reviewed_on]
                official_metadata.update(status='coverage_unknown', dates=len(holidays),
                    source_urls=sorted({row.source_url for row in holidays if row.source_url}),
                    last_reviewed=max(reviews) if reviews else None)
            for h in holidays:
                items.append(dict(id=h.name, title=h.title, date=str(h.start_date), end_date=str(h.end_date),
                                  kind=kind, version=str(h.modified)))
        except frappe.PermissionError:
            source_status[kind] = 'denied'
        except Exception:
            source_status[kind] = 'error'
            if kind == 'Official':
                official_metadata['status'] = 'error'
            frappe.log_error(title='Calendar holiday source: ' + kind)
    alerts = frappe.db.sql('''select n.name as id, e.subject as title, e.starts_on as due
        from `tabNotification Log` n inner join `tabASOUD Calendar Scope` s on s.event=n.document_name
        inner join `tabEvent` e on e.name=s.event
        where n.document_type='Event' and n.for_user=%s and n.`read`=0
        and s.user=%s and s.company=%s and s.active=1 and e.owner=%s and e.status!='Cancelled'
        order by n.creation desc,n.name desc limit 20''',
        (frappe.session.user, frappe.session.user, company, frappe.session.user), as_dict=True)
    from asoud_erp.services.daily_work import notification_target

    alerts = [row for row in alerts if notification_target(frappe.get_doc('Notification Log', row.id),
                                                         frappe.session.user, company)]
    from asoud_erp.services.system_admin import is_system_admin

    return success(dict(items=items, alerts=alerts, action_counts=counts, source_warnings=source_warnings,
        source_status=source_status, official_metadata=official_metadata,
        can_manage=manager(company), can_import=bool(is_system_admin() and not getattr(frappe.local, 'asoud_personnel_representation', None)),
        timezone=get_system_timezone(),
        official_status='فقط تعطیلات رسمی واردشده نمایش داده می‌شوند؛ کامل بودن پوشش سال تأیید نشده است.'))


@frappe.whitelist(methods=['POST'])
def read_alert(company, name):
    from asoud_erp.api.v1.workflow_runtime import mark_workflow_notification_read

    require_office(company)
    if not isinstance(name, str) or frappe.db.get_value('Notification Log', name, 'document_type') != 'Event':
        frappe.throw('اعلان در دسترس نیست.', frappe.PermissionError)
    mark_workflow_notification_read(name, company)
    return success(dict(saved=True))


@frappe.whitelist(methods=['POST'])
def save_personal(company, payload):
    require_office(company)
    if not frappe.has_permission('Event', 'read'):
        frappe.throw('مجوز رویداد شخصی وجود ندارد.', frappe.PermissionError)
    data = parse_payload(payload)
    if 'server_reminder_minutes' in data:
        try:
            calendar_payload.reminder_minutes(data['server_reminder_minutes'])
        except ValueError as error:
            fail(str(error))
    client_id = str(data.get('id', ''))
    mutation = str(data.get('mutation_id', ''))
    if not re.fullmatch(r'[a-f0-9]{24}', client_id) or not re.fullmatch(r'[a-f0-9]{24}', mutation):
        fail('شناسه درخواست معتبر نیست.')
    user = frappe.session.user
    name = hashlib.sha256(f'{company}\0{user}\0{client_id}'.encode()).hexdigest()
    # Serialize create/retry as well as update; the mutation receipt survives deletion.
    frappe.get_doc('User', user, for_update=True)
    exists = frappe.db.exists(SCOPE, name)
    scope = frappe.get_doc(SCOPE, name, for_update=True) if exists else frappe.get_doc(dict(
        doctype=SCOPE, name=name, user=user, company=company, client_id=client_id, active=1))
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    receipt_key, receipt_hash, received = _receipt(company, 'save_personal', mutation, data)
    event = frappe.get_doc('Event', scope.event, for_update=True) if exists and scope.event else None
    if event and (event.owner != user or scope.user != user or scope.company != company):
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    if received or (exists and scope.last_mutation == mutation):
        if not received and scope.fingerprint != fingerprint:
            fail('شناسه ارسال تکراری با محتوای متفاوت است.')
        return success(dict(saved=True, id=client_id, deleted=not bool(scope.active),
                            item=personal_row(scope, event) if scope.active and event else None))
    if exists and (not scope.active or not event or str(event.modified) != str(data.get('version', ''))):
        frappe.throw('تقویم در دستگاه دیگری تغییر کرده؛ تغییر محلی محفوظ است.', frappe.TimestampMismatchError)
    if event:
        frappe.db.delete('Notification Log', {'document_type': 'Event', 'document_name': event.name,
                                              'for_user': user})
    if data.get('deleted') is True:
        if event:
            event.status = 'Cancelled'
            event.flags.calendar_service = True
            event.save(ignore_permissions=True)
        scope.active = 0
    else:
        kind = data.get('kind')
        if kind not in ('Reminder', 'PersonalDay'):
            fail('نوع تقویم معتبر نیست.')
        start, end = day(data.get('date')), day(data.get('end_date', data.get('date')))
        if end < start or (end - start).days > 366:
            fail('بازه تاریخ معتبر نیست.')
        if kind == 'Reminder' and end != start:
            fail('یادآور باید در یک روز باشد؛ برای بازه چندروزه روز شخصی را انتخاب کنید.')
        clock = str(data.get('time', '09:00'))
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', clock):
            fail('ساعت معتبر نیست.')
        if not event:
            event = frappe.get_doc(dict(doctype='Event', event_type='Private', owner=user,
                event_category='Other', send_reminder=0, sync_with_google_calendar=0))
        event.subject = title(data.get('title'))
        event.status = 'Completed' if data.get('done') is True else 'Open'
        event.all_day = int(kind == 'PersonalDay')
        event.starts_on = datetime.combine(start, time.fromisoformat(clock) if kind == 'Reminder' else time())
        event.ends_on = datetime.combine(end + timedelta(days=1), time()) if kind == 'PersonalDay' else event.starts_on + timedelta(minutes=1)
        event.flags.calendar_service = True
        event.save(ignore_permissions=True)
        scope.event, scope.kind = event.name, kind
        scope.notified_version = None
        scope.advance_notified_version = None
        try:
            scope.reminder_minutes = calendar_payload.reminder_minutes(
                data.get('server_reminder_minutes', int(scope.get('reminder_minutes') or 0)))
        except ValueError as error:
            fail(str(error))
    scope.last_mutation, scope.fingerprint = mutation, fingerprint
    store(scope)
    _remember_receipt(receipt_key, receipt_hash, 'save_personal')
    return success(dict(saved=True, id=client_id, deleted=not bool(scope.active),
                        item=personal_row(scope, event) if scope.active and event else None))


@frappe.whitelist()
def get_personal(company, id):
    """Authoritative conflict lookup, including a moved or deleted personal row."""
    require_office(company)
    if not frappe.has_permission('Event', 'read'):
        frappe.throw('مجوز مشاهده رویداد شخصی وجود ندارد.', frappe.PermissionError)
    if not isinstance(id, str) or not re.fullmatch(r'[a-f0-9]{24}', id):
        fail('شناسه درخواست معتبر نیست.')
    user = frappe.session.user
    name = hashlib.sha256(f'{company}\0{user}\0{id}'.encode()).hexdigest()
    if not frappe.db.exists(SCOPE, name):
        return success(dict(id=id, deleted=True, item=None))
    scope = frappe.get_doc(SCOPE, name)
    if not scope.active or not scope.event:
        return success(dict(id=id, deleted=True, item=None))
    event = frappe.get_doc('Event', scope.event)
    if event.owner != user or scope.user != user or scope.company != company:
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    event.check_permission('read')
    return success(dict(id=id, deleted=event.status == 'Cancelled',
                        item=personal_row(scope, event) if event.status != 'Cancelled' else None))


@frappe.whitelist(methods=['POST'])
def save_holiday(company, payload):
    require_office(company)
    if not manager(company):
        frappe.throw('مجوز مدیریت تعطیلی لازم است.', frappe.PermissionError)
    data = parse_payload(payload)
    ident = str(data.get('id', ''))
    if not re.fullmatch(r'[a-f0-9]{24}', ident):
        fail('شناسه نامعتبر است.')
    frappe.get_doc('Company', company, for_update=True)
    exists = frappe.db.exists(HOLIDAY, ident)
    doc = frappe.get_doc(HOLIDAY, ident, for_update=True) if exists else frappe.get_doc(dict(
        doctype=HOLIDAY, name=ident, company=company, kind='Organization', active=1))
    if doc.company != company or doc.kind != 'Organization':
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    receipt_key, receipt_hash, received = _receipt(company, 'save_holiday', None, data)
    if received:
        return success(dict(saved=True))
    if exists and str(doc.modified) != str(data.get('version', '')):
        frappe.throw('تعطیلی تغییر کرده؛ تقویم را تازه کنید.', frappe.TimestampMismatchError)
    doc.title = title(data.get('title'))
    doc.start_date, doc.end_date = day(data.get('date')), day(data.get('end_date'))
    if doc.end_date < doc.start_date or (doc.end_date - doc.start_date).days > 366:
        fail('بازه تعطیلی معتبر نیست.')
    doc.active = 0 if data.get('deleted') is True else 1
    if doc.active and frappe.db.exists(HOLIDAY, {'name': ['!=', ident], 'company': company,
            'kind': 'Organization', 'active': 1, 'title': doc.title,
            'start_date': doc.start_date, 'end_date': doc.end_date}):
        fail('این تعطیلی با همین عنوان و بازه قبلاً ثبت شده است.')
    overlaps = frappe.get_all(HOLIDAY, filters={'name': ['!=', ident], 'company': company,
        'kind': 'Organization', 'active': 1, 'start_date': ['<=', doc.end_date],
        'end_date': ['>=', doc.start_date]},
        fields=['name', 'title', 'start_date', 'end_date', 'modified'], order_by='name',
        limit_page_length=201) if doc.active else []
    if len(overlaps) > 200:
        fail('تعداد تعطیلات متداخل زیاد است؛ بازه را محدود کنید.')
    revision = hashlib.sha256(json.dumps([overlaps, ident, data.get('version'), doc.title,
        str(doc.start_date), str(doc.end_date), doc.active], sort_keys=True, default=str).encode()).hexdigest()
    if data.get('preview') is True:
        return success(dict(overlaps=overlaps, revision=revision))
    if overlaps and (data.get('confirm_overlap') is not True or data.get('revision') != revision):
        fail('تعطیلات همپوشان وجود دارد؛ پیش‌نمایش و تأیید مجدد لازم است.')
    if data.get('revision') and data['revision'] != revision:
        frappe.throw('تعطیلات پس از پیش‌نمایش تغییر کرده‌اند.', frappe.TimestampMismatchError)
    store(doc)
    from asoud_erp.services.security_audit import record

    record('calendar.organization.change', company=company, target_type=HOLIDAY, target=doc.name,
           details={'removed': not bool(doc.active), 'overlap_count': len(overlaps)}, strict=True)
    _remember_receipt(receipt_key, receipt_hash, 'save_holiday')
    return success(dict(saved=True))


@frappe.whitelist(methods=['POST'])
def import_official(payload):
    """Explicit reviewed batch import; never scrape or guess lunar holidays."""
    from asoud_erp.services.action_permissions import atomic
    from asoud_erp.services.security_audit import record
    from asoud_erp.services.system_admin import is_system_admin

    if not is_system_admin() or getattr(frappe.local, 'asoud_personnel_representation', None):
        frappe.throw('مجوز مدیر کل تعیین‌شده لازم است.', frappe.PermissionError)
    data = parse_payload(payload)
    source = str(data.get('source_url', ''))
    try:
        parsed = urlparse(source)
        valid_source = parsed.hostname == 'calendar.ut.ac.ir' and parsed.scheme == 'https' and not parsed.username
    except ValueError:
        valid_source = False
    if not valid_source:
        fail('مرجع تطبیق باید نشانی HTTPS مرکز تقویم دانشگاه تهران باشد.')
    if data.get('reviewed') is not True:
        fail('تأیید تطبیق انسانی با تقویم رسمی لازم است.')
    start, end = day(data.get('start')), day(data.get('end'))
    rows = data.get('days')
    if end < start or (end - start).days > 366 or not isinstance(rows, list) or not 1 <= len(rows) <= 366:
        fail('بازه واردسازی معتبر نیست.')
    prepared = {}
    for row in rows:
        if not isinstance(row, dict):
            fail('هر ردیف تعطیلی باید شامل تاریخ و عنوان معتبر باشد.')
        date_value = day(row.get('date'))
        if not start <= date_value <= end:
            fail('تاریخ خارج از بازه است.')
        label = title(row.get('title'))
        labels = prepared.setdefault(date_value, [])
        if label not in labels:
            labels.append(label)
        if len('، '.join(labels)) > 140:
            fail('مجموع عنوان‌های یک روز نباید بیش از ۱۴۰ نویسه باشد.')
    frappe.get_doc('User', 'Administrator', for_update=True)
    existing = frappe.get_all(HOLIDAY, filters={'kind': 'Official', 'start_date': ['between', [start, end]]},
                              fields=['name', 'start_date', 'title', 'active', 'modified'], order_by='name')
    revision = hashlib.sha256(json.dumps([existing, source, str(start), str(end),
        {str(key): value for key, value in prepared.items()}], sort_keys=True, default=str).encode()).hexdigest()
    removed = [row for row in existing if row.active and day(str(row.start_date)) not in prepared]
    current = {day(str(row.start_date)): row.title for row in existing if row.active}
    changes = [dict(date=str(value), before=current.get(value), after='، '.join(labels))
               for value, labels in sorted(prepared.items()) if current.get(value) != '، '.join(labels)]
    changes.extend(dict(date=str(row.start_date), before=row.title, after=None) for row in removed)
    preview = dict(count=len(prepared), removed=len(removed), revision=revision,
                   added=sum(value not in current for value in prepared),
                   updated=sum(value in current and current[value] != '، '.join(labels)
                               for value, labels in prepared.items()),
                   changes=changes, start=str(start), end=str(end), source_url=source)
    if data.get('preview') is True:
        return success(preview)
    if data.get('revision') and data['revision'] != revision:
        frappe.throw('تعطیلات پس از پیش‌نمایش تغییر کرده‌اند؛ دوباره بررسی کنید.', frappe.TimestampMismatchError)
    if removed and (data.get('confirm_removals') is not True or data.get('revision') != revision):
        fail('حذف تعطیلات قبلی نیازمند پیش‌نمایش و تأیید صریح است.')
    with atomic('calendar_official_import'):
        for row in existing:
            if day(str(row.start_date)) not in prepared and row.active:
                doc = frappe.get_doc(HOLIDAY, row.name)
                doc.active = 0
                store(doc)
        for date_value, titles in prepared.items():
            name = hashlib.sha256(f'official:{date_value}'.encode()).hexdigest()[:24]
            doc = frappe.get_doc(HOLIDAY, name) if frappe.db.exists(HOLIDAY, name) else frappe.get_doc(dict(doctype=HOLIDAY, name=name))
            doc.update(dict(kind='Official', title='، '.join(titles), start_date=date_value, end_date=date_value,
                            active=1, source_url=source, reviewed_by=frappe.session.user, reviewed_on=now_datetime()))
            store(doc)
        record('calendar.import_official', target_type=HOLIDAY, strict=True,
               details={key: value for key, value in {**preview, 'previous_count': len(existing)}.items()
                        if key != 'changes'})
    return success(dict(count=len(prepared)))


def dispatch_reminders():
    """Native in-app Notification Log only; not a workflow task or mobile push."""
    current = now_datetime()
    params = {"current": current}
    cursor = ""
    sent = 0
    while sent < 200:
        records = frappe.db.sql(
            """SELECT s.name, e.starts_on FROM `tabASOUD Calendar Scope` s
               INNER JOIN `tabEvent` e ON e.name=s.event
               INNER JOIN `tabUser` u ON u.name=s.user AND u.enabled=1
               WHERE s.active=1 AND s.kind='Reminder' AND e.status='Open'
                 AND e.owner=s.user AND (
                   (e.starts_on <= %(current)s
                    AND (s.notified_version IS NULL OR s.notified_version != e.modified))
                   OR (s.reminder_minutes > 0 AND e.starts_on > %(current)s
                    AND DATE_SUB(e.starts_on, INTERVAL s.reminder_minutes MINUTE) <= %(current)s
                    AND (s.advance_notified_version IS NULL OR s.advance_notified_version != e.modified)))"""
            + cursor + " ORDER BY e.starts_on, s.name LIMIT 200",
            params, as_dict=True,
        )
        for record in records:
            frappe.db.savepoint("calendar_reminder")
            try:
                sent += _dispatch_reminder(record.name, current)
            except Exception:
                frappe.db.rollback(save_point="calendar_reminder")
                frappe.log_error(title="Calendar reminder: " + record.name)
            if sent == 200:
                return
        if len(records) < 200:
            return
        params.update(start=records[-1].starts_on, name=records[-1].name)
        cursor = " AND (e.starts_on > %(start)s OR (e.starts_on = %(start)s AND s.name > %(name)s))"


def _dispatch_reminder(name, current):
    scope = frappe.get_doc(SCOPE, name, for_update=True)
    event = frappe.get_doc("Event", scope.event, for_update=True)
    due = get_datetime(event.starts_on)
    early = due > current
    minutes = int(scope.get('reminder_minutes') or 0)
    marker = 'advance_notified_version' if early else 'notified_version'
    if (not scope.active or scope.kind != "Reminder" or event.status != "Open"
            or (early and (minutes <= 0 or due - timedelta(minutes=minutes) > current))
            or str(scope.get(marker)) == str(event.modified)):
        return False
    if (event.owner != scope.user or not company_access(scope.company, scope.user)
            or not frappe.db.get_value("User", scope.user, "enabled")):
        return False
    from asoud_erp.services.daily_work import insert_notification

    notice = insert_notification(dict(doctype="Notification Log", for_user=scope.user, type="Alert",
        subject=escape(event.subject), document_type="Event", document_name=event.name,
        from_user=scope.user))
    if notice is None:
        return False
    scope.set(marker, event.modified)
    store(scope)
    return True


def refresh_official_holidays():
    """Optional trusted server adapter. The app never calls a public holiday API.

    Admin must review a provider's license, reliability and official comparison
    process before configuring its installed Python dotted path in site_config.
    It returns the exact reviewed import_official payload; failure is atomic and
    preserves the previously imported calendar. No request can set this path.
    """
    path = frappe.conf.get('asoud_calendar_provider')
    if not path:
        return
    from asoud_erp.services.session_scope import as_administrator
    with as_administrator():
        import_official(frappe.get_attr(path)())
