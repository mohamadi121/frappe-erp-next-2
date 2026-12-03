"""Pure rules. No persistence, no clock source and no sequence allocation."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from asoud_erp.services.jalali import gregorian_to_jalali
from asoud_erp.services.secretariat_register_codes import canonical

MAX_START = 999_999_999
SEPARATORS = ("/", "-", ".")
_MARK = re.compile(r"[A-Z0-9آابپتثجچحخدذرزژسشصضطظعغفقکگلمنوهیءأإؤئۀ]{1,10}")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def abbreviation(value):
    value = canonical(value)
    if not _MARK.fullmatch(value):
        raise ValueError("abbreviation")
    return value


def whole_number(raw, minimum, maximum):
    value = str(raw).translate(_DIGITS)
    if not re.fullmatch(r"[0-9]{1,12}", value) or not minimum <= int(value) <= maximum:
        raise ValueError("integer")
    return int(value)


def jalali_year(instant: datetime, timezone: str):
    if instant.tzinfo is None:
        raise ValueError("instant requires timezone")
    return gregorian_to_jalali(instant.astimezone(ZoneInfo(timezone)).date())[0]


def samples(year, shared, register, separator, width, start):
    # Width is a minimum. Do not wrap, truncate, or go outside the safe range.
    return [separator.join((f"{year:04d}", shared, register, str(n).zfill(width)))
            for n in range(start, min(start + 3, MAX_START + 1))]
