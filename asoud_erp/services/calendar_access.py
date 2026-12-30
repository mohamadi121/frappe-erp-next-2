"""Denial-only protection for private calendar bindings and their native Events."""

import frappe

from asoud_erp.services.request_access import company_access, require_company

SCOPE = 'ASOUD Calendar Scope'
HOLIDAY = 'ASOUD Calendar Holiday'
DENIED = 'این رکورد تقویم در محدوده دسترسی شما نیست.'


def require_office(company):
    from asoud_erp.services.secretariat_routing import office_matches

    require_company(company)
    if not office_matches(company, frappe.session.user):
        frappe.throw('دفتر فعال تغییر کرده است؛ تقویم دفتر جاری را باز کنید.', frappe.PermissionError)


def allowed(company, action, user=None):
    from asoud_erp.services.office_permission_scope import has_action_permission

    return bool(not getattr(frappe.local, 'asoud_personnel_representation', None)
                and has_action_permission(user or frappe.session.user, company, 'calendar.' + action))


def require_action(company, action):
    require_office(company)
    if not allowed(company, action):
        frappe.throw('مجوز این اقدام تقویم در دفتر جاری تخصیص نیافته است.', frappe.PermissionError)


def technical_permission(doc, user=None, **kwargs):
    if (user or frappe.session.user) != 'Administrator':
        frappe.throw(DENIED, frappe.PermissionError)
    return None


def technical_query(user=None):
    return '' if (user or frappe.session.user) == 'Administrator' else '1=0'


def event_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    scopes = frappe.get_all(SCOPE, filters={'event': doc.name}, fields=['user', 'company', 'active'])
    if not scopes:
        if doc.get('reference_doctype') == 'Company' and doc.get('reference_docname'):
            company = doc.reference_docname
            from asoud_erp.services.secretariat_routing import office_matches
            if (not office_matches(company, user) or not allowed(company, 'meeting.read', user)
                    or not meeting_member(doc, user)):
                frappe.throw(DENIED, frappe.PermissionError)
        return None  # Native document permission still applies.
    action = ptype or permission_type or 'read'
    if (action not in ('read', 'select') or doc.owner != user or doc.event_type != 'Private'
            or not any(row.active and row.user == user and company_access(row.company, user) and allowed(row.company, 'personal.read', user) for row in scopes)):
        frappe.throw(DENIED, frappe.PermissionError)
    return None  # Never manufacture a native permission grant.


def event_query(user=None):
    user = user or frappe.session.user
    companies = [row for row in frappe.get_all('Company', pluck='name') if company_access(row, user) and allowed(row, 'personal.read', user)]
    offices = ','.join(frappe.db.escape(row) for row in companies) or 'NULL'
    actor = frappe.db.escape(user)
    from asoud_erp.services.communication_access import office
    company = office(user)
    meeting_office = frappe.db.escape(company) if company and allowed(company, 'meeting.read', user) else 'NULL'
    meeting_filter = (f"(COALESCE(`tabEvent`.reference_doctype,'')!='Company' OR ("
        f"`tabEvent`.reference_docname={meeting_office} AND (`tabEvent`.owner={actor} OR EXISTS ("
        f"SELECT 1 FROM `tabEvent Participants` p WHERE p.parent=`tabEvent`.name AND (p.email={actor} OR (p.reference_doctype='User' "
        f"AND p.reference_docname={actor})))))) AND ")
    return meeting_filter + (f"(NOT EXISTS (SELECT 1 FROM `tab{SCOPE}` s WHERE s.event=`tabEvent`.name) OR "
            f"(`tabEvent`.owner={actor} AND `tabEvent`.event_type='Private' AND EXISTS "
            f"(SELECT 1 FROM `tab{SCOPE}` s WHERE s.event=`tabEvent`.name AND s.user={actor} "
            f"AND s.active=1 AND s.company IN ({offices}))))")


