"""The Persian message the first-office endpoint answers with when the error is not already Persian.

Pure on purpose: the app replaces an English-only 417 text with a generic sentence, so the server
has to decide here which errors keep their message and which ones point at a logged Error Log row.
"""

import re

_PERSIAN = re.compile(r"[؀-ۿ]")
SENTENCE = "ساخت دفتر انجام نشد. خطای سرور ثبت شد؛ کد پیگیری: "


def has_persian(text) -> bool:
    """True when ``text`` carries at least one Arabic/Persian script character (U+0600-U+06FF)."""
    return bool(_PERSIAN.search(text or ""))


def user_message(exc, log_name) -> str | None:
    """The message for ``exc``, or None when it must pass through unchanged.

    None means the error is a permission error (403) or already reads Persian; anything else is a
    server error the user cannot act on, answered with a Persian sentence naming the Error Log row.
    """
    import frappe

    if isinstance(exc, frappe.PermissionError):
        return None
    message = str(exc)
    if has_persian(message):
        return None
    return f"{SENTENCE}{log_name}"