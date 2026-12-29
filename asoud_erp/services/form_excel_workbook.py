"""Versioned XLSX codec for general form definitions; no database access."""

import json
import math
import re
import zipfile
from collections import defaultdict
from decimal import Decimal
from io import BytesIO
from xml.etree import ElementTree

MAX_BYTES = 5 * 1024 * 1024
MAX_XML_BYTES = 30 * 1024 * 1024
MAX_ROWS = 20_000
PROFILES = {"0.2": "request_draft_only", "0.3": "general_draft_only", "0.4": "hr_and_general_draft_only"}
GENERAL_KINDS = ("Request", "Document")
HR_FAMILIES = ("contract", "salary", "certificate", "introduction", "hiring")
TABS = {
    "راهنما": "topic note",
    "Manifest": "schema_id revision profile source_kind source_sha256 origin_ticket",
    "Forms": "form_ref seq kind title schema_version module rules_state attrs_json",
    "Sections": "form_ref section_id seq title attrs_json",
    "Fields": "form_ref section_id field_key seq field_type label source default_source required default_json "
              "columns_state options_state attrs_json",
    "Columns": "form_ref table_key column_key seq field_type label source default_source required default_json "
               "options_state attrs_json",
    "Options": "form_ref owner_kind field_key column_key option_id seq label",
    "Rules": "form_ref seq target action join conditions_json",
    "Bindings": "form_ref property value_json workflow_choice",
    "Dictionary": "category key label allowed evidence",
}
TABS = {name: columns.split() for name, columns in TABS.items()}
LIMITS = {"Forms": 50, "Sections": 1500, "Fields": 5000, "Columns": MAX_ROWS,
          "Options": MAX_ROWS, "Rules": 5000, "Bindings": 150}
LABELS = dict(zip(
    "topic note schema_id revision profile source_kind source_sha256 origin_ticket form_ref seq kind title "
    "schema_version module rules_state attrs_json section_id field_key field_type label source default_source "
    "required default_json columns_state options_state table_key column_key owner_kind option_id target action "
    "join conditions_json property value_json workflow_choice category key allowed evidence".split(),
    ("موضوع|توضیح|شناسه استاندارد|نسخه اکسل|نمایه|نوع مبدأ|اثر انگشت مبدأ|رسید منشأ|شناسه فرم|ترتیب|نوع فرم|عنوان|"
     "نسخهٔ شِما|ماژول|آرایه قواعد|تنظیمات تکمیلی|کلید بخش|کلید فیلد|نوع فیلد|برچسب|منبع|پیش‌فرض سیستمی|"
     "اجباری|پیش‌فرض JSON|آرایه ستون‌ها|آرایه گزینه‌ها|کلید جدول|کلید ستون|نوع والد|شناسه گزینه|هدف|عمل قاعده|"
     "ترکیب|شرط‌های JSON|تنظیم اتصال|مقدار JSON|روش گردش‌کار|دسته|کلید|قواعد|مرجع").split("|"), strict=True,
))
MODULES = "HR Finance Sales Selling Stock Admin Purchase Manufacturing Projects IT General".split()
KINDS = "Text LongText Integer Decimal Money Date Time DateTime Select MultiSelect Boolean Checkbox Link Table Formula Display Rating File Image Signature Barcode Schedule".split()
SOURCES = ("Employee|Customer|Supplier|Item|Warehouse|Account|Cost Center|Project|Department|Attendance|"
           "Shift Type|Leave Type|Training Event|Asset").split("|")
DEFAULTS = "user company today employee department designation joining_date employee_number default_shift contract_start".split()
MODES = {"Fixed": "Fixed", "Conditional": "Conditional", "RecordOnly": "RecordOnly",
         "legacy_null": None, "legacy_empty": ""}
