"""The approved confidentiality level (PA-055) applied to request comments (F-6).

The same FULL/MASKED/NONE levels as ``request_access_policy`` decide what a viewer may
read and write in the request's free-comment thread:

- ``FULL``   — reads every comment and may add one.
- ``MASKED`` — reads only their own comments; the structure (who, when) of the others'
  comments is not part of the response at all. They may not add a new comment: earlier
  participation (a decision they made) does not keep the thread open for them.
- ``NONE``   — the caller denies the read and the write before this module is reached.

The functions are pure: the caller passes the level and the serialized rows and gets the
visible rows back, so the rule is testable without a site.
"""

from asoud_erp.services import request_access_policy as policy

#: The Persian error a MASKED viewer gets when they try to add a comment.
ADD_DENIED = "افزودن نظر به این درخواست برای شما مجاز نیست."


def visible_comments(level, user, comments) -> list:
    """The comment rows a viewer of ``level`` may see on a request.

    FULL sees every row. MASKED sees only the rows they wrote (``author`` == ``user``);
    another participant's comment is not in their authorized view. NONE sees nothing.
    Rows without an ``author`` are treated as not written by the viewer.
    """
    rows = list(comments or [])
    if level == policy.FULL:
        return rows
    if level == policy.MASKED:
        return [row for row in rows if (row.get("author") or "") == user]
    return []


def may_add_comment(level) -> bool:
    """Whether a viewer of ``level`` may add a comment: FULL only.

    A MASKED previous participant keeps reading their own comments but may not add a new
    one; a Claim alone is not participation at all (it never grants a level above NONE).
    """
    return level == policy.FULL
