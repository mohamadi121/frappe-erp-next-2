import pytest

from asoud_erp.services.person_identity import organization_for, request_key


def test_scope_uses_only_registered_offices_and_native_hierarchy():
    structure = {"root": (None, 1), "a": ("root", 0), "b": ("root", 0),
                 "c": (None, 0), "d": (None, 0), "unknown": ("root", 0)}
    offices = {"a": "", "b": "ignored text", "c": "", "d": "root"}
    assert organization_for("a", structure, offices) == "root"
    assert organization_for("b", structure, offices) == "root"
    assert organization_for("c", structure, offices) == "c"
    assert organization_for("d", structure, offices) is None
    assert organization_for("unknown", structure, offices) is None


def test_scope_rejects_cycles_dangling_links_and_non_group_parents():
    for parent, tree in (
        ("a", {"a": ("a", 1)}),
        ("b", {"a": ("b", 0)}),
        ("b", {"a": ("b", 0), "b": (None, 0)}),
    ):
        assert organization_for("a", tree, {"a": parent}) is None


def test_request_key_is_canonical_and_actor_scoped():
    key = "fb46e864-e4a1-4f95-9126-a96f28d512fc"
    assert request_key("actor", key) == request_key("actor", key.upper())
    assert request_key("actor", key) != request_key("other", key)
    with pytest.raises(ValueError):
        request_key("actor", "reused text")