CHOICES = {
    "kind": ["Request"], "module": MODULES, "field_type": KINDS, "source": SOURCES, "default_source": DEFAULTS,
    "rules_state": ["list"], "columns_state": ["list"], "options_state": ["list"],
    "owner_kind": ["Field", "Column"], "action": ["visible", "required", "readonly"], "join": ["and", "or"],
    "property": ["access", "workflow", "workflow_mode"], "workflow_choice": list(MODES),
}
DICTIONARY_LABELS = {
    "Text": "متن کوتاه", "LongText": "متن بلند", "Integer": "عدد صحیح", "Decimal": "عدد اعشاری",
    "Money": "مبلغ", "Date": "تاریخ", "Time": "زمان", "DateTime": "تاریخ و زمان", "Select": "تک‌انتخاب",
    "MultiSelect": "چندانتخاب", "Boolean": "بله یا خیر", "Checkbox": "چک‌باکس", "Link": "پیوند رکورد",
    "Table": "جدول تکرارشونده", "Formula": "فرمول آسود", "Display": "نمایشی", "Rating": "امتیاز",
    "File": "فایل", "Image": "تصویر", "Signature": "امضا", "Barcode": "بارکد", "Schedule": "برنامه شیفت",
    "Employee": "پرسنل", "Customer": "مشتری", "Supplier": "تأمین‌کننده", "Item": "کالا", "Warehouse": "انبار",
    "Account": "حساب", "Cost Center": "مرکز هزینه", "Project": "پروژه", "Department": "واحد سازمانی",
    "Attendance": "تردد", "Shift Type": "نوع شیفت", "Leave Type": "نوع مرخصی", "Training Event": "دوره آموزشی",
    "Asset": "دارایی", "HR": "منابع انسانی", "Finance": "مالی", "Sales": "فروش", "Selling": "فروش",
    "Stock": "انبار", "Admin": "اداری", "Purchase": "خرید", "Manufacturing": "تولید", "Projects": "پروژه‌ها",
    "IT": "فناوری اطلاعات", "General": "عمومی", "Fixed": "گردش‌کار مشخص", "Conditional": "گردش‌کار شرطی",
    "RecordOnly": "فقط ثبت", "legacy_null": "تهی صریح", "legacy_empty": "رشته خالی", "Request": "درخواست",
    "Document": "سند عمومی",
}
BINDINGS = tuple(CHOICES["property"])
FORM_ATTRS = set("format description color icon layout usage category execution target hr_template".split())
SECTION_ATTRS = set("description icon color background_color collapsible collapsed hr_settings".split())
FIELD_ATTRS = set(
    ("help format min max min_length max_length min_rows max_rows style span readonly hidden visible sensitive unique "
     "icon color placeholder exclude_self link_filter fetch_from formula compare template_body time_after "
     "time_after_message after_or_equal after_or_equal_message before_or_equal before_or_equal_message not_equal "
     "not_equal_message next_day_allowed from_field to_field schedule_of max_mb max_files extensions error_message "
     "workflow_key execution_key native_key hr_settings").split()
)
COLUMN_ATTRS = FIELD_ATTRS - {"min_rows", "max_rows", "schedule_of", "from_field", "to_field", "template_body"}
KEY = re.compile(r"[a-z][a-z0-9_]{0,59}")
REF = re.compile(r"[a-z][a-z0-9_-]{0,59}")
PART = re.compile(
    r"(?:\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core)\.xml|"
    r"xl/(?:workbook|styles|sharedStrings)\.xml|xl/_rels/workbook\.xml\.rels|xl/theme/theme[0-9]+\.xml|"
    r"xl/worksheets/(?:sheet[0-9]+\.xml|_rels/sheet[0-9]+\.xml\.rels)|xl/tables/table[0-9]+\.xml)"
)
FORBIDDEN_XML = {"f", "definedName", "oleObject", "externalLink", "control", "ext", "dataTable"}
ALLOWED_RELATIONS = {"officeDocument", "core-properties", "extended-properties", "worksheet",
                     "styles", "theme", "sharedStrings", "table"}


class WorkbookError(ValueError):
    def __init__(self, message, sheet="Manifest", row=7, column=""):
        super().__init__(message)
        self.details = {"sheet": sheet, "row": row, "column": column, "message": message}


def _error(record, column, message):
    raise WorkbookError(message, record.get("_sheet", "Forms"), record.get("_row", 7), column)


def _is_filter_name(elem, part):
    if part != "xl/workbook.xml" or elem.get("name") != "_xlnm._FilterDatabase":
        return False
    expected = re.fullmatch(r"'?([A-Za-z]+)'?!\$B\$6:\$([A-Z]+)\$([0-9]+)", elem.text or "")
    if not expected or expected[1] not in LIMITS:
        return False
    from openpyxl.utils import get_column_letter

    return expected[2] == get_column_letter(len(TABS[expected[1]]) + 1) and 7 <= int(expected[3]) <= 6 + LIMITS[expected[1]]


