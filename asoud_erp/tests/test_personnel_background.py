from types import SimpleNamespace

import pytest

from asoud_erp.services import personnel_background as background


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
