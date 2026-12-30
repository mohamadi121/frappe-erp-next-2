import pytest

from asoud_erp.services import business_permissions, form_excel_workbook, hr_template_identity


@pytest.mark.parametrize("family, key", [
    ("contract", "hr.contract.design"),
    ("certificate", "hr.certificate.design"),
    ("introduction", "hr.introduction.design"),
    ("hiring", "hr.hiring.design"),
    ("salary", "salary.orders.design"),
])
def test_design_permission_uses_the_central_action_and_keeps_legacy_hr_roles(family, key):
    assert hr_template_identity.design_permission(family) == key
    _, _, _, roles, required, _ = business_permissions.BY_KEY[key]
    assert set(roles) == {"System Manager", "HR Manager"}
    assert "forms.design" in required
    assert (family in form_excel_workbook.HR_FAMILIES) == (family != "hiring")


def test_no_default_design_grant_for_unknown_families():
    for family in (None, "random", "hr.contract.design", [], {}):
        assert hr_template_identity.design_permission(family) is None