def _inspect_package(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise WorkbookError("اندازه فایل اکسل بیش از حد مجاز است.")
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            parts = archive.infolist()
            names = {p.filename for p in parts}
            if (len(parts) != len(names) or len(parts) > 85 or sum(p.file_size for p in parts) > MAX_XML_BYTES
                    or not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(names)):
                raise WorkbookError("ساختار یا اندازه بسته اکسل مجاز نیست.")
            for part in parts:
                if not PART.fullmatch(part.filename) or part.flag_bits & 1:
                    raise WorkbookError("فایل حاوی بخش یا قابلیت غیرمجاز است.")
                payload = archive.read(part)
                if b"\x00" in payload or re.search(br"<!\s*(DOCTYPE|ENTITY)", payload, re.I):
                    raise WorkbookError("ساختار XML اکسل مجاز نیست.")
                if not part.filename.endswith(".rels"):
                    root = ElementTree.fromstring(payload)
                    for elem in root.iter():
                        local = elem.tag.rsplit("}", 1)[-1]
                        if local == "definedName" and _is_filter_name(elem, part.filename):
                            continue
                        if local in FORBIDDEN_XML or (local == "c" and elem.get("t") == "e"):
                            raise WorkbookError("فرمول سلول، خطای اکسل یا کنترل غیرمجاز یافت شد.")
                else:
                    for elem in ElementTree.fromstring(payload):
                        target = elem.get("Target", "")
                        relationship = elem.get("Type", "")
                        recognized = relationship.startswith(
                            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
                        ) or relationship == "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
                        if (elem.get("TargetMode") or not target or target.startswith("//") or ":" in target
                                or "\\" in target or not recognized
                                or relationship.rsplit("/", 1)[-1] not in ALLOWED_RELATIONS):
                            raise WorkbookError("پیوند خارجی یا نوع رابطه غیرمجاز است.")
    except (zipfile.BadZipFile, ElementTree.ParseError, OSError, RuntimeError, NotImplementedError) as error:
        if isinstance(error, WorkbookError):
            raise
        raise WorkbookError("فایل اکسل معتبر نیست.") from error


def _json_text(value, rec, column, kind=None):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError
        return result

    def number(token):
        decimal = Decimal(token)
        result = float(decimal)
        if not math.isfinite(result) or Decimal(str(result)) != decimal or (not result and decimal.is_signed()):
            raise ValueError
        return result

    def integer(token):
        value = int(token)
        if not -(2**53 - 1) <= value <= 2**53 - 1 or token == "-0":
            raise ValueError
        return value

    try:
        if not isinstance(value, str) or len(value) > 32767:
            raise ValueError
        result = json.loads(value, object_pairs_hook=pairs, parse_float=number, parse_int=integer,
                            parse_constant=number)
        if kind is not None and not isinstance(result, kind):
            raise ValueError
        # Bound nested containers and reject non-scalar UTF-8 before Frappe encodes the result.
        pending = [(result, 0)]
        while pending:
            item, depth = pending.pop()
            if depth > 32:
                raise ValueError
            if isinstance(item, dict):
                pending.extend((k, depth + 1) for k in item)
                pending.extend((v, depth + 1) for v in item.values())
            elif isinstance(item, list):
                pending.extend((v, depth + 1) for v in item)
            elif isinstance(item, str):
                item.encode("utf-8")
        return result
    except (ValueError, ArithmeticError, RecursionError, UnicodeError):
        _error(rec, column, "JSON نامعتبر، تکراری یا غیرقابل بازسازی است.")


def _attrs(rec, keys):
    if "attrs_json" not in rec:
        return {}
    data = _json_text(rec["attrs_json"], rec, "attrs_json", dict)
    if set(data) - keys:
        _error(rec, "attrs_json", "تنظیم ناشناخته یا دارای ستون جداگانه است.")
    return data


def _text(rec, key, *, pattern=None):
    value = rec.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 140 or (pattern and not pattern.fullmatch(value)):
        _error(rec, key, "مقدار متنی یا شناسه معتبر نیست.")
    return value


def _ordered(rows):
    for row in rows:
        if type(row.get("seq")) is not int or row["seq"] < 1:
            _error(row, "seq", "ترتیب باید عدد صحیح مثبت باشد.")
    ordered = sorted(rows, key=lambda x: x["seq"])
    for i, row in enumerate(ordered, 1):
        if row["seq"] != i:
            _error(row, "seq", "شماره ترتیب باید پیوسته و بدون تکرار باشد.")
    return ordered


def _array(rec, state, rows):
    if state not in rec:
        if rows:
            _error(rec, state, "برای ردیف‌های فرزند وضعیت آرایه را انتخاب کنید.")
        return None
    if rec[state] != "list":
        _error(rec, state, "وضعیت آرایه نامعتبر است.")
    return _ordered(rows)


def _uniques(rows, keys):
    seen = set()
    for r in rows:
        key = tuple(r.get(k) for k in keys)
        if key in seen:
            _error(r, keys[-1], "شناسه در محدوده والد تکراری است.")
        seen.add(key)


def _groups(rows, keys):
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(r.get(k) for k in keys)].append(r)
    return groups


