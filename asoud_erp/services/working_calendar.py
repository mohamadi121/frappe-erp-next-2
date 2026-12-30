"""Native HR Holiday Lists: scoped reads and explicit future-only date changes."""
import hashlib
import json
from datetime import timedelta

import frappe
from frappe.utils import getdate

from asoud_erp.services.calendar_access import allowed, require_action, require_office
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
    require_action(company, "working.read")
    require(company, "Holiday List")
    if getattr(frappe.local, "asoud_personnel_representation", None):
        frappe.throw("مدیریت تقویم کاری در نمایندگی مجاز نیست.", frappe.PermissionError)


def details(company, start, end, holiday_list=None, target_start=0):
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
              "from_date": None, "to_date": None, "version": None, "shared": False, "can_manage": allowed(company, "working.manage") and can(company, "Holiday List", "write")}
    try:
        offset = int(target_start)
        if offset < 0:
            raise ValueError
    except (TypeError, ValueError):
        frappe.throw('صفحه مقصدهای انتساب معتبر نیست.')
    result.update(assignment_targets=[], effective_calendars=[], target_next_cursor=None)
    if result['can_manage']:
        if offset == 0:
            result['assignment_targets'].append(dict(type='Company', name=company, title=company))
        visible = []
        for doctype, field in (('Employee', 'employee_name'), ('Department', 'department_name'), ('Shift Type', 'name')):
            if not can(company, doctype):
                continue
            filters = {'name': ['in', sorted(shifts) or ['']]} if doctype == 'Shift Type' else {'company': company}
            fields = list(dict.fromkeys(['name', field] + (['holiday_list', 'default_shift', 'date_of_joining', 'relieving_date', 'status'] if doctype == 'Employee' else [])))
            rows = frappe.get_list(doctype, filters=filters, fields=fields, order_by='name', start=offset, page_length=50)
            if len(rows) == 50:
                result['target_next_cursor'] = str(offset + 50)
            result['assignment_targets'].extend(dict(type=doctype, name=row.name, title=row.get(field) or row.name) for row in rows)
            if doctype == 'Employee':
                visible = rows
        value = getdate()
        assignments = frappe.get_all('Shift Assignment', filters={'company': company, 'employee': ['in', [row.name for row in visible] or ['']],
            'docstatus': 1, 'status': 'Active', 'start_date': ['<=', value]},
            or_filters=[['end_date', '>=', value], ['end_date', 'is', 'not set']], fields=['employee', 'shift_type'], order_by='name', limit_page_length=0)
        shift_lists = {row.name: row.holiday_list for row in frappe.get_all('Shift Type',
            filters={'name': ['in', sorted(shifts) or ['']]}, fields=['name', 'holiday_list'], limit_page_length=0)}
        for employee in visible:
            if (employee.date_of_joining and getdate(employee.date_of_joining) > value
                    or employee.relieving_date and getdate(employee.relieving_date) < value
                    or employee.status != 'Active' and not employee.relieving_date):
                continue
            plans = [row.shift_type for row in assignments if row.employee == employee.name] or [employee.default_shift]
            for plan in sorted(set(plans), key=lambda item: item or ''):
                effective = shift_lists.get(plan) or employee.holiday_list or default
                result['effective_calendars'].append(dict(employee=employee.name, employee_name=employee.employee_name,
                    holiday_list=effective if effective in available else None,
                    source='شیفت' if shift_lists.get(plan) else 'پرسنل' if employee.holiday_list else 'دفتر',
                    state='مشخص' if effective in available else 'تقویم قابل مشاهده تعیین نشده', date=str(value)))
    if selected is None:
        return result
    doc = frappe.get_doc("Holiday List", selected)
    doc.check_permission("read")
    exclusive = _exclusive(company, selected, shifts)
    result.update(from_date=str(doc.from_date or ""), to_date=str(doc.to_date or ""),
                  version=str(doc.modified), shared=not exclusive,
                  can_write=bool(allowed(company, "working.manage") and exclusive and can(company, "Holiday List", "write")
                                 and frappe.has_permission("Holiday List", "write", doc=doc)))
    result["rows"] = sorted([
        {"date": str(row.holiday_date), "description": row.description or "",
         "weekly_off": bool(row.get("weekly_off"))}
        for row in doc.holidays if row.holiday_date and start <= getdate(row.holiday_date) <= end
    ], key=lambda row: row["date"])
    return result


