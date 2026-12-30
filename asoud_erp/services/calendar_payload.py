"""Pure input validation for the existing calendar API."""

import json
from datetime import date, datetime, time, timedelta


def payload(value):
    if isinstance(value, str):
        if len(value) > 100000:
            raise ValueError('حجم داده بیش از حد است.')
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            raise ValueError('ساختار داده معتبر نیست.') from None
    if not isinstance(value, dict):
        raise ValueError('ساختار داده معتبر نیست.')
    for key in ('done', 'deleted', 'reviewed', 'preview', 'confirm_removals', 'confirm_overlap', 'coverage_confirmed', 'create', 'all_day'):
        if key in value and not isinstance(value[key], bool):
            raise ValueError('مقدار گزینه‌های انتخابی باید درست یا نادرست باشد.')
    return value


def day(value):
    try:
        result = date.fromisoformat(str(value))
        if not 1900 <= result.year <= 2100:
            raise ValueError()
        return result
    except (TypeError, ValueError):
        raise ValueError('تاریخ معتبر نیست.') from None


def title(value):
    text = value.strip() if isinstance(value, str) else ''
    if not text or len(text) > 140:
        raise ValueError('عنوان باید بین ۱ تا ۱۴۰ نویسه باشد.')
    return text


def reminder_minutes(value):
    if type(value) is not int or value not in (0, 5, 15, 30, 60, 1440):
        raise ValueError('فاصله یادآوری سرور معتبر نیست.')
    return value


def shift_bounds(value, start_time, end_time):
    """Display instants only; never change the native shift's work-date attribution."""
    if not start_time or not end_time:
        return None, None
    try:
        began = datetime.combine(day(value), time.fromisoformat(str(start_time)))
        ended = datetime.combine(day(value), time.fromisoformat(str(end_time)))
    except (TypeError, ValueError):
        return None, None
    if ended == began:
        return None, None
    if ended < began:
        ended += timedelta(days=1)
    return began, ended