def _restore(rows, kinds):
    form, sections, fields, cols, opts, rules, links = [rows[k] for k in LIMITS]
    for tab in LIMITS:
        for r in rows[tab]:
            _text(r, "form_ref", pattern=REF)
            for key, values in CHOICES.items():
                # Module is editable; the row kind is checked against the Manifest profile below.
                if key not in {"module", "kind"} and key in r and r[key] not in values:
                    _error(r, key, "این گزینه در استاندارد مجاز نیست.")
            for key in ("section_id", "field_key", "table_key", "column_key", "target"):
                if key in r:
                    _text(r, key, pattern=KEY)
    _uniques(form, ("form_ref",))
    _uniques(sections, ("form_ref", "section_id"))
    _uniques(fields, ("form_ref", "field_key"))
    _uniques(cols, ("form_ref", "table_key", "column_key"))
    _uniques(opts, ("form_ref", "owner_kind", "field_key", "column_key", "option_id"))
    _uniques(links, ("form_ref", "property"))
    form_ids = {f["form_ref"] for f in form}
    sec_ids = {(r["form_ref"], _text(r, "section_id", pattern=KEY)) for r in sections}
    field_map = {(r["form_ref"], _text(r, "field_key", pattern=KEY)): r for r in fields}
    col_map = {(r["form_ref"], _text(r, "table_key", pattern=KEY), _text(r, "column_key", pattern=KEY)): r for r in cols}
    for r in sections + fields + cols + opts + rules + links:
        if r["form_ref"] not in form_ids:
            _error(r, "form_ref", "فرم والد پیدا نشد.")
    for r in fields:
        if (r["form_ref"], r.get("section_id")) not in sec_ids:
            _error(r, "section_id", "بخش والد پیدا نشد.")
    for r in cols:
        parent = field_map.get((r["form_ref"], r["table_key"]))
        if not parent or parent.get("field_type") != "Table":
            _error(r, "table_key", "والد ستون باید جدول همان فرم باشد.")
    for r in opts:
        p = (r["form_ref"], r.get("field_key"))
        parent = (col_map.get((*p, r.get("column_key"))) if r.get("owner_kind") == "Column"
                  else field_map.get(p) if r.get("owner_kind") == "Field" and "column_key" not in r else None)
        if not parent or parent.get("field_type") not in {"Select", "MultiSelect"}:
            _error(r, "owner_kind", "فیلد انتخابی والد گزینه معتبر نیست.")
    s_by = _groups(sections, ("form_ref",))
    f_by = _groups(fields, ("form_ref", "section_id"))
    c_by = _groups(cols, ("form_ref", "table_key"))
    o_by = _groups(opts, ("form_ref", "field_key", "column_key"))
    r_by = _groups(rules, ("form_ref",))
    b_by = _groups(links, ("form_ref",))

    def field(row, *, column=False):
        fid = row["form_ref"]
        key = row["column_key" if column else "field_key"]
        result = {"key": key, "type": _text(row, "field_type"), "label": _text(row, "label")}
        result.update(_attrs(row, COLUMN_ATTRS if column else FIELD_ATTRS))
        for name in ("source", "default_source", "required"):
            if name in row:
                result[name] = row[name]
        if "required" in row and type(row["required"]) is not bool:
            _error(row, "required", "مقدار باید بولی اکسل باشد، نه متن.")
        if "default_json" in row:
            result["default"] = _json_text(row["default_json"], row, "default_json")
        choices = _array(row, "options_state", o_by[(fid, row.get("table_key") if column else key, key if column else None)])
        if choices is not None:
            result["options"] = [{"id": _text(x, "option_id"), "label": _text(x, "label")} for x in choices]
        if not column:
            children = _array(row, "columns_state", c_by[(fid, key)])
            if children is not None:
                result["columns"] = [field(c, column=True) for c in children]
        return result

    output = []
    for r in _ordered(form):
        fid = r["form_ref"]
        if r.get("kind") not in kinds:
            _error(r, "kind", "نوع تعریف در این نسخه پشتیبانی نمی‌شود؛ قالب تخصصی قابل ورود نیست.")
        if "schema_version" in r and (type(r["schema_version"]) is not int or r["schema_version"] not in (1, 2)):
            _error(r, "schema_version", "نسخهٔ شِما معتبر نیست.")
        schema = {"kind": r["kind"], "title": _text(r, "title"), **_attrs(r, FORM_ATTRS)}
        if "schema_version" in r:
            schema["schema_version"] = r["schema_version"]
        if "module" in r:
            schema["module"] = _text(r, "module")
        schema["sections"] = [
            {"id": s["section_id"], "title": _text(s, "title"), **_attrs(s, SECTION_ATTRS),
             "fields": [field(f) for f in _ordered(f_by[(fid, s["section_id"])])]}
            for s in _ordered(s_by[(fid,)])
        ]
        rr = _array(r, "rules_state", r_by[(fid,)])
        if rr is not None:
            schema["rules"] = [
                {"target": _text(x, "target", pattern=KEY), "action": _text(x, "action"), "join": _text(x, "join"),
                 "conditions": _json_text(x.get("conditions_json"), x, "conditions_json", list)} for x in rr
            ]
        for b in b_by[(fid,)]:
            prop = _text(b, "property")
            if prop == "workflow_mode":
                if "value_json" in b or b.get("workflow_choice") not in MODES:
                    _error(b, "workflow_choice", "روش گردش‌کار فقط در ستون مخصوص آن وارد شود.")
                schema[prop] = MODES[b["workflow_choice"]]
            else:
                if "workflow_choice" in b:
                    _error(b, "workflow_choice", "این ستون فقط برای ردیف روش گردش‌کار است.")
                schema[prop] = _json_text(b.get("value_json"), b, "value_json", dict if prop == "access" else None)
        output.append({"ref": fid, "row": r["_row"], "schema": schema})
    return output


