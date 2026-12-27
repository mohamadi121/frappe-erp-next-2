"""Payroll processing on HRMS: structure assignments, payroll entries and salary slips.

The calculation (components, formulas, taxes, insurance) lives in HRMS Salary
Components and Salary Structures. This module assigns structures to employees,
runs a Payroll Entry for a period (HRMS creates the salary slips), and submits
the slips (HRMS books the accrual journal entry).
"""

from datetime import date

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import erp_documents
from asoud_erp.services.office_permission_scope import hr_subject_access
from asoud_erp.services.request_access import require_company
from asoud_erp.services.transaction_lines import number, paging

MANAGER_ROLES = ("System Manager", "HR Manager")
ASSIGNMENT_ROLES = ("System Manager", "HR Manager", "HR User")
FREQUENCIES = {"Monthly", "Fortnightly", "Bimonthly", "Weekly", "Daily"}
ASSIGNMENT = "Salary Structure Assignment"


def can_start_initial_assignment(company, employee):
    return bool(employee and employee.status == "Active"
                and set(frappe.get_roles()).intersection(ASSIGNMENT_ROLES)
                and hr_subject_access(company, employee.name, ASSIGNMENT, "create")
                and frappe.has_permission(ASSIGNMENT, "create"))


def _existing_assignment(company, employee, *, lock=False):
    # On a write, use a current locking read after serializing on Employee.
    return frappe.db.get_value(ASSIGNMENT, {"company": company, "employee": employee,
                                          "docstatus": ["<", 2]}, "docstatus", for_update=lock)


@frappe.whitelist()
def payroll_options(company: str, initial_employee: str | None = None, resume_draft: int = 0) -> dict:
    erp_documents.require_roles(ASSIGNMENT_ROLES)
    require_company(company)
    from asoud_erp.services import salary_setup_templates
    values = frappe.get_cached_value("Company", company, ["default_payroll_payable_account", "cost_center",
                                                         "default_currency"], as_dict=True)
    structure_filters = {"company": company, "docstatus": 1, "is_active": "Yes"}
    can_read_structure = frappe.has_permission("Salary Structure", "read")
    structures = frappe.get_list("Salary Structure", filters=structure_filters,
                                 fields=["name", "payroll_frequency", "currency"], order_by="name asc",
                                 limit_page_length=0) if can_read_structure else []
    hidden_structure = not structures and can_read_structure and frappe.db.exists("Salary Structure", structure_filters)
    data = {
        "currency": values.default_currency,
        "payroll_payable_account": values.default_payroll_payable_account,
        "cost_center": values.cost_center,
        "frequencies": sorted(FREQUENCIES),
        "salary_structures": structures,
        "salary_structure_state": ("not_permitted" if not can_read_structure or hidden_structure else
                                   "ready" if structures else "not_configured"),
        "can_manage_structures": frappe.has_permission("Salary Structure", "write") and
                                 frappe.has_permission("Salary Component", "write"),
        "can_create_salary_preset": bool(set(frappe.get_roles()).intersection(MANAGER_ROLES)
                                         and salary_setup_templates.can_create()),
        "salary_presets": salary_setup_templates.options(),
    }
    if initial_employee:
        employee = frappe.db.get_value("Employee", {"name": initial_employee, "company": company},
                                       ["name", "status", "date_of_joining"], as_dict=True)
        if not employee or employee.status != "Active":
            frappe.throw(_("مجوز تخصیص اولیه حقوق برای این پرسنل وجود ندارد."), frappe.PermissionError)
        rows = frappe.db.get_values(ASSIGNMENT, {"company": company, "employee": initial_employee, "docstatus": ["<", 2]},
            ["name", "docstatus"], as_dict=True, limit=2)
        if (len(rows) == 1 and rows[0].docstatus == 0 and cint(resume_draft)
                and hr_subject_access(company, initial_employee, ASSIGNMENT, "write")
                and frappe.has_permission(ASSIGNMENT, "write", doc=rows[0].name)):
            draft = frappe.db.get_value(ASSIGNMENT, rows[0].name,
                ["name", "salary_structure", "from_date", "base", "variable", "modified"], as_dict=True)
            data["assignment_draft"] = {**draft, "from_date": str(draft.from_date), "revision": str(draft.modified)}
            data["assignment_draft"].pop("modified", None)
        elif not can_start_initial_assignment(company, employee):
            frappe.throw(_("مجوز تخصیص اولیه حقوق برای این پرسنل وجود ندارد."), frappe.PermissionError)
        elif rows:
            frappe.throw(_("برای این پرسنل قبلاً تخصیص حقوق یا پیش‌نویس ثبت شده است."))
        joining = employee.date_of_joining
        data["minimum_date"] = str(joining) if joining else None
    return success(data)


@frappe.whitelist(methods=["POST"])
def create_salary_setup_draft(company: str, title: str, preset: str) -> dict:
    """Create native salary setup records only, under the caller's native permissions."""
    erp_documents.require_roles(MANAGER_ROLES, company)
    require_company(company)
    from asoud_erp.services import salary_setup_templates

    return success(salary_setup_templates.create_draft(company, title, preset))


