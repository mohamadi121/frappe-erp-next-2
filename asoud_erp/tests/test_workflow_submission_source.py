"""route() must not take FOR UPDATE locks on definitions or stage rows (PA-001)."""
import importlib
import json
import sys
import types

import pytest

from asoud_erp.tests import _fake_site as fake


@pytest.fixture
def env(monkeypatch):
    site = fake.Site()
    frappe, utils = fake.install(site)
    naming = types.ModuleType("frappe.model.naming")
    naming.make_autoname = lambda key: key
    model = types.ModuleType("frappe.model")
    model.naming = naming
    frappe.model = model
    utils.cint = int
    utils.now_datetime = lambda: "now"
    for name, module in {"frappe": frappe, "frappe.utils": utils, "frappe.model": model,
                         "frappe.model.naming": naming}.items():
        monkeypatch.setitem(sys.modules, name, module)
    restore = fake.isolate([
        "asoud_erp.services.workflow_submission_source",
        "asoud_erp.services.workflow_submission_policy",
        "asoud_erp.services.request_access",
        "asoud_erp.services.erp_documents",
        "asoud_erp.services.form_schema",
        "asoud_erp.services.workflow_condition",
        "asoud_erp.services.workflow_condition_binding",
    ])
    site.user = "Administrator"
    site.roles = ["System Manager"]
    # One bound workflow definition, Active/Ready, matching the form revision.
    site.add("ASOUD Workflow Definition", "WF-1", company="Co", status="Active",
             readiness_status="Ready", source_form="FORM-1", source_revision="REV-1",
             target_doctype="ASOUD Workflow Request")
    site.add("ASOUD Workflow Stage", "ST-1", workflow_definition="WF-1",
             stage_type="Start", config_json="{}")
    site.add("ASOUD Workflow Stage", "ST-2", workflow_definition="WF-1",
             stage_type="User Task", config_json="{}")
    # Capture every raw SQL string passed to frappe.db.sql.
    sql_calls = []

    def recording_sql(query, *args, **kwargs):
        sql_calls.append(query)
        # The definition query returns one matching row so route() proceeds to
        # read the stage rows; the stage read must not be a locked raw SQL call.
        if "ASOUD Workflow Definition" in query:
            return [fake.Dict(name="WF-1", company="Co", status="Active",
                               readiness_status="Ready", source_revision="REV-1")]
        return []

    monkeypatch.setattr(frappe.db, "sql", recording_sql, raising=False)
    module = importlib.import_module("asoud_erp.services.workflow_submission_source")
    env = types.SimpleNamespace(site=site, frappe=frappe, module=module, sql_calls=sql_calls)
    yield env
    restore()


def test_route_does_not_use_for_update(env):
    """PA-001: route() must not take FOR UPDATE locks on definitions or stage rows."""
    revision = types.SimpleNamespace(name="REV-1", schema_json=json.dumps(
        {"kind": "Request", "title": "Test", "sections": [
            {"id": "main", "title": "Info", "fields": [
                {"key": "note", "label": "Note", "type": "Text", "required": True}]}]}))
    form_doc = types.SimpleNamespace(name="FORM-1", company="Co")
    env.module.route(form_doc, revision, {"note": "hello"})
    # The stage rows must have been read (route() reached the routing decision).
    assert env.sql_calls, "route() did not read the bound definitions"
    for query in env.sql_calls:
        assert "for update" not in query.lower(), (
            f"route() used FOR UPDATE in: {query}")


def test_protected_columns_maps_source_tables_to_protected_keys(env):
    """Pure mapping: a whole sensitive table protects every column; otherwise only the
    sensitive/private columns of the source table are protected."""
    schema = {'sections': [{'fields': [
        {'key': 'items', 'type': 'Table', 'columns': [
            {'key': 'item', 'type': 'Text'},
            {'key': 'secret', 'type': 'Text', 'sensitive': True},
            {'key': 'attachment', 'type': 'File'}]},
        {'key': 'notes', 'type': 'Table', 'sensitive': True, 'columns': [
            {'key': 'title', 'type': 'Text'},
            {'key': 'qty', 'type': 'Integer'}]},
        {'key': 'plain', 'type': 'Table', 'columns': [{'key': 'label', 'type': 'Text'}]}]}]}
    assert env.module.protected_columns(schema) == {'items': {'secret', 'attachment'},
                                                    'notes': {'title', 'qty'}}


