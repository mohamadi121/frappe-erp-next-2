"""Workflow sheets using the shared Form Excel package and JSON safety checks."""
import json
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from asoud_erp.services import form_excel_workbook as shared

TABLES = {
    "Workflows": ("workflow_ref", "title", "module", "target", "description"),
    "Start": ("workflow_ref", "settings"),
    "Stages": ("workflow_ref", "stage_ref", "type", "title", "order", "x", "y"),
    "Routes": ("workflow_ref", "route_ref", "from_stage", "to_stage", "label", "condition"),
    "StageSettings": ("workflow_ref", "stage_ref", "settings"),
}
LIMITS = {"Workflows": 30, "Start": 30, "Stages": 1200, "Routes": 1800, "StageSettings": 1200}
STAGES = ("Start", "User Task", "Approval", "Condition", "Wait", "System Action", "End")


def failure(row, column, message):
    raise shared.WorkbookError(message, row["_sheet"], row["_row"], column)


def write(ticket, tables=()):
    book = Workbook()
    manifest = book.active
    manifest.title = "Manifest"
    manifest.append(["workflow-excel", ticket])
    tables = dict(tables)
    for name, headers in TABLES.items():
        sheet = book.create_sheet(name)
        sheet.sheet_view.rightToLeft = True
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "B2"
        for row in tables.get(name, []):
            sheet.append([json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list))
                          else row.get(key) for key in headers])
            # Values beginning with '=' are authored text, never an Excel formula.
            for cell in sheet[sheet.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
    guide = book.create_sheet("Guide")
    for value in ("هر گردش‌کار یک شناسهٔ ثابت؛ شناسهٔ مراحل در هر گردش‌کار یکتا است.",
                  "تنظیمات JSON را در Start و StageSettings وارد کنید؛ در Routes نتیجهٔ شرط boolean است.",
                  "نوع ایستگاه: " + " / ".join(STAGES),
                  "نسخهٔ واردشده پیش‌نویس است و خودکار منتشر یا اجرا نمی‌شود."):
        guide.append([value])
    target = BytesIO()
    book.save(target)
    raw = target.getvalue()
    shared._inspect_package(raw)
    return raw


def read(raw):
    shared._inspect_package(raw)
    try:
        book = load_workbook(BytesIO(raw), read_only=True, keep_links=False)
    except (OSError, ValueError, KeyError) as error:
        raise shared.WorkbookError("فایل گردش‌کار معتبر نیست.") from error
    try:
        if set(book.sheetnames) != {*TABLES, "Manifest", "Guide"} or book["Manifest"]["A1"].value != "workflow-excel":
            raise shared.WorkbookError("از قالب مستقل گردش‌کار استفاده کنید.")
        rows = {}
        for name, headers in TABLES.items():
            sheet = book[name]
            if not sheet.max_row or sheet.max_row > LIMITS[name] + 1 or sheet.max_column != len(headers):
                raise shared.WorkbookError("تعداد سطر یا ستون از محدودهٔ مجاز خارج است.", name, 1)
            records = iter(sheet.values)
            if tuple(next(records, ())) != headers:
                raise shared.WorkbookError("ستون‌های قالب تغییر کرده‌اند.", name, 1)
            rows[name] = [
                {"_row": index, "_sheet": name, **dict(zip(headers, row, strict=True))}
                for index, row in enumerate(records, 2) if any(value is not None for value in row)
            ]
            for record in rows[name]:
                for column in headers:
                    value = record[column]
                    if value is not None and type(value) not in (str, bool, int, float):
                        failure(record, column, "مقدار را به‌صورت متن یا عدد وارد کنید.")
        return book["Manifest"]["B1"].value, rows
    finally:
        book.close()


def object_value(row, key):
    raw = row[key]
    return {} if raw in (None, "") else shared._json_text(raw, row, key, dict)
