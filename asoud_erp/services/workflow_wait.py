"""Durable Wait adapter on the existing workflow instance and Frappe scheduler."""
import json
from datetime import datetime, timezone

import frappe

from asoud_erp.services.workflow_graph_snapshot import require_stage, transitions_for
from asoud_erp.services.workflow_wait_policy import due_time, normalize, zone

INSTANCE = 'ASOUD Workflow Instance'


def utc_now():
    return datetime.now(timezone.utc)


def ready():
    return frappe.db.has_column(INSTANCE, 'wait_due_utc') and frappe.db.has_column(INSTANCE, 'wait_snapshot_json')


def blocked_message():
    from frappe.utils.scheduler import is_scheduler_inactive

    if not ready():
        return 'اجرای انتظار به به‌روزرسانی پایگاه دادهٔ سامانه نیاز دارد.'
    if is_scheduler_inactive(verbose=False):
        return 'زمان‌بند سامانه غیرفعال است یا سامانه در حالت نگهداری است؛ مدیر باید آن را بررسی کند.'
    return None


def office_zone(definition, *, company=None):
    from frappe.utils import get_system_timezone

    company = company or frappe.db.get_value('ASOUD Workflow Definition', definition, 'company')
    value = frappe.db.get_value('Company', company, 'time_zone') if frappe.get_meta('Company').has_field('time_zone') else None
    result = value or get_system_timezone()
    zone(result)
    return result, 'Company' if value else 'System'


def fields(definition, stage, *, instance=None, planned=None):
    from asoud_erp.services.workflow_condition_binding import catalog

    available = (catalog(definition, stage, stage_types=('Wait',), planned=planned) if planned is not None
                 else catalog(definition, stage, stage_types=('Wait',), instance=instance))
    return [row for row in available
            if row['source_kind'] in {'Original', 'Stage'} and row['field_type'] in {'Date', 'DateTime'}]


def binding(config, available):
    source = config.get('date_source')
    if config['wait_type'] != 'FormDate':
        return
    if not any(all(row.get(key) == source.get(key) for key in
            ('source_kind', 'source_stage', 'source_field', 'field_type')) for row in available):
        raise ValueError('فیلد تاریخ مبدأ حذف، مخفی یا تغییرنوع داده است؛ دوباره فیلد معتبر انتخاب کنید.')


def destination(definition, stage, *, instance=None, planned=None):
    if planned is not None:
        rows = [frappe._dict(row) for row in planned['transitions'] if row['from_stage'] == stage]
    else:
        rows = transitions_for(instance, stage) if instance is not None else frappe.get_all(
        'ASOUD Workflow Transition', filters={'workflow_definition': definition,
        'from_stage': stage}, fields=['to_stage', 'condition_json'], limit_page_length=3)
    if len(rows) != 1 or json.loads(rows[0].condition_json or '{}'):
        raise ValueError('مرحلهٔ انتظار باید دقیقاً یک اتصال خروجی عادی در نمودار داشته باشد.')
    if planned is None and instance is None and not frappe.db.exists('ASOUD Workflow Stage', rows[0].to_stage):
        raise ValueError('مقصد خروجی انتظار حذف شده است؛ اتصال نمودار را اصلاح کنید.')
    if planned is not None:
        target = planned['stages'].get(rows[0].to_stage)
    else:
        target = require_stage(instance, rows[0].to_stage) if instance is not None else frappe.get_doc('ASOUD Workflow Stage', rows[0].to_stage)
    if not target or target.workflow_definition != definition or target.stage_type == 'Start' or target.name == stage:
        raise ValueError('مقصد خروجی انتظار معتبر نیست؛ اتصال نمودار را اصلاح کنید.')
    return target


def validate_design(definition, stage, config, *, instance=None, planned=None):
    config = normalize(config)
    blocked = blocked_message()
    if blocked:
        raise ValueError(blocked)
    tz, _ = office_zone(definition, company=planned['workflow'].company) if planned is not None else office_zone(definition)
    if config['wait_type'] == 'FormDate':
        available = fields(definition, stage, planned=planned) if planned is not None else fields(definition, stage, instance=instance)
        binding(config, available)
    elif config['wait_type'] == 'Date':
        due_time(config, utc_now(), tz)
    if planned is not None:
        destination(definition, stage, planned=planned)
    else:
        destination(definition, stage, instance=instance)
    return config


