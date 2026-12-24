"""Iranian provinces and cities shipped with the app; the source is named in the file."""

import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "iran_geo.json"


@lru_cache(maxsize=1)
def iran_geo() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


_PERSIAN_ALPHABET = "آاأإبپتثجچحخدذرزژسشصضطظعغفقکگلمنوؤهةیئء"


def persian_order(text: str) -> list[int]:
    """Sort key: code point order puts پ, چ, ژ and گ after the other letters."""
    return [_PERSIAN_ALPHABET.index(c) + 1000 if c in _PERSIAN_ALPHABET else ord(c) for c in text]


@lru_cache(maxsize=1)
def _territory_names() -> dict:
    from babel import Locale

    return dict(Locale("fa").territories)


def country_label(country) -> str:
    """Persian name (CLDR, through Babel) of a stored Country id."""
    if not country:
        return ""
    import frappe

    code = frappe.db.get_value("Country", country, "code")
    return _territory_names().get((code or "").upper()) or country


def countries() -> list[dict]:
    import frappe

    names = _territory_names()
    result = [{"name": row.name, "country_name": row.country_name,
               "label": names.get((row.code or "").upper()) or row.country_name}
              for row in frappe.get_all("Country", fields=["name", "country_name", "code"],
                                        limit_page_length=0)]
    return sorted(result, key=lambda row: persian_order(row["label"]))
