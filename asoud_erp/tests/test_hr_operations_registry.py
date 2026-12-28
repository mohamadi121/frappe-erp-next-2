from asoud_erp.api.v1.registry import classify, is_impactful, is_queued_mutation


def test_native_hr_writes_are_effectful_and_online_only():
    for method in (
        "hr_operations.save_shift_type", "hr_operations.create_shift_assignment",
        "hr_operations.update_shift_end", "hr_operations.update_default_shift",
        "hr_operations.save_exit", "hr.review_report", "hr_self_service.review_checkin",
    ):
        qualified = f"asoud_erp.api.v1.{method}"
        assert classify(qualified) == "write"
        assert is_impactful(qualified)
        assert not is_queued_mutation(qualified)


def test_native_hr_reads_are_not_mutations():
    for method in (
        "list_people", "list_shift_types", "list_shift_assignments",
        "get_leave_details", "list_report_reviews", "get_report_detail", "get_exit_state",
    ):
        qualified = f"asoud_erp.api.v1.hr_operations.{method}"
        assert classify(qualified) == "read"
        assert not is_queued_mutation(qualified)
        assert not is_impactful(qualified)
