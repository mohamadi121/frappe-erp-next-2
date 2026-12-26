from types import SimpleNamespace

import pytest

from asoud_erp.services import personnel_background as background
from asoud_erp.services.personnel_additional_background import highest_education


class Row(SimpleNamespace):
    def get(self, key):
        return getattr(self, key, None)

    def update(self, values):
        for key, value in values.items():
            setattr(self, key, value)


class Employee(Row):
    def append(self, table, values):
        self.get(table).append(Row(name="new-row", **values))

    def remove(self, row):
        self.external_work_history.remove(row)


def test_work_changes_keep_unexposed_values_and_other_rows():
    chosen = Row(name="row-1", company_name="قبل", salary=5000, contact="۰۲۱۰۰")
    other = Row(name="row-2", company_name="شرکت دیگر", salary=3400)
    employee = Employee(external_work_history=[chosen, other])
    change = background.parse_change("previous_work", {
        "operation": "update", "id": "row-1", "values": {"company": "بعد", "contact": None},
    })
    background.apply_change(employee, "previous_work", change)
    assert employee.external_work_history == [chosen, other]
    assert chosen.company_name == "بعد"
    assert chosen.salary == 5000
    assert chosen.contact is None
    assert other.company_name == "شرکت دیگر"
    assert "salary" not in background.rows(employee, "previous_work")[0]


def test_child_operations_never_accept_unrelated_or_hidden_fields():
    employee = Employee(external_work_history=[Row(name="row-1", company_name="کارفرما")])
    with pytest.raises(ValueError):
        background.parse_change("previous_work", {
            "operation": "create", "values": {"company": "کارفرما", "salary": 5000},
        })
    delete = background.parse_change("previous_work", {"operation": "delete", "id": "other-employee-row"})
    with pytest.raises(ValueError):
        background.apply_change(employee, "previous_work", delete)
    assert [row.name for row in employee.external_work_history] == ["row-1"]


def test_education_uses_standard_fields_and_persian_year_digits():
    employee = Employee(education=[])
    create = background.parse_change("education", {
        "operation": "create", "values": {"school": "دانشگاه", "year_of_passing": "۱۴۰۱"},
    })
    background.apply_change(employee, "education", create)
    row, = employee.education
    assert row.school_univ == "دانشگاه"
    assert row.year_of_passing == 1401


def test_education_rejects_conflicting_native_level_on_create():
    employee = Employee(company="دفتر", education=[])
    with pytest.raises(ValueError, match="سطح"):
        change = background.parse_change("education", {"operation": "create", "values": {
            "qualification": "کارشناسی", "level": "Post Graduate",
        }})
        background.apply_change(employee, "education", change)
    assert not employee.education


def test_education_preserves_historic_pair_for_unrelated_edit():
    row = Row(name="old-education", qualification="مدرک قدیمی", level="Under Graduate", school_univ="قبل")
    employee = Employee(company="دفتر", education=[row])
    change = background.parse_change("education", {
        "operation": "update", "id": row.name, "values": {"school": "بعد"},
    })
    background.apply_change(employee, "education", change)
    assert employee.education == [row]
    assert (row.qualification, row.level, row.school_univ) == ("مدرک قدیمی", "Under Graduate", "بعد")


def test_education_derives_native_level_from_selected_preset():
    employee = Employee(company="دفتر", education=[])
    change = background.parse_change("education", {"operation": "create", "values": {
        "qualification_option": "preset:6",
    }})
    background.apply_change(employee, "education", change)
    row, = employee.education
    assert (row.qualification, row.level) == ("کارشناسی", "Graduate")


def test_highest_education_uses_completed_rows_and_keeps_other_below_doctorate():
    doctorate = {"qualification": "دکتری تخصصی", "study_status": "Completed"}
    other = {"qualification": "سایر", "study_status": "Completed"}
    undeclared = {"qualification": "مقطع ناشناخته", "year_of_passing": 1403, "study_status": None}
    unfinished = {"qualification": "مقطع جدید", "study_status": "In Progress"}
    assert highest_education([other, doctorate, undeclared, unfinished],
                             {"سایر": 999, "مقطع ناشناخته": 999, "مقطع جدید": 999}) == doctorate
    assert highest_education([undeclared, unfinished], {}) is None