def read_workbook(raw):
    """Reconstruct without formula execution; caller must validate scope and Frappe schema."""
    from openpyxl import load_workbook

    _inspect_package(raw)
    try:
        book = load_workbook(BytesIO(raw), read_only=True, keep_links=False, data_only=False)
    except (ValueError, KeyError, TypeError, IndexError, OSError, ElementTree.ParseError) as error:
        raise WorkbookError("خواندن فایل اکسل ناموفق بود.") from error
    try:
        if set(book.sheetnames) != set(TABS) or len(book.sheetnames) != len(TABS):
            raise WorkbookError("نام یا تعداد شیت‌ها با نسخه ۰٫۲ سازگار نیست.")
        rows = {}
        for name, headers in TABS.items():
            sheet = book[name]
            # Do not let an advertised worksheet dimension hide real cells.
            sheet.reset_dimensions()
            rows[name] = []
            for i, vals in enumerate(sheet.iter_rows(min_row=5, values_only=True), 5):
                vals = tuple(vals)
                if i == 5:
                    if list(vals[1:1 + len(headers)]) != headers or vals[:1] not in ((), (None,)) or any(
                        x is not None for x in vals[1 + len(headers):]
                    ):
                        raise WorkbookError("سربرگ فنی شیت تغییر کرده است.", name, 5)
                elif i > 6 and any(x is not None for x in vals) and name not in ("Dictionary", "راهنما"):
                    if vals[0] is not None or any(x is not None for x in vals[1 + len(headers):]):
                        raise WorkbookError("داده‌ای خارج از ستون‌های استاندارد وجود دارد.", name, i)
                    if i > 6 + LIMITS.get(name, 1):
                        raise WorkbookError("ردیف خارج از محدوده مجاز است.", name, i)
                    rows[name].append({"_sheet": name, "_row": i,
                                       **{k: v for k, v in zip(headers, vals[1:]) if v is not None}})
                if i > MAX_ROWS + 6:
                    raise WorkbookError("محدوده ردیف شیت بیش از حد مجاز است.", name, i)
            if i < 5:
                raise WorkbookError("سربرگ فنی پیدا نشد.", name, 5)
        if sum(len(rows[n]) for n in LIMITS) > MAX_ROWS or len(rows["Manifest"]) != 1:
            raise WorkbookError("تعداد ردیف‌ها یا مشخصات فایل معتبر نیست.")
        metadata = {k: v for k, v in rows["Manifest"][0].items() if not k.startswith("_")}
        version = metadata.get("revision")
        if (metadata.get("schema_id") != "ASOUD-FORM-XLSX" or version not in PROFILES
                or metadata.get("profile") != PROFILES[version]):
            raise WorkbookError("نسخه یا نمایه استاندارد اکسل پشتیبانی نمی‌شود.")
        return metadata, _restore(rows, GENERAL_KINDS if version in ("0.3", "0.4") else ("Request",))
    finally:
        book.close()


def _encoded(forms):
    rows = {name: [] for name in TABS}

    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    def attrs(value, known, allowed, tab):
        extra = {k: v for k, v in value.items() if k not in known}
        if set(extra) - allowed:
            raise WorkbookError("این تعریف تنظیمی دارد که در نسخهٔ اکسل بدون اتلاف منتقل نمی‌شود.", tab, 7, "attrs_json")
        return {"attrs_json": compact(extra)} if extra else {}

    def state(value, k):
        if k not in value:
            return {}
        if not isinstance(value[k], list):
            raise WorkbookError("آرایه تعریف‌شده معتبر نیست.", "Forms")
        return {k + "_state": "list"}

    def encode_field(form_ref, field_key, f, scope, column_key=None):
        common = ("key", "label", "type", "source", "default_source", "required", "default", "options")
        tab = "Columns" if column_key is not None else "Fields"
        row = {
            "form_ref": form_ref, "field_type": f["type"], "label": f["label"], **scope,
            **({"table_key": field_key, "column_key": column_key} if column_key else {"field_key": field_key}),
            **{k: f[k] for k in ("source", "default_source", "required") if k in f},
            **({"default_json": compact(f["default"])} if "default" in f else {}),
            **state(f, "options"),
            **(state(f, "columns") if not column_key else {}),
            **attrs(f, (*common, "columns") if not column_key else common,
                    COLUMN_ATTRS if column_key else FIELD_ATTRS, tab),
        }
        rows[tab].append(row)
        for i, opt in enumerate(f.get("options", []), 1):
            if set(opt) != {"id", "label"}:
                raise WorkbookError("ویژگی گزینه با این نسخهٔ اکسل سازگار نیست.", "Options")
            rows["Options"].append(
                {"form_ref": form_ref, "field_key": field_key, "column_key": column_key,
                 "owner_kind": "Column" if column_key else "Field", "option_id": opt["id"],
                 "label": opt["label"], "seq": i}
            )
        for i, child in enumerate(f.get("columns", []), 1):
            encode_field(form_ref, field_key, child, {"seq": i}, child["key"])

    for i, item in enumerate(forms, 1):
        form_ref, f = item["ref"], item["schema"]
        rows["Forms"].append(
            {"form_ref": form_ref, "seq": i, **{k: f[k] for k in ("kind", "title", "schema_version", "module") if k in f},
             **state(f, "rules"),
             **attrs(f, ("kind", "title", "schema_version", "module", "rules", "sections", *BINDINGS),
                     FORM_ATTRS, "Forms")}
        )
        for p in BINDINGS:
            if p not in f:
                continue
            row = {"form_ref": form_ref, "property": p}
            if p == "workflow_mode":
                row["workflow_choice"] = next((k for k, v in MODES.items() if f[p] == v), None)
            else:
                row["value_json"] = compact(f[p])
            rows["Bindings"].append(row)
        for j, r in enumerate(f.get("rules", []), 1):
            if set(r) != {"target", "action", "join", "conditions"}:
                raise WorkbookError("ویژگی قاعده با این نسخهٔ اکسل سازگار نیست.", "Rules")
            rows["Rules"].append(
                {"form_ref": form_ref, "seq": j, **{k: r[k] for k in ("target", "action", "join")},
                 "conditions_json": compact(r["conditions"])}
            )
        for j, s in enumerate(f["sections"], 1):
            rows["Sections"].append(
                {"form_ref": form_ref, "section_id": s["id"], "title": s["title"], "seq": j,
                 **attrs(s, ("id", "title", "fields"), SECTION_ATTRS, "Sections")}
            )
            for position, child in enumerate(s["fields"], 1):
                encode_field(form_ref, child["key"], child, {"section_id": s["id"], "seq": position})
    return rows


