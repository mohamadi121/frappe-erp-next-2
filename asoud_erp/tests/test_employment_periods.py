from datetime import date

import pytest

from asoud_erp.services.employment_periods import (
    collaboration_status,
    employee_periods,
    merge_periods,
    notice_period,
    probation,
    tenure,
)
from asoud_erp.services.personnel_contract import employment_type_label
from asoud_erp.services.personnel_file import (
    attendance_card,
    contract_card,
    count_card,
    current_salary,
    leave_card,
    manager_assignment,
    missing_employment_fields,
    overlapping_contracts,
    pair_contradicts,
    service_length,
    tenure_card,
)

TODAY = date(2026, 9, 25)


def p(start, end=None):
    return {"start": date.fromisoformat(start), "end": date.fromisoformat(end) if end else None}


def test_gaps_are_excluded_from_tenure() -> None:
    assert tenure([p("2020-01-01", "2021-01-01"), p("2023-01-01", "2023-07-01")], TODAY) == {
        "years": 1, "months": 6, "days": 547}


def test_overlapping_and_back_to_back_periods_count_once() -> None:
    assert merge_periods([p("2021-01-01", "2022-01-01"), p("2020-01-01", "2021-06-01"),
                          p("2022-01-02", "2022-03-01")], TODAY) == [(date(2020, 1, 1), date(2022, 3, 1))]
    assert tenure([p("2020-01-01", "2022-01-01"), p("2020-06-01", "2021-06-01")], TODAY)["years"] == 2


def test_open_and_future_periods_stop_at_today() -> None:
    assert tenure([p("2025-09-25")], TODAY) == {"years": 1, "months": 0, "days": 365}
    assert tenure([p("2027-01-01")], TODAY) == {"years": 0, "months": 0, "days": 0}
    assert tenure([], TODAY) == {"years": 0, "months": 0, "days": 0}


def test_leftover_days_of_separate_periods_add_up_to_a_month() -> None:
    assert tenure([p("2024-01-01", "2024-01-21"), p("2025-01-01", "2025-01-21")], TODAY)["months"] == 1


def test_single_period_keeps_the_previous_service_length() -> None:
    assert service_length("2020-03-21", TODAY) == {"years": 6, "months": 6, "days": 2379}
    assert service_length("2020-01-31", TODAY, until="2021-02-28") == {"years": 1, "months": 0, "days": 394}


@pytest.mark.parametrize("args, reason", [
    ((None, None, "Active"), "missing_start_date"),
    (("2020-01-01", None, "Left"), "missing_end_date"),
    (("2020-01-01", "2019-01-01", "Active"), "invalid_dates"),
    (("bad", None, "Active"), "invalid_dates"),
])
def test_unknown_periods_say_why(args, reason) -> None:
    assert employee_periods(*args, TODAY) == ([], reason)


def test_completed_exit_closes_the_period() -> None:
    assert employee_periods("2020-01-01", None, "Active", TODAY, exit_ended=True) == ([], "missing_end_date")
    assert service_length("2020-01-01", TODAY, status="Active", exit_ended=True) is None


def test_collaboration_status() -> None:
    assert collaboration_status("Active")["code"] == "active"
    assert collaboration_status("Active", exit_ended=True)["code"] == "ended"
    assert collaboration_status("Left")["label"] == "پایان همکاری"
    assert collaboration_status("", linked=False)["code"] == "unlinked"
    assert collaboration_status("Something")["code"] == "unknown"


def test_probation_and_notice_keep_unknown_apart_from_not_applicable() -> None:
    assert probation(None, None, "Active", TODAY)["applicable"] is None
    assert probation(None, None, "Left", TODAY) == {"applicable": False, "status": "not_applicable",
                                                    "label": "موضوعیت ندارد", "end_date": None}
    assert probation("2026-12-01", None, "Active", TODAY)["status"] == "in_progress"
    assert probation("2026-01-01", None, "Active", TODAY)["status"] == "awaiting_confirmation"
    assert probation("2026-01-01", "2026-02-01", "Active", TODAY)["end_date"] == "2026-02-01"
    assert notice_period(0, "Active") == {"applicable": None, "state": "not_recorded", "days": None}
    assert notice_period(30, "Active")["days"] == 30
    assert notice_period(0, "Left")["state"] == "not_applicable"