# ---------------------------------------------------------------- structure assignments

@frappe.whitelist()
def list_salary_structure_assignments(company: str, employee: str | None = None, limit_start: int = 0,
                                      limit_page_length: int = 50) -> dict:
    erp_documents.require_roles(ASSIGNMENT_ROLES)
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=200)
    filters: dict = {"company": company, "docstatus": 1}
    if employee:
        filters["employee"] = employee
    rows = frappe.get_list("Salary Structure Assignment", filters=filters,
                           fields=["name", "employee", "employee_name", "salary_structure", "from_date",
                                   "base", "variable", "currency"],
                           order_by="from_date desc", limit_start=start, limit_page_length=length)
    return success(rows, meta=erp_documents.list_meta(start, length, rows))


@frappe.whitelist(methods=["POST"])
def create_salary_structure_assignment(employee: str, salary_structure: str, from_date: str, base,
                                       variable=0, payroll_payable_account: str | None = None,
                                       submit: int = 1, initial_only: int = 0,
                                       draft: str | None = None, revision: str | None = None) -> dict:
    """Gives an employee a salary structure from a date, with its base (and variable) pay.

    Payroll entries pick employees by this payable account (default: the company's).
    """
    erp_documents.require_roles(ASSIGNMENT_ROLES)
    company = frappe.db.get_value("Employee", employee, "company")
    if not company:
        frappe.throw(_("Employee {0} does not exist").format(employee), frappe.DoesNotExistError)
    require_company(company)
    if draft and not cint(initial_only):
        frappe.throw(_("ویرایش پیش‌نویس فقط از مسیر تخصیص اولیه مجاز است."))
    existing = None
    if cint(initial_only):
        target = frappe.db.get_value("Employee", {"name": employee, "company": company},
                                     ["name", "status", "date_of_joining"], as_dict=True, for_update=True)
        if draft and target and target.status == "Active":
            if not hr_subject_access(company, employee, ASSIGNMENT, "write"):
                frappe.throw(_("مجوز ویرایش پیش‌نویس تخصیص حقوق را ندارید."), frappe.PermissionError)
            existing = frappe.get_doc(ASSIGNMENT, draft, for_update=True)
            if existing.company != company or existing.employee != employee or existing.docstatus != 0:
                frappe.throw(_("پیش‌نویس تخصیص برای این پرسنل در دسترس نیست."), frappe.PermissionError)
            existing.check_permission("write")
            if not revision or str(existing.modified) != revision:
                frappe.throw(_("پیش‌نویس تخصیص تغییر کرده است. آن را دوباره بارگیری کنید."), frappe.TimestampMismatchError)
            if frappe.db.get_value(ASSIGNMENT, {"company": company, "employee": employee,
                "name": ["!=", draft], "docstatus": ["<", 2]}, "name", for_update=True):
                frappe.throw(_("تخصیص دیگری برای این پرسنل ثبت شده است."))
        elif not can_start_initial_assignment(company, target):
            frappe.throw(_("مجوز تخصیص اولیه حقوق برای این پرسنل وجود ندارد."), frappe.PermissionError)
        if not existing and _existing_assignment(company, employee, lock=True) is not None:
            frappe.throw(_("برای این پرسنل قبلاً تخصیص حقوق یا پیش‌نویس ثبت شده است."))
        try:
            effective = date.fromisoformat(from_date)
        except (ValueError, TypeError):
            frappe.throw(_("تاریخ اثر تخصیص معتبر نیست."))
        if target.date_of_joining and effective < getdate(target.date_of_joining):
            frappe.throw(_("تاریخ اثر تخصیص باید مشخص و بعد از شروع همکاری یا برابر آن باشد."))
        if not frappe.db.exists("Salary Structure", {"name": salary_structure, "company": company,
                                                      "docstatus": 1, "is_active": "Yes"}) or not frappe.has_permission(
            "Salary Structure", "read", doc=salary_structure,
        ):
            frappe.throw(_("ساختار حقوق تأییدشدهٔ همین دفتر را انتخاب کنید."))
        submit = 0
        payroll_payable_account = None
    try:
        base_pay = number(base, "Base", minimum=0)
        variable_pay = number(variable or 0, "Variable", minimum=0)
    except ValueError as error:
        frappe.throw(_(str(error)))
    fields = {
        "doctype": "Salary Structure Assignment", "employee": employee, "company": company,
        "salary_structure": salary_structure, "from_date": getdate(from_date), "base": base_pay,
        "variable": variable_pay, "currency": frappe.db.get_value("Salary Structure", salary_structure, "currency"),
        "payroll_payable_account": payroll_payable_account
        or frappe.get_cached_value("Company", company, "default_payroll_payable_account"),
    }
    if existing:
        doc = existing
        fields.pop("doctype")
        doc.update(fields)
        doc.save()
    else:
        doc = frappe.get_doc(fields)
        erp_documents.insert(doc, submit_now=cint(submit))
    return success({"name": doc.name, "employee": doc.employee, "salary_structure": doc.salary_structure,
                    "from_date": str(doc.from_date), "base": flt(doc.base), "variable": flt(doc.variable),
                    "docstatus": doc.docstatus})


