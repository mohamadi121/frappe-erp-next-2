"""Workflow sheets using the shared Form Excel package and JSON safety checks."""
import json
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from asoud_erp.services import form_excel_workbook as shared

LEGACY_TABLES = {
    "Workflows": ("workflow_ref", "title", "module", "target", "description"),
    "Start": ("workflow_ref", "settings"),
    "Stages": ("workflow_ref", "stage_ref", "type", "title", "order", "x", "y"),
    "Routes": ("workflow_ref", "route_ref", "from_stage", "to_stage", "label", "condition"),
    "StageSettings": ("workflow_ref", "stage_ref", "settings"),
}
SIMPLE = {
    "Start": ("trigger_type", "initiator_roles", "source_route", "form", "revision", "allow_manager_restart"),
    "Routes": ("action", "result"),
    "StageSettings": ("activity_type", "assignment_type", "assignee_roles", "approver_roles",
                      "approval_mode", "document_access", "outcome", "wait_type", "wait_value", "wait_unit", "past_policy"),
}
TABLES = {name: columns + SIMPLE.get(name, ()) for name, columns in LEGACY_TABLES.items()}
LIMITS = {"Workflows": 30, "Start": 30, "Stages": 1200, "Routes": 1800, "StageSettings": 1200}
STAGES = ("Start", "User Task", "Approval", "Condition", "Wait", "System Action", "End")
LIST_FIELDS = {"initiator_roles", "assignee_roles", "approver_roles"}
BOOL_FIELDS = {"allow_manager_restart", "result"}
CHOICES = {
    "Stages": {"type": STAGES},
    "Start": {"trigger_type": ("Manual", "Document Event"), "source_route": ("Available", "Default", "Conditional"),
              "allow_manager_restart": ("TRUE", "FALSE")},
    "Routes": {"action": ("Complete", "Approve", "Reject", "Return", "Success", "Error"), "result": ("TRUE", "FALSE")},
    "StageSettings": {"activity_type": ("Data Entry", "Review", "Correction", "Task"),
                      "assignment_type": ("Role", "Department", "Employee", "Initiator", "Initiator Department", "Direct Manager"),
                      "approval_mode": ("Any", "All", "Majority"), "document_access": ("Read Only", "Edit"),
                      "outcome": ("Completed", "Rejected", "Cancelled", "Stopped"),
                      "wait_type": ("Duration", "Date", "FormDate"), "wait_unit": ("Minute", "Hour", "Day"),
                      "past_policy": ("Continue", "Error")},
}


def failure(row, column, message):
    raise shared.WorkbookError(message, row["_sheet"], row["_row"], column)


