"""Server-owned assignment history in the existing authoritative position store."""
from copy import deepcopy
from datetime import date


def _occupants(row):
    return row.get("occupants", [row["employee"]] if row.get("employee") else [])


def _movement_commands(rows, previous, timestamp, employment):
    if not any(row.get("assignment_changes") for row in rows):
        return {}
    modern_positions = {row["code"] for row in rows if "occupants" in row}
    previous_position = {employee: row["code"] for row in previous for employee in _occupants(row)}
    next_position = {employee: row["code"] for row in rows for employee in _occupants(row)}
    boundaries = {}
    for old in previous:
        for entry in old.get("assignment_history", []):
            boundary = (entry.get("effective_end") or entry.get("ended_at")
                        or entry.get("effective_start") or entry.get("started_at"))
            if boundary:
                employee = entry["employee"]
                boundaries[employee] = max(boundaries.get(employee, ""), str(boundary)[:10])
    movements = {}
    for row in rows:
        for request in row.pop("assignment_changes", []):
            employee = request.get("employee")
            kind = request.get("kind")
            reason = request.get("reason")
            day = request.get("effective_date")
            if not isinstance(employee, str) or not employee.startswith("employee:") or employee in movements:
                raise ValueError("برای هر پرسنل فقط یک تغییر انتساب معتبر ثبت کنید.")
            source = previous_position.get(employee)
            target = next_position.get(employee)
            allowed = (("assign",) if not source and target else ("end",) if source and not target
                       else ("transfer", "promotion") if source and target and source != target else ())
            if (kind not in allowed or row["code"] != (target or source)
                    or any(code and code not in modern_positions for code in (source, target))):
                raise ValueError("نوع تغییر انتساب با تغییر واقعی جایگاه همخوانی ندارد.")
            if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
                raise ValueError("دلیل تغییر انتساب را وارد کنید (حداکثر ۱۰۰۰ نویسه).")
            try:
                effective = date.fromisoformat(day)
                current = date.fromisoformat(timestamp[:10])
            except (TypeError, ValueError):
                raise ValueError("تاریخ مؤثر انتساب معتبر نیست.") from None
            joining, relieving = employment.get(employee, (None, None))
            if (str(effective) != day or effective > current or
                    (joining and effective < joining) or (relieving and effective > relieving)):
                raise ValueError("تاریخ مؤثر باید در دورهٔ همکاری و حداکثر امروز باشد.")
            if day < boundaries.get(employee, ""):
                raise ValueError("تاریخ مؤثر با سابقهٔ قبلی انتساب همپوشانی دارد.")
            movements[employee] = {
                "effective_date": day, "movement_kind": kind, "movement_reason": reason.strip(),
                "from_position": source, "to_position": target,
            }
    return movements


def deletion_review(rows, code):
    position = next((row for row in rows if row["code"] == code), None)
    if position is None:
        raise ValueError("جایگاه موردنظر در ساختار فعلی وجود ندارد.")
    occupants = set(position.get("occupants") or [])
    if position.get("employee"):
        occupants.add(position["employee"])
    counts = {
        "occupants": len(occupants),
        "subordinates": sum(row.get("parent") == code for row in rows),
        "history": len(position.get("assignment_history") or []),
    }
    labels = {"occupants": "متصدی فعال", "subordinates": "جایگاه زیرمجموعه", "history": "سابقه انتساب"}
    blockers = [f"جایگاه دارای {count} {labels[key]} است؛ حذف مجاز نیست."
                for key, count in counts.items() if count]
    return {"can_delete": not blockers, "blockers": blockers, "counts": counts}


def reconcile(rows, previous, timestamp, actor, employment=None):
    old = {r["code"]: r for r in previous}
    new = {r["code"]: r for r in rows}
    for code, before in old.items():
        if code not in new:
            blockers = deletion_review(previous, code)["blockers"]
            if blockers:
                raise ValueError("\n".join(blockers))
    movements = _movement_commands(rows, previous, timestamp, employment or {})
    for row in rows:
        before = old.get(row["code"], {})
        if "occupants" in before and "occupants" not in row:
            raise ValueError("نسخه برنامه قدیمی است؛ حفظ سوابق انتساب نیازمند نسخه جدید است.")
        if "occupants" not in row:
            # Legacy clients must not silently erase an assignment with no history.
            if before.get("employee") and before.get("employee") != row.get("employee"):
                raise ValueError("برای تغییر انتساب و حفظ سابقه، از مدیریت انتساب جدید استفاده کنید.")
            continue
        history = deepcopy(before.get("assignment_history", []))
        prior = _occupants(before)
        if prior and not history:
            # Unknown legacy dates remain unknown. Do not invent a start date.
            history = [dict(employee=e, started_at=None, ended_at=None,
                assigned_by=None, ended_by=None, legacy=True) for e in prior]
        for entry in history:
            if not entry.get("ended_at") and entry["employee"] not in row["occupants"]:
                entry.update(ended_at=timestamp, ended_by=actor)
                if closing := movements.get(entry["employee"]):
                    entry.update(effective_end=closing["effective_date"], end_movement=closing)
        for employee in row["occupants"]:
            if employee not in prior:
                entry = dict(employee=employee, started_at=timestamp, ended_at=None,
                             assigned_by=actor, ended_by=None, legacy=False)
                if opening := movements.get(employee):
                    entry.update(effective_start=opening["effective_date"], start_movement=opening)
                history.append(entry)
        row["assignment_history"] = history
    return rows
