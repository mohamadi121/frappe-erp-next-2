"""One permission-filtered source for letter lists, counts and reports."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_system_timezone

from asoud_erp.services import secretariat_letter_access as access
from asoud_erp.services import secretariat_letters as letters
from asoud_erp.services.secretariat_numbering import _period


def view_conditions(content):
    table = access.TABLE
    replies = access.query(content=content, table='reply')
    # A reply closes the follow-up only after actual dispatch, not at draft/registration.
    awaiting = (f"{table}.letter_direction='Incoming' AND {table}.letter_state='Registered' "
                f"AND {table}.due_date IS NOT NULL AND COALESCE({table}.void_reason,'')='' AND NOT EXISTS "
                f"(SELECT 1 FROM {table} reply WHERE reply.reply_to={table}.name "
                f"AND reply.company={table}.company AND reply.letter_direction='Outgoing' "
                "AND reply.letter_state IN ('Registered','Archived') AND COALESCE(reply.void_reason,'')='' "
                f"AND reply.delivery_status IN ('Sent','Received') AND {replies})")
    return {
        'pending_registration': f"(({table}.letter_direction='Incoming' AND {table}.letter_state='Draft') "
                                f"OR ({table}.letter_direction='Outgoing' AND {table}.letter_state='Approved'))",
        'pending_referral': f"(({table}.letter_direction='Outgoing' AND {table}.letter_state='Draft' "
                            f"AND (COALESCE({table}.workflow_instance,'')='' OR EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` prev "
                            f"WHERE prev.name={table}.workflow_instance AND prev.status IN ('Failed','Rejected','Cancelled')))) "
                            f"OR ({table}.letter_direction='Incoming' AND {table}.letter_state='Registered' "
                            f"AND (COALESCE({table}.workflow_instance,'')='' OR EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` i "
                            f"WHERE i.name={table}.workflow_instance AND i.status IN ('Failed','Rejected','Cancelled')))))",
        'pending_send': f"{table}.letter_direction='Outgoing' AND {table}.letter_state='Registered' AND {table}.delivery_status IN ('Pending','Failed')",
        'pending_receive': f"{table}.letter_state='Registered' AND (({table}.letter_direction='Incoming' AND {table}.delivery_status='Pending') OR ({table}.letter_direction='Outgoing' AND {table}.delivery_status='Sent'))",
        'delivery_followup': f"{table}.letter_direction='Outgoing' AND {table}.letter_state='Registered' AND {table}.delivery_status IN ('Pending','Failed','Sent')",
        'pending_action': f"EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` i WHERE i.name={table}.workflow_instance AND i.status='Running')",
        'delivery': f"{table}.letter_state IN ('Registered','Archived') AND {table}.delivery_status IN ('Sent','Received','Failed')",
        'awaiting_response': awaiting,
        'overdue_response': f"({awaiting}) AND {table}.due_date < %(today)s",
    }


def filters(company, values, *, content=True):
    access.require(company, 'registration.read')
    if content:
        access.require(company, 'correspondence.read')
    if not isinstance(values, dict):
        frappe.throw('فیلتر نامه‌ها معتبر نیست.')
    where, params = [access.query(content=content), f"COALESCE({access.TABLE}.status,'')!='Cancelled'"], {}
    table = access.TABLE
    views = view_conditions(content)
    view = values.get('view')
    if view:
        if view not in views:
            frappe.throw('نمای مکاتبات معتبر نیست.')
        if view == 'overdue_response':
            params['today'] = office_day(company)
            if params['today'] is None:
                frappe.throw('منطقه زمانی دفتر برای مهلت پاسخ مشخص نیست.')
        where.append('(' + views[view] + ')')
    for key, field, choices in (
        ('direction', 'letter_direction', access.DIRECTIONS),
        ('state', 'letter_state', letters.STATES),
    ):
        value = values.get(key)
        if value in (None, '', 'all'):
            continue
        if value not in choices:
            frappe.throw('فیلتر نوع یا وضعیت نامه معتبر نیست.')
        if key == 'state' and value == 'Voided':
            where.append(f"({access.TABLE}.letter_state='Voided' OR COALESCE({access.TABLE}.void_reason,'')!='')")
        else:
            where.append(f'{access.TABLE}.{field}=%({key})s')
            params[key] = value
    for key, field in (('secretariat', 'secretariat'), ('register', 'letter_register')):
        value = values.get(key)
        if value:
            if not isinstance(value, str):
                frappe.throw('فیلتر دبیرخانه یا دفتر ثبت معتبر نیست.')
            where.append(f'{access.TABLE}.{field}=%({key})s')
            params[key] = value
    search = values.get('search', '')
    if not isinstance(search, str) or len(search) > 120:
        frappe.throw('عبارت جست‌وجو معتبر نیست.')
    if search and not content:
        where.append(f"LOCATE(%(search)s, COALESCE({table}.official_number, '')) > 0")
        params['search'] = search
    elif search:
        columns = ('subject', 'official_number', 'reference_number', 'party_name')
        where.append('(' + ' OR '.join(f"LOCATE(%(search)s,COALESCE({access.TABLE}.{field},''))>0" for field in columns)
            + f" OR EXISTS (SELECT 1 FROM `tabUser` u WHERE u.name={access.TABLE}.sender AND LOCATE(%(search)s,u.full_name)>0)"
            + f" OR EXISTS (SELECT 1 FROM `tabASOUD Communication Recipient` r JOIN `tabUser` u ON u.name=r.user "
              f"WHERE r.parent={access.TABLE}.name AND r.parenttype=%(doctype)s AND LOCATE(%(search)s,u.full_name)>0))")
        params.update(search=search, doctype=letters.DT)
    date_from = letters._date(values.get('date_from'), 'تاریخ جست‌وجو')
    date_to = letters._date(values.get('date_to'), 'تاریخ جست‌وجو')
    if date_from and date_to and date_from > date_to:
        frappe.throw('بازه تاریخ جست‌وجو معتبر نیست.')
    if date_from or date_to:
        _, zone, _ = _period(company)
        if not zone:
            frappe.throw('منطقه زمانی دفتر برای فیلتر تاریخ مشخص نیست.')
        site_zone = ZoneInfo(get_system_timezone())
        for key, day, operator in (('date_from', date_from, '>='), ('date_to', date_to, '<')):
            if day:
                if key == 'date_to':
                    day += timedelta(days=1)
                params[key] = datetime.combine(day, time(), ZoneInfo(zone)).astimezone(site_zone).replace(tzinfo=None)
                where.append(f'COALESCE({table}.registered_on,{table}.received_on,{table}.creation){operator}%({key})s')
    return ' AND '.join(where), params


def listing(company, values, start=0, report=False):
    if not isinstance(start, int) or not 0 <= start <= 1000000:
        frappe.throw('شماره صفحه معتبر نیست.')
    if report:
        access.require(company, 'correspondence.report')
    content = report or access.allowed(company, 'correspondence.read')
    where, params = filters(company, values, content=content)
    params.update(start=start, size=letters.PAGE)
    table = access.TABLE
    total = frappe.db.sql(f'SELECT COUNT(*) FROM {table} WHERE {where}', params)[0][0]
    # Keep restricted data out of the result at the query boundary, including the search path.
    columns = (f'{table}.name AS id,{table}.subject,{table}.reference_number,{table}.due_date,'
               f'{table}.confidential,u.full_name AS sender,' if content else '')
    sender_join = f' LEFT JOIN `tabUser` u ON u.name={table}.sender' if content else ''
    rows = frappe.db.sql(
        f'SELECT {columns}{table}.official_number,{table}.letter_direction AS direction,'
        f"{table}.letter_state AS state,(COALESCE({table}.void_reason,'')!='' OR {table}.letter_state='Voided') AS voided,{table}.registered_on,{table}.delivery_status,"
        's.title AS secretariat_title,r.register_name AS register_title '
        f'FROM {table} LEFT JOIN `tabASOUD Secretariat` s ON s.name={table}.secretariat AND s.company={table}.company '
        f'LEFT JOIN `tabASOUD Secretariat Register` r ON r.name={table}.letter_register AND r.secretariat=s.name '
        f'{sender_join} WHERE {where} '
        f'ORDER BY {table}.modified DESC,{table}.name DESC LIMIT %(size)s OFFSET %(start)s', params, as_dict=True)
    rights = access.capabilities(company, values.get('secretariat'))
    for direction in access.DIRECTIONS:
        rights[direction] = rights.get('registration.' + direction.lower(), False) and access.registration_allowed(company, direction, 'create')
    result = dict(company=company, items=rows, total=total, next_start=start + letters.PAGE if start + letters.PAGE < total else None,
                  capabilities=rights)
    if report:
        result['summary'] = summary(company, where, params, content=content)
    return result


def office_day(company):
    _, zone, _ = _period(company)
    return datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).date() if zone else None


def summary(company, where, params, *, content):
    views = view_conditions(content)
    params = {**params, 'today': office_day(company)}
    table = access.TABLE
    counts = [f"COALESCE(SUM({condition}),0) AS {key}" for key, condition in views.items()]
    counts += [
        f"COUNT(*) AS total",
        f"COALESCE(SUM({table}.letter_direction='Incoming'),0) AS incoming",
        f"COALESCE(SUM({table}.letter_direction='Outgoing'),0) AS outgoing",
        f"COALESCE(SUM({table}.letter_state='Archived'),0) AS archived",
        f"COALESCE(SUM({table}.letter_state='Voided' OR COALESCE({table}.void_reason,'')!=''),0) AS voided",
        f"COALESCE(SUM({table}.letter_direction='Outgoing' AND {table}.delivery_status='Failed' AND {table}.letter_state='Registered'),0) AS failed_delivery",
    ]
    row = frappe.db.sql(f"SELECT {','.join(counts)} FROM {table} WHERE {where}", params, as_dict=True)[0]
    result = {key: int(value) for key, value in row.items()}
    if params['today'] is None:
        result['overdue_response'] = None
    return result


def metrics(company, secretariat=None):
    content = access.allowed(company, 'correspondence.read')
    where, params = filters(company, {'secretariat': secretariat}, content=content)
    counts = summary(company, where, params, content=content)
    _, zone, _ = _period(company)
    counts['received_today'] = None
    if zone:
        today = office_day(company)
        site_zone = ZoneInfo(get_system_timezone())
        params.update(day_start=datetime.combine(today, time(), ZoneInfo(zone)).astimezone(site_zone).replace(tzinfo=None),
            day_end=datetime.combine(today + timedelta(days=1), time(), ZoneInfo(zone)).astimezone(site_zone).replace(tzinfo=None))
        counts['received_today'] = int(frappe.db.sql(
            f"SELECT COUNT(*) FROM {access.TABLE} WHERE {where} AND letter_direction='Incoming' "
            "AND received_on >= %(day_start)s AND received_on < %(day_end)s", params)[0][0])
    rights = access.capabilities(company, secretariat)
    for direction in access.DIRECTIONS:
        rights[direction] = rights.get('registration.' + direction.lower(), False) and access.registration_allowed(company, direction, 'create')
    return dict(company=company, **counts, capabilities=rights)


def options(company, kind, direction='Incoming', secretariat=None, search='', start=0, party_type='Contact', name=None):
    access.require(company, 'registration.read')
    access.require(company, 'correspondence.read')
    if direction not in access.DIRECTIONS:
        frappe.throw('جهت نامه معتبر نیست.')
    access.require(company, 'correspondence.route' if kind == 'workflows' else
        'registration.' + direction.lower())
    if not isinstance(search, str) or len(search) > 120 or not isinstance(start, int) or not 0 <= start <= 1000000:
        frappe.throw('جست‌وجو معتبر نیست.')
    if kind == 'parties':
        if party_type not in ('Customer', 'Supplier', 'Contact'):
            frappe.throw('نوع طرف مکاتبه معتبر نیست.')
        label = {'Customer': 'customer_name', 'Supplier': 'supplier_name', 'Contact': 'full_name'}[party_type]
        rows = frappe.get_list(party_type, filters={label: ['like', '%' + search + '%']},
            fields=['name as id', label + ' as title'], order_by=label + ',name', limit_start=start, limit_page_length=31)
    elif kind == 'people':
        from asoud_erp.services.correspondence import recipient_options

        return recipient_options(company, search, start)
    elif kind == 'departments':
        rows = frappe.get_list('Department', filters={'company': company, 'disabled': 0,
            'department_name': ['like', '%' + search + '%']}, fields=['name as id', 'department_name as title'],
            order_by='department_name,name', limit_start=start, limit_page_length=31)
    elif kind == 'workflows':
        from asoud_erp.services.secretariat_letter_workflow import eligible_definitions

        doc = letters.document(company, name)
        access.operation(doc, 'correspondence.route')
        rows = eligible_definitions(doc, search)[start:start + 31]
    elif kind in ('secretariats', 'registers'):
        member = ''
        params = dict(company=company, user=frappe.session.user, needle=search, start=start,
                      secretariat=secretariat, direction=direction)
        from asoud_erp.services.system_admin import is_system_admin

        if not is_system_admin():
            from asoud_erp.services.form_execution.exit import ended_employees

            candidates = frappe.get_all('Employee', filters={'company': company, 'user_id': frappe.session.user,
                'status': 'Active'}, pluck='name', limit_page_length=0)
            eligible = sorted(set(candidates) - ended_employees(company, candidates))
            params['employees'] = tuple(eligible or [''])
            member = (" AND EXISTS (SELECT 1 FROM `tabASOUD Secretariat Member` m JOIN `tabEmployee` e ON e.name=m.employee "
                "WHERE m.secretariat=s.name AND m.status='Active' AND e.company=s.company AND e.status='Active' "
                "AND e.name IN %(employees)s AND e.user_id=%(user)s)")
        if kind == 'secretariats':
            rows = frappe.db.sql("SELECT s.name AS id,s.title FROM `tabASOUD Secretariat` s WHERE s.company=%(company)s "
                "AND s.active=1 AND LOCATE(%(needle)s,s.title)>0" + member +
                " ORDER BY s.title,s.name LIMIT 31 OFFSET %(start)s", params, as_dict=True)
        else:
            rows = frappe.db.sql("SELECT r.name AS id,r.register_name AS title FROM `tabASOUD Secretariat Register` r "
                "JOIN `tabASOUD Secretariat` s ON s.name=r.secretariat WHERE s.company=%(company)s AND s.active=1 "
                "AND s.name=%(secretariat)s AND r.is_active=1 AND r.register_type=%(direction)s "
                "AND LOCATE(%(needle)s,r.register_name)>0" + member +
                " ORDER BY r.register_name,r.name LIMIT 31 OFFSET %(start)s", params, as_dict=True)
    else:
        frappe.throw('نوع فهرست انتخاب معتبر نیست.')
    return dict(company=company, items=rows[:30], next_start=start + 30 if len(rows) > 30 else None)