def audit(instance, snapshot, action, message):
    from frappe.utils import now_datetime

    frappe.get_doc({'doctype': 'ASOUD Workflow Activity', 'workflow_instance': instance.name,
        'workflow_stage': snapshot['stage'], 'actor': frappe.session.user, 'action': action,
        'comment': message, 'created_on': now_datetime(),
        'change_json': json.dumps(snapshot, default=str, ensure_ascii=False)}).insert(ignore_permissions=True)


def source_value(instance, config):
    from asoud_erp.api.v1.workflow_runtime import _assert_instance_access
    from asoud_erp.services.request_access import require_company
    from asoud_erp.services.workflow_condition_binding import resolver

    available = fields(instance.workflow_definition, instance.current_stage, instance=instance)
    binding(config, available)
    previous = frappe.session.user
    try:
        # Background work must not turn an unreadable source into Administrator access.
        if not frappe.db.get_value('User', instance.started_by, 'enabled'):
            raise ValueError('حساب ثبت‌کننده برای خواندن تاریخ مبدأ فعال نیست.')
        frappe.set_user(instance.started_by)
        company = frappe.db.get_value('ASOUD Workflow Definition', instance.workflow_definition, 'company')
        require_company(company)
        _assert_instance_access(instance)
        return resolver(instance, {'conditions': [config['date_source']]}, available)(config['date_source'])
    except frappe.PermissionError as error:
        raise ValueError('ثبت‌کننده دیگر دسترسی معتبر برای خواندن تاریخ مبدأ این فرایند ندارد.') from error
    finally:
        frappe.set_user(previous)


def persist(instance, snapshot):
    instance.wait_snapshot_json = json.dumps(snapshot, default=str, ensure_ascii=False)
    instance.wait_due_utc = (datetime.fromisoformat(snapshot['due_utc']).replace(tzinfo=None)
        if snapshot['state'] == 'Waiting' else None)
    instance.save(ignore_permissions=True)


def lock_for_cancellation(request_name):
    """Serialize cancellation with task completion and Wait on the instance first."""
    from asoud_erp.services.request_access import require_company

    request = frappe.db.get_value('ASOUD Workflow Request', request_name,
        ['owner', 'company', 'workflow_instance'], as_dict=True)
    if not request or not request.workflow_instance:
        return None
    if request.owner != frappe.session.user:
        frappe.throw('فقط ثبت‌کننده می‌تواند این درخواست را لغو کند.', frappe.PermissionError)
    require_company(request.company)
    return frappe.get_doc(INSTANCE, request.workflow_instance, for_update=True)


def failed(instance, snapshot, error):
    from frappe.utils import now_datetime

    snapshot.update(state='Failed', error=str(error), actual_utc=utc_now().isoformat())
    instance.status, instance.completed_on = 'Failed', now_datetime()
    persist(instance, snapshot)
    audit(instance, snapshot, 'Wait Failed', str(error))


def _notify_wait(instance, subject, message):
    from asoud_erp.api.v1.workflow_runtime import _notify_user

    frappe.db.savepoint('wait_past_notice')
    try:
        _notify_user(instance.started_by, subject, instance, message=message)
    except Exception:
        frappe.db.rollback(save_point='wait_past_notice')