def test_strip_protected_removes_only_readonly_copied_source_columns_and_keeps_the_rows(env):
    """A legacy stage table under a different key keeps its row count and editable values;
    only the stage's read-only columns that coincide with a protected source column are
    stripped, other stage keys are untouched."""
    fields = [{'key': 'approved_items', 'type': 'Table', 'rows_from_request': 'items',
               'columns': [{'key': 'item', 'type': 'Short Text', 'readonly': True},
                           {'key': 'secret', 'type': 'Short Text'},
                           {'key': 'approved', 'type': 'Number'}]}]
    response = {'approved_items': [{'item': 'A', 'secret': 'x', 'approved': 1},
                                   {'item': 'B', 'secret': 'y', 'approved': 2}],
                'note': 'keep me'}
    result = env.module.strip_protected(response, fields, {'items': {'item', 'secret'}})
    # ``item`` is the read-only copied column (stripped); ``secret`` is an editable stage
    # column, not the copied read-only one: it survives, and the unrelated keys stay.
    assert result == {'approved_items': [{'secret': 'x', 'approved': 1},
                                         {'secret': 'y', 'approved': 2}],
                      'note': 'keep me'}
    # The input is never modified: validation keeps the canonical raw values.
    assert response['approved_items'][0]['item'] == 'A'
    # An editable stage column named like a protected source column survives.
    editable = [{'key': 't', 'type': 'Table', 'rows_from_request': 'items',
                 'columns': [{'key': 'a', 'type': 'Short Text'}]}]
    assert env.module.strip_protected({'t': [{'a': 1}]}, editable,
                                      {'items': {'a', 'b'}}) == {'t': [{'a': 1}]}
    # A whole sensitive source table protects every read-only column of the stage table.
    readonly = [{'key': 't', 'type': 'Table', 'rows_from_request': 'items',
                 'columns': [{'key': 'a', 'type': 'Short Text', 'readonly': True},
                             {'key': 'b', 'type': 'Short Text', 'readonly': True}]}]
    assert env.module.strip_protected({'t': [{'a': 1, 'b': 2}]}, readonly,
                                      {'items': {'a', 'b'}}) == {'t': [{}]}


def test_redacted_projection_roundtrips_against_the_canonical_source(env):
    """A Form Entry legacy draft: the client never sees the protected source column, but the
    resubmitted response reprojects to exactly the canonical full rows (no marker persists)."""
    from asoud_erp.services.workflow_step_validation import project_request_rows

    schema = {'sections': [{'fields': [{'key': 'items', 'type': 'Table', 'columns': [
        {'key': 'item', 'type': 'Text'},
        {'key': 'attachment', 'type': 'File', 'sensitive': True},
        {'key': 'secret', 'type': 'Text'}]}]}]}
    protected = env.module.protected_columns(schema)
    assert protected == {'items': {'attachment'}}
    source = {'items': [{'item': 'A', 'attachment': '/private/files/a.pdf', 'secret': 'x'},
                        {'item': 'B', 'attachment': '/private/files/b.pdf', 'secret': 'y'}]}
    fields = [{'key': 'approved_items', 'type': 'Table', 'rows_from_request': 'items',
               'columns': [{'key': 'item', 'type': 'Short Text', 'readonly': True},
                           {'key': 'attachment', 'type': 'Short Text', 'readonly': True},
                           {'key': 'approved', 'type': 'Number'}]}]
    # Server-side projection on the canonical raw values; the outbound strip removes the
    # protected read-only column only. The editable ``approved`` values are the user's own.
    projected = project_request_rows(fields, source, {'approved_items': [{'approved': 1}, {'approved': 2}]})
    outbound = env.module.strip_protected(projected, fields, protected)
    assert outbound == {'approved_items': [{'item': 'A', 'approved': 1},
                                           {'item': 'B', 'approved': 2}]}
    # The same response sent back reprojects to exactly the canonical full rows, and the
    # original raw values are unchanged.
    assert project_request_rows(fields, source, outbound) == projected
    assert source == {'items': [{'item': 'A', 'attachment': '/private/files/a.pdf', 'secret': 'x'},
                                {'item': 'B', 'attachment': '/private/files/b.pdf', 'secret': 'y'}]}


def test_explicit_conditional_cannot_use_available_only_record_fallback(env):
    env.site.add('ASOUD Workflow Stage', 'ST-1', workflow_definition='WF-1', stage_type='Start',
        config_json=json.dumps({'submission_source': {'form': 'FORM-1', 'revision': 'REV-1'},
                                'source_route': 'Available'}))
    schema = {'kind': 'Request', 'workflow_mode': 'Conditional', 'sections': [
        {'id': 'main', 'fields': [{'key': 'note', 'type': 'Text', 'label': 'شرح'}]}]}
    revision = types.SimpleNamespace(name='REV-1', schema_json=json.dumps(schema))
    form = types.SimpleNamespace(name='FORM-1', company='Co')
    with pytest.raises(env.frappe.ValidationError, match='هیچ مسیر معتبر'):
        env.module.route(form, revision, {'note': 'عادی'})