def guard_event(doc, method=None, *args, **kwargs):
    if doc.flags.calendar_service:
        return
    previous = doc.get_doc_before_save()
    if previous and previous.get('reference_doctype') == 'Company' and (previous.reference_doctype != doc.reference_doctype or previous.reference_docname != doc.reference_docname):
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.get('reference_doctype') == 'Company' and doc.get('reference_docname'):
        company = doc.reference_docname
        action = 'create' if doc.is_new() else 'cancel' if doc.status == 'Cancelled' or method in ('on_trash', 'before_rename') else 'edit'
        require_action(company, 'meeting.' + action)
        if not doc.is_new() and doc.owner != frappe.session.user:
            frappe.throw(DENIED, frappe.PermissionError)
        previous = doc.get_doc_before_save()
        if previous and (previous.reference_doctype != doc.reference_doctype or previous.reference_docname != company):
            frappe.throw(DENIED, frappe.PermissionError)
        doc.send_reminder = 0  # Managed meetings use the ACL-checked existing app dispatcher.
        if doc.event_type != 'Private':
            frappe.throw('جلسه دفتر باید خصوصی باشد.', frappe.PermissionError)
        participants = {row.email or (row.reference_docname if row.reference_doctype == 'User' else None) for row in doc.event_participants}
        previous_participants = {row.email or (row.reference_docname if row.reference_doctype == 'User' else None) for row in previous.event_participants} if previous else set()
        if participants != previous_participants:
            require_action(company, 'meeting.participants')
            if None in participants or '' in participants:
                frappe.throw('دعوت‌شده باید حساب کاربری معتبر در دفتر داشته باشد.')
            validate_meeting_people(company, participants)
        if doc.status == 'Open' and method not in ('on_trash', 'before_rename'):
            validate_meeting_schedule(doc)
    if (not doc.flags.calendar_service and doc.name
            and frappe.db.exists(SCOPE, {'event': doc.name})):
        frappe.throw('این رویداد شخصی را از تقویم آسود تغییر دهید.', frappe.PermissionError)


def guard_share(doc, method=None):
    if doc.share_doctype == 'File':
        file = frappe.get_doc('File', doc.share_name)
        if file.attached_to_doctype == 'Event' and file.attached_to_name:
            event = frappe.get_doc('Event', file.attached_to_name)
            if event.reference_doctype == 'Company' or frappe.db.exists(SCOPE, {'event': event.name}):
                frappe.throw('اشتراک مستقل پیوست خصوصی تقویم مجاز نیست.', frappe.PermissionError)
    if doc.share_doctype == 'Holiday List':
        from asoud_erp.services.working_calendar import _all_bound_lists
        if doc.share_name in _all_bound_lists():
            frappe.throw('دسترسی تقویم کاری باید از مجوز دفتر تخصیص یابد.', frappe.PermissionError)
    if getattr(frappe.flags, 'asoud_calendar_share', None) == (doc.share_name, doc.user) and doc.share_doctype == 'Event' and doc.read and not any(doc.get(key) for key in ('write', 'share', 'submit', 'everyone')):
        return
    if (doc.share_doctype in (SCOPE, HOLIDAY)
            or (doc.share_doctype == 'Event' and (frappe.db.exists(SCOPE, {'event': doc.share_name})
                or frappe.db.get_value('Event', doc.share_name, 'reference_doctype') == 'Company'))):
        frappe.throw('اشتراک‌گذاری رکورد خصوصی تقویم مجاز نیست.', frappe.PermissionError)


def notification_creation_target(row, user):
    """Background delivery authority; viewing still requires the selected office."""
    if (row.document_type != 'Event' or row.for_user != user or user == 'Guest'
            or not frappe.db.get_value('User', user, 'enabled')):
        return None
    scopes = frappe.get_all(SCOPE, filters={'event': row.document_name, 'user': user, 'active': 1},
                            fields=['company'])
    if not frappe.db.exists('Event', row.document_name):
        return None
    event = frappe.get_doc('Event', row.document_name)
    if event.reference_doctype == 'Company' and event.reference_docname and not scopes:
        company = event.reference_docname
        from asoud_erp.services.office_permission_scope import has_grant
        if (company_access(company, user) and allowed(company, 'meeting.read', user) and meeting_member(event, user)
                and has_grant(user, company, 'Event', 'read')):
            return dict(doctype='Event', name=event.name, company=company, full=True)
        return None
    if not scopes:
        return None
    if (event.owner != user or event.event_type != 'Private' or event.status != 'Open'
            or not frappe.has_permission('Event', 'read', event, user=user)):
        return None
    for scope in scopes:
        if company_access(scope.company, user):
            return dict(doctype='Event', name=event.name, company=scope.company, full=True)
    return None


