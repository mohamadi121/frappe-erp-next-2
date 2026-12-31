"""One permission-filtered source for letter lists, counts and reports."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_system_timezone

from asoud_erp.services import secretariat_letter_access as access
from asoud_erp.services import secretariat_letters as letters
from asoud_erp.services.secretariat_numbering import _period


def filters(company, values, *, content=True):
    access.require(company, 'registration.read')
    if content:
        access.require(company, 'correspondence.read')
    if not isinstance(values, dict):
        frappe.throw('فیلتر نامه‌ها معتبر نیست.')
    issue = access.scope_issue(company, values.get('secretariat'))
    if issue:
        frappe.throw(issue, frappe.PermissionError)
    where, params = [access.query(content=content)], {}
    table = access.TABLE
    views = {
        'pending_registration': f"{table}.letter_state IN ('Draft','Approved')",
        'pending_referral': f"{table}.letter_state='Registered' AND COALESCE({table}.workflow_instance,'')=''",
        'pending_send': f"{table}.letter_direction='Outgoing' AND {table}.letter_state='Registered' AND {table}.delivery_status IN ('Pending','Failed')",
        'pending_action': f"EXISTS (SELECT 1 FROM `tabASOUD Workflow Instance` i WHERE i.name={table}.workflow_instance AND i.status='Running')",
        'delivery': f"{table}.letter_state IN ('Registered','Archived') AND {table}.delivery_status IN ('Sent','Received','Failed')",
    }
    view = values.get('view')
    if view:
        if view == 'awaiting_response':
            replies = access.query(content=content, table='reply')
            views[view] = (f"{table}.letter_state='Registered' AND {table}.due_date IS NOT NULL AND NOT EXISTS "
                           f"(SELECT 1 FROM {table} reply WHERE reply.reply_to={table}.name "
                           f"AND reply.letter_state IN ('Registered','Archived') AND {replies})")
        if view not in views:
            frappe.throw('نمای مکاتبات معتبر نیست.')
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
    for key, operator in (('date_from', '>='), ('date_to', '<=')):
        if values.get(key):
            params[key] = letters._date(values[key], 'تاریخ جست‌وجو')
            where.append(f'DATE({access.TABLE}.registered_on){operator}%({key})s')
    if params.get('date_from') and params.get('date_to') and params['date_from'] > params['date_to']:
        frappe.throw('بازه تاریخ جست‌وجو معتبر نیست.')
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
        f'{table}.letter_state AS state,{table}.registered_on,{table}.delivery_status,'
        's.title AS secretariat_title,r.register_name AS register_title '
        f'FROM {table} LEFT JOIN `tabASOUD Secretariat` s ON s.name={table}.secretariat AND s.company={table}.company '
        f'LEFT JOIN `tabASOUD Secretariat Register` r ON r.name={table}.letter_register AND r.secretariat=s.name '
        f'{sender_join} WHERE {where} '
        f'ORDER BY {table}.modified DESC,{table}.name DESC LIMIT %(size)s OFFSET %(start)s', params, as_dict=True)
    rights = access.capabilities(company, values.get('secretariat'))
    for direction in access.DIRECTIONS:
        rights[direction] = rights.get('draft.create', False)
    return dict(company=company, items=rows, total=total, next_start=start + letters.PAGE if start + letters.PAGE < total else None,
                capabilities=rights)


def metrics(company, secretariat=None):
    where, params = filters(company, {'secretariat': secretariat}, content=False)
    _, zone, _ = _period(company)
    params.update(day_start=None, day_end=None)
    if zone:
        today = datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).date()
        site_zone = ZoneInfo(get_system_timezone())
        params.update(day_start=datetime.combine(today, time(), ZoneInfo(zone)).astimezone(site_zone).replace(tzinfo=None),
            day_end=datetime.combine(today + timedelta(days=1), time(), ZoneInfo(zone)).astimezone(site_zone).replace(tzinfo=None))
    row = frappe.db.sql(f"SELECT COALESCE(SUM(letter_state IN ('Draft','Approved')),0) AS pending_registration,"
        "COALESCE(SUM(letter_state='Registered' AND COALESCE(workflow_instance,'')=''),0) AS pending_referral,"
        "COALESCE(SUM(letter_direction='Outgoing' AND letter_state='Registered' AND delivery_status IN ('Pending','Failed')),0) AS pending_send,"
        "COALESCE(SUM(letter_direction='Incoming' AND received_on >= %(day_start)s AND received_on < %(day_end)s),0) AS received_today "
        f"FROM {access.TABLE} WHERE {where}", params, as_dict=True)[0]
    counts = {key: int(value) for key, value in row.items()}
    if not zone:
        counts['received_today'] = None  # Unknown office day is never a fabricated zero.
    return dict(company=company, **counts,
        capabilities=access.capabilities(company, secretariat))


def options(company, kind, direction='Incoming', secretariat=None, search='', start=0, party_type='Contact'):
    if direction not in access.DIRECTIONS:
        frappe.throw('جهت نامه معتبر نیست.')
    if kind == 'workflows':
        access.require(company, 'correspondence.route')
    elif not (access.allowed(company, 'draft.create') or access.allowed(company, 'draft.update')):
        frappe.throw(access.DENIED, frappe.PermissionError)
    if not access.member(company, secretariat):
        frappe.throw(access.DENIED, frappe.PermissionError)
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
        rows = frappe.get_list('ASOUD Workflow Definition', filters={'company': company, 'status': 'Active',
            'readiness_status': 'Ready', 'target_doctype': letters.DT, 'workflow_title': ['like', '%' + search + '%']},
            fields=['name as id', 'workflow_title as title'], order_by='workflow_title,name', limit_start=start, limit_page_length=31)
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
