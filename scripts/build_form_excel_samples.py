"""Export disposable XLSX samples through the production workbook codec, without Frappe."""

import argparse
import ast
import hashlib
import json
from pathlib import Path

from asoud_erp.services.form_excel_workbook import catalog_rows, read_workbook, write_workbook


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--version", choices=("0.2", "0.3"), default="0.2")
    args = parser.parse_args()
    dest = args.output_directory
    src = Path(__file__).parents[1] / "asoud_erp" / "services" / "hr_form_presets.json"
    original = src.read_bytes()
    presets = json.loads(original)
    forms = [{"ref": f"r{i:03}", "schema": s} for i, s in enumerate(presets.values(), 1)]
    if args.version == "0.3":
        forms.append({"ref": "d001", "schema": {
            "title": "نمونه تعریف سند حسابداری", "kind": "Document", "module": "Finance", "schema_version": 2,
            "target": "Journal Entry",
            "sections": [{"id": "main", "title": "اطلاعات سند", "fields": [
                {"key": "posting_date", "label": "تاریخ ثبت", "type": "Date", "native_key": "posting_date"},
                {"key": "accounts", "label": "ردیف‌ها", "type": "Table", "native_key": "accounts",
                 "columns": [{"key": "debit", "label": "مبلغ", "type": "Money",
                              "native_key": "debit_in_account_currency"}]},
            ]}],
        }})
    source_tree = ast.parse(src.with_name("form_schema.py").read_text(encoding="utf-8"))
    keys = {"OPERATORS", "FORMULAS", "FETCH_ATTRIBUTES", "LINK_FILTERS"}
    constants = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in source_tree.body if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in keys
    }
    doc_constants = {}
    if args.version == "0.3":
        api_source = src.parents[1] / "api" / "v1" / "forms.py"
        doc_constants = {
            node.targets[0].id: ast.literal_eval(node.value)
            for node in ast.parse(api_source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in {"NATIVE", "CHILDREN"}
        }
    dictionary = list(catalog_rows(constants, doc_constants.get("NATIVE", {}), doc_constants.get("CHILDREN", {})))
    dest.mkdir(parents=True, exist_ok=True)
    sample = write_workbook(forms, kind="source_presets", source_digest=hashlib.sha256(original).hexdigest(),
                            dictionary=dictionary, version=args.version,
                            source_notes=[("d001", "سند عمومی ساختگی برای آزمون؛ بدون داده عملیاتی.")]
                            if args.version == "0.3" else [])
    template = write_workbook(kind="template", dictionary=dictionary, version=args.version)
    sample_name = "ASOUD-Excel-Mixed-Sample.xlsx" if args.version == "0.3" else "ASOUD-Excel-Sample-10-HR.xlsx"
    (dest / sample_name).write_bytes(sample)
    (dest / "ASOUD-Excel-Template.xlsx").write_bytes(template)
    _, rebuilt = read_workbook(sample)
    assert len(forms) == len(rebuilt)
    for form, result in zip(forms, rebuilt, strict=True):
        baseline = json.dumps(form["schema"], sort_keys=True, ensure_ascii=False)
        actual = json.dumps(result["schema"], sort_keys=True, ensure_ascii=False)
        assert baseline == actual and form["ref"] == result["ref"], form["ref"]
        print(f'{form["ref"]}: {hashlib.sha256(actual.encode()).hexdigest()} — identical')
    _, empty = read_workbook(template)
    assert not empty
    print("Both are unsigned reference files; download a signed empty template in the current office for import.")


if __name__ == "__main__":
    main()