def _mark_past(instance, snapshot):
    """A past due date under the Error policy on a Recalculate wait parks the wait; it does
    not burn the instance. The instance stays ``Running`` and recoverable: the owner can
    correct the source date and the dispatcher re-checks it (a Recalculate wait keeps its
    past due) and resumes once the date is in the future.
    """
    snapshot.update(state='Past',
                    error='زمان تعیین‌شدهٔ انتظار گذشته است؛ برای ادامهٔ فرایند تاریخ را اصلاح کنید.',
                    actual_utc=utc_now().isoformat())
    instance.wait_snapshot_json = json.dumps(snapshot, default=str, ensure_ascii=False)
    # A Recalculate wait keeps its (past) due so the dispatcher re-checks it after a date
    # correction; it is the only kind of wait that can recover from a past date.
    instance.wait_due_utc = datetime.fromisoformat(snapshot['due_utc']).replace(tzinfo=None)
    instance.save(ignore_permissions=True)
    audit(instance, snapshot, 'Wait Past Date', 'زمان انتظار در گذشته است؛ برای ادامه، تاریخ مبدأ را اصلاح کنید.')
    _notify_wait(instance, 'زمان انتظار گذشته است',
                 'زمان تعیین‌شدهٔ انتظار در گذشته است؛ برای ادامهٔ فرایند تاریخ مبدأ را اصلاح کنید.')


def _fail_past(instance, snapshot):
    """A past due date under the Error policy on a wait that cannot recover (no Recalculate)
    fails the instance with a business reason — not a technical error — and notifies the
    requester, instead of leaving it Running forever with nothing to wake it.
    """
    reason = 'زمان تعیین‌شدهٔ انتظار در گذشته است و امکان اصلاح خودکار آن وجود ندارد؛ فرایند متوقف شد.'
    failed(instance, snapshot, reason)
    _notify_wait(instance, 'زمان انتظار گذشته است',
                 'زمان تعیین‌شدهٔ انتظار در گذشته است و امکان اصلاح خودکار آن وجود ندارد؛ فرایند متوقف شد.')


def _handle_past(instance, snapshot):
    """Route a past due date under the Error policy: park a Recalculate wait (recoverable),
    otherwise fail the instance with a business reason."""
    if snapshot.get('config', {}).get('date_change_policy') == 'Recalculate':
        _mark_past(instance, snapshot)
    else:
        _fail_past(instance, snapshot)


def schedule(instance, stage, config):
    existing = json.loads(instance.get('wait_snapshot_json') or '{}')
    if existing.get('state') == 'Waiting' and existing.get('stage') == stage.name:
        return
    snapshot = {'state': 'Waiting', 'stage': stage.name, 'entered_utc': utc_now().isoformat(),
        'definition_version': frappe.db.get_value('ASOUD Workflow Definition', instance.workflow_definition, 'version_no')}
    try:
        config = validate_design(instance.workflow_definition, stage.name, {'title': stage.stage_title, **config}, instance=instance)
        tz, _ = office_zone(instance.workflow_definition)
        value = source_value(instance, config) if config['wait_type'] == 'FormDate' else None
        due = due_time(config, datetime.fromisoformat(snapshot['entered_utc']), tz, value)
        snapshot.update(config=config, time_zone=tz, source_value=str(value) if value is not None else None,
            due_utc=due.isoformat(), scheduled_utc=due.isoformat(),
            target=destination(instance.workflow_definition, stage.name, instance=instance).name)
        if due < utc_now() and config['past_policy'] == 'Error':
            _handle_past(instance, snapshot)
            return
        persist(instance, snapshot)
        audit(instance, snapshot, 'Wait Scheduled', 'انتظار ثبت شد؛ ادامهٔ فرایند به‌صورت خودکار در سرور انجام می‌شود.')
    except (ValueError, frappe.ValidationError, frappe.PermissionError) as error:
        if not ready():
            frappe.throw('زیرساخت انتظار نصب نشده است؛ مدیر باید به‌روزرسانی پایگاه داده را اجرا کند.')
        failed(instance, snapshot, error)