def test_salary_conflict_leaves_the_amount_unknown() -> None:
    old, a, b = ({"name": n, "from_date": d} for n, d in
                 (("old", "2025-01-01"), ("a", "2026-01-01"), ("b", "2026-01-01")))
    future = {"name": "next", "from_date": "2027-01-01"}
    assert current_salary([future, a, b, old], TODAY) == (None, [a, b])
    assert current_salary([future, a, old], TODAY) == (a, [])
    assert current_salary([future], TODAY) == (None, [])


def test_cards_separate_zero_missing_and_unreadable() -> None:
    assert tenure_card({"years": 0, "months": 0, "days": 0}, None)["state"] == "zero"
    assert tenure_card(None, "missing_start_date")["state"] == "not_recorded"
    assert tenure_card(None, "not_linked")["state"] == "unavailable"
    assert leave_card([])["state"] == "not_recorded"
    assert leave_card([{"remaining_leaves": 0}])["state"] == "zero"
    assert leave_card([{"remaining_leaves": 3}])["remaining"] == 3
    assert attendance_card({"by_status": {}, "checkins": 2})["reason"] == "unprocessed_checkins"
    assert attendance_card({"by_status": {}})["absent"] is None
    assert attendance_card({"by_status": {"Present": 1}, "absent": 0, "late_entries": 0,
                            "early_exits": 0})["state"] == "zero"
    assert count_card(0, total=0)["state"] == "not_recorded"
    assert count_card(0, total=4)["state"] == "zero"
    assert count_card(2)["state"] == "ok"


def test_contract_card() -> None:
    rows = [{"name": "old", "state": "expired", "end_date": "2025-01-01"},
            {"name": "now", "state": "active", "end_date": "", "days_remaining": None}]
    card = contract_card(rows, "2030-01-01", TODAY)
    assert (card["contract"], card["reason"], card["end_date"]) == ("now", "open_ended", None)
    assert contract_card([], "2026-10-05", TODAY)["days_remaining"] == 10
    assert contract_card([{"name": "d", "state": "draft"}], None, TODAY)["reason"] == "no_final_contract"


def test_overlaps_ignore_addenda_and_cancelled() -> None:
    rows = [{"name": "a", "start_date": "2026-01-01", "end_date": "2026-06-30", "docstatus": 1},
            {"name": "b", "start_date": "2026-06-30", "end_date": "", "docstatus": 0},
            {"name": "c", "start_date": "2026-01-01", "end_date": "", "docstatus": 2},
            {"name": "d", "start_date": "2026-01-01", "end_date": "", "docstatus": 1, "amendment": True}]
    assert overlapping_contracts(rows) == {"a": ["b"], "b": ["a"]}


def test_manager_date_is_only_the_change_that_is_still_in_force() -> None:
    history = [{"date": "2024-01-01", "manager": "A"}, {"date": "2025-01-01", "manager": "B"}]
    assert manager_assignment(history, "B") == "2025-01-01"
    assert manager_assignment(history, "A") is None
    assert manager_assignment([], "A") is None


def test_labels_missing_fields_and_position_pairs() -> None:
    assert employment_type_label("Intern") == "کارورز"
    assert employment_type_label("Full-time") == "تمام‌وقت"
    assert employment_type_label("قرارداد خاص") == "قرارداد خاص"
    assert missing_employment_fields({"birth_date": "", "national_id": "1", "department": None}) == [
        {"field": "birth_date", "label": "تاریخ تولد", "section": "personal", "blocking": True},
        {"field": "department", "label": "واحد سازمانی", "section": "organization", "blocking": False}]
    jobs = [{"designation": "Lead", "department": "Sales"}, {"designation": "Lead", "department": ""}]
    assert pair_contradicts(jobs, "Lead", "HR")
    assert not pair_contradicts(jobs, "Lead", "Sales")
    assert not pair_contradicts(jobs, "Other", "HR")
    assert not pair_contradicts(jobs, "Lead", "")
