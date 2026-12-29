import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

openpyxl = pytest.importorskip("openpyxl")

from asoud_erp.services.form_excel_workbook import (  # noqa: E402
    KINDS,
    WorkbookError,
    read_workbook,
    write_workbook,
)


def presets():
    path = Path(__file__).parents[1] / "services" / "hr_form_presets.json"
    return [{"ref": f"r{i:03}", "schema": s}
            for i, s in enumerate(json.loads(path.read_text(encoding="utf-8")).values(), 1)]


def test_real_xlsx_roundtrip_all_presets_and_native_features(tmp_path):
    source = presets()
    payload = write_workbook(source, kind="source_presets")
    f = tmp_path / "forms.xlsx"
    f.write_bytes(payload)
    _, rebuilt = read_workbook(f.read_bytes())
    assert len(source) == len(rebuilt) == 10
    assert [{"ref": x["ref"], "schema": x["schema"]} for x in rebuilt] == source
    wb = openpyxl.load_workbook(BytesIO(payload))
    assert len(wb.sheetnames) == 10
    assert all(s.sheet_view.rightToLeft and s.protection.sheet for s in wb)
    fields = wb["Fields"]
    assert fields["B5"].protection.locked
    assert not fields["B7"].protection.locked
    assert fields["B5006"].number_format == "@"
    assert not fields["B5006"].protection.locked
    assert not fields.column_dimensions["B"].protection.locked
    assert fields.auto_filter.ref.endswith("5006")
    assert any(str(x.sqref) == "F7:F5006" for x in fields.data_validations.dataValidation)


def change(payload, sheet, cell, value):
    wb = openpyxl.load_workbook(BytesIO(payload))
    wb[sheet][cell] = value
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()


def test_v03_mixed_kinds_and_v02_stays_request_only():
    request = presets()[0]
    document = {"ref": "document", "schema": {**request["schema"], "kind": "Document"}}
    payload = write_workbook([request, document], kind="template", version="0.3")
    manifest, rebuilt = read_workbook(payload)
    assert manifest["profile"] == "general_draft_only"
    assert [{"ref": row["ref"], "schema": row["schema"]} for row in rebuilt] == [request, document]
    wb = openpyxl.load_workbook(BytesIO(payload))
    assert any(v.formula1 == '"Request,Document"' for v in wb["Forms"].data_validations.dataValidation)
    legacy = write_workbook([request], kind="template")
    assert read_workbook(legacy)[0]["revision"] == "0.2"
    with pytest.raises(WorkbookError, match="نوع تعریف"):
        read_workbook(change(legacy, "Forms", "D7", "Document"))
    with pytest.raises(WorkbookError, match="نوع تعریف"):
        write_workbook([document], kind="template")


def test_header_changes_and_sheet_formulas_rejected():
    payload = write_workbook(kind="template")
    with pytest.raises(WorkbookError, match="سربرگ"):
        read_workbook(change(payload, "Fields", "F5", "wrong"))
    with pytest.raises(WorkbookError, match="فرمول"):
        read_workbook(change(payload, "Forms", "E7", "=1+2"))


def test_unrecognized_package_parts_are_rejected():
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/not-allowed.bin", b"test")
    with pytest.raises(WorkbookError, match="غیرمجاز"):
        read_workbook(raw.getvalue())


def test_existing_values_and_unknown_settings_are_not_silently_modified():
    row = presets()[0]
    row["schema"]["sections"][0]["fields"][0]["unrecognized_setting"] = True
    with pytest.raises(WorkbookError, match="بدون اتلاف"):
        write_workbook([row], kind="export")


