"""Cooperation periods, tenure and employment status (no Frappe imports).

A period is ``{"start": date, "end": date | None}``; ``None`` means still open.
"""

import calendar
from datetime import date, timedelta

ENDED_STATUSES = ("Left", "Retired")
STATUS_LABELS = {
    "active": "در حال همکاری",
    "inactive": "غیرفعال",
    "suspended": "تعلیق",
    "left": "پایان همکاری",
    "retired": "بازنشسته",
    "ended": "پایان همکاری",
    "unlinked": "اطلاعات استخدامی تکمیل نشده",
    "unknown": "نامشخص",
}


def _date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def collaboration_status(status, *, linked=True, exit_ended=False) -> dict:
    """The one employment status shown everywhere; a completed exit overrides a stale Active."""
    if not linked:
        code = "unlinked"
    elif status in ENDED_STATUSES:
        code = status.lower()
    elif exit_ended:
        code = "ended"
    else:
        code = str(status or "").lower()
        if code not in STATUS_LABELS:
            code = "unknown"
    return {"code": code, "label": STATUS_LABELS[code]}


def employee_periods(joining, relieving, status, today: date, *, exit_ended=False):
    """``(periods, None)`` from one employment record, or ``([], reason)`` when it cannot be known."""
    try:
        start, end = _date(joining), _date(relieving)
    except (TypeError, ValueError):
        return [], "invalid_dates"
    ended = status in ENDED_STATUSES or exit_ended
    if start is None:
        return [], "missing_start_date"
    if ended and end is None:
        return [], "missing_end_date"
    if end is not None and (end < start or (status in ENDED_STATUSES and end > today)):
        return [], "invalid_dates"
    return [{"start": start, "end": end}], None


def merge_periods(periods, today: date) -> list[tuple[date, date]]:
    """Union of the periods up to today; overlapping and back-to-back ones become one."""
    spans = sorted((_date(row["start"]), min(_date(row.get("end")) or today, today)) for row in periods)
    merged: list[tuple[date, date]] = []
    for start, end in spans:
        if end < start:
            continue
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _months_between(start: date, end: date) -> tuple[int, int]:
    """Whole calendar months and the days left over."""
    months = (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0)
    year, month = divmod(start.month - 1 + months, 12)
    year, month = start.year + year, month + 1
    anchor = date(year, month, min(start.day, calendar.monthrange(year, month)[1]))
    return months, max((end - anchor).days, 0)


def tenure(periods, today: date) -> dict:
    """Total service over all periods: gaps excluded, shared time counted once."""
    merged = merge_periods(periods, today)
    months = leftover = days = 0
    for start, end in merged:
        whole, rest = _months_between(start, end)
        months, leftover, days = months + whole, leftover + rest, days + (end - start).days
    if len(merged) > 1:
        months += leftover // 30
    return {"years": months // 12, "months": months % 12, "days": days}


def probation(scheduled, final, status, today: date) -> dict:
    """``applicable`` is ``None`` when nothing recorded says whether there is a probation period."""
    scheduled, final = _date(scheduled), _date(final)
    end = final or scheduled
    if end is None:
        if status in ENDED_STATUSES:
            return {"applicable": False, "status": "not_applicable", "label": "موضوعیت ندارد", "end_date": None}
        return {"applicable": None, "status": "not_recorded", "label": "ثبت نشده", "end_date": None}
    if final and final <= today:
        state, label = "completed", "پایان یافته"
    elif end > today:
        state, label = "in_progress", "در دوره آزمایشی"
    else:
        state, label = "awaiting_confirmation", "در انتظار تأیید پایان دوره"
    return {"applicable": True, "status": state, "label": label, "end_date": str(end)}


def notice_period(days, status) -> dict:
    """The native column is an integer, so zero means it was never entered."""
    if days:
        return {"applicable": True, "state": "ok", "days": int(days)}
    if status in ENDED_STATUSES:
        return {"applicable": False, "state": "not_applicable", "days": None}
    return {"applicable": None, "state": "not_recorded", "days": None}
