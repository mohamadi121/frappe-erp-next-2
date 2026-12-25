import pytest

from asoud_erp.services.hr_template_identity import template_family, template_name


@pytest.mark.parametrize("family", ["contract", "certificate", "introduction"])
def test_office_identity_distinguishes_ordinary_hr_forms(family):
    name = template_name(family, "Office A")
    assert template_family("Office A", name, "HR") == family
    assert template_family("Office B", name, "HR") is None
    assert template_family("Office A", "ordinary", "HR") is None


def test_specialized_module_identity_and_invalid_input():
    assert template_family("Office", "any", "hiring_order") == "hiring"
    assert template_family("Office", "any", "salary_change_order") == "salary"
    assert template_family("Office", "any", []) is None
