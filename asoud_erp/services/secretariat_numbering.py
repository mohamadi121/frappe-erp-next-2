"""Numbering configuration only. Never allocates, reserves or advances a number."""

import hashlib
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from frappe.utils import get_datetime, get_system_timezone

from asoud_erp.asoud_erp.doctype.asoud_secretariat.asoud_secretariat import numbering_initial_abbreviation
from asoud_erp.asoud_erp.doctype.asoud_secretariat_numbering_settings.asoud_secretariat_numbering_settings import (
    DOCTYPE,
    numbering_write,
)
from asoud_erp.services.secretariat_numbering_rules import (
    MAX_START,
    SEPARATORS,
    abbreviation,
    jalali_year,
    samples,
    whole_number,
)
from asoud_erp.services.secretariat_register_edit import _actor
from asoud_erp.services.secretariat_registers import _detail_data, _parent, _register, _writable_parent
from asoud_erp.services.secretariat_scope import current_office
from asoud_erp.services.secretariats import _can_edit

PATTERN_FIELDS = ("register_abbreviation", "separator", "digit_width", "start_number")
SHARED = "numbering_abbreviation"
SAVEPOINT = "asoud_secretariat_numbering"


def _period(company):
    overrides = frappe.conf.get("asoud_secretariat_numbering_office_timezones") or {}
    zone = overrides.get(company) if isinstance(overrides, dict) else None
    source = "office_policy" if zone else None
    if not zone and frappe.db.get_value("Company", company, "country") == "Iran":
        site_zone = get_system_timezone()
        if site_zone == "Asia/Tehran":
            zone, source = site_zone, "iran_site_timezone"
    if not isinstance(zone, str) or not zone:
        return None, None, None
    try:
        ZoneInfo(zone)
        return jalali_year(datetime.now(timezone.utc), zone), zone, source
    except (ValueError, ZoneInfoNotFoundError):
        return None, None, None


def _known_period(company):
    year, zone, source = _period(company)
    if year is None:
        frappe.throw("منطقهٔ زمانی معتبر این دفتر مشخص نیست؛ تنظیمات دوره قابل ذخیره نیست.",
                     title="SECRETARIAT_NUMBERING_TIMEZONE_REQUIRED")
    return year, zone, source


def _row(register, year, *, lock=False):
    if year is None:
        return None
    name = frappe.db.get_value(DOCTYPE, {"register": register, "jalali_year": year}, "name", for_update=lock)
    return frappe.get_doc(DOCTYPE, name, for_update=lock) if name else None


def _revision(parent, register, period, clock):
    values = [parent.name, parent.modified, parent.get(SHARED), register.name, register.modified,
              period.name if period else None, period.modified if period else None, *clock]
    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()


def _context(parent, register, clock, row, *, decorate=True):
    year, zone, source = clock
    shared = parent.get(SHARED) or ""
    if row:
        values = {key: row.get(key) for key in PATTERN_FIELDS}
    else:
        previous = (frappe.db.get_value(DOCTYPE, {"register": register.name, "jalali_year": ("<", year)},
                                        "register_abbreviation", order_by="jalali_year desc") if year else None)
        values = dict(register_abbreviation=previous or "", separator="/", digit_width=4, start_number=1)
    effective = row.secretariat_abbreviation if row else shared
    can_prepare = _can_edit(parent, "numbering.configure")
    data = dict(year=year, timezone=zone, year_source=source, saved=row is not None,
                shared_abbreviation=effective, shared_locked=bool(shared),
                can_prepare=can_prepare, can_edit=bool(year and can_prepare),
                revision=_revision(parent, register, row, clock), **values,
                samples=(samples(year, effective, values["register_abbreviation"], values["separator"],
                                 values["digit_width"], values["start_number"]) if row else []))
    if decorate:
        return {**_detail_data(parent, register), **data}
    return data


def summary(company, register):
    if not frappe.db.table_exists(DOCTYPE):
        return None
    year, _, _ = _period(company)
    return year if year is not None and frappe.db.exists(DOCTYPE, {"register": register, "jalali_year": year}) else None


def context(company, secretariat_id, register_id):
    parent = _parent(company, secretariat_id)
    register = _register(parent, register_id)
    clock = _period(parent.company)
    return _context(parent, register, clock, _row(register.name, clock[0]))


def _values(parent, shared, register, separator, digits, start, *, effective=None):
    actual = effective or parent.get(SHARED)
    try:
        shared_value = abbreviation(shared) if shared else actual
        shared_value = abbreviation(shared_value or "")
    except ValueError:
        frappe.throw("علامت دبیرخانه باید ۱ تا ۱۰ حرف یا رقم و بدون جداکننده باشد.",
                     title="SECRETARIAT_NUMBERING_SHARED_INVALID")
    if actual and shared_value != actual:
        frappe.throw("علامت مشترک دبیرخانه از این فرم قابل تغییر نیست.",
                     title="SECRETARIAT_NUMBERING_SHARED_LOCKED")
    try:
        register_value = abbreviation(register)
    except ValueError:
        frappe.throw("علامت دفتر ثبت باید ۱ تا ۱۰ حرف یا رقم و بدون جداکننده باشد.",
                     title="SECRETARIAT_NUMBERING_REGISTER_INVALID")
    if separator not in SEPARATORS:
        frappe.throw("جداکنندهٔ شماره معتبر نیست.")
    try:
        width = whole_number(digits, 3, 6)
        first = whole_number(start, 1, MAX_START)
    except ValueError:
        frappe.throw("تعداد ارقام باید ۳ تا ۶ و شماره شروع عدد صحیح مثبت تا ۹۹۹۹۹۹۹۹۹ باشد.")
    return shared_value, dict(register_abbreviation=register_value, separator=separator,
                              digit_width=width, start_number=first)