def meeting_member(doc, user):
    return doc.owner == user or any(row.email == user or row.reference_doctype == 'User' and row.reference_docname == user
                                   for row in doc.event_participants)


def validate_meeting_people(company, users):
    if len(users) > 100:
        frappe.throw('حداکثر ۱۰۰ دعوت‌شده مجاز است.')
    enabled = set(frappe.get_all('User', filters={'name': ['in', sorted(users) or ['']], 'enabled': 1}, pluck='name'))
    employees = frappe.get_all('Employee', filters={'company': company, 'user_id': ['in', sorted(users) or ['']],
        'status': 'Active'}, fields=['name', 'user_id', 'date_of_joining', 'relieving_date'], limit_page_length=0)
    from frappe.utils import getdate

    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.system_admin import is_system_admin
    ended = ended_employees(company, [row.name for row in employees])
    eligible = {row.user_id for row in employees if row.name not in ended
        and (not row.date_of_joining or getdate(row.date_of_joining) <= getdate())
        and (not row.relieving_date or getdate(row.relieving_date) >= getdate())}
    for user in users:
        if (user not in enabled or not company_access(company, user)
                or not allowed(company, 'meeting.read', user)
                or user not in eligible and not is_system_admin(user)):
            frappe.throw('یکی از دعوت‌شدگان فعال یا مجاز این دفتر نیست.', frappe.PermissionError)


def guard_event_file(doc, method=None):
    previous = doc.get_doc_before_save()
    for file in (previous, doc):
        if not file or file.attached_to_doctype != 'Event' or not file.attached_to_name:
            continue
        event = frappe.get_doc('Event', file.attached_to_name)
        if event.get('reference_doctype') != 'Company' and not frappe.db.exists(SCOPE, {'event': event.name}):
            continue
        event.check_permission('read')
        if event.reference_doctype == 'Company':
            require_action(event.reference_docname, 'meeting.edit')
            event.check_permission('write')
        if not doc.is_private or event.owner != frappe.session.user:
            frappe.throw(DENIED, frappe.PermissionError)
        if previous and any(previous.get(key) != doc.get(key) for key in ('attached_to_doctype', 'attached_to_name', 'is_private', 'file_url')):
            frappe.throw(DENIED, frappe.PermissionError)


def file_permission(doc, user=None, permission_type=None):
    if doc.attached_to_doctype != 'Event' or not doc.attached_to_name:
        return None
    if not frappe.db.exists('Event', doc.attached_to_name):
        return False
    event = frappe.get_doc('Event', doc.attached_to_name)
    if event.reference_doctype != 'Company' and not frappe.db.exists(SCOPE, {'event': event.name}):
        return None
    if not doc.is_private:
        return False
    try:
        event_permission(event, user=user, permission_type='read')
        if not frappe.has_permission('Event', 'read', event, user=user):
            return False
    except frappe.PermissionError:
        return False
    return None


@frappe.whitelist()
def get_events(start, end, user=None, for_reminder=False, filters=None):
    from frappe.desk.doctype.event.event import get_events as native
    if user and user != frappe.session.user:
        frappe.throw(DENIED, frappe.PermissionError)
    result = native(start, end, user=frappe.session.user, for_reminder=for_reminder, filters=filters)
    visible = []
    for row in result:
        try:
            event_permission(frappe.get_cached_doc('Event', row.name), user=user or frappe.session.user)
        except frappe.PermissionError:
            continue
        visible.append(row)
    return visible


@frappe.whitelist(methods=['POST'])
def update_attending_status(event_name, attendee, status):
    from frappe.desk.doctype.event.event import update_attending_status as native
    doc = frappe.get_doc('Event', event_name)
    if doc.reference_doctype != 'Company' and not frappe.db.exists(SCOPE, {'event': event_name}):
        return native(event_name, attendee, status)
    if attendee != frappe.session.user or doc.reference_doctype != 'Company':
        frappe.throw(DENIED, frappe.PermissionError)
    from secrets import token_hex

    from asoud_erp.api.v1.calendar import save_meeting
    return save_meeting(doc.reference_docname, dict(id=doc.name, version=str(doc.modified),
        action='rsvp', response=status, mutation_id=token_hex(12)))