def _assert_no_processed(company, value, employees=None):
    # Do not silently rewrite processed future attendance or leave.
    if employees == []:
        return
    scope = {'company': company, **({'employee': ['in', employees]} if employees is not None else {})}
    if frappe.db.exists("Salary Slip", {**scope, "docstatus": 1,
                                       "start_date": ["<=", value], "end_date": [">=", value]}):
        frappe.throw("این روز در دوره حقوق پردازش‌شده قرار دارد؛ تغییر تقویم مجاز نیست.")
    if frappe.db.exists("Attendance", {**scope, "attendance_date": value, "docstatus": 1}):
        frappe.throw("برای این روز حضور ثبت قطعی دارد؛ اصلاح تقویم نیازمند بررسی جداگانه است.")
    if frappe.db.exists("Leave Application", {**scope, "docstatus": 1, "status": "Approved",
                                             "from_date": ["<=", value], "to_date": [">=", value]}):
        frappe.throw("برای این روز مرخصی قطعی وجود دارد؛ ابتدا آثار تغییر را بررسی کنید.")
    # Hourly leave is posted directly to the native ledger, not Leave Application.
    # A submitted debit is sufficient evidence to block calendar changes, even
    # if its workflow snapshot is incomplete or cannot be decoded.
    if frappe.db.exists("Leave Ledger Entry", {
        **scope, "docstatus": 1, "transaction_type": "ASOUD Workflow Request",
        "leaves": ["<", 0], "from_date": ["<=", value], "to_date": [">=", value],
    }):
        frappe.throw("برای این روز مرخصی ساعتی ثبت قطعی دارد؛ ابتدا آثار تغییر را بررسی کنید.")


def change(company, holiday_list, value, description, expected_version, remove, *, preview=False, revision=None):
    _authorize(company)
    require_action(company, "working.manage")
    require(company, "Holiday List", "write")
    frappe.db.get_value('Company', company, 'name', for_update=True)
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
    impact = _impact(company, holiday_list, value)
    _assert_no_processed(company, value, [row['name'] for row in impact['employees']])
    matches = [row for row in doc.holidays if row.holiday_date and getdate(row.holiday_date) == value]
    if len(matches) > 1:
        frappe.throw("چند تعطیلی برای این روز ثبت شده است؛ ابتدا رکورد بومی را بررسی کنید.")
    prior = matches[0] if matches else None
    if prior and prior.get("weekly_off"):
        frappe.throw("روز تعطیل هفتگی از این مسیر تغییر نمی‌کند؛ تقویم اصلی را بررسی کنید.")
    old = prior.description if prior else None
    if remove and prior is None:
        frappe.throw("تعطیلی موردنظر دیگر وجود ندارد.")
    snapshot = dict(company=company, holiday_list=holiday_list, date=str(value),
                    version=str(doc.modified), before=old, after=None if remove else description,
                    was_holiday=prior is not None, is_holiday=not remove, **impact)
    fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
    if preview:
        visible_employees = frappe.get_list("Employee",
            filters={"company": company, "name": ["in", [row['name'] for row in impact['employees']] or ['']]},
            fields=["name", "employee_name"], order_by="name", limit_page_length=0
        ) if can(company, 'Employee') else []
        visible_shifts = frappe.get_list('Shift Type',
            filters={'name': ['in', [row['name'] for row in impact['shifts']] or ['']]},
            fields=['name'], order_by='name', limit_page_length=0
        ) if can(company, 'Shift Type') else []
        return {**snapshot, "revision": fingerprint, "employees": visible_employees,
                "employee_count": len(impact['employees']), "assignments": [],
                "shifts": visible_shifts,
                "shift_count": len(impact['shifts'])}
    if not isinstance(revision, str) or not revision or revision != fingerprint:
        frappe.throw("اطلاعات اثر تغییر پس از پیش‌نمایش عوض شده است؛ دوباره بررسی کنید.",
                     frappe.TimestampMismatchError)
    if remove:
        if prior is None:
            frappe.throw("تعطیلی موردنظر دیگر وجود ندارد.")
        doc.remove(prior)
    else:
        if prior is not None:
            prior.description = description
        else:
            doc.append("holidays", {"holiday_date": value, "description": description, "weekly_off": 0})
    doc.flags.calendar_service = True
    doc.save()
    record("hr.working_calendar.change", company=company, target_type="Holiday List", target=doc.name,
           details={"date": str(value), "removed": remove, "previous": old,
                    "description": None if remove else description}, strict=True)
    return {"saved": True, "version": str(doc.modified)}