def catalog_rows(constants, targets=(), children=()):
    """Definition metadata only, supplied by the deployed form schema or its source fixture."""
    for category, key in (("عملگر فرمول", "FORMULAS"), ("عملگر شرط", "OPERATORS"),
                          ("حالت دسترسی", "ACCESS_MODES")):
        for value in sorted(constants.get(key, ("all", "roles", "departments", "and", "or"))):
            yield {"category": category, "key": value, "label": DICTIONARY_LABELS.get(value, value),
                   "allowed": "طبق اعتبارسنجی همین نسخه", "evidence": "فرم‌ساز آسود"}
    for category, key in (("فیلد وابسته", "FETCH_ATTRIBUTES"), ("فیلتر منبع", "LINK_FILTERS")):
        for source, keys in sorted(constants[key].items()):
            for value in sorted(keys):
                yield {"category": f"{category} {source}", "key": value, "label": value,
                       "allowed": "بدون مقدار یا رکورد عملیاتی", "evidence": "فرم‌ساز آسود"}
    for target, keys in sorted(dict(targets).items()):
        yield {"category": "مقصد سند عمومی", "key": target, "label": target,
               "allowed": "Forms.attrs_json.target", "evidence": "نگاشت استاندارد سند"}
        for value in sorted(keys):
            yield {"category": f"فیلد {target}", "key": value, "label": value,
                   "allowed": "Fields.attrs_json.native_key", "evidence": "نگاشت استاندارد سند"}
            for child in sorted(dict(children).get(value, ())):
                yield {"category": f"ستون {target} / {value}", "key": child, "label": child,
                       "allowed": "Columns.attrs_json.native_key", "evidence": "نگاشت استاندارد سند"}