def _check_year(year, expected):
    if year != expected:
        frappe.throw("دورهٔ شماره‌گذاری تغییر کرده است. دورهٔ جدید را دریافت و تنظیمات را بازبینی کنید.",
                     title="SECRETARIAT_NUMBERING_YEAR_CHANGED")


def preview(company, secretariat_id, register_id, year, shared, register_mark, separator, digits, start):
    parent = _writable_parent(company, secretariat_id, capability="numbering.configure")
    register = _register(parent, register_id)
    actual, _, _ = _known_period(parent.company)
    _check_year(actual, year)
    period = _row(register.name, year)
    symbol, values = _values(parent, shared, register_mark, separator, digits, start,
                              effective=period.secretariat_abbreviation if period else None)
    return dict(samples=samples(year, symbol, values["register_abbreviation"], separator,
                               values["digit_width"], values["start_number"]))


def _assert_namespace(parent, register, year, shared, mark):
    # Company row lock is already held. Use a current read, not a pre-lock snapshot.
    rows = frappe.db.sql("""
        select n.name, n.register, n.jalali_year, n.secretariat_abbreviation, n.register_abbreviation
        from `tabASOUD Secretariat Numbering Settings` n
        where n.company=%s and n.register<>%s
        order by n.jalali_year desc
        for update
    """, (parent.company, register.name), as_dict=True)
    latest = set()
    historical = []
    for row in rows:
        if row.register not in latest:
            latest.add(row.register)
            if (row.register_abbreviation == mark
                    and frappe.db.get_value("ASOUD Secretariat Register", row.register, "secretariat") == parent.name):
                frappe.throw("این علامت اختصاری قبلاً در یکی از دفاتر ثبت این دبیرخانه استفاده شده است.",
                             title="SECRETARIAT_NUMBERING_REGISTER_TAKEN")
        if row.jalali_year == year and row.secretariat_abbreviation == shared:
            if row.register_abbreviation == mark:
                _pattern_taken()
            historical.append(row.name)
    if historical:
        versions = frappe.db.sql(
            "select data from `tabVersion` where ref_doctype=%s and docname in %s for update",
            (DOCTYPE, tuple(historical)), as_dict=True)
        for version in versions:
            try:
                changes = json.loads(version.data).get("changed", [])
                if any(key == "register_abbreviation" and mark in (before, after) for key, before, after in changes):
                    _pattern_taken()
            except (AttributeError, ValueError, TypeError):
                frappe.throw("تاریخچهٔ الگو برای بررسی تداخل قابل خواندن نیست.")


def _pattern_taken():
    frappe.throw("این ترکیب علامت‌ها با الگوی دیگری در همین دفتر کار و دوره تداخل دارد.",
                 title="SECRETARIAT_NUMBERING_PATTERN_TAKEN")


def _verified_version(doc, expected):
    versions = frappe.get_all("Version", filters={"ref_doctype": doc.doctype, "docname": doc.name},
                              fields=["name", "data", "owner", "creation"],
                              order_by="creation desc, name desc", limit_page_length=1)
    if versions:
        row = versions[0]
        try:
            actual = {key: ("" if before is None else str(before), "" if after is None else str(after))
                      for key, before, after in json.loads(row.data).get("changed", []) if key in expected}
            wanted = {key: ("" if before is None else str(before), str(after))
                      for key, (before, after) in expected.items()}
            if row.owner == frappe.session.user and row.creation >= get_datetime(doc.modified) and actual == wanted:
                return row.name
        except (AttributeError, ValueError, TypeError):
            pass
    frappe.throw("تاریخچهٔ معتبر تنظیمات ثبت نشد؛ تغییری ذخیره نشد.",
                 title="SECRETARIAT_NUMBERING_HISTORY_FAILED")


