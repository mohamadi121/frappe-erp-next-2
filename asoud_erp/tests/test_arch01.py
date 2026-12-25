from asoud_erp.services.office_structure import office_metadata
from asoud_erp.services.person_identity import personnel_number, profile_code_state


def test_personnel_override_does_not_change_shared_code():
    assert personnel_number("0007", "0012") == "0007"
    assert personnel_number(None, "0012") == "0012"
    assert personnel_number(" ", None) == "ثبت نشده"


def test_repeated_detail_needs_review_without_allocation(monkeypatch):
    from types import SimpleNamespace

    from asoud_erp.services import person_identity as service

    detail = SimpleNamespace(profile="p", owner_company="A", detail_code="0004", disabled=0,
                             group_disabled=0, identity_review_required=0)
    rows = [{"name": "p", "company": "A", "roles_text": '["Employee","Customer"]'}]
    monkeypatch.setattr(service, "_accounting_details", lambda *args: [detail])
    assert profile_code_state("A", rows) == ({"p": "0004"}, set())
    monkeypatch.setattr(service, "_accounting_details", lambda *args: [detail, detail])
    assert profile_code_state("A", rows) == ({}, {"p"})


def test_group_and_branches_are_scoped():
    tree = {"A": ("H", 0), "H": (None, 1), "B": (None, 0)}
    links = [("A", "a1"), ("A", "a2"), ("B", "secret")]
    data = office_metadata(["A"], tree, links, True)
    assert data["A"]["branches"] == ["a1", "a2"]
    assert data["A"]["parent_company"] is None
    assert "B" not in data
    data = office_metadata(["A", "H", "B"], tree, links, True)
    assert data["A"]["parent_company"] == "H"
    assert not data["H"]["can_create_branch"]
    assert data["B"]["parent_company"] is None
    assert data["B"]["can_create_branch"]


def test_custom_code_format_and_manual_validation():
    import pytest

    from asoud_erp.services.person_policy import code_format, validate_policy

    policy = validate_policy({"prefix": "P-", "suffix": "A", "start": "۰۰۷", "width": 5})
    fmt = code_format(policy, "1000")
    assert fmt.render(fmt.start) == "P-00007A"
    assert fmt.parse("P-00008A") == 8
    assert fmt.parse("P-8A") is None
    assert fmt.parse("P-00007B") is None
    for invalid in [{"scope": "company"}, {"width": True}, {"allow_override": "0"},
                    {"start": 2}, {"prefix": "%"}, {"allocation": "guess"}]:
        with pytest.raises(ValueError):
            validate_policy(invalid)
