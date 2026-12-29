"""Office-scoped screens for native HR operations (online only)."""
import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import hr_operations as ops


@frappe.whitelist()
def list_people(company, section, query=None, start=0, length=20):
    return success(ops.people(company, section, query, start, length))


@frappe.whitelist()
def list_shift_types(company, start=0, length=20, query=None):
    return success(ops.shift_types(company, start, length, query))


@frappe.whitelist(methods=["POST"])
def save_shift_type(company, name, start_time, end_time, edit=0):
    return success(ops.save_shift_type(company, name, start_time, end_time, edit))


@frappe.whitelist()
def list_shift_assignments(company, employee, start=0, length=20):
    return success(ops.shift_assignments(company, employee, start, length))


@frappe.whitelist(methods=["POST"])
def create_shift_assignment(company, employee, shift_type, start_date, end_date=None):
    return success(ops.assign_shift(company, employee, shift_type, start_date, end_date))


@frappe.whitelist(methods=["POST"])
def update_shift_end(company, employee, assignment, end_date):
    return success(ops.update_shift_end(company, employee, assignment, end_date))


@frappe.whitelist(methods=["POST"])
def update_default_shift(company, employee, shift_type):
    return success(ops.default_shift(company, employee, shift_type))


@frappe.whitelist()
def get_leave_details(company, employee, as_of=None, status=None, start=0, length=20, history_kind="daily"):
    return success(ops.leave_details(company, employee, as_of, status, start, length, history_kind))


@frappe.whitelist()
def list_report_reviews(company, status=None, start=0, length=20):
    return success(ops.report_reviews(company, status, start, length))


@frappe.whitelist()
def get_report_detail(company, report):
    return success(ops.report_detail(company, report))


@frappe.whitelist()
def get_exit_state(company, employee):
    return success(ops.exit_state(company, employee))


@frappe.whitelist(methods=["POST"])
def save_exit(company, employee, last_day, reason, finish=0):
    return success(ops.save_exit(company, employee, last_day, reason, finish))


@frappe.whitelist(methods=["POST"])
def update_exit_draft(company, employee, interview, expected_day, last_day, reason):
    return success(ops.update_exit_draft(company, employee, interview, expected_day, last_day, reason))


@frappe.whitelist(methods=["POST"])
def cancel_exit_draft(company, employee, interview, expected_day, reason, restore_day=None, clear_date=0):
    return success(ops.cancel_exit_draft(company, employee, interview, expected_day, reason, restore_day, clear_date))


@frappe.whitelist()
def get_management_reports(company, report=None, from_date=None, to_date=None, group_by="department", start=0, length=20):
    from asoud_erp.services.hr_management_reports import report as management_report

    return success(management_report(company, report, from_date, to_date, group_by, start, length))
