import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import ANY, Mock


def test_explicit_group_does_not_allocate_role_default_codes(monkeypatch):
    fake = ModuleType("frappe")
    fake._ = lambda text: text
    fake.whitelist = lambda *args, **kwargs: lambda fn: fn
    fake.get_single = lambda name: SimpleNamespace(detail_code_digits=5)
    fake.db = SimpleNamespace(
        exists=lambda doctype, filters: doctype == "ASOUD Detail Group",
        get_value=Mock(return_value="unrelated-default"),
        multisql=Mock(),
        set_value=Mock(),
    )
    profile = SimpleNamespace(name="person", company="office", party_type="Individual", identity_review_required=0)
    detail = SimpleNamespace(insert=Mock(), save=Mock(), title="Person")
    fake.get_doc = Mock(side_effect=lambda *args, **kwargs: (
        detail if isinstance(args[0], dict) or args[0] == "ASOUD Floating Detail" else profile
    ))
    fake.session = SimpleNamespace(user="Administrator")
    fake.get_roles = lambda *args, **kwargs: ["System Manager"]
    fake.has_permission = lambda *args, **kwargs: True
    utils = ModuleType("frappe.utils")
    utils.getdate = lambda value=None: value
    utils.nowdate = lambda: "2026-01-01"
    monkeypatch.setitem(sys.modules, "frappe.utils", utils)
    monkeypatch.setitem(sys.modules, "frappe", fake)
    path = Path(__file__).parents[1] / "api" / "v1" / "party.py"
    spec = importlib.util.spec_from_file_location("party_assignment_test_api", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    allocate = Mock(return_value="01000")
    monkeypatch.setattr(module, "next_detail_code", allocate)
    monkeypatch.setattr(module.person_identity, "_accounting_details", lambda *args, **kwargs: [])
    fake.db.get_value.return_value = None

    module._sync_floating_details(
        "person", "Person", ["Customer", "Supplier", "Employee"],
        primary_role="Customer", detail_groups=["people"], new_person=True,
    )

    allocate.assert_called_once_with("people", 5, policy=None, manual=None, unavailable=ANY)
    fake.db.get_value.assert_called_once_with("ASOUD Detail Group", "people", "party_role")
    payload = fake.get_doc.call_args.args[0]
    assert payload["detail_code"] == "01000"
    assert payload["detail_group"] == "people"

    # Editing the same profile updates the title without consuming a code.
    monkeypatch.setattr(module.person_identity, "_accounting_details", lambda *args, **kwargs: [
        SimpleNamespace(detail_owner="person", name="existing-detail"),
    ])
    allocate.reset_mock()
    module._sync_floating_details(
        "person", "Renamed", ["Customer", "Employee"],
        primary_role="Customer", detail_groups=["people"],
    )
    allocate.assert_not_called()
    assert detail.title == "Renamed"
    detail.save.assert_called_once_with()
