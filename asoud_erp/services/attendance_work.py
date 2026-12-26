"""Minute-based read model of native attendance, not a payroll ledger."""

import json
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

MINUTE_KEYS = ('required_minutes', 'actual_minutes', 'excess_minutes',
               'approved_minutes', 'unapproved_minutes', 'deficit_minutes')


def minutes(hours):
    if hours is None:
        return None
    value = Decimal(str(hours)) * 60
    if not value.is_finite() or value < 0:
        return None
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def clock_minutes(value):
    if isinstance(value, timedelta):
        return int(value.total_seconds() // 60)
    if isinstance(value, datetime):
        value = value.time()
    if not isinstance(value, time):
        value = time.fromisoformat(str(value))
    return value.hour * 60 + value.minute


def union(intervals):
    result = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def overlap(left, right):
    return sum(max(0, min(b, d) - max(a, c)) for a, b in union(left) for c, d in union(right))


def calculate_day(*, day, required, actual, worked=(), approved=(), issues=(), rounding=None, cap=None,
                  approvals_known=True):
    issues = list(issues)
    if required is None:
        issues.append('برنامه یا سیاست موظفی نیازمند تنظیمات است.')
    if actual is None:
        issues.append('کارکرد معتبر این روز هنوز پردازش نشده است.')
    excess = deficit = accepted = unapproved = None
    if required is not None and actual is not None:
        excess, deficit = max(0, actual - required), max(0, required - actual)
        accepted = min(excess, overlap(worked, approved))
        if not approvals_known:
            accepted = None
        if approved and actual and not worked:
            issues.append('تطبیق اضافه‌کاری با تردد معتبر ممکن نیست.')
            accepted = None
        if accepted is not None:
            if rounding is not None and rounding > 0:
                accepted = accepted // rounding * rounding
            if cap is not None and cap >= 0:
                accepted = min(accepted, cap)
            unapproved = excess - accepted
    return dict(date=day.isoformat(), required_minutes=required, actual_minutes=actual,
                excess_minutes=excess, deficit_minutes=deficit, approved_minutes=accepted,
                unapproved_minutes=unapproved, needs_review=bool(issues), issues=list(dict.fromkeys(issues)))


def summarize(rows):
    rows = list(rows)
    result = {key: sum(row[key] for row in rows if row.get(key) is not None)
              if any(row.get(key) is not None for row in rows) else None for key in MINUTE_KEYS}
    result['unprocessed_days'] = sum(row.get('actual_minutes') is None for row in rows)
    result['review_days'] = sum(bool(row.get('needs_review')) for row in rows)
    result['partial'] = any(row.get(key) is None for row in rows for key in MINUTE_KEYS)
    return result


def approved_request_values(values, snapshot, tasks):
    """Use the frozen request-form stage and the existing response merge rule."""
    from asoud_erp.services.workflow_history import merge_completed_responses

    stages = snapshot.get('stages', [])
    starts = {s['name'] for s in stages if s.get('stage_type') == 'Start'}
    targets = {t['to_stage'] for t in snapshot.get('transitions', []) if t.get('from_stage') in starts}
    forms = {s['name'] for s in stages if s.get('stage_type') == 'User Task' and s['name'] in targets}
    if len(starts) != 1 or len(targets) != 1 or len(forms) != 1:
        raise ValueError('نسخهٔ فرم درخواست نیازمند بررسی است.')
    completed = sorted((t for t in tasks if t.get('status') == 'Completed' and t['workflow_stage'] in forms),
                       key=lambda t: (str(t['completed_on']), t['name']))
    original = json.loads(values or '{}') if isinstance(values, str) else dict(values)
    return original | merge_completed_responses(completed)
