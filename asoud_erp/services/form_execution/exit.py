"""Settlement drafts for an approved exit request: Exit Interview, Full and Final Statement, relieving date."""

from datetime import date

KIND = 'exit'
LABEL = 'تسویه حساب و خروج'
PARAMETERS = {
    'last_working_day': {'label': 'آخرین روز کاری', 'types': ['Date'], 'required': True},
    'reason': {'label': 'علت خروج', 'types': ['Select', 'Text', 'LongText'], 'required': False},
    'notes': {'label': 'توضیحات', 'types': ['Text', 'LongText'], 'required': False},
}
SAVEPOINT = 'exit_settlement'
NATIVE_ERROR = 'ثبت تسویه حساب انجام نشد؛ تاریخ پایان همکاری و اطلاعات پرونده کارمند را بررسی کنید.'
DUPLICATE_ERROR = 'برای این کارمند یک تسویه حساب باز یا ثبت‌شده وجود دارد؛ ابتدا آن را رد یا ابطال کنید.'
OPEN_STATUSES_EXCLUDED = ('Rejected', 'Cancelled')


def _text(value, message):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(message)
    return value.strip()


def _optional_text(value, message):
    if value is None or isinstance(value, str) and not value.strip():
        return None
    return _text(value, message)


def _day(value):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError('آخرین روز کاری معتبر نیست.') from None


def check(params: dict) -> dict:
    """Validated parameters; the reason is checked but never copied to a native field."""
    if not isinstance(params, dict):
        raise ValueError('اطلاعات تسویه حساب معتبر نیست.')
    return {'last_working_day': _day(params.get('last_working_day')),
            'reason': _optional_text(params.get('reason'), 'علت خروج باید متن باشد.'),
            'notes': _optional_text(params.get('notes'), 'توضیحات تسویه حساب باید متن باشد.')}


def ended_employees(company, employees):
    """Office-local cutoff from completed exit executions; never mutate HRMS or User."""
    import frappe
    from frappe.utils import nowdate

    from asoud_erp.services.request_void_actions import EFFECTS, _change

    employees = tuple({employee for employee in employees if employee})
    if not employees or not frappe.db.table_exists('Exit Interview'):
        return set()
    rows = frappe.db.sql(
        """select r.requester_employee, r.workflow_instance, a.change_json
           from `tabASOUD Workflow Request` r
           join `tabASOUD Workflow Instance` i on i.name = r.workflow_instance
                and i.reference_doctype = 'ASOUD Workflow Request' and i.reference_name = r.name
           join `tabExit Interview` x on x.name = r.native_name and x.employee = r.requester_employee
                and x.company = r.company and x.docstatus < 2
           join `tabASOUD Workflow Activity` a on a.workflow_instance = i.name and a.action = %s
                and a.owner = 'Administrator' and a.actor = 'Administrator'
           where r.company = %s and r.requester_employee in %s and i.status = 'Completed'
                and r.native_status = 'Created' and r.native_doctype = 'Exit Interview'
           order by a.created_on desc, a.creation desc, a.name desc""", (EFFECTS, company, employees), as_dict=True)
    today = nowdate()
    seen, ended = set(), set()
    for row in rows:
        if row.workflow_instance in seen:
            continue  # after reissue, only the latest execution can be authoritative
        seen.add(row.workflow_instance)
        after = _change(row).get('after')
        if not isinstance(after, dict):
            continue
        try:
            last_day = _day(after.get('relieving_date'))
        except ValueError:
            continue
        if last_day < today:  # the approved last working day is inclusive
            ended.add(row.requester_employee)
    return ended


def live_employee_links(user, company=None):
    """Find current Employee links without treating standalone office access as employment."""
    import frappe

    filters = {'user_id': user, 'status': 'Active'}
    if company:
        filters['company'] = company
    rows = frappe.get_all('Employee', filters=filters, fields=['name', 'company', 'employee_name', 'designation', 'department'],
                          order_by='name', limit_page_length=0)
    offices = {}
    for row in rows:
        offices.setdefault(row.company, []).append(row.name)
    ended = {name for office, employees in offices.items() for name in ended_employees(office, employees)}
    return [row for row in rows if row.name not in ended]


