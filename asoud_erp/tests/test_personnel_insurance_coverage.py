from datetime import date

import pytest

from asoud_erp.services import personnel_insurance as insurance
from asoud_erp.services.insurance_metadata import COVERAGE_FIELDS, WORKPLACE_FIELDS


def test_coverage_patch_preserves_absent_keys_and_validates_standard_date_values():
    change = insurance.parse_changes({"coverage_status": "Active", "coverage_start": "2026-03-21"})
    assert change == {"coverage_status": "Active", "coverage_start": "2026-03-21"}
    assert insurance.parse_changes({"coverage_end": ""}) == {"coverage_end": None}
    with pytest.raises(ValueError):
        insurance.parse_changes({"coverage_status": "Invented"})
    with pytest.raises(ValueError):
        insurance.parse_changes({"coverage_end": "2026-02-31"})
    with pytest.raises(ValueError):
        insurance.coverage_dates({"coverage_end": "2026-01-01"}, {
            COVERAGE_FIELDS["coverage_start"]: date(2026, 3, 21),
        })


def test_workplace_codes_are_shared_strings_and_can_be_explicitly_cleared():
    values = insurance.parse_workplace_changes({"workshop_code": "۰۰۵۷", "insurance_branch_code": ""})
    assert values == {WORKPLACE_FIELDS["workshop_code"]: "0057", WORKPLACE_FIELDS["insurance_branch_code"]: None}
    with pytest.raises(ValueError):
        insurance.parse_workplace_changes({"insurance_number": "0057"})


def test_native_version_projection_omits_other_employee_changes():
    assert insurance._version_status([
        ["health_insurance_no", "00561234", "00671234"],
        [COVERAGE_FIELDS["coverage_status"], "Active", "Ended"],
    ]) == {"from_status": "Active", "to_status": "Ended"}