def _impact(company, holiday_list, value):
    """Batch native references; list potential impact without recalculating history."""
    employees = frappe.get_all("Employee", filters={"company": company},
        fields=["name", "employee_name", "holiday_list", "default_shift", "modified", "date_of_joining", "relieving_date", "status"],
        order_by="name", limit_page_length=0)
    assignments = frappe.get_all("Shift Assignment", filters={
        "company": company, "docstatus": 1, "status": "Active", "start_date": ["<=", value]},
        or_filters=[["end_date", ">=", value], ["end_date", "is", "not set"]],
        fields=["name", "employee", "shift_type", "modified"], order_by="name", limit_page_length=0)
    shifts = frappe.get_all("Shift Type", fields=["name", "holiday_list", "modified"],
                            order_by="name", limit_page_length=0)
    shift_lists = {row.name: row.holiday_list for row in shifts}
    by_employee = {}
    for row in assignments:
        by_employee.setdefault(row.employee, []).append(row.shift_type)
    default = frappe.db.get_value("Company", company, "default_holiday_list")
    affected = []
    for employee in employees:
        if (employee.date_of_joining and getdate(employee.date_of_joining) > value
                or employee.relieving_date and getdate(employee.relieving_date) < value
                or employee.status != 'Active' and not employee.relieving_date):
            continue
        plans = by_employee.get(employee.name) or [employee.default_shift]
        if any((shift_lists.get(plan) or employee.holiday_list or default) == holiday_list for plan in plans):
            affected.append(dict(employee))
    return dict(employees=affected,
                shifts=[dict(row) for row in shifts if row.holiday_list == holiday_list],
                assignments=[dict(row) for row in assignments if row.employee in {e["name"] for e in affected}],
                company_default=default)


def guard_native(doc, method=None, *args, **kwargs):
    """Protect bound lists on native writes too; leave unbound native setup alone."""
    if doc.flags.calendar_service or doc.is_new():
        return
    from asoud_erp.services.communication_access import office

    company = office(frappe.session.user)
    bound = frappe.db.sql_list("""
        select name from `tabCompany` where default_holiday_list=%(name)s
        union select company from `tabEmployee` where holiday_list=%(name)s
        union select e.company from `tabEmployee` e inner join `tabShift Type` s
            on s.name=e.default_shift where s.holiday_list=%(name)s
        union select a.company from `tabShift Assignment` a inner join `tabShift Type` s
            on s.name=a.shift_type where a.docstatus=1 and s.holiday_list=%(name)s
        """, {'name': doc.name})
    if not bound:
        return
    if company not in bound:
        frappe.throw("تقویم متعلق به دفتر فعال نیست.", frappe.PermissionError)
    _authorize(company)
    require_action(company, "working.manage")
    require(company, "Holiday List", "write")
    if len(bound) != 1 or not _exclusive(company, doc.name, _shift_names(company)):
        frappe.throw("تغییر تقویم مشترک از این دفتر مجاز نیست.", frappe.PermissionError)
    if method in ("on_trash", "before_rename"):
        frappe.throw("ابتدا انتساب‌های تقویم کاری را تعیین تکلیف کنید.")
    previous = doc.get_doc_before_save()
    if not previous:
        previous = frappe.get_doc("Holiday List", doc.name)
    if (str(previous.from_date), str(previous.to_date)) != (str(doc.from_date), str(doc.to_date)):
        frappe.throw("دوره تقویم تخصیص‌یافته قابل تغییر نیست؛ تقویم جدید ایجاد کنید.")
    def dates(value):
        return {str(row.holiday_date): (row.description, bool(row.get("weekly_off"))) for row in value.holidays}
    before, after = dates(previous), dates(doc)
    changes = []
    for value in sorted(before.keys() | after.keys()):
        if before.get(value) == after.get(value):
            continue
        if getdate(value) <= getdate():
            frappe.throw("تغییر روز جاری و روزهای گذشته مجاز نیست.")
        impact = _impact(company, doc.name, getdate(value))
        _assert_no_processed(company, getdate(value), [row['name'] for row in impact['employees']])
        changes.append(dict(date=value, before=before.get(value), after=after.get(value)))
    if changes:
        record("hr.working_calendar.native_change", company=company,
               target_type="Holiday List", target=doc.name, details={'changes': changes}, strict=True)