def write_workbook(forms=(), *, kind, ticket="", source_digest="", dictionary=(), source_notes=(), version="0.2"):
    """Production workbook writer. Read-only tests reopen the real OpenXML output."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill, Protection
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    if version not in PROFILES:
        raise WorkbookError("نسخه استاندارد اکسل پشتیبانی نمی‌شود.", "Manifest")
    kinds = GENERAL_KINDS if version in ("0.3", "0.4") else ("Request",)
    choices = {**CHOICES, "kind": kinds}
    rows = _encoded(forms)
    if any(row.get("kind") not in kinds for row in rows["Forms"]):
        raise WorkbookError("نوع تعریف در این نسخه پشتیبانی نمی‌شود.", "Forms", column="kind")
    if any(len(rows[n]) > LIMITS[n] for n in LIMITS) or sum(len(rows[n]) for n in LIMITS) > MAX_ROWS:
        raise WorkbookError("تعداد ردیف‌های تعریف از ظرفیت فایل بیشتر است.")
    rows["Manifest"] = [{
        "schema_id": "ASOUD-FORM-XLSX", "revision": version, "profile": PROFILES[version],
        "source_kind": kind, "source_sha256": source_digest or None, "origin_ticket": ticket or None,
    }]
    rows["راهنما"] = [{"topic": title, "note": body} for title, body in (
        ("دامنه", ("تعریف درخواست و سند عمومی؛ ورود فقط پیش‌نویس می‌سازد. نسخهٔ ۰٫۴ قالب‌های منابع انسانی موجود را پوشش می‌دهد؛ قرارداد، تمدید و الحاقیه از یک قالب استفاده می‌کنند. گزارش کارکرد و اعلان قالب تخصصی قابل ورود ندارند."
                    if version in ("0.3", "0.4") else "فقط تعریف درخواست عمومی؛ ورود، فرم را منتشر نمی‌کند.")),
        ("ساختار", "ستون A فاصله است. ردیف ۵ کلید فنی، ردیف ۶ عنوان فارسی، و ردیف ۷ شروع ورود است."),
        ("ساخت اولین فرم", "در Forms: r001، ترتیب 1، نوع Request، شِمای 2. در Sections: r001، بخش main. "
         "در Fields: r001، main، description، ترتیب 1، نوع LongText."),
        ("پیش‌فرض", 'سلول خالی یعنی کلید تعریف‌نشده. در JSON، null، false و "" با هم متفاوت‌اند.'),
        ("منشأ", "اطلاعات Manifest ثابت‌اند. از قالبی استفاده کنید که از همان دفتر دریافت کرده‌اید."),
        ("محدوده", "اطلاعات پرسنلی، مالی، رکوردها و پیوست عملیاتی در این فایل جای ندارند."),
    )]
    if version in ("0.3", "0.4"):
        rows["راهنما"].append({
            "topic": "نوع سند عمومی",
            "note": "در Forms برای سند عمومی از نوع Document استفاده کنید. هر تعریف، شناسهٔ سطری مستقل دارد.",
        })
    rows["راهنما"].extend({"topic": ref, "note": description} for ref, description in source_notes)
    rows["Dictionary"] = [
        {"category": f"ستون‌های {tab}", "key": column, "label": LABELS[column],
         "allowed": ("متن JSON؛ بدون تعریف تکراری در ستون دیگر" if column.endswith("_json") else
                     "عدد صحیح" if column in {"seq", "schema_version"} else
                     "بولی واقعی یا خالی" if column == "required" else
                     "متن یا گزینه معتبر طبق عنوان ستون"),
         "evidence": f"استاندارد Excel {version}"}
        for tab, columns in TABS.items() for column in columns
    ] + list(dictionary)
    for key in ("span", "layout", "icon", "color", "background_color", "collapsible", "collapsed"):
        rows["Dictionary"].append({"category": "ظاهر و چیدمان", "key": key, "label": key,
                                   "allowed": "در تنظیمات تکمیلیِ همان بخش یا فیلد", "evidence": "طراح فرم"})
    for column, options in choices.items():
        for option in options:
            rows["Dictionary"].append(
                {"category": LABELS[column], "key": option, "label": DICTIONARY_LABELS.get(option, option),
                 "allowed": LABELS[column],
                 "evidence": "فرم‌ساز آسود"}
            )
    book = Workbook()
    book.remove(book.active)
    unlocked = Protection(locked=False)
    right = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
    for name, headers in TABS.items():
        sheet = book.create_sheet(name)
        sheet.sheet_view.rightToLeft = True
        sheet.sheet_view.showGridLines = False
        sheet.freeze_panes = "B7"
        sheet.column_dimensions["A"].width = 3
        sheet["B2"] = name if name in ("راهنما",) else {"Manifest": "مشخصات فایل", "Forms": "تعریف فرم‌ها",
            "Sections": "بخش‌ها", "Fields": "فیلدها", "Columns": "ستون‌ها", "Options": "گزینه‌ها",
            "Rules": "قواعد", "Bindings": "گردش‌کار و دسترسی", "Dictionary": "فرهنگ داده"}.get(name, name)
        sheet["B2"].font = Font(name="Segoe UI", size=15, bold=True, color="143C67")
        sheet["B2"].alignment = right
        sheet["B3"] = name
        editable = name in LIMITS
        sheet.protection.sheet = True
        sheet.protection.autoFilter = False
        # Sheet protection is only an editing aid; the reader still rejects bad headers.
        sheet.protection.selectLockedCells = False
        sheet.protection.selectUnlockedCells = False
        last = LIMITS.get(name, 0) + 6
        for i, col in enumerate(headers, 2):
            letter = get_column_letter(i)
            dim = sheet.column_dimensions[letter]
            dim.width = 69 if col in {"attrs_json", "conditions_json", "value_json", "note", "allowed", "origin_ticket"} else 27
            num_format = "General" if col in {"seq", "schema_version", "required"} else "@"
            if editable:
                dim.protection = unlocked
                dim.number_format = num_format
            for index, value in ((5, col), (6, LABELS[col])):
                cell = sheet.cell(index, i, value)
                required = col in {"form_ref", "seq", "kind", "field_key", "table_key", "column_key",
                                   "section_id", "label", "field_type", "title", "property", "target"}
                color = "143C67" if index == 5 else ("C3DBF9" if editable and required else "E6F0FC" if editable else "E7EBF0")
                cell.fill = PatternFill("solid", fgColor=color)
                cell.font = Font(name="Segoe UI", bold=True, color="FFFFFF" if index == 5 else "162F4B")
                cell.protection = Protection(locked=True)
                cell.alignment = right
            if editable and col in choices:
                validator = DataValidation(type="list", formula1='"' + ",".join(choices[col]) + '"', allow_blank=True)
                validator.showErrorMessage = col != "module"
                validator.error = "از گزینه‌های معتبر انتخاب کنید."
                sheet.add_data_validation(validator)
                validator.add(f"{letter}7:{letter}{last}")
            if editable:
                for j in (*range(7, min(last, 16) + 1), last):
                    c = sheet.cell(j, i)
                    c.protection, c.number_format = unlocked, num_format
        for j, row in enumerate(rows[name], 7):
            for i, col in enumerate(headers, 2):
                value = row.get(col)
                if isinstance(value, str) and len(value) > 32767:
                    raise WorkbookError("متن سلول بیش از حد مجاز است.", name, j, col)
                cell = sheet.cell(j, i, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                if editable:
                    cell.protection = unlocked
                    cell.number_format = "General" if col in {"seq", "schema_version", "required"} else "@"
                cell.alignment = right
        if editable:
            sheet.auto_filter.ref = f"B6:{get_column_letter(len(headers) + 1)}{last}"
    stream = BytesIO()
    book.save(stream)
    content = stream.getvalue()
    _, rebuilt = read_workbook(content)
    if json.dumps([{"ref": r["ref"], "schema": r["schema"]} for r in rebuilt], sort_keys=True) != json.dumps(
        list(forms), sort_keys=True
    ):
        raise WorkbookError("ساختار تعریف با خروجی اکسل یکسان نیست؛ خروجی تولید نشد.")
    return content


def encode_hr_template(family, template, title, version=0):
    """Use the same Sections/Fields sheets; preserve specialist settings losslessly."""
    if family not in HR_FAMILIES:
        raise WorkbookError('این نوع قالب تخصصی هنوز در اکسل پشتیبانی نمی‌شود.')
    articles, money = {'salary': ('articles', 'comparison_rows'),
                       'hiring': ('articles', 'payroll_rows')}.get(family, ('clauses', 'salary_rows'))
    sections = []
    for i, article in enumerate(template[articles], 1):
        sections.append({'id': f'article_{i}', 'title': article['title'],
            'hr_settings': {k: v for k, v in article.items() if k not in ('title', 'body')},
            'fields': [{'key': f'body_{i}', 'type': 'Display', 'label': 'متن ماده',
                        'template_body': article['body']}]})
    label = 'name' if family == 'contract' else 'title'
    sections.append({'id': 'pay_items', 'title': 'اقلام حقوق و نگاشت داده', 'fields': [
        {'key': f'pay_{i}', 'type': 'Money', 'label': row[label],
         'hr_settings': {k: v for k, v in row.items() if k != label}}
        for i, row in enumerate(template.get(money, []), 1)]})
    if family == 'introduction':
        sections.pop()
    return {'kind': 'Document', 'schema_version': 2, 'module': 'HR', 'title': title,
        'hr_template': {'family': family, 'expected_version': version,
                        'settings': {k: v for k, v in template.items() if k not in (articles, money, 'title')}},
        'sections': sections}


def decode_hr_template(schema):
    if set(schema) != {'kind', 'schema_version', 'module', 'title', 'hr_template', 'sections'}:
        raise ValueError('تنظیمات اضافی قالب تخصصی پشتیبانی نمی‌شود.')
    meta = schema['hr_template']
    if (not isinstance(meta, dict) or set(meta) != {'family', 'expected_version', 'settings'}
            or meta['family'] not in HR_FAMILIES or not isinstance(meta['settings'], dict)
            or type(meta['expected_version']) is not int or meta['expected_version'] < 0
            or schema['kind'] != 'Document' or schema['module'] != 'HR' or schema['schema_version'] != 2):
        raise ValueError('تنظیمات تخصصی یا نسخهٔ قالب معتبر نیست.')
    contract = meta['family'] == 'contract'
    articles, money = {'salary': ('articles', 'comparison_rows'),
                       'hiring': ('articles', 'payroll_rows')}.get(meta['family'], ('clauses', 'salary_rows'))
    result = dict(meta['settings'])
    result[articles], result[money] = [], []
    if contract:
        result['title'] = schema['title']
    seen_money = False
    for section in schema['sections']:
        if section['id'] == 'pay_items':
            if seen_money or set(section) != {'id', 'title', 'fields'}:
                raise ValueError('بخش اقلام حقوقی تکراری یا نامعتبر است.')
            seen_money = True
            for field in section['fields']:
                if set(field) != {'key', 'type', 'label', 'hr_settings'} or field['type'] != 'Money':
                    raise ValueError('تنظیمات قلم حقوقی معتبر نیست.')
                result[money].append({**field['hr_settings'], 'name' if contract else 'title': field['label']})
        else:
            if set(section) != {'id', 'title', 'hr_settings', 'fields'} or len(section['fields']) != 1:
                raise ValueError('ساختار مادهٔ سند معتبر نیست.')
            field = section['fields'][0]
            if set(field) != {'key', 'type', 'label', 'template_body'} or field['type'] != 'Display':
                raise ValueError('متن ماده باید در فیلد نمایشی ثبت شود.')
            result[articles].append({**section['hr_settings'], 'title': section['title'], 'body': field['template_body']})
    if not seen_money and meta['family'] != 'introduction':
        raise ValueError('بخش اقلام حقوقی یافت نشد.')
    for key in (articles, money):
        ids = [row.get('id') for row in result[key]]
        if len(set(ids)) != len(ids):
            raise ValueError('شناسهٔ ماده یا قلم حقوقی تکراری است.')
    if meta['family'] == 'introduction':
        if seen_money:
            raise ValueError('معرفی‌نامه بخش اقلام حقوقی ندارد.')
        result.pop(money)
    return meta['family'], result, meta['expected_version']