def run(name):
    """One native transaction: lock, source refresh, idempotent continuation, audit."""
    from asoud_erp.api.v1.workflow_runtime import _activate_stage
    from asoud_erp.services.workflow_secretariat_members import marked_instance

    instance = frappe.get_doc(INSTANCE, name, for_update=True)
    if marked_instance(instance):
        return  # Non-operational linkage must not resume from a worker.
    snapshot = json.loads(instance.wait_snapshot_json or '{}')
    # A parked (Past) wait is re-checked so a corrected source date can resume it.
    if snapshot.get('state') not in {'Waiting', 'Past'}:
        return
    if instance.status != 'Running' or instance.current_stage != snapshot['stage']:
        snapshot.update(state='Cancelled', actual_utc=utc_now().isoformat())
        persist(instance, snapshot)
        audit(instance, snapshot, 'Wait Cancelled', 'انتظار قبلی به دلیل خاتمه یا تغییر مرحلهٔ جاری بی‌اثر شد.')
        return
    frappe.db.savepoint('wait_resume')
    try:
        config = snapshot['config']  # Pin the entry-time config, not a newer designer edit.
        if config['wait_type'] == 'FormDate' and config['date_change_policy'] == 'Recalculate':
            value = source_value(instance, config)
            if str(value) != snapshot.get('source_value'):
                due = due_time(config, datetime.fromisoformat(snapshot['entered_utc']), snapshot['time_zone'], value)
                snapshot.update(source_value=str(value), previous_due_utc=snapshot['due_utc'], due_utc=due.isoformat())
                if due < utc_now() and config['past_policy'] == 'Error':
                    _mark_past(instance, snapshot)
                    return
                # A corrected date that is acceptable resumes the wait from a parked state.
                snapshot['state'] = 'Waiting'
                persist(instance, snapshot)
                audit(instance, snapshot, 'Wait Rescheduled', 'زمان انتظار بر اساس تغییر معتبر تاریخ مبدأ محاسبه شد.')
        if snapshot.get('state') == 'Past':
            # A parked wait (past date under the Error policy) is recoverable, not a
            # completed one: it resumes only when the source date is corrected.
            return
        if datetime.fromisoformat(snapshot['due_utc']) > utc_now():
            return
        target = require_stage(instance, snapshot['target'])
        if target.workflow_definition != instance.workflow_definition or target.stage_type == 'Start' or target.name == snapshot['stage']:
            raise ValueError('مقصد ثبت‌شدهٔ انتظار دیگر معتبر نیست؛ فرایند ادامه نیافت.')
        snapshot.update(state='Completed', actual_utc=utc_now().isoformat())
        persist(instance, snapshot)
        audit(instance, snapshot, 'Wait Completed', 'زمان انتظار پایان یافت؛ فرایند از اتصال ثبت‌شده ادامه یافت.')
        _activate_stage(instance, target, automatic_trigger=f"wait:{snapshot['stage']}:{snapshot['entered_utc']}")
    except Exception as error:
        frappe.db.rollback(save_point='wait_resume')
        instance.reload()
        # Do not expose infrastructure errors or pretend a failed action is a false result.
        message = str(error) if isinstance(error, (ValueError, frappe.ValidationError)) else 'ادامهٔ انتظار در سرور انجام نشد؛ مدیر سامانه باید سوابق خطا را بررسی کند.'
        failed(instance, snapshot, message)
        frappe.log_error(title='خطا در ادامهٔ انتظار', message=frappe.get_traceback())


def dispatch():
    if not ready():
        return
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    after = ''
    while True:
        # Scan waiting rows in keyset pages; future Recalculate waits also need polling.
        rows = frappe.get_all(INSTANCE,
            filters=[['name', '>', after], ['status', '=', 'Running'], ['wait_due_utc', 'is', 'set']],
            or_filters=[['wait_due_utc', '<=', now_naive], ['wait_snapshot_json', 'like', '%Recalculate%']],
            pluck='name', order_by='name asc', limit_page_length=200)
        if not rows:
            break
        for name in rows:
            frappe.db.savepoint('wait_dispatch_row')
            try:
                frappe.enqueue('asoud_erp.services.workflow_wait.run', name=name, job_id=f'asoud-wait-{name}',
                    deduplicate=True, enqueue_after_commit=True)
            except Exception:
                frappe.db.rollback(save_point='wait_dispatch_row')
                frappe.log_error(title='خطا در صف انتظار', message=frappe.get_traceback())
        after = rows[-1]