def manage(company, data):
    """Preview/create/assign native lists; never rewrite processed or past days."""
    from asoud_erp.services.action_permissions import atomic
    _authorize(company)
    require_action(company, 'working.manage')
    require(company, 'Holiday List', 'write')
    frappe.db.get_value('Company', company, 'name', for_update=True)
    kind, target = data.get('target_type'), data.get('target')
    if kind not in ('Company', 'Employee', 'Shift Type', 'Department'):
        frappe.throw('نوع انتساب تقویم معتبر نیست.')
    if kind == 'Company' and target != company:
        frappe.throw('دفتر مقصد معتبر نیست.', frappe.PermissionError)
    if kind == 'Shift Type':
        if target not in _shift_names(company) or frappe.db.exists('Employee', {'company': ['!=', company], 'default_shift': target}) or frappe.db.exists('Shift Assignment', {'company': ['!=', company], 'shift_type': target, 'docstatus': 1}):
            frappe.throw('شیفت اختصاصی دفتر جاری نیست.', frappe.PermissionError)
    target_type = 'Employee' if kind == 'Department' else kind
    require(company, target_type, 'write')
    if kind == 'Department':
        if not frappe.db.exists('Department', {'name': target, 'company': company}):
            frappe.throw('واحد سازمانی معتبر نیست.', frappe.PermissionError)
        names = frappe.get_list('Employee', filters={'company': company, 'department': target}, pluck='name', limit_page_length=501)
    else:
        names = [target] if isinstance(target, str) and target else []
    if not names or len(names) > 500:
        frappe.throw('انتساب باید شامل یک تا ۵۰۰ رکورد مجاز باشد.')
    targets = []
    for name in sorted(names):
        doc = frappe.get_doc(target_type, name)
        doc.check_permission('write')
        if target_type == 'Employee' and doc.company != company:
            frappe.throw('پرسنل در دفتر جاری نیست.', frappe.PermissionError)
        if data.get('preview') is not True:
            doc = frappe.get_doc(target_type, name, for_update=True)
        targets.append(doc)
    create = data.get('create') is True
    if create:
        require(company, 'Holiday List', 'create')
        name = data.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 140 or frappe.db.exists('Holiday List', name):
            frappe.throw('نام تقویم جدید معتبر و غیرتکراری نیست.')
        from asoud_erp.services.calendar_payload import day
        first, last = day(data.get('from_date')), day(data.get('to_date'))
        if not data.get('from_date') or not data.get('to_date') or last < first or (last - first).days > 1098:
            frappe.throw('دوره تقویم باید معتبر و حداکثر سه سال باشد.')
        weekdays = data.get('weekdays', [])
        if not isinstance(weekdays, list) or any(type(value) is not int or value not in range(7) for value in weekdays):
            frappe.throw('الگوی تعطیلات هفتگی معتبر نیست.')
        dates = {first + timedelta(days=offset): dict(description='تعطیل هفتگی', weekly_off=1)
                 for offset in range((last - first).days + 1) if (first + timedelta(days=offset)).weekday() in weekdays}
        custom = data.get('days', [])
        if not isinstance(custom, list) or len(custom) > 1099:
            frappe.throw('فهرست روزهای اختصاصی معتبر نیست.')
        seen = set()
        for row in custom:
            if not isinstance(row, dict) or not row.get('date'):
                frappe.throw('تاریخ روز اختصاصی لازم است.')
            value = day(row['date'])
            if 'working' in row and type(row['working']) is not bool:
                frappe.throw('وضعیت روز کاری اختصاصی معتبر نیست.')
            if value in seen or not first <= value <= last:
                frappe.throw('روز اختصاصی تکراری یا خارج از دوره است.')
            seen.add(value)
            if row.get('working') is True:
                dates.pop(value, None)
            else:
                label = str(row.get('description') or '').strip()
                if not label or len(label) > 140:
                    frappe.throw('عنوان تعطیلی اختصاصی معتبر نیست.')
                dates[value] = dict(description=label, weekly_off=0)
        calendar = frappe.get_doc(dict(doctype='Holiday List', holiday_list_name=name, from_date=first, to_date=last,
            holidays=[dict(holiday_date=value, **row) for value, row in sorted(dates.items())]))
        calendar.check_permission('create')
    else:
        name = data.get('holiday_list')
        if not name or not frappe.db.exists('Holiday List', name):
            frappe.throw('تقویم انتخاب‌شده موجود نیست.')
        calendar = frappe.get_doc('Holiday List', name)
        calendar.check_permission('read')
        if not _exclusive(company, name, _shift_names(company)):
            frappe.throw('انتساب تقویم مشترک بدون تعیین تکلیف سایر دفاتر مجاز نیست.')
        first, last = getdate(calendar.from_date), getdate(calendar.to_date)
    employees = frappe.get_all('Employee', filters={'company': company}, fields=['name', 'holiday_list', 'default_shift',
        'date_of_joining', 'relieving_date', 'modified', 'status'], order_by='name', limit_page_length=0)
    assignments = frappe.get_all('Shift Assignment', filters={'company': company, 'docstatus': 1, 'status': 'Active'},
        fields=['name', 'employee', 'shift_type', 'start_date', 'end_date', 'modified'], order_by='name', limit_page_length=0)
    shifts = frappe.get_all('Shift Type', filters={'name': ['in', sorted(_shift_names(company)) or ['']]}, fields=['name', 'holiday_list', 'modified'], order_by='name', limit_page_length=0)
    shift_lists = {row.name: row.holiday_list for row in shifts}
    default = frappe.db.get_value('Company', company, 'default_holiday_list')
    referenced = {default} | {row.holiday_list for row in employees} | set(shift_lists.values())
    referenced.discard(None)
    referenced.discard('')
    headers = frappe.get_all('Holiday List', filters={'name': ['in', sorted(referenced) or ['']]},
        fields=['name', 'from_date', 'to_date', 'modified'], order_by='name', limit_page_length=0)
    holidays = frappe.get_all('Holiday', filters={'parent': ['in', sorted(referenced) or ['']], 'parenttype': 'Holiday List'},
        fields=['parent', 'holiday_date'], limit_page_length=0)
    holiday_days = {(row.parent, getdate(row.holiday_date)) for row in holidays}
    proposed_days = {getdate(row.holiday_date) for row in calendar.holidays}
    bounds = [getdate(row.from_date) for row in headers] + [first]
    until = max([getdate(row.to_date) for row in headers] + [last])
    since = min(bounds)
    if (until - since).days > 2196:
        frappe.throw('سوابق بیش از شش سال است؛ انتساب باید در مسیر بررسی تخصصی انجام شود.')
    target_names = set(names)
    def effective(employee, value, proposed):
        plans = [row.shift_type for row in assignments if row.employee == employee.name and getdate(row.start_date) <= value
                 and (not row.end_date or getdate(row.end_date) >= value)] or [employee.default_shift]
        employee_list = name if proposed and target_type == 'Employee' and employee.name in target_names else employee.holiday_list
        company_list = name if proposed and kind == 'Company' else default
        return {((name if proposed and kind == 'Shift Type' and plan == target else shift_lists.get(plan))
                  or employee_list or company_list) for plan in plans}
    changed, affected = {}, set()
    for offset in range((until - since).days + 1):
        value = since + timedelta(days=offset)
        for employee in employees:
            if (employee.date_of_joining and getdate(employee.date_of_joining) > value
                    or employee.relieving_date and getdate(employee.relieving_date) < value
                    or employee.status != 'Active' and not employee.relieving_date):
                continue
            before, after = effective(employee, value, False), effective(employee, value, True)
            if before == after:
                continue
            if name in after and not first <= value <= last and value >= getdate() and any(row.name in before and getdate(row.from_date) <= value <= getdate(row.to_date) for row in headers):
                frappe.throw('دوره تقویم جدید تمام دوره انتساب قبلی را پوشش نمی‌دهد.')
            old = any((item, value) in holiday_days for item in before)
            new = any(value in proposed_days if item == name else (item, value) in holiday_days for item in after)
            if old != new:
                if value <= getdate():
                    frappe.throw('این انتساب روز جاری یا سوابق گذشته را تغییر می‌دهد؛ روزهای گذشته باید عیناً حفظ شوند.')
                changed.setdefault(value, []).append(employee.name)
                affected.add(employee.name)
    for value, people in changed.items():
        _assert_no_processed(company, value, people)
    snapshot = dict(company=company, input={key: value for key, value in data.items() if key not in ('preview', 'revision')},
        targets=[(doc.name, str(doc.modified)) for doc in targets], employees=employees, assignments=assignments,
        shifts=shifts, default=default, calendars=headers, holidays=sorted(holiday_days),
        calendar_version=str(calendar.modified or ''))
    revision = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
    if data.get('preview') is True:
        return dict(revision=revision, employee_count=len(affected), changed_days=len(changed), target_count=len(targets),
                    from_date=str(first), to_date=str(last))
    if not isinstance(data.get('revision'), str) or data['revision'] != revision:
        frappe.throw('پیش‌نمایش انتساب معتبر نیست؛ دوباره بررسی کنید.', frappe.TimestampMismatchError)
    with atomic('working_calendar_assignment'):
        if create:
            calendar.flags.calendar_service = True
            calendar.insert()
        field = 'default_holiday_list' if kind == 'Company' else 'holiday_list'
        for doc in targets:
            doc.set(field, calendar.name)
            doc.flags.calendar_assignment_service = True
            doc.save()
        record('hr.working_calendar.assignment', company=company, target_type='Holiday List', target=calendar.name,
            details=dict(target_type=kind, targets=names, employee_count=len(affected), changed_days=len(changed)), strict=True)
    return dict(saved=True, holiday_list=calendar.name)


