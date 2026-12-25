"""Office and financial scope for HRMS bank reports and their exports."""

import frappe
from frappe.core.doctype.custom_role.custom_role import get_custom_allowed_roles
from frappe.core.doctype.report.report import Report

from asoud_erp.services.native_bank_access import DENIED
from asoud_erp.services.personnel_documents import can_see_financial
from asoud_erp.services.request_access import company_access

BANK_REPORTS = frozenset({"Bank Remittance", "Salary Payments via ECS"})


def bank_report(name):
    seen = set()
    while isinstance(name, str) and name and name not in seen:
        if name in BANK_REPORTS:
            return name
        seen.add(name)
        name = frappe.db.get_value("Report", name, "reference_report")
    return None


def _filters(values):
    try:
        result = frappe.parse_json(values) if isinstance(values, str) else values
    except ValueError:
        result = None
    return frappe._dict(result if isinstance(result, dict) else {})


def may_read_bank_report(report_name, filters, user):
    from asoud_erp.services.office_permission_scope import has_grant

    company = _filters(filters).get("company")
    if not isinstance(company, str) or not company or not company_access(company, user):
        return False
    if not can_see_financial(company, user):
        return False
    name = bank_report(report_name)
    if not name or not frappe.db.exists("Report", name):
        return False
    report = frappe.get_cached_doc("Report", name)
    roles = get_custom_allowed_roles("report", name) or [item.role for item in report.roles]
    return bool(not report.disabled and (not roles or set(roles).intersection(frappe.get_roles(user)))
                and frappe.has_permission(report.ref_doctype, "report", user=user)
                and has_grant(user, company, report.ref_doctype, "report"))


def _require_bank_report(report_name, filters, user=None):
    if not may_read_bank_report(report_name, filters, user or frappe.session.user):
        frappe.throw(DENIED, frappe.PermissionError)


@frappe.whitelist()
def run(report_name, filters=None, user=None, ignore_prepared_report=False, custom_columns=None,
        is_tree=False, parent_field=None, are_default_filters=True):
    from frappe.desk import query_report
    from frappe.utils import sbool

    if bank_report(report_name):
        report = query_report.get_report_doc(report_name)
        scope = report.get("custom_filters") if sbool(are_default_filters) and report.get("custom_filters") else filters
        _require_bank_report(report_name, scope)
        prepared_id = _filters(scope).get("prepared_report_name")
        if prepared_id:
            prepared = frappe.get_doc("Prepared Report", prepared_id)
            prepared.check_permission("read")
            if bank_report(prepared.report_name) != bank_report(report_name):
                frappe.throw(DENIED, frappe.PermissionError)
            _require_bank_report(prepared.report_name, prepared.filters)
            if _filters(scope).company != _filters(prepared.filters).company:
                frappe.throw(DENIED, frappe.PermissionError)
    return query_report.run(report_name, filters, user, ignore_prepared_report, custom_columns,
                            is_tree, parent_field, are_default_filters)


def _visible_employees(company):
    return frappe.get_list("Employee", filters={"company": company}, pluck="name", limit_page_length=0)


def _salary_payments_via_ecs(filters, visible):
    """Use HRMS columns and filters, and resolve bank fields within the authorized company."""
    import erpnext
    from hrms.payroll.report.salary_payments_via_ecs import salary_payments_via_ecs as original

    columns = original.get_columns(filters)
    if not visible:
        return columns, []
    visible_slips = frappe.get_list("Salary Slip", filters={"company": filters.company,
        "employee": ["in", visible], "docstatus": 1}, pluck="name", limit_page_length=0)
    if not visible_slips:
        return columns, []
    salary = frappe.qb.DocType("Salary Slip")
    query = (frappe.qb.from_(salary).select(salary.employee, salary.employee_name, salary.gross_pay, salary.net_pay)
             .where((salary.docstatus == 1) & salary.name.isin(visible_slips)))
    for constraint in original.get_conditions(filters):
        query = query.where(constraint)
    payroll = query.run(as_dict=True)
    fields = ["name", "branch", "bank_name", "bank_ac_no", "salary_mode"]
    ind = erpnext.get_region() == "India"
    if ind:
        fields.extend(("ifsc_code", "micr_code"))
    employees = {row.name: row for row in frappe.get_all("Employee", filters={"company": filters.company,
        "name": ["in", list({row.employee for row in payroll})]}, fields=fields)} if payroll else {}
    rows = []
    for item in payroll:
        employee = employees.get(item.employee)
        if not employee:
            continue
        row = {**item, "branch": employee.branch, "account_no": employee.salary_mode}
        if employee.salary_mode == "Bank":
            row.update(bank=employee.bank_name, account_no=employee.bank_ac_no)
            if ind:
                row.update(ifsc=employee.ifsc_code, micr=employee.micr_code)
        rows.append(row)
    return columns, rows


class ASOUDPayrollBankReport(Report):
    def execute_script_report(self, filters):
        name = bank_report(self.name)
        if not name:
            return super().execute_script_report(filters)
        filters = _filters(filters)
        _require_bank_report(name, filters)
        visible = _visible_employees(filters.company)
        if name == "Salary Payments via ECS":
            return _salary_payments_via_ecs(filters, visible)
        columns, rows, *rest = super().execute_script_report(filters)
        allowed = set(visible)
        payroll_entries = set()
        if rows:
            payroll_entries = set(frappe.get_list("Payroll Entry", filters={"company": filters.company,
                "name": ["in", list({row["payroll_no"] for row in rows})]}, pluck="name", limit_page_length=0))
        for column in columns:
            if column.get("fieldname") in {"employee_account_no", "debit_account"}:
                column["fieldtype"] = "Data"
        rows = [row for row in rows if row.get("payroll_no") in payroll_entries
                and (row.get("employee_name") or "").partition(": ")[0] in allowed]
        return columns, rows, *rest


@frappe.whitelist()
def export_query():
    from frappe.desk.query_report import export_query as native_export

    current = frappe.local.form_dict
    name = current.get("report_name")
    if not bank_report(name):
        return native_export()
    _require_bank_report(name, current.get("filters"))
    # Keep the native download. Do not send sensitive output as an unscoped email attachment.
    frappe.local.form_dict = frappe._dict(current, export_in_background=0)
    try:
        return native_export()
    finally:
        frappe.local.form_dict = current


def prepared_report_permission(doc, user=None, **kwargs):
    user = user or frappe.session.user
    if bank_report(doc.report_name):
        _require_bank_report(doc.report_name, doc.filters, user)
    return None


def bank_report_file_denied(file, user=None):
    user = user or frappe.session.user
    if not file.file_url or not file.is_private:
        return False
    links = frappe.get_all("File", filters={"file_url": file.file_url,
        "attached_to_doctype": ["in", ["Report", "Prepared Report"]]},
        fields=["attached_to_doctype", "attached_to_name"], limit_page_length=0)
    for link in links:
        if link.attached_to_doctype == "Report" and bank_report(link.attached_to_name):
            # An earlier background export depended on transient request filters.
            return user != "Administrator"
        if link.attached_to_doctype == "Prepared Report":
            report = frappe.db.get_value("Prepared Report", link.attached_to_name,
                                         ["report_name", "filters"], as_dict=True)
            if (report and bank_report(report.report_name)
                    and not may_read_bank_report(report.report_name, report.filters, user)):
                return True
    return False