def _meeting_intervals(row, first, last):
    """Use v15 native date helpers and Event recurrence semantics, bounded by the query interval."""
    from datetime import datetime, timedelta

    from frappe.utils import add_months, add_years, get_datetime, getdate, month_diff
    start, end = get_datetime(row.starts_on), get_datetime(row.ends_on or row.starts_on)
    if not row.repeat_this_event:
        return [(start, end)] if start.date() <= last and end.date() >= first else []
    requested_first = first
    first = first - timedelta(days=max(0, (end.date() - start.date()).days))
    until = min(last, getdate(row.repeat_till)) if row.repeat_till else last
    repeat = row.repeat_on
    candidate = first
    if repeat == 'Monthly':
        candidate = getdate(add_months(start.date(), month_diff(first, start.date()) - 1))
    elif repeat == 'Yearly':
        candidate = getdate(add_years(start.date(), month_diff(first, start.date()) // 12))
    result = []
    week = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
    while candidate <= until:
        final = candidate + timedelta(days=(end.date() - start.date()).days)
        if candidate >= max(first, start.date()) and final >= requested_first and (not row.repeat_till or candidate <= getdate(row.repeat_till)) and (repeat != 'Weekly' or row.get(week[candidate.weekday()])):
            result.append((datetime.combine(candidate, start.time()), datetime.combine(final, end.time())))
        candidate = getdate(add_months(candidate, 1)) if repeat == 'Monthly' else getdate(add_years(candidate, 1)) if repeat == 'Yearly' else candidate + timedelta(days=1)
    return result


def validate_meeting_schedule(doc):
    from datetime import timedelta

    from frappe.utils import get_datetime, getdate
    first = get_datetime(doc.starts_on).date()
    last = getdate(doc.repeat_till) if doc.repeat_this_event and doc.repeat_till else get_datetime(doc.ends_on or doc.starts_on).date()
    if doc.repeat_this_event and (not doc.repeat_till or last < first or (last - first).days > 366):
        frappe.throw('تکرار جلسه باید پایان مشخص و حداکثر یک‌ساله داشته باشد.')
    users = sorted({doc.owner or frappe.session.user} | {row.email or row.reference_docname for row in doc.event_participants if row.email or row.reference_doctype == 'User'})
    # All meeting writers lock the office, then accounts in a stable order.
    frappe.db.get_value('Company', doc.reference_docname, 'name', for_update=True)
    for user in users:
        frappe.db.get_value('User', user, 'name', for_update=True)
    rows = frappe.db.sql("""select e.name, e.starts_on, e.ends_on, e.repeat_this_event, e.repeat_on, e.repeat_till,
        e.monday, e.tuesday, e.wednesday, e.thursday, e.friday, e.saturday, e.sunday from `tabEvent` e
        where e.status='Open' and e.name!=%(name)s and e.starts_on<%(end)s
        and (coalesce(e.ends_on,e.starts_on)>=%(start)s or (e.repeat_this_event=1 and (e.repeat_till is null or e.repeat_till>=%(start)s)))
        and (e.owner in %(users)s or exists (select 1 from `tabEvent Participants` p where p.parent=e.name and p.email in %(users)s))
        order by e.name limit 2001""", dict(name=doc.name or '', start=first, end=last + timedelta(days=1), users=tuple(users)), as_dict=True)
    if len(rows) > 2000:
        frappe.throw('برنامه‌های هم‌پوشان بیش از حد است؛ بازه کوتاه‌تری انتخاب کنید.')
    proposed = _meeting_intervals(doc, first, last)
    for row in rows:
        for start, end in _meeting_intervals(row, first - timedelta(days=366), last):
            if any(start < proposed_end and end > proposed_start for proposed_start, proposed_end in proposed):
                frappe.throw('بازه جلسه با برنامه یکی از شرکت‌کنندگان تداخل دارد؛ بازه دیگری انتخاب کنید.')


def file_query(user=None):
    return ("(COALESCE(`tabFile`.attached_to_doctype,'')!='Event' OR EXISTS (SELECT 1 FROM tabEvent "
            "WHERE `tabEvent`.name=`tabFile`.attached_to_name AND (" + event_query(user) + ")))" )