def save(company, secretariat_id, register_id, year, revision, shared, register_mark, separator, digits, start):
    company = _writable_parent(company, secretariat_id, capability="numbering.configure").company
    frappe.db.savepoint(SAVEPOINT)
    try:
        # Company -> Secretariat -> Register -> Period. No shared global counter.
        frappe.db.get_value("Company", company, "name", for_update=True)
        parent = _writable_parent(company, secretariat_id, capability="numbering.configure", lock=True)
        register = _register(parent, register_id, lock=True)
        current_office(parent.company, "write", capability="numbering.configure")
        clock = _known_period(parent.company)
        _check_year(clock[0], year)
        row = _row(register.name, year, lock=True)
        symbol, values = _values(parent, shared, register_mark, separator, digits, start,
                                 effective=row.secretariat_abbreviation if row else None)
        changes = {key: (row.get(key), after) for key, after in values.items() if row and row.get(key) != after}
        if row and not changes:
            return _context(parent, register, clock, row)
        from asoud_erp.services.secretariat_letter_access import COMMUNICATION, ready

        if row and changes and ready() and frappe.db.exists(COMMUNICATION, {
                'letter_register': register.name, 'registration_year': year, 'official_number': ['is', 'set']}):
            frappe.throw('الگوی این دوره پس از نخستین ثبت رسمی قابل تغییر نیست.')
        if _revision(parent, register, row, clock) != revision:
            frappe.throw("تنظیمات یا مشخصات دفتر تغییر کرده است. آخرین نسخه را دریافت و بازبینی کنید.",
                         title="SECRETARIAT_NUMBERING_CONFLICT")
        _assert_namespace(parent, register, year, symbol, values["register_abbreviation"])
        shared_version = None
        if not parent.get(SHARED):
            taken = frappe.db.get_value(parent.doctype, {"company": parent.company, SHARED: symbol},
                                        "name", for_update=True)
            if taken:
                frappe.throw("این علامت اختصاری دبیرخانه در همین دفتر کار استفاده شده است.",
                             title="SECRETARIAT_NUMBERING_SHARED_TAKEN")
            before = parent.get(SHARED)
            parent.set(SHARED, symbol)
            with numbering_initial_abbreviation(parent):
                parent.save(ignore_permissions=True, ignore_version=False)
            shared_version = _verified_version(parent, {SHARED: (before, symbol)})
        if row:
            row.update(values)
            with numbering_write(row):
                row.save(ignore_permissions=True, ignore_version=False)
            _verified_version(row, changes)
        else:
            row = frappe.get_doc(doctype=DOCTYPE, company=parent.company, register=register.name,
                                 jalali_year=year, secretariat_abbreviation=symbol,
                                 shared_version=shared_version, **values)
            with numbering_write(row):
                row.insert(ignore_permissions=True)
        return _context(parent, register, clock, row)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except frappe.UniqueValidationError:
        frappe.db.rollback(save_point=SAVEPOINT)
        _pattern_taken()
    except Exception:
        frappe.db.rollback(save_point=SAVEPOINT)
        raise


def history(company, secretariat_id, register_id, start):
    if not 0 <= start <= 400:
        frappe.throw("شمارهٔ صفحهٔ تاریخچه معتبر نیست.")
    parent = _writable_parent(company, secretariat_id, capability="numbering.configure")
    register = _register(parent, register_id)
    periods = frappe.get_all(DOCTYPE, filters={"register": register.name, "company": parent.company},
                             fields=["name", "jalali_year", "owner", "creation", "modified", "shared_version"],
                             order_by="jalali_year desc", limit_page_length=51)
    partial = len(periods) > 50
    events = []
    by_id = {row.name: row for row in periods[:50]}
    versions = frappe.get_all("Version", filters={"ref_doctype": DOCTYPE, "docname": ("in", list(by_id))},
                              fields=["docname", "data", "owner", "creation"], limit_page_length=201,
                              order_by="creation desc, name desc") if by_id else []
    partial |= len(versions) > 200
    latest = {}
    for v in versions[:200]:
        latest.setdefault(v.docname, v.creation)
        try:
            changes = [dict(field=key, before=old, after=new) for key, old, new in
                       json.loads(v.data).get("changed", []) if key in PATTERN_FIELDS]
            if not changes:
                raise ValueError("missing change")
            events.append(dict(kind="numbering_edited", at=v.creation, user=v.owner,
                               year=by_id[v.docname].jalali_year, changes=changes))
        except (AttributeError, ValueError, TypeError):
            partial = True
    for row in by_id.values():
        if row.creation:
            events.append(dict(kind="numbering_created", at=row.creation, user=row.owner,
                               year=row.jalali_year, changes=[]))
        if row.modified != row.creation and (row.name not in latest or latest[row.name] < row.modified):
            partial = True
        if row.shared_version:
            v = frappe.db.get_value("Version", {"name": row.shared_version, "ref_doctype": parent.doctype,
                                               "docname": parent.name}, ["creation", "owner", "data"], as_dict=True)
            try:
                change = next((dict(field=key, before=old, after=new)
                               for key, old, new in json.loads(v.data).get("changed", []) if key == SHARED), None) if v else None
                if not change:
                    raise ValueError("missing shared change")
                events.append(dict(kind="numbering_shared", at=v.creation, user=v.owner,
                                   year=row.jalali_year, changes=[change]))
            except (AttributeError, ValueError, TypeError):
                partial = True
    events.sort(key=lambda event: event["at"], reverse=True)
    page = events[start:start + 20]
    for event in page:
        event["actor"] = _actor(event.pop("user"))
        event["at"] = str(event["at"])
    return dict(_detail_data(parent, register), events=page, partial=partial,
                next_start=start + 20 if start + 20 < len(events) else None)