def guard_assignment(doc, method=None):
    lock_schedule(doc)
    if doc.flags.calendar_assignment_service:
        return
    field = 'default_holiday_list' if doc.doctype == 'Company' else 'holiday_list'
    previous = doc.get_doc_before_save()
    if (previous.get(field) if previous else None) == doc.get(field):
        return
    company = doc.name if doc.doctype == 'Company' else doc.get('company')
    if (doc.doctype == 'Employee' and doc.is_new() and company
            and doc.get(field) == frappe.db.get_value('Company', company, 'default_holiday_list')):
        return
    if doc.doctype == 'Shift Type':
        companies = set(frappe.get_all('Employee', filters={'default_shift': doc.name}, pluck='company'))
        companies.update(frappe.get_all('Shift Assignment', filters={'shift_type': doc.name, 'docstatus': 1}, pluck='company'))
    else:
        companies = {company} if company else set()
    if any(frappe.db.exists('ASOUD Company Setup', {'name': value, 'office_saved': 1}) for value in companies):
        frappe.throw('تغییر انتساب تقویم نیازمند پیش‌نمایش معتبر در مدیریت تقویم کاری آسود است.')


def _all_bound_lists():
    return set(frappe.db.sql_list("""select default_holiday_list from tabCompany where coalesce(default_holiday_list,'')!=''
        union select holiday_list from tabEmployee where coalesce(holiday_list,'')!=''
        union select holiday_list from `tabShift Type` where coalesce(holiday_list,'')!=''"""))