def test_native_codec_preserves_absent_null_empty_false_text_and_legacy_workflow():
    fields = [
        {"key": "missing", "label": "تعریف‌نشده", "type": "Text"},
        {"key": "null", "label": "تهی", "type": "Text", "default": None},
        {"key": "empty", "label": "خالی", "type": "Text", "default": ""},
        {"key": "off", "label": "خاموش", "type": "Boolean", "default": False, "required": False},
        {"key": "text", "label": "متن", "type": "Text", "default": "=1+2\r\n۰۰۱\u200c"},
        {"key": "choice", "label": "شناسه", "type": "Select", "options": [{"id": "001", "label": "یک"}]},
    ]
    schema = {"kind": "Request", "title": "آزمون", "schema_version": 2, "rules": [], "workflow_mode": None,
              "sections": [{"id": "main", "title": "بخش", "fields": fields}]}
    _, rebuilt = read_workbook(write_workbook([{"ref": "r001", "schema": schema}], kind="export"))
    assert json.dumps(rebuilt[0]["schema"], sort_keys=True) == json.dumps(schema, sort_keys=True)


def test_excel_endpoints_are_never_offline_queued():
    from asoud_erp.api.v1.registry import classify, is_queued_mutation

    for action in ("get_catalog", "get_template", "export_workbook", "preview_workbook", "list_history", "commit_workbook"):
        method = f"asoud_erp.api.v1.form_excel.{action}"
        assert classify(method) == ("write" if action == "commit_workbook" else "read")
        assert not is_queued_mutation(method)


def test_codec_can_carry_every_field_type_without_changing_keys_or_settings():
    fields = [{"key": f"field_{i}", "type": t, "label": t} for i, t in enumerate(KINDS)]
    for field in fields:
        if field["type"] in ("Select", "MultiSelect"):
            field["options"] = [{"id": "001", "label": "یک"}]
        elif field["type"] == "Link":
            field["source"] = "Employee"
        elif field["type"] == "Table":
            field["columns"] = [{"key": "amount", "type": "Integer", "label": "مبلغ"}]
        elif field["type"] in ("Display", "Schedule"):
            field["readonly"] = True
        elif field["type"] == "Formula":
            field["formula"] = {"op": "sum", "table": "field_13", "columns": ["amount"], "precision": 0}
    schema = {"kind": "Request", "title": "انواع فیلد", "schema_version": 2,
              "sections": [{"id": "main", "title": "بخش", "fields": fields}]}
    data = write_workbook([{"ref": "r001", "schema": schema}], kind="export")
    _, reopened = read_workbook(data)
    assert reopened[0]["schema"] == schema


@pytest.mark.parametrize('family', ['contract', 'salary', 'certificate', 'introduction', 'hiring'])
def test_specialist_templates_roundtrip_without_losing_native_settings(family):
    from asoud_erp.services.employment_contract import (
        DEFAULT_CLAUSES,
        DEFAULT_SALARY_ROWS,
        validate_contract_template,
    )
    from asoud_erp.services.form_excel_workbook import decode_hr_template, encode_hr_template
    from asoud_erp.services.salary_change_orders import default_template

    template = (validate_contract_template(DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS)
                if family == 'contract' else default_template())
    if family == 'hiring':
        from asoud_erp.services.hiring_orders import default_template as hiring_template
        template = hiring_template()
    if family in ('certificate', 'introduction'):
        from asoud_erp.services import employment_certificates, personnel_introduction_letters
        service = employment_certificates if family == 'certificate' else personnel_introduction_letters
        template = service.validate_template(service.DEFAULT_TEMPLATE)
    wire = encode_hr_template(family, template, template.get('title', 'قالب حکم'), 7)
    payload = write_workbook([{'ref': 'hr', 'schema': wire}], version='0.4', kind='template')
    _, rows = read_workbook(payload)
    assert decode_hr_template(rows[0]['schema']) == (family, template, 7)
    rows[0]['schema']['sections'][0]['fields'][0]['template_body'] = 'متن اصلاح شده'
    assert decode_hr_template(rows[0]['schema'])[1]['articles' if family in ('salary', 'hiring') else 'clauses'][0]['body'] == 'متن اصلاح شده'
    rows[0]['schema']['sections'][0]['fields'][0]['required'] = True
    with pytest.raises(ValueError):
        decode_hr_template(rows[0]['schema'])
