"""Canonical identity codes without changing any legacy stored value."""

import re
import unicodedata

MAX_LENGTH = 140  # Frappe Data fields in the existing register DocType
PREFIX = {"Incoming": "IN", "Outgoing": "OUT"}
SPACE = " \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"
TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يىكabcdefghijklmnopqrstuvwxyz",
    "01234567890123456789ییکABCDEFGHIJKLMNOPQRSTUVWXYZ",
)
CODE = re.compile(r"[A-Z0-9آابپتثجچحخدذرزژسشصضطظعغفقکگلمنوهیءأإؤئۀ-]+")


def canonical(value):
    return value.strip(SPACE).translate(TRANSLATION)


def valid_code(value):
    return 0 < len(value) <= MAX_LENGTH and bool(CODE.fullmatch(value)) and bool(value.strip("-"))


def valid_name(value):
    return (0 < len(value.strip(SPACE + "\u200c")) <= MAX_LENGTH and len(value) <= MAX_LENGTH
            and all(char == "\u200c" or unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                    for char in value))


def suggest(register_type, occupied):
    occupied = {canonical(code) for code in occupied}
    prefix = PREFIX[register_type]
    for number in range(1, len(occupied) + 2):
        value = f"{prefix}-{number:02d}"
        if value not in occupied:
            return value
    raise AssertionError("unreachable: there are more candidates than occupied codes")