@frappe.whitelist(methods=["GET", "POST"])
def get_employee_compensation_records(company: str, employee: str, limit_start: int = 0,
                                      limit_page_length: int = 20, effective_date: str | None = None) -> dict:
    """Read the employee's native compensation records without running payroll."""
    from asoud_erp.services.personnel_compensation import read

    return success(read(company, employee, limit_start, limit_page_length, effective_date))


@frappe.whitelist(methods=["POST"])
def save_employee_compensation_record(company: str, employee: str, values, request_id: str,
                                      name: str | None = None, revision: str | None = None,
                                      reason: str | None = None) -> dict:
    """Create or edit an authorized Additional Salary draft."""
    from asoud_erp.services.personnel_compensation import save

    return success(save(company, employee, values, request_id, name=name, revision=revision, reason=reason))


# ---------------------------------------------------------------- payroll entries

def serialize_payroll_entry(doc) -> dict:
    slips = frappe.get_all("Salary Slip", filters={"payroll_entry": doc.name, "docstatus": ["<", 2]},
                           fields=["name", "employee", "employee_name", "gross_pay", "total_deduction",
                                   "net_pay", "docstatus"], order_by="employee_name asc")
    return {
        "name": doc.name, "company": doc.company, "status": doc.status, "docstatus": doc.docstatus,
        "posting_date": str(doc.posting_date), "start_date": str(doc.start_date), "end_date": str(doc.end_date),
        "payroll_frequency": doc.payroll_frequency, "currency": doc.currency,
        "number_of_employees": cint(doc.number_of_employees),
        "salary_slips_created": cint(doc.salary_slips_created),
        "salary_slips_submitted": cint(doc.salary_slips_submitted),
        "totals": {key: flt(sum(flt(row[key]) for row in slips))
                   for key in ("gross_pay", "total_deduction", "net_pay")},
        "salary_slips": slips,
        "error_message": doc.error_message or "",
    }


@frappe.whitelist(methods=["POST"])
def create_payroll_entry(company: str, start_date: str, end_date: str, posting_date: str | None = None,
                         payroll_frequency: str = "Monthly", department: str | None = None,
                         branch: str | None = None, designation: str | None = None,
                         validate_attendance: int = 0) -> dict:
    """Runs payroll for a period: HRMS picks the employees with an active structure and
    creates their draft salary slips (queued in the background above 30 employees)."""
    erp_documents.require_roles(MANAGER_ROLES)
    require_company(company)
    if payroll_frequency not in FREQUENCIES:
        frappe.throw(_("Invalid payroll frequency"))
    start, end = getdate(start_date), getdate(end_date)
    if start > end:
        frappe.throw(_("Start date must not be after end date"))
    values = frappe.get_cached_value("Company", company, ["default_payroll_payable_account", "cost_center",
                                                         "default_currency"], as_dict=True)
    if not values.default_payroll_payable_account:
        frappe.throw(_("Set the Default Payroll Payable Account of company {0}").format(company))
    doc = frappe.get_doc({
        "doctype": "Payroll Entry", "company": company, "posting_date": getdate(posting_date or nowdate()),
        "payroll_frequency": payroll_frequency, "start_date": start, "end_date": end,
        "department": department or None, "branch": branch or None, "designation": designation or None,
        "validate_attendance": cint(validate_attendance), "cost_center": values.cost_center,
        "currency": values.default_currency, "exchange_rate": 1,
        "payroll_payable_account": values.default_payroll_payable_account,
    })
    doc.insert()
    doc.fill_employee_details()  # HRMS throws when no employee has a matching assignment
    doc.save()
    doc.submit()
    doc.reload()
    return success(serialize_payroll_entry(doc))


@frappe.whitelist(methods=["POST"])
def submit_payroll_salary_slips(payroll_entry: str) -> dict:
    """Submits the draft slips of a payroll entry; HRMS books the payroll accrual journal entry."""
    erp_documents.require_roles(MANAGER_ROLES)
    doc = erp_documents.load("Payroll Entry", payroll_entry, "write")
    if doc.docstatus != 1:
        frappe.throw(_("Submit the payroll entry first"))
    doc.submit_salary_slips()
    doc.reload()
    return success(serialize_payroll_entry(doc))


@frappe.whitelist()
def list_payroll_entries(company: str, limit_start: int = 0, limit_page_length: int = 20) -> dict:
    erp_documents.require_roles(MANAGER_ROLES)
    require_company(company)
    start, length = paging(limit_start, limit_page_length)
    rows = frappe.get_list("Payroll Entry", filters={"company": company},
                           fields=["name", "posting_date", "start_date", "end_date", "payroll_frequency",
                                   "number_of_employees", "status", "docstatus"],
                           order_by="start_date desc", limit_start=start, limit_page_length=length)
    return success(rows, meta=erp_documents.list_meta(start, length, rows))


@frappe.whitelist()
def get_payroll_entry(name: str) -> dict:
    erp_documents.require_roles(MANAGER_ROLES)
    return success(serialize_payroll_entry(erp_documents.load("Payroll Entry", name)))