def holiday_permission(doc, user=None, permission_type=None, ptype=None, **kwargs):
    if doc.is_new() or doc.name not in _all_bound_lists():
        return None
    from asoud_erp.services.communication_access import office
    user = user or frappe.session.user
    company = office(user)
    action = ptype or permission_type or 'read'
    names, _, shifts = _bound_lists(company) if company else (set(), None, set())
    if doc.name not in names or not allowed(company, 'working.read', user):
        frappe.throw('تقویم کاری در دفتر فعال قابل دسترسی نیست.', frappe.PermissionError)
    if action not in ('read', 'select') and (not allowed(company, 'working.manage', user) or not _exclusive(company, doc.name, shifts)):
        frappe.throw('تقویم مشترک یا فاقد مجوز مدیریت است.', frappe.PermissionError)
    return None


def holiday_query(user=None):
    from asoud_erp.services.communication_access import office
    user = user or frappe.session.user
    company = office(user)
    names = _bound_lists(company)[0] if company and allowed(company, 'working.read', user) else set()
    known = ','.join(frappe.db.escape(value) for value in sorted(_all_bound_lists())) or 'NULL'
    permitted = ','.join(frappe.db.escape(value) for value in sorted(names)) or 'NULL'
    return f'(`tabHoliday List`.name NOT IN ({known}) OR `tabHoliday List`.name IN ({permitted}))'


def lock_schedule(doc, method=None):
    """Serialize effective-schedule inputs with preview/final calendar writes."""
    previous = doc.get_doc_before_save()
    fields = ('holiday_list', 'default_holiday_list', 'default_shift', 'date_of_joining', 'relieving_date',
              'status', 'shift_type', 'start_date', 'end_date', 'docstatus')
    if previous and all(previous.get(field) == doc.get(field) for field in fields):
        return
    company = doc.name if doc.doctype == 'Company' else doc.get('company')
    if company and frappe.db.exists('Company', company):
        from asoud_erp.services.request_access import require_company
        require_company(company)
        frappe.db.get_value('Company', company, 'name', for_update=True)
