"""ERPNext ``Bank`` as the single bank reference, seeded from ``iran_banks.json``.

The data set is compiled from public community and commercial lists (the URLs are
kept per value in the file). It is not confirmed by the central bank.
"""

import json
from pathlib import Path

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

DATA = Path(__file__).with_name("iran_banks.json")


def _field(fieldname, label, fieldtype, **extra):
    return {"fieldname": fieldname, "label": label, "fieldtype": fieldtype, "module": "ASOUD ERP", **extra}


CUSTOM_FIELDS = {
    "Bank": [
        _field("asoud_key", "ASOUD Key", "Data", unique=1, read_only=1, no_copy=1),
        _field("asoud_name_en", "English Name", "Data"),
        _field("asoud_iban_code", "IBAN Bank Code", "Data"),
        _field("asoud_card_bins", "Card Prefixes", "Small Text"),
        _field("asoud_former_names", "Former Names", "Small Text"),
        _field("asoud_active", "Active", "Check", default="1"),
        _field("asoud_merged_into", "Merged Into", "Link", options="Bank"),
        _field("asoud_account_lengths", "Documented Account Number Lengths", "Data"),
        _field("asoud_data_confidence", "Data Confidence", "Data", read_only=1),
        _field("asoud_data_source", "Data Source", "Small Text", read_only=1),
    ],
    # permlevel 1 keeps the full values out of generic Employee reads.
    "Employee": [
        _field("asoud_card_number", "Bank Card Number", "Data", insert_after="iban", permlevel=1, no_copy=1),
        _field("asoud_account_holder", "Bank Account Holder", "Data", insert_after="asoud_card_number",
               permlevel=1, no_copy=1),
    ],
}


def load_data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _key(name) -> str:
    text = str(name or "").replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    words = [word for word in text.casefold().split() if word not in {"بانک", "مؤسسه", "موسسه", "اعتباری", "bank"}]
    if len(words) > 1 and words[-1] in {"ایران", "iran"}:
        words.pop()
    return "".join(words)


def _values(bank: dict, overrides: list, retrieved: str) -> dict:
    code = bank.get("iban_code") or {}
    bins = [row["value"] for row in bank.get("card_bins") or [] if row.get("use_for_detection")]
    bins += [row["prefix"] for row in overrides if row["bank"] == bank["key"]]
    lengths = bank.get("account_number_lengths") or []
    return {
        "asoud_name_en": bank.get("name_en"),
        "asoud_iban_code": code.get("value"),
        "asoud_card_bins": "\n".join(dict.fromkeys(bins)),
        "asoud_former_names": "\n".join(bank.get("former_names") or []),
        "asoud_account_lengths": ",".join(str(length) for length in lengths),
        "asoud_data_confidence": code.get("confidence"),
        "asoud_data_source": f"{bank.get('source_url') or ''}\n{retrieved} (not confirmed by the central bank)",
    }


def ensure_banks() -> None:
    """Idempotent. Adopts existing rows; never renames or deletes, fills only empty fields."""
    if not frappe.db.exists("DocType", "Bank"):
        return
    # Only when a column is missing: schema changes commit the open transaction.
    if any(not frappe.db.has_column(doctype, field["fieldname"])
           for doctype, fields in CUSTOM_FIELDS.items() for field in fields):
        create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
    data = load_data()
    existing = frappe.get_all("Bank", fields=["name", "asoud_key"], order_by="creation asc", limit_page_length=0)
    by_key = {row.asoud_key: row.name for row in existing if row.asoud_key}
    by_name = {}
    for row in existing:
        if not row.asoud_key:
            by_name.setdefault(_key(row.name), row.name)
    names = {}
    for bank in data["banks"]:
        key = bank["key"]
        name = by_key.get(key)
        adopted = not name
        if not name:
            candidates = [bank["name_fa"], bank["name_en"], *(bank.get("former_names") or [])]
            name = next((by_name.pop(_key(text)) for text in candidates if _key(text) in by_name), None)
        values = _values(bank, data.get("bin_overrides") or [], data["retrieved"])
        if not name:
            name = frappe.get_doc({"doctype": "Bank", "bank_name": bank["name_fa"], "asoud_key": key,
                                   "asoud_active": 0 if bank["active"] is False else 1,
                                   **values}).insert(ignore_permissions=True).name
        else:
            stored = frappe.db.get_value("Bank", name, list(values), as_dict=True)
            updates = {field: value for field, value in values.items() if value and not stored.get(field)}
            if adopted:
                updates.update(asoud_key=key, asoud_active=0 if bank["active"] is False else 1)
            if updates:
                frappe.db.set_value("Bank", name, updates)
        names[key] = name
    for bank in data["banks"]:
        if bank.get("merged_into") and not frappe.db.get_value("Bank", names[bank["key"]], "asoud_merged_into"):
            frappe.db.set_value("Bank", names[bank["key"]], "asoud_merged_into", names[bank["merged_into"]])


def banks() -> dict:
    """Every Bank row (also ones added by hand), keyed by name, for validation and pickers."""
    if not frappe.db.has_column("Bank", "asoud_key"):
        return {}
    rows = frappe.get_all("Bank", fields=["name", *(field["fieldname"] for field in CUSTOM_FIELDS["Bank"])],
                          order_by="name", limit_page_length=0)
    return {row.name: {
        "id": row.name, "label": row.name, "key": row.asoud_key or "", "name_en": row.asoud_name_en or "",
        "iban_code": row.asoud_iban_code or "",
        "card_bins": (row.asoud_card_bins or "").split(),
        "former_names": [line for line in (row.asoud_former_names or "").splitlines() if line.strip()],
        # A hand-made row has no key; its unchecked box does not mean "merged".
        "active": bool(row.asoud_active) or not row.asoud_key,
        "merged_into": row.asoud_merged_into or None,
        "account_lengths": [int(x) for x in (row.asoud_account_lengths or "").split(",") if x.strip().isdigit()],
        "data_confidence": row.asoud_data_confidence or None,
    } for row in rows}
