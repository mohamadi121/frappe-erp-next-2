import pytest

from asoud_erp.services.form_excel_origin import OriginError, issue_origin, verify_origin

KEY = b"unit-test-only-not-a-live-site-key"
NOW = 1_800_000_000
SOURCE = {"ref": "r001", "form": "example-form", "basis": "draft", "version": "2"}


def issue(**overrides):
    kwargs = {"site": "test-a", "company": "Office A", "purpose": "export", "sources": [SOURCE], "now": NOW}
    return issue_origin(KEY, **(kwargs | overrides))


def verify(ticket, **overrides):
    kwargs = {"site": "test-a", "company": "Office A", "now": NOW}
    return verify_origin(KEY, ticket, **(kwargs | overrides))


def test_export_and_template_purposes_preserve_source_version():
    export = verify(issue())
    assert export["sources"] == [SOURCE]
    assert export["purpose"] == "export"
    template = verify(issue(purpose="template", sources=[]))
    assert template["purpose"] == "template"
    assert template["sources"] == []
    assert template["id"] != export["id"]


@pytest.mark.parametrize("scope", [{"site": "test-b"}, {"company": "Office B"}])
def test_cross_scope_is_rejected(scope):
    with pytest.raises(OriginError):
        verify(issue(), **scope)


def test_invalid_or_expired_receipts_are_rejected():
    ticket = issue()
    with pytest.raises(OriginError):
        verify(ticket, now=NOW + 3600)
    with pytest.raises(OriginError):
        verify("")
    with pytest.raises(OriginError):
        verify_origin(b"another-test-key-not-a-production-key", ticket, site="test-a", company="Office A", now=NOW)


@pytest.mark.parametrize("purpose,sources", [
    ("publish", [SOURCE]),
    ("template", [SOURCE]),
    ("export", []),
    ("export", [SOURCE, SOURCE]),
    ("export", [SOURCE | {"basis": "historical-document"}]),
])
def test_invalid_source_metadata_is_rejected(purpose, sources):
    with pytest.raises(OriginError):
        issue(purpose=purpose, sources=sources)
