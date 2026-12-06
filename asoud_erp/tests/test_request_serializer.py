from asoud_erp.services.request_serializer import (
    build_search_text,
    default_summary,
    first_per_key,
    item_count,
    item_rows_of,
    mask_sensitive_values,
    masked_values,
    strip_refs,
    with_attachment_refs,
)

ROWS = [{"item_code": "ICU-MON-01", "item_name": "مانیتور ICU", "qty": 2}, {"item_code": "A-2", "item_name": "کابل"}]


def test_item_rows_are_found_by_shape():
    assert item_rows_of({"items": ROWS}) == ROWS
    assert item_rows_of({"lines": ROWS, "reason": "x"}) == ROWS
    assert item_rows_of({"items": [], "reason": "x"}) == []
    assert item_rows_of({"table": [{"file": "a"}]}) == []
    assert item_rows_of(None) == []
    assert item_count({"items": ROWS}) == 2 and item_count({}) == 0


def test_search_text_joins_unique_parts_and_item_names():
    text = build_search_text("PR-1405-0023", "خرید تجهیزات ICU", "سارا محمدی", "ICU", "ICU", ROWS)
    assert text == "PR-1405-0023 خرید تجهیزات ICU سارا محمدی ICU ICU-MON-01 مانیتور ICU A-2 کابل"
    assert build_search_text("N", "s") == "N s"
    assert build_search_text("N", "  a   b ") == "N a b"


def test_search_text_is_capped():
    big = [{"item_code": f"CODE-{index:04d}", "item_name": f"نام {index} " * 20} for index in range(100)]
    assert len(build_search_text("N", "s", items=big)) == 4000


def test_attachment_refs_are_added_to_a_copy():
    values = {"items": [{"item_code": "A", "attachment": "/private/files/m.png"}, {"item_code": "B"}],
              "reason": "x"}
    entries = {"/private/files/m.png": {"name": "1a2b3c", "filename": "m.png", "is_image": True}}
    result = with_attachment_refs(values, entries)
    assert result["items"][0]["attachment_ref"] == {"name": "1a2b3c", "filename": "m.png", "is_image": True}
    assert "attachment_ref" not in result["items"][1]
    assert "attachment_ref" not in values["items"][0]
    unknown = with_attachment_refs({"items": [{"item_code": "A", "attachment": "/private/files/x"}]}, entries)
    assert "attachment_ref" not in unknown["items"][0]


def test_default_summary_uses_values_then_the_row():
    row = {"department": "ICU - WP", "project": "", "priority": "High", "required_by": "2026-10-20"}
    summary = default_summary({"org_unit": "ICU - WP", "priority": "High", "needed_date": "2026-10-20"}, row,
                              {"department": {"ICU - WP": "ICU"}, "project": {}})
    assert summary == {"org_unit": "ICU - WP", "org_unit_label": "ICU", "project": "", "project_label": "",
                       "priority": "High", "priority_label": "مهم", "needed_date": "2026-10-20"}
    fallback = default_summary({}, row)
    assert fallback["org_unit"] == "ICU - WP" and fallback["needed_date"] == "2026-10-20"
    assert default_summary({}, {})["priority_label"] == "عادی"


def test_first_per_key_keeps_the_newest_row():
    rows = [{"i": "a", "c": "new"}, {"i": "b", "c": "x"}, {"i": "a", "c": "old"}]
    assert first_per_key(rows, "i") == {"a": {"i": "a", "c": "new"}, "b": {"i": "b", "c": "x"}}


def test_sensitive_values_are_masked_recursively_without_mutating_storage():
    values = {"reason": "درمان", "items": [{"name": "دارو", "cost": 500}], "public": "نمایان"}
    fields = [
        {"key": "reason", "type": "Text", "sensitive": True},
        {"key": "items", "type": "Table", "columns": [
            {"key": "name", "type": "Text"}, {"key": "cost", "type": "Money", "sensitive": True},
        ]},
        {"key": "public", "type": "Text"},
    ]
    assert mask_sensitive_values(values, fields, False) == {
        "reason": "محرمانه", "items": [{"name": "دارو", "cost": "محرمانه"}], "public": "نمایان"}
    assert mask_sensitive_values(values, fields, True) == values
    assert values["reason"] == "درمان" and values["items"][0]["cost"] == 500


def test_form_sensitivity_marks_the_mapped_workflow_field_and_column():
    from asoud_erp.services.request_serializer import overlay_sensitive, schema_fields

    workflow = [{"key": "reason", "type": "Long Text"}, {"key": "amount", "type": "Currency"},
                {"key": "rows", "type": "Table", "columns": [{"key": "a"}, {"key": "b"}]}]
    schema = {"sections": [{"fields": [
        {"key": "why", "type": "LongText", "workflow_key": "reason", "sensitive": True},
        {"key": "sum", "type": "Money", "workflow_key": "amount"},
        {"key": "lines", "type": "Table", "workflow_key": "rows", "columns": [
            {"key": "x", "workflow_key": "a", "sensitive": True}, {"key": "y", "workflow_key": "b"}]}]}]}
    marked = overlay_sensitive(workflow, schema_fields(schema))
    assert marked[0]["sensitive"] is True and "sensitive" not in marked[1]
    assert marked[2]["columns"][0]["sensitive"] is True and "sensitive" not in marked[2]["columns"][1]
    assert "sensitive" not in workflow[0], "the input must not be modified"
    values = {"reason": "بیماری", "amount": 5, "rows": [{"a": 1, "b": 2}]}
    assert mask_sensitive_values(values, marked, False) == {
        "reason": "محرمانه", "amount": 5, "rows": [{"a": "محرمانه", "b": 2}]}


def test_a_field_already_sensitive_in_the_workflow_stays_sensitive():
    from asoud_erp.services.request_serializer import overlay_sensitive

    assert overlay_sensitive([{"key": "k", "sensitive": True}], [])[0]["sensitive"] is True


def test_masked_values_hide_sensitive_values_and_only_their_files():
    fields = [
        {"key": "salary", "type": "Long Text", "sensitive": True},
        {"key": "proof", "type": "Attachment", "sensitive": True},
        {"key": "invoice", "type": "Attachment"},
        {"key": "note", "type": "Long Text"},
    ]
    values = {"salary": "SECRET", "proof": "/private/files/proof.pdf",
              "invoice": "/private/files/invoice.pdf", "note": "public"}
    assert masked_values(values, fields) == {
        "salary": "محرمانه", "proof": "محرمانه", "invoice": "/private/files/invoice.pdf", "note": "public"}
    assert values["salary"] == "SECRET"


def test_masked_values_drop_a_hidden_file_that_another_key_repeats():
    fields = [{"key": "proof", "type": "Attachment", "sensitive": True}, {"key": "copy", "type": "Long Text"}]
    values = {"proof": "/private/files/p.pdf", "copy": "/private/files/p.pdf"}
    assert masked_values(values, fields) == {"proof": "محرمانه"}


def test_masked_values_without_sensitive_fields_change_nothing():
    fields = [{"key": "note", "type": "Long Text"}]
    assert masked_values({"note": "x", "extra": 1}, fields) == {"note": "x", "extra": 1}


def test_strip_refs_removes_hidden_urls_inside_table_rows():
    hidden = {"/private/files/a.pdf"}
    values = {"rows": [{"file": "/private/files/a.pdf", "qty": 1}, "text"], "f": "/private/files/a.pdf", "k": 2}
    assert strip_refs(values, hidden) == {"rows": [{"qty": 1}, "text"], "k": 2}
