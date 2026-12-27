from datetime import date, datetime

from asoud_erp.services.attendance_work import (
    approved_request_values,
    calculate_day,
    summarize,
    timestamp_work_date,
)


def day(**changes):
    values = dict(day=date(2026, 12, 1), required=480, actual=600,
                  worked=[(480, 1080)], approved=[(960, 1050), (1020, 1080)], eligible=[(960, 1080)])
    return calculate_day(**(values | changes))


def test_approved_intervals_are_unioned_and_capped_by_actual_surplus():
    result = day()
    assert result['excess_minutes'] == 120
    assert result['approved_minutes'] == 120
    assert result['unapproved_minutes'] == 0


def test_approval_outside_actual_work_is_not_counted():
    assert day(approved=[(1080, 1200)])['approved_minutes'] == 0


def test_daily_deficit_does_not_cancel_another_days_surplus():
    result = summarize([day(), day(actual=420, worked=[(480, 900)], approved=[])])
    assert result['excess_minutes'] == 120
    assert result['deficit_minutes'] == 60
    assert result['actual_minutes'] == 1020


def test_missing_attendance_and_schedule_are_not_zero():
    result = day(actual=None)
    assert result['actual_minutes'] is None
    assert result['excess_minutes'] is None
    assert result['needs_review']
    summary = summarize([result, day()])
    assert summary['unprocessed_days'] == 1
    assert summary['actual_minutes'] == 600
    assert summary['partial']
    assert summarize([result])['actual_minutes'] is None
    assert day(required=None)['deficit_minutes'] is None


def test_night_shift_intervals_keep_the_work_date_and_break_gaps():
    result = day(worked=[(1320, 1560), (1590, 1830)], actual=480,
                 required=420, approved=[(1500, 1620)], eligible=[(1500, 1620)])
    assert result['date'] == '2026-12-01'
    assert result['approved_minutes'] == 60


def test_holiday_has_no_duty_but_still_requires_real_processed_work():
    assert day(required=0, actual=120, worked=[(480, 600)], approved=[])['excess_minutes'] == 120
    assert day(required=0, actual=None)['actual_minutes'] is None


def test_explicit_policy_rounding_and_cap_only():
    assert day(approved=[(960, 1069)], rounding=15, cap=90)['approved_minutes'] == 90
    assert day(approved=[(960, 1069)])['approved_minutes'] == 109


def test_unresolved_policy_or_evidence_is_visible():
    result = day(issues=['سیاست مأموریت مشخص نیست'])
    assert result['needs_review']
    assert result['issues'] == ['سیاست مأموریت مشخص نیست']


def test_unknown_approval_does_not_claim_zero_or_unapproved_surplus():
    result = day(approvals_known=False)
    assert result['approved_minutes'] is None
    assert result['unapproved_minutes'] is None


def test_inside_shift_approval_cannot_approve_outside_shift_surplus():
    assert day(approved=[(600, 720)])['approved_minutes'] == 0


def test_missing_overtime_policy_keeps_actual_but_marks_dependent_metrics_unknown():
    result = day(eligible=None)
    assert result['actual_minutes'] == 600
    assert result['approved_minutes'] is None
    totals = summarize([result])
    assert totals['partial_metrics']['approved_minutes']
    assert not totals['partial_metrics']['actual_minutes']


def test_corrected_request_values_use_frozen_form_and_latest_completed_response():
    snapshot = {'stages': [{'name': 'start', 'stage_type': 'Start'},
                           {'name': 'form', 'stage_type': 'User Task'},
                           {'name': 'review', 'stage_type': 'Approval'}],
                'transitions': [{'from_stage': 'start', 'to_stage': 'form'}]}
    task = dict(workflow_stage='form', status='Completed', completed_on='2026-12-01 10:00:00')
    tasks = [dict(task, name='2', response_json='{"end_time":"19:00"}'),
             dict(task, name='1', response_json='{"end_time":"18:00"}'),
             dict(task, name='3', workflow_stage='review', response_json='{"end_time":"22:00"}')]
    assert approved_request_values({'start_time': '17:00', 'end_time': '17:30'}, snapshot, tasks) == {
        'start_time': '17:00', 'end_time': '19:00'}


def test_unprocessed_night_evidence_uses_shift_date_across_month_boundary():
    shifts = {'night': {'start_time': '22:00:00', 'end_time': '06:00:00',
                        'allow_check_out_after_shift_end_time': 30}}
    assert timestamp_work_date(datetime(2026, 12, 1, 6, 10), [], 'night', shifts) == date(2026, 11, 30)
    assert timestamp_work_date(datetime(2026, 12, 1, 12), [], 'night', shifts) is None
    assert timestamp_work_date(datetime(2026, 12, 1, 6), [], None, shifts) is None


def test_valid_nonworking_day_has_real_zero_without_unknown_metrics():
    result = day(required=0, actual=0, worked=[], approved=[])
    assert all(result[key] == 0 for key in ('actual_minutes', 'required_minutes',
        'excess_minutes', 'deficit_minutes', 'approved_minutes', 'unapproved_minutes'))
    assert not summarize([result])['partial']
