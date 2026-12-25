from types import SimpleNamespace

import pytest

from asoud_erp.services.person_identity_audit import profile_link_status


class Employee(dict):
    company = "Office"


@pytest.mark.parametrize(("native", "claims", "review", "verification", "scope", "expected"), [
    (None, 1, False, "Verified", "Office", "ready"),
    ("PROFILE", 1, False, "Verified", "Office", "already_linked"),
    ("OTHER", 1, False, "Verified", "Office", "native_link_conflict"),
    (None, 2, False, "Verified", "Office", "multiple_employee_claims"),
    (None, 1, True, "Verified", "Office", "identity_review_required"),
    (None, 1, False, "Pending", "Office", "identity_review_required"),
    (None, 1, False, "Verified", "Other", "identity_scope_conflict"),
])
def test_classifies_explicit_legacy_link(native, claims, review, verification, scope, expected):
    profile = SimpleNamespace(company="Office", name="PROFILE", identity_review_required=review)
    identity = SimpleNamespace(organization="Office", verification_status=verification)
    assert profile_link_status(profile, Employee(link=native), identity, claims, scope, "link") == expected