def build(params: dict, ctx: dict) -> dict:
    if not isinstance(ctx, dict):
        raise ValueError('اطلاعات تسویه حساب معتبر نیست.')
    values = check(params)
    company = _text(ctx.get('company'), 'شرکت درخواست مشخص نشده است.')
    employee = _text(ctx.get('employee'), 'پرونده پرسنلی درخواست‌دهنده ثبت نشده است.')
    today = ctx.get('today')
    statement = {'doctype': 'Full and Final Statement', 'docstatus': 0, 'company': company,
                 'employee': employee, 'relieving_date': values['last_working_day'],
                 'transaction_date': _day(today) if today else date.today().isoformat()}
    return {'doctype': 'Exit Interview', 'docstatus': 0, 'company': company, 'employee': employee,
            'status': 'Pending', 'employee_update': {'relieving_date': values['last_working_day']},
            'statement': statement, 'notes': values['notes']}


def _open_requests(employee: str, exclude_request: str | None):
    """Names of other live requests of this employee whose form executes as ``exit``.

    Rows are read with ``for update`` so a concurrent submit waits and then sees the other one.
    """
    import json

    import frappe

    rows = frappe.db.sql(
        """select r.name, v.name as revision, v.schema_json
           from `tabASOUD Workflow Request` r
           join `tabASOUD Form Entry` e on e.reference_doctype = 'ASOUD Workflow Request'
                and e.reference_name = r.name
           join `tabASOUD Form Revision` v on v.name = e.revision
           where r.requester_employee = %s and r.status not in %s and r.name != %s
                and ifnull(r.native_status, '') != 'Voided'
           for update""", (employee, OPEN_STATUSES_EXCLUDED, exclude_request or ''), as_dict=True)
    return [row.name for row in rows
            if (json.loads(row.schema_json or '{}').get('execution') or {}).get('kind') == KIND]


def assert_no_open_settlement(employee: str, exclude_request: str | None = None) -> None:
    import frappe

    # Serialise concurrent settlements of one employee until the surrounding transaction ends.
    frappe.db.sql('select name from `tabEmployee` where name = %s for update', (employee,))
    from asoud_erp.services.request_void_actions import voided_documents

    left_by_void = voided_documents('Full and Final Statement')
    statements = frappe.db.sql(
        'select name from `tabFull and Final Statement` where employee = %s and docstatus != 2 '
        'for update', (employee,), pluck='name')
    if _open_requests(employee, exclude_request) or [name for name in statements if name not in left_by_void]:
        raise ValueError(DUPLICATE_ERROR)


def validate_submit(params: dict, ctx: dict) -> None:
    """Registry hook: runs when the request is submitted, before it is stored."""
    check(params)
    employee = ctx.get('employee')
    if not employee:
        raise ValueError('پرونده پرسنلی درخواست‌دهنده ثبت نشده است.')
    assert_no_open_settlement(employee)


def apply(request, params: dict):
    import frappe

    from asoud_erp.services.request_templates.base import NativeResult
    from asoud_erp.services.session_scope import as_administrator

    filters = {'user_id': request.owner, 'company': request.company, 'status': 'Active'}
    if request.get('requester_employee'):
        filters['name'] = request.requester_employee
    employee = frappe.db.get_value('Employee', filters, 'name')
    payload = build(params, {'company': request.company, 'employee': employee,
                             'today': frappe.utils.nowdate()})
    update, statement, notes = payload.pop('employee_update'), payload.pop('statement'), payload.pop('notes')
    assert_no_open_settlement(employee, request.get('name'))
    frappe.db.savepoint(SAVEPOINT)
    try:
        with as_administrator():
            person = frappe.get_doc('Employee', employee)
            previous = str(person.relieving_date or '')
            person.relieving_date = update['relieving_date']
            person.save(ignore_permissions=True)
            interview = frappe.get_doc(payload).insert(ignore_permissions=True)
            if notes:
                from html import escape

                interview.add_comment('Comment', escape(notes))
            final = frappe.get_doc(statement).insert(ignore_permissions=True)
            from asoud_erp.services.request_void_actions import record_effects

            # What a void must undo: the date before this execution and the statement created with it.
            record_effects(request, {'relieving_date': previous},
                           {'relieving_date': str(update['relieving_date']), 'statement': final.name})
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except Exception as error:
        frappe.db.rollback(save_point=SAVEPOINT)
        frappe.clear_messages()
        if isinstance(error, (frappe.ValidationError, frappe.DoesNotExistError)):
            raise ValueError(NATIVE_ERROR) from None
        raise
    return NativeResult(status='Created', doctype='Exit Interview', name=interview.name)
