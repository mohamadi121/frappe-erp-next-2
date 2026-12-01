"""Pure rules for the HR review follow-up task (B-05).

An approved overtime or attendance-correction request that ends ``Needs Review`` must not stay
without an owner. The database work (creating the task, recording the outcome) lives in
``request_followup_runtime``. Documented in ``docs/api/form-execution.md``.
"""

import json

HR_REVIEW = "hr_review"
# The executors whose needs_review result must get an HR review task (B-05).
HR_REVIEW_KINDS = {"overtime", "attendance_correction"}
TITLE = "بررسی منابع انسانی"
REASON_LIMIT = 500
MARKER = "followup"
ACTIVITY_TYPE = {HR_REVIEW: "HRReview"}
# The task is closed with these; the request itself stays ``Needs Review`` (the approval is not
# an operational result).
CLOSED = {
    "Completed": "نتیجهٔ بررسی منابع انسانی قبلاً ثبت شده است.",
    "Rejected": "نتیجهٔ بررسی منابع انسانی قبلاً ثبت شده است.",
    "Cancelled": "این وظیفه لغو شده است و نتیجهٔ بررسی قابل ثبت نیست.",
}
NO_OFFICER = "کارمند منابع انسانی برای این شرکت تعیین نشده است؛ پس از تعیین، دوباره تلاش کنید."


def hr_review_of(draft_json) -> dict | None:
    """The ``hr_review`` marker of a task's ``draft_json``, or None for any other task."""
    try:
        value = json.loads(draft_json) if isinstance(draft_json, str) and draft_json.strip() else None
    except ValueError:
        return None
    marker = value.get(MARKER) if isinstance(value, dict) else None
    if not isinstance(marker, dict) or marker.get("kind") != HR_REVIEW:
        return None
    return marker


def marker(request_name: str, subject: str = "") -> dict:
    """The server-written marker stored in the task's ``draft_json``."""
    return {"kind": HR_REVIEW, "request": request_name,
            "subject": (subject or "").strip()[:140]}


def task_title(request_name: str, subject: str = "") -> str:
    subject = (subject or "").strip()
    return f"{TITLE}: {subject}"[:140] if subject else TITLE


def clean_review_reason(reason) -> str:
    text = reason.strip() if isinstance(reason, str) else ""
    if not text:
        raise ValueError("نتیجهٔ بررسی را بنویسید.")
    if len(text) > REASON_LIMIT:
        raise ValueError("نتیجهٔ بررسی نباید بیشتر از ۵۰۰ نویسه باشد.")
    return text


def closed_message(status: str) -> str | None:
    """The refusal for a task that is no longer open (None while it is open)."""
    return CLOSED.get(status)


def wants_hr_review(execution) -> bool:
    """Whether a form's ``execution`` block is one of the HR-review kinds (B-05)."""
    if not isinstance(execution, dict):
        return False
    return execution.get("kind") in HR_REVIEW_KINDS


def resolve_officer(candidates, requester: str) -> str | None:
    """The first valid HR officer, or None.

    ``candidates`` is the ordered list of enabled HR-Manager users that the request's company
    accepts (``company_access`` is the authority; the caller builds it). The requester is never
    assigned their own review, so a list holding only the requester yields None.
    """
    for user in candidates or []:
        if user and user != requester and user not in {"Guest", "Administrator"}:
            return user
    return None