def _split_settings(name, row):
    """Export common scalar/list settings as cells; keep advanced JSON lossless."""
    row = dict(row)
    key = "condition" if name == "Routes" else "settings"
    if name not in SIMPLE or not isinstance(row.get(key), dict):
        return row
    config = dict(row[key])
    for column in SIMPLE[name]:
        if column in {"form", "revision"}:
            continue
        if column not in config:
            continue
        value = config[column]
        if column in CHOICES.get(name, {}) and column not in BOOL_FIELDS and value not in CHOICES[name][column]:
            continue
        if column in LIST_FIELDS:
            if not isinstance(value, list) or not all(isinstance(item, str) and "\n" not in item for item in value):
                continue
            if not value:
                continue
            value = "\n".join(value)
        if value is not None and value != "" and type(value) in (str, bool, int, float):
            row[column] = value
            config.pop(column)
    if name == "Start" and isinstance(config.get("submission_source"), dict):
        binding = config["submission_source"]
        if binding.get("form") and binding.get("revision"):
            row.update(form=binding["form"], revision=binding["revision"])
            config.pop("submission_source")
    row[key] = config or None
    return row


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
        for index, cell in enumerate(sheet[1], 1):
            cell.font = Font(bold=True)
            sheet.column_dimensions[get_column_letter(index)].width = 28
        sheet.freeze_panes = "B2"
        for original in tables.get(name, []):
            row = _split_settings(name, original)
            sheet.append([json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list))
                          else row.get(key) for key in headers])
            # Values beginning with '=' are authored text, never an Excel formula.
            for cell in sheet[sheet.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        for column, values in CHOICES.get(name, {}).items():
            letter = get_column_letter(headers.index(column) + 1)
            validation = DataValidation(type="list", formula1='"' + ",".join(values) + '"',
                                        allow_blank=True, showErrorMessage=True)
            validation.errorTitle = "مقدار نامعتبر"
            validation.error = "از گزینه‌های فهرست انتخاب کنید."
            sheet.add_data_validation(validation)
            validation.add(f"{letter}2:{letter}{LIMITS[name] + 1}")
    guide = book.create_sheet("Guide")
    guide.sheet_view.rightToLeft = True
    guide.column_dimensions["A"].width = 32
    guide.column_dimensions["B"].width = 110
    for topic, value in (
        ("شناسه‌ها", "هر گردش‌کار یک workflow_ref ثابت مانند w001؛ stage_ref در هر گردش‌کار یکتا است."),
        ("نمونه Workflows", "w001 | عنوان دلخواه | HR | ASOUD Workflow Request | توضیح اختیاری"),
        ("نمونه Start", "w001 | trigger_type=Manual | initiator_roles=System Manager | بدون form و revision"),
        ("اتصال فرم", "Document Event؛ form و revision شناسه‌های فرم منتشرشده؛ Available فقط اتصال، Default پیش‌فرض، Conditional مشروط."),
        ("نمونه Stages", "w001 | s1 | Start | شروع | 0 ؛ w001 | s2 | End | پایان | 1"),
        ("نمونه Routes", "w001 | r1 | s1 | s2 | ادامه؛ مسیر شروع و انتظار action و result خالی باشند."),
        ("نمونه StageSettings", "w001 | s2 | outcome=Completed؛ سایر ستون‌ها خالی."),
        ("ارجاع کاربر/تأیید", "activity_type=Task برای User Task، assignment_type=Role و assignee_roles؛ Approval با approver_roles و approval_mode."),
        ("نمونه انتظار", "wait_type=Duration | wait_value=2 | wait_unit=Hour | past_policy=Continue"),
        ("انتظار تاریخ", "Date با متن میلادی ISO مانند 2027-01-15T09:00؛ FormDate به تنظیمات پیشرفته date_source نیاز دارد."),
        ("مسیر شرط", "برای دو خروجی Condition ستون result را TRUE و FALSE بگذارید؛ action را خالی بگذارید."),
        ("نقش‌ها", "شناسهٔ دقیق هر نقش در یک خط سلول. برای واحد/پرسنل و فرم نتیجه از تنظیمات پیشرفته استفاده کنید."),
        ("تنظیمات پیشرفته", "settings و condition اختیاری JSON هستند. ستون سادهٔ پرشده بر همان کلید JSON اولویت دارد؛ ستون نامربوط را خالی بگذارید."),
        ("نوع ایستگاه", " / ".join(STAGES)),
        ("ثبت", "این مثال‌ها فقط راهنما هستند. فایل پرشده ابتدا پیش‌نمایش، سپس پیش‌نویس می‌سازد؛ خودکار منتشر یا اجرا نمی‌شود."),
    ):
        guide.append([topic, value])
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
            if not sheet.max_row or sheet.max_row > LIMITS[name] + 1 or sheet.max_column not in {len(headers), len(LEGACY_TABLES[name])}:
                raise shared.WorkbookError("تعداد سطر یا ستون از محدودهٔ مجاز خارج است.", name, 1)
            records = iter(sheet.values)
            actual = tuple(next(records, ()))
            if actual not in (headers, LEGACY_TABLES[name]):
                raise shared.WorkbookError("ستون‌های قالب تغییر کرده‌اند.", name, 1)
            rows[name] = [
                {"_row": index, "_sheet": name, **dict(zip(actual, row, strict=True))}
                for index, row in enumerate(records, 2) if any(value is not None for value in row)
            ]
            for record in rows[name]:
                for column in actual:
                    value = record[column]
                    if value is not None and type(value) not in (str, bool, int, float):
                        failure(record, column, "مقدار را به‌صورت متن یا عدد وارد کنید.")
        return book["Manifest"]["B1"].value, rows
    finally:
        book.close()


def object_value(row, key):
    raw = row[key]
    config = {} if raw in (None, "") else shared._json_text(raw, row, key, dict)
    sheet = row["_sheet"]
    for column in SIMPLE.get(sheet, ()):
        value = row.get(column)
        if value is None or value == "" or column in {"form", "revision"}:
            continue
        if column in LIST_FIELDS:
            if not isinstance(value, str):
                failure(row, column, "هر نقش را در یک خط متنی وارد کنید.")
            value = [item.strip() for item in value.splitlines() if item.strip()]
        elif column in BOOL_FIELDS:
            if type(value) is not bool:
                if isinstance(value, str) and value.strip().upper() in {"TRUE", "FALSE"}:
                    value = value.strip().upper() == "TRUE"
                else:
                    failure(row, column, "مقدار باید TRUE یا FALSE باشد.")
        elif column != "wait_value" and not isinstance(value, str):
            failure(row, column, "مقدار متنی انتخاب کنید.")
        accepted = CHOICES.get(sheet, {}).get(column)
        if accepted and column not in BOOL_FIELDS and value not in accepted:
            failure(row, column, "از گزینه‌های معتبر این ستون انتخاب کنید.")
        config[column] = value
    if sheet == "Start" and (row.get("form") or row.get("revision")):
        if not isinstance(row.get("form"), str) or not isinstance(row.get("revision"), str):
            failure(row, "form", "شناسهٔ فرم و نسخهٔ منتشرشده را با هم وارد کنید.")
        config["submission_source"] = {"form": row["form"], "revision": row["revision"]}
    if sheet == "StageSettings" and row.get("wait_type"):
        config.setdefault("wait_version", 1)
    return config
