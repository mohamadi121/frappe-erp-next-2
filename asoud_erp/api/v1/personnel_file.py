"""The personnel file (پرونده پرسنلی) and the employee's own panel.

One read aggregates what HR and the employee see about a person, from the
standard records: Employee (personal, organizational, employment data,
education, work history), ERPNext Contract (party type Employee), HRMS Salary
Structure Assignment and Salary Slip, Employee Promotion and Transfer, Attendance,
Employee Checkin, leave balances, private Files and change Versions.

Access follows `api.v1.personnel`: HR Manager and System Manager see every
profile of their companies; an employee sees only their own. Bank details are
never returned (they stay on the ERPNext Employee form).
"""

import base64
import html
import json
from datetime import timedelta
from pathlib import PurePosixPath

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, strip_html

from asoud_erp.api.v1 import personnel as personnel_api
from asoud_erp.api.v1.responses import success
from asoud_erp.services import personnel_bank, personnel_documents
from asoud_erp.services.employment_contract import contract_overlap_confirmation, contract_signature_method
from asoud_erp.services.employment_periods import (
    collaboration_status,
    employee_periods,
    notice_period,
    probation,
    tenure,
)
from asoud_erp.services.geo import country_label
from asoud_erp.services.onboarding import own_admin_person
from asoud_erp.services.organization_labels import organization_label, persian_designation
from asoud_erp.services.personnel_contract import employment_type_label
from asoud_erp.services.personnel_employee import (
    EMPLOYEE_FIELD_LABELS,
    EMPLOYEE_FIELDS,
    employee_for,
)
from asoud_erp.services.personnel_file import (
    CONTRACT_STATE_LABELS,
    CORE_FIELD_LABELS,
    HISTORY_FIELD_LABELS,
    HISTORY_FIELDS,
    HISTORY_LIMIT,
    HISTORY_TITLES,
    VALUE_LABELS,
    as_date,
    attendance_card,
    contract_card,
    contract_state,
    count_card,
    current_salary,
    days_remaining,
    failed_card,
    leave_card,
    manager_assignment,
    missing_employment_fields,
    overlapping_contracts,
    pair_contradicts,
    promotion_rows,
    sort_history,
    tenure_card,
)

ACTIVITY_LIMIT = 15
ANNOUNCEMENT_LIMIT = 5
VERSION_LIMIT = 200
ATTENDANCE_MAX_DAYS = 366
BANK_NUMBER_LABELS = {"iban": "شماره شبا", "bank_ac_no": "شماره حساب", "account_number": "شماره حساب",
                      "asoud_card_number": "شماره کارت", "card_number": "شماره کارت",
                      "asoud_account_holder": "نام صاحب حساب", "account_holder": "نام صاحب حساب",
                      "bank_name": "بانک"}
MAX_FILE_BYTES = 5 * 1024 * 1024


def _label(doctype: str, name: str | None, field: str) -> str:
    if not name:
        return ""
    return frappe.db.get_value(doctype, name, field) or name


def _has(doctype: str) -> bool:
    return bool(frappe.db.exists("DocType", doctype))


def _my_profile() -> str:
    from asoud_erp.services.self_service import active_employee

    return active_employee().name


def _require_manager():
    if not personnel_api._manager():
        frappe.throw(_("Only HR managers can change the personnel file"), frappe.PermissionError)


# ---------------------------------------------------------------- sections

def _standing(person, employee, row, today):
    """Status and tenure, computed once for every part of the file."""
    exit_ended = False
    if employee:
        from asoud_erp.services.form_execution.exit import ended_employees

        exit_ended = employee.name in ended_employees(person.company, [employee.name])
    status = collaboration_status(employee.status if employee else "", linked=bool(employee),
                                  exit_ended=exit_ended)
    periods, reason = employee_periods(
        row.get("date_of_joining"), employee.relieving_date, employee.status, today, exit_ended=exit_ended,
    ) if employee else ([], "not_linked")
    return {"status": status, "reason": reason, "length": None if reason else tenure(periods, today),
            "periods": [{"start": str(item["start"]), "end": str(item["end"] or ""),
                         "current": item["end"] is None or item["end"] >= today} for item in periods]}


def _header(person, employee, row, standing):
    title = row.get("job_title_label") or ""
    designation_label = organization_label(title)
    persian_title = persian_designation(title)
    return {
        "name": row.get("display_name") or person.get("display_name") or "",
        "employee_code": employee.name if employee else None,
        "shared_person_code": row.get("shared_person_code"),
        "designation": row.get("job_title") or "",
        "designation_label": designation_label,
        "designation_persian_label": persian_title,
        "designation_requires_review": bool((row.get("job_title") or title) and not persian_title),
        "position_label": row.get("position_label") or "",
        "job_label": designation_label or organization_label(row.get("position_label")),
        "department": row.get("department") or "",
        "department_name": organization_label(row.get("department_label")),
        "company": person.company,
        "status": employee.status if employee else "",
        "collaboration_status": standing["status"],
        "photo_record": row.get("photo_record"),
        "employment_type": row.get("employment_type") or "",
        "employment_type_label": employment_type_label(row.get("employment_type")),
        "date_of_joining": row.get("date_of_joining") or "",
        "service_length": standing["length"],
        "periods": standing["periods"],
        "linked": bool(employee),
    }


def _personal(employee, row):
    data = {key: row.get(key) or "" for key in (
        "national_id", "father_name", "birth_date", "employee_gender", "marital_status", "blood_group",
        "mobile", "phone", "email", "company_email", "address_line", "province", "city", "postal_code",
        "family_background")}
    data.update({key: row.get(key) or "" for key in personnel_api.PERSON_IDENTITY_EXTENSIONS if key in row})
    data["emergency"] = {"name": row.get("emergency_contact_name") or "",
                         "phone": row.get("emergency_phone") or "",
                         "relation": row.get("emergency_relation") or ""}
    data["permanent_address"] = (employee.permanent_address or "") if employee else ""
    data["education"] = [
        {"qualification": r.qualification or "", "school": r.school_univ or "", "level": r.level or "",
         "year_of_passing": cint(r.year_of_passing) or None, "major": r.maj_opt_subj or ""}
        for r in (employee.education if employee else [])]
    # Previous salary in external history is deliberately left out.
    data["previous_work"] = [
        {"company": r.company_name or "", "designation": r.designation or "",
         "experience": r.total_experience or ""}
        for r in (employee.external_work_history if employee else [])]
    return data


def _manager_photo(employee: str, company: str):
    """The direct manager's photo: their private Employee file, else their personnel record.

    A manager does not need a personnel file of their own for the photo to show.
    """
    native = personnel_api.native_photo(employee)
    if native:
        return native
    manager_profile = frappe.db.get_value(
        "ASOUD Party Profile", {"employee": employee, "company": company}, "name"
    )
    if not manager_profile:
        return None
    return personnel_api.photo_record(manager_profile, employee)


def _employee_versions(employee):
    """Newest native change records of the Employee, as ``(creation, owner, changes)``."""
    if not employee:
        return []
    rows = frappe.get_all("Version", filters={"ref_doctype": "Employee", "docname": employee.name},
                          fields=["creation", "owner", "data"], order_by="creation desc",
                          limit_page_length=VERSION_LIMIT)
    return [(str(row.creation), row.owner, _changes(row.data)) for row in rows]


def _changes(data):
    return [change for change in (frappe.parse_json(data or "{}").get("changed") or [])
            if isinstance(change, list) and len(change) == 3 and str(change[1] or "") != str(change[2] or "")]


def _chart_entries(employee):
    """Every assignment the organization chart has recorded for this Employee."""
    raw = frappe.db.get_value("ASOUD Organization Chart", {"company": employee.company}, "structure_json")
    key = f"employee:{employee.name}"
    return [(position, item) for position in json.loads(raw or "[]")
            for item in position.get("assignment_history") or [] if item.get("employee") == key]


def _names(doctype, field, values, company=None):
    values = sorted({value for value in values if value})
    if not values:
        return {}
    filters = {"name": ["in", values]}
    if company:
        filters["company"] = company
    return {row.name: row.get(field) or row.name for row in frappe.get_all(
        doctype, filters=filters, fields=["name", field], limit_page_length=0)}


def _manager_history(employee, versions, include_reason):
    """Recorded manager changes, newest first; nothing is inferred from the current value."""
    entries = []
    for _position, item in _chart_entries(employee):
        for change in item.get("reporting_history") or []:
            if change.get("status") == "applied" and change.get("before_manager") != change.get("manager"):
                entries.append({"date": change.get("effective_date"), "manager": change.get("manager"),
                                "previous": change.get("before_manager"), "source": "chart",
                                "actor": change.get("actor"), "reason": change.get("reason") or ""})
    entries.reverse()
    for creation, owner, changes in versions:
        entries += [{"date": creation[:10], "manager": new or None, "previous": old or None, "source": "record",
                     "actor": owner, "reason": ""} for field, old, new in changes if field == "reports_to"]
    entries.sort(key=lambda row: row["date"] or "", reverse=True)
    entries = entries[:HISTORY_LIMIT]
    names = _names("Employee", "employee_name",
                   [row[key] for row in entries for key in ("manager", "previous")], employee.company)
    return [{"date": row["date"], "manager": row["manager"], "manager_name": names.get(row["manager"]),
             "previous": row["previous"], "previous_name": names.get(row["previous"]), "source": row["source"],
             "by": frappe.utils.get_fullname(row["actor"]) if row["actor"] else "",
             "reason": row["reason"] if include_reason else ""} for row in entries]


def _organization(employee, row, versions=(), include_reason=False):
    if not employee:
        return {"department": row.get("department") or "", "designation": row.get("job_title") or "",
                "manager_source": None, "manager_editable": False, "manager_assigned_on": None,
                "manager_history": []}
    from asoud_erp.services.personnel_employee import chart_assignment

    assigned = chart_assignment(employee.company, employee.name) or {}
    department = assigned.get("department") or employee.department
    path, current = [], department
    while current and len(path) < 10:
        values = frappe.db.get_value("Department", {"name": current, "company": employee.company},
                                     ["department_name", "parent_department", "is_group"],
                                     as_dict=True)
        if not values:
            break
        if values.department_name != "All Departments":
            path.insert(0, organization_label(values.department_name))
        current = values.parent_department
    manager = None
    if employee.reports_to:
        values = frappe.db.get_value("Employee", {"name": employee.reports_to, "company": employee.company},
                                     ["name", "employee_name", "designation", "department"], as_dict=True)
        if values:
            manager = {"employee": values.name, "name": values.employee_name,
                       "designation": values.designation or "",
                       "department_name": organization_label(
                           _label("Department", values.department, "department_name")),
                       "photo_record": _manager_photo(values.name, employee.company)}
    from asoud_erp.services.person_identity import personnel_number

    history = _manager_history(employee, versions, include_reason)
    return {
        "company": employee.company,
        "department": department or "",
        "department_name": organization_label(_label("Department", department, "department_name")),
        "department_path": path,
        "designation": assigned.get("designation") or employee.designation or "",
        "position_id": assigned.get("position_id"),
        "position_label": assigned.get("title"),
        "manager_mode": assigned.get("manager_mode"),
        "manager_source": "chart" if assigned else "manual" if employee.reports_to else None,
        "manager_editable": not assigned,
        "manager_missing_reason": None if manager else assigned.get('manager_missing_reason') or 'جایگاه سازمانی تخصیص نیافته است.',
        "manager_assigned_on": manager_assignment(history, employee.reports_to),
        "manager_history": history,
        "branch": employee.branch or "",
        "employee_number": personnel_number(employee.get("employee_number"), row.get("shared_person_code")),
        "reports_to": manager,
        "direct_reports": frappe.db.count("Employee", {
            "reports_to": employee.name, "company": employee.company, "status": "Active",
        }),
    }


def _employment(person, employee, row, today, standing, versions=()):
    values = {"office": person.company, "employee_link": person.employee, **{
        key: row.get(key) for key in ("employee_gender", "birth_date", "date_of_joining", "national_id",
                                      "department", "job_title", "employment_type")}}
    data = {
        "employment_type": row.get("employment_type") or "",
        "employment_type_label": employment_type_label(row.get("employment_type")),
        "date_of_joining": row.get("date_of_joining") or "",
        "status": employee.status if employee else "",
        "collaboration_status": standing["status"],
        "service_length": standing["length"],
        "missing_fields": missing_employment_fields(values),
    }
    if employee:
        from asoud_erp.services.office_permission_scope import hr_subject_access

        changed = next(((creation[:10], old, new) for creation, _owner, changes in versions
                        for field, old, new in changes if field == "status" and new == employee.status), None)
        status_changed_at = changed[0] if changed else ""
        settlement = None
        ended = employee.status in ("Left", "Retired")
        if ((ended or personnel_api._manager(employee.company, "read")) and _has("Full and Final Statement")
                and hr_subject_access(employee.company, employee.name, 'Full and Final Statement')):
            from asoud_erp.services.request_void_actions import voided_documents

            voided = voided_documents("Full and Final Statement")
            filters = {"employee": employee.name, "company": employee.company, "docstatus": ["<", 2]}
            if voided:
                filters["name"] = ["not in", list(voided)]
            statement = frappe.db.get_value(
                "Full and Final Statement", filters, ["name", "status", "docstatus"],
                as_dict=True, order_by="creation desc",
            )
            if statement and (ended or frappe.has_permission("Full and Final Statement", "read", statement.name)):
                settlement = {"status": statement.status, "docstatus": statement.docstatus,
                              "state": "draft" if statement.docstatus == 0 else "paid" if statement.status == "Paid" else "submitted"}
        data.update({
            "scheduled_confirmation_date": str(employee.scheduled_confirmation_date or ""),
            "final_confirmation_date": str(employee.final_confirmation_date or ""),
            "contract_end_date": str(employee.contract_end_date or ""),
            "planned_end_date": str(employee.get("custom_asoud_planned_end_date") or ""),
            "employment_type_changes": _employment_type_history(employee),
            "notice_number_of_days": cint(employee.notice_number_of_days),
            "relieving_date": str(employee.relieving_date or ""),
            "status_changed_at": status_changed_at,
            "last_status_change": {
                "state": "ok" if changed else "not_recorded",
                "date": changed[0] if changed else None,
                "from": collaboration_status(changed[1])["label"] if changed else None,
                "to": collaboration_status(changed[2])["label"] if changed else None,
            },
            "probation": probation(employee.scheduled_confirmation_date, employee.final_confirmation_date,
                                   employee.status, today),
            "notice": notice_period(cint(employee.notice_number_of_days), employee.status),
            "relieving_reason": (employee.get("reason_for_leaving") or "")
                                if employee.status in ("Left", "Retired") else "",
            "settlement": settlement,
            "holiday_list": employee.holiday_list or "",
            "default_shift": (employee.get("default_shift") or "") if employee.meta.has_field("default_shift") else "",
        })
    return data


def _contract_file(contract: str) -> dict | None:
    row = frappe.db.get_value("File", {"attached_to_doctype": "Contract", "attached_to_name": contract,
                                       "is_private": 1}, ["name", "file_name"], as_dict=True,
                              order_by="creation desc")
    return {"id": row.name, "filename": row.file_name} if row else None


def _contract_offices(contract):
    return {row.company for row in frappe.get_all("ASOUD Form Entry",
        filters={"reference_doctype": "Contract", "reference_name": contract},
        fields=["company"], limit_page_length=0)}


def _contracts(employee, today, *, include_cancelled=False, detail_name=None):
    if not employee:
        return []
    filters = {"party_type": "Employee", "party_name": employee.name, "docstatus": ["<=", 2 if include_cancelled else 1]}
    if detail_name:
        filters["name"] = detail_name
    meta = frappe.get_meta("Contract")
    optional = [field for field in ("custom_asoud_external_number", "custom_asoud_physical_signature",
                                    "custom_asoud_external_signature_method")
                if meta.has_field(field)]
    rows = frappe.get_all("Contract", filters=filters,
                          fields=["name", "start_date", "end_date", "status", "is_signed", "signed_on",
                                  "docstatus", "contract_terms", "creation", "modified", *optional],
                          order_by="start_date desc, creation desc")
    snapshots = {}
    if rows:
        entries = frappe.get_all("ASOUD Form Entry", filters={
            "reference_doctype": "Contract", "reference_name": ["in", [row.name for row in rows]]},
            fields=["company", "reference_name", "values_json", "creation"],
            order_by="creation asc, name asc", limit_page_length=0)
        outside = {entry.reference_name for entry in entries if entry.company != employee.company}
        rows = [row for row in rows if row.name not in outside]
        for entry in entries:
            if entry.reference_name in outside:
                continue
            try:
                data = json.loads(entry.values_json or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict):
                snapshots[entry.reference_name] = {**data, "registered_on": str(entry.creation)[:10]}
    cancelled = {row.name for row in rows if row.docstatus == 2}
    renewed = {data.get("renewed_from") for name, data in snapshots.items()
               if data.get("status") != "rejected" and name not in cancelled}
    result = [{
        "name": row.name, "start_date": str(row.start_date or ""), "end_date": str(row.end_date or ""),
        "status": row.status, "is_signed": cint(row.is_signed), "signed_on": str(row.signed_on or ""),
        "docstatus": row.docstatus,
        "number": row.get("custom_asoud_external_number") or (
            snapshots.get(row.name, {}).get("contract_number") if row.docstatus in (1, 2) else None),
        "signature_method": contract_signature_method(row),
        "external_record": row.name not in snapshots,
        "registered_on": snapshots.get(row.name, {}).get("registered_on"),
        "creation": str(row.creation), "modified": str(row.modified),
        "issued_on": snapshots.get(row.name, {}).get("finalized_on") if row.docstatus in (1, 2) else None,
        "issuance_state": snapshots.get(row.name, {}).get("status"),
        **({"workflow_request": snapshots.get(row.name, {}).get("workflow_request")} if detail_name else {}),
        "renewal": bool(snapshots.get(row.name, {}).get("renewed_from")),
        "amendment": bool(snapshots.get(row.name, {}).get("addendum")),
        "contract_type": snapshots.get(row.name, {}).get("contract_type"),
        "addendum_of": parent if (parent := (snapshots.get(row.name, {}).get("addendum") or {}).get("parent")) in snapshots else None,
        "renewed_from": snapshots.get(row.name, {}).get("renewed_from") if snapshots.get(row.name, {}).get("renewed_from") in snapshots else None,
        "renewal_status": snapshots.get(row.name, {}).get("status_label"),
        "can_renew": (row.docstatus == 1 and bool(row.is_signed and row.end_date)
                      and snapshots.get(row.name, {}).get("status") == "final" and row.name not in renewed
                      and not snapshots.get(row.name, {}).get("addendum")),
        "can_addendum": (row.docstatus == 1 and bool(row.is_signed) and snapshots.get(row.name, {}).get("status") == "final"
                         and not snapshots.get(row.name, {}).get("addendum")),
        "state": ("addendum" if snapshots.get(row.name, {}).get("addendum") else
                  contract_state(row.start_date, row.end_date, row.docstatus, cint(row.is_signed), today)),
        "days_remaining": days_remaining(row.end_date, today),
        # Mask before cutting, or half a number stays at the edge.
        "terms": personnel_bank.hide_contract_iban(
            employee.company, employee.name, strip_html(row.contract_terms or ""))[:500],
        "file": _contract_file(row.name),
    } for row in rows]
    overlaps = overlapping_contracts(result)
    for row in result:
        row["status_label"] = CONTRACT_STATE_LABELS[row["state"]]
        row["overlaps"] = overlaps.get(row["name"], [])
        live = [other for other in result if other["docstatus"] != 2]
        row["addenda"] = [other["name"] for other in live if other["addendum_of"] == row["name"]]
        row["renewals"] = [other["name"] for other in live if other["renewed_from"] == row["name"]]
    return result


def _employment_type_history(employee):
    from asoud_erp.services.office_permission_scope import hr_subject_access

    doctype = "Employee Promotion"
    if not frappe.has_permission(doctype, "read") or not hr_subject_access(employee.company, employee.name, doctype):
        return []
    promotions = frappe.get_list(doctype,
        filters={"employee": employee.name, "company": employee.company},
        fields=["name", "owner", "promotion_date", "docstatus"],
        order_by="promotion_date desc, creation desc", limit_page_length=70)
    if not promotions:
        return []
    ids = [row.name for row in promotions]
    changes = {row.parent: row for row in frappe.get_all("Employee Property History",
        filters={"parenttype": doctype, "parent": ["in", ids], "fieldname": "employment_type"},
        fields=["parent", "current", "new"])}
    reasons = {}
    if changes:
        for comment in frappe.get_all("Comment", filters={"reference_doctype": doctype,
            "reference_name": ["in", list(changes)], "comment_type": "Comment"},
            fields=["reference_name", "content"], order_by="creation asc, name asc"):
            reasons.setdefault(comment.reference_name, html.unescape(frappe.utils.strip_html(comment.content or "")))
    return [{"name": row.name, "by": row.owner, "effective_date": str(row.promotion_date),
             "docstatus": row.docstatus, "from": changes[row.name].current,
             "to": changes[row.name].new, "reason": reasons.get(row.name)}
            for row in promotions if row.name in changes]


def _salary(employee, row, manager, today):
    result = {"visible": True, "currency": None, "current": None, "history": [], "latest_slip": None,
              "legacy": None}
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    scoped = user != "Administrator" and managed(user) and employee and employee.user_id != user
    if scoped and not has_grant(user, employee.company, "Salary Structure Assignment", "read"):
        return {**result, "visible": False, "state": "not_permitted"}
    result.update(state="unavailable" if not employee else "not_configured", conflict=False,
                  conflict_date=None, conflicts=[])
    if manager and not employee:
        result["legacy"] = {key: row.get(key) for key in personnel_api.FINANCIAL_FIELDS}
    if not employee or not _has("Salary Structure Assignment"):
        return result
    if not frappe.has_permission("Salary Structure Assignment", "read") and employee.user_id != user:
        return {**result, "visible": False, "state": "not_permitted"}
    result["currency"] = frappe.get_cached_value("Company", employee.company, "default_currency")
    assignments = frappe.get_all("Salary Structure Assignment",
                                 filters={"employee": employee.name, "company": employee.company, "docstatus": 1},
                                 fields=["name", "salary_structure", "from_date", "base", "variable", "currency"],
                                 order_by="from_date desc, creation desc")
    history = [{"name": a.name, "salary_structure": a.salary_structure, "from_date": str(a.from_date),
                "base": flt(a.base), "variable": flt(a.variable), "currency": a.currency} for a in assignments]
    dates = [a["from_date"] for a in history]
    for assignment in history:
        assignment["conflict"] = dates.count(assignment["from_date"]) > 1
    from asoud_erp.services.personnel_compensation import can_read_salary_history

    result["history"] = history if can_read_salary_history(employee.company, employee.name) else []
    result["current"], conflicting = current_salary(history, today)
    result["state"] = "ok" if result["current"] else "not_recorded"
    if conflicting:
        result.update(state="unavailable", conflict=True, conflict_date=conflicting[0]["from_date"],
                      conflicts=[{key: a[key] for key in ("name", "salary_structure", "from_date")}
                                 for a in conflicting])
    if not history:
        from asoud_erp.api.v1.payroll import _existing_assignment, can_start_initial_assignment
        from asoud_erp.services.office_permission_scope import hr_subject_access

        existing = _existing_assignment(employee.company, employee.name)
        if existing == 0 and hr_subject_access(employee.company, employee.name, 'Salary Structure Assignment', 'write'):
            draft = frappe.db.get_value('Salary Structure Assignment', {'company': employee.company,
                'employee': employee.name, 'docstatus': 0}, 'name')
            if draft and frappe.has_permission('Salary Structure Assignment', 'write', doc=draft):
                result['initial_assignment_state'] = 'draft'
        elif existing is None and can_start_initial_assignment(employee.company, employee):
            result['initial_assignment_state'] = 'available'
    slip = [] if scoped and not has_grant(user, employee.company, "Salary Slip", "read") else frappe.get_all(
                          "Salary Slip", filters={"employee": employee.name, "company": employee.company, "docstatus": 1},
                          fields=["name"], order_by="start_date desc", limit_page_length=1)
    if slip:
        doc = frappe.get_doc("Salary Slip", slip[0].name)

        def lines(rows):
            return [{"component": r.salary_component, "amount": flt(r.amount)} for r in rows]

        result["latest_slip"] = {
            "name": doc.name, "start_date": str(doc.start_date), "end_date": str(doc.end_date),
            "gross_pay": flt(doc.gross_pay), "total_deduction": flt(doc.total_deduction),
            "net_pay": flt(doc.net_pay), "earnings": lines(doc.earnings), "deductions": lines(doc.deductions),
        }
    if manager and not history:
        result["legacy"] = {key: row.get(key) for key in personnel_api.FINANCIAL_FIELDS}
    return result


def _documents(person, employee, today):
    from asoud_erp.services.personnel_documents import list_documents

    return list_documents(person, employee, today)


def _history_values(company, pairs):
    """Persian display of the old and new values of ``(field, value)`` pairs."""
    wanted: dict = {}
    for field, value in pairs:
        wanted.setdefault(field, set()).add(value)
    units = _names("Department", "department_name", wanted.get("department", set()), company)
    titles = _names("Designation", "designation_name",
                    wanted.get("designation", set()) | wanted.get("job_title", set()))
    people = _names("Employee", "employee_name", wanted.get("reports_to", set()), company)

    def display(field, value):
        if value in (None, ""):
            return None
        if field == "department":
            return organization_label(units.get(value, value))
        if field in {"designation", "job_title"}:
            return organization_label(titles.get(value, value))
        if field == "reports_to":
            return people.get(value, value)
        if field == "employment_type":
            return employment_type_label(value)
        if field == "status":
            return collaboration_status(value)["label"]
        if field == "is_signed":
            return "امضاشده" if cint(value) else "امضانشده"
        if field in {"nationality", "residence_country"}:
            return country_label(value)
        return VALUE_LABELS.get(str(value), str(value))

    return display


def _change(field, label, old=None, new=None):
    return {"field": field, "label": label, "old": old, "new": new}


def _event(kind, day, changes=(), *, details=None, order=0, reference=None, by=""):
    if details is None:
        details = "، ".join(
            f"{c['label']}: {c['old'] or '—'} ← {c['new'] or '—'}" if c["old"] or c["new"] else c["label"]
            for c in changes)
    return {"kind": kind, "title": HISTORY_TITLES[kind], "date": str(day)[:10], "details": details,
            "order": order, "reference": reference, "changes": list(changes), "by": by}


def _version_events(company, versions, labels, *, bank_visible, skip=frozenset()):
    """One event per change record and kind. ``labels`` are the fields that may be shown."""
    shown = [(creation, owner, [c for c in changes if c[0] in labels and (c[0], str(c[2] or "")) not in skip])
             for creation, owner, changes in versions]
    display = _history_values(company, [(field, value) for _, _, changes in shown
                                        for field, old, new in changes for value in (old, new)])
    events = []
    for creation, owner, changes in shown:
        groups: dict = {}
        for field, old, new in changes:
            kind = HISTORY_FIELDS.get(field, "core")
            if field in BANK_NUMBER_LABELS:
                if not bank_visible:
                    continue
                # Numbers are never copied; only the bank's own name is a value worth showing.
                old, new = (old, new) if field == "bank_name" else (None, None)
                kind = "bank"
            row = _change(field, labels[field], display(field, old), display(field, new))
            if row not in groups.setdefault(kind, []):
                groups[kind].append(row)
        by = frappe.utils.get_fullname(owner) if owner else ""
        events += [_event(kind, creation, rows, order=4, by=by) for kind, rows in groups.items()]
    return events


def _chart_history(employee):
    events, entries = [], _chart_entries(employee)
    ordered = sorted(entries, key=lambda entry: str(entry[1].get("started_at") or ""))
    previous = None
    for position, item in ordered:
        title = organization_label(position.get("title"))
        if item.get("started_at"):
            events.append(_event("position", item["started_at"],
                                 [_change("position", "جایگاه", previous, title)], order=3))
        previous = title
    changes = [change for _position, item in entries for change in item.get("organization_history") or []]
    display = _history_values(employee.company, [
        (field, side.get(field)) for change in changes for side in (change.get("before") or {},
                                                                   change.get("after") or {})
        for field in ("department", "designation")])
    for change in changes:
        for field, new in (change.get("after") or {}).items():
            if field in {"department", "designation"}:
                events.append(_event(HISTORY_FIELDS[field], change.get("effective_date"), [_change(
                    field, HISTORY_FIELD_LABELS[field], display(field, (change.get("before") or {}).get(field)),
                    display(field, new))], order=3))
    return events


def _party_versions(person):
    if person.get("native_subject"):
        return []
    rows = frappe.get_all("Version", filters={"ref_doctype": "ASOUD Party Profile", "docname": person.name},
                          fields=["creation", "owner", "data"], order_by="creation desc",
                          limit_page_length=VERSION_LIMIT)
    return [(str(row.creation), row.owner, _changes(row.data)) for row in rows]


def _history(person, employee, salary_visible, today, *, contracts=(), versions=(), versions_visible=False,
             bank_visible=False):
    """Newest first. Returns ``(events, truncated)``; only recorded changes, never inferred ones."""
    labels = {**CORE_FIELD_LABELS, **HISTORY_FIELD_LABELS,
              **(BANK_NUMBER_LABELS if bank_visible else {})}
    events, promoted = [], set()
    truncated = len(versions) >= VERSION_LIMIT
    if versions_visible:
        party = _party_versions(person)
        truncated = truncated or len(party) >= VERSION_LIMIT
        # Shared fields of a linked person are recorded on the Employee.
        allowed = {key: label for key, label in labels.items() if not employee or key not in EMPLOYEE_FIELDS}
        events += _version_events(person.company, party, allowed, bank_visible=bank_visible)
    if not employee:
        events = sort_history(events)
        return _public(events), truncated or len(events) > HISTORY_LIMIT

    def add(kind, day, details="", order=0, reference=None, changes=()):
        if day:
            events.append(_event(kind, day, changes, details=details, order=order, reference=reference))

    add("joining", employee.date_of_joining, " · ".join(filter(None, [
        organization_label(employee.designation),
        organization_label(_label("Department", employee.department, "department_name"))])))
    for row in employee.internal_work_history:
        add("internal", row.from_date, " · ".join(filter(None, [
            organization_label(row.designation),
            organization_label(_label("Department", row.department, "department_name")), row.branch])), order=1)
    if _has("Employee Promotion"):
        promotions = frappe.get_all("Employee Promotion", filters={"employee": employee.name, "docstatus": 1},
                                    fields=["name", "promotion_date"])
        details = frappe.get_all(
            "Employee Property History",
            filters={"parent": ["in", [row.name for row in promotions]], "parenttype": "Employee Promotion"},
            fields=["parent", "fieldname", "property", "current", "new"], order_by="parent asc, idx asc",
        ) if promotions else []
        display = _history_values(employee.company, [
            (row.fieldname, value) for row in details for value in (row.current, row.new)])
        for promotion in promotions:
            changes = [_change(row.fieldname, HISTORY_FIELD_LABELS.get(row.fieldname, row.property),
                               display(row.fieldname, row.current), display(row.fieldname, row.new))
                       for row in details if row.parent == promotion.name]
            promoted.update((row.fieldname, str(row.new or "")) for row in details if row.parent == promotion.name)
            add("promotion", promotion.promotion_date,
                "، ".join(f"{c['label']}: {c['old'] or '—'} ← {c['new']}" for c in changes), 2,
                promotion.name, changes)
    if _has("Employee Transfer"):
        for transfer in frappe.get_all("Employee Transfer", filters={"employee": employee.name, "docstatus": 1},
                                       fields=["name", "transfer_date", "new_company"]):
            add("transfer", transfer.transfer_date, transfer.new_company or "", 2, transfer.name)
    for contract in contracts:
        prefix = "الحاقیه: " if contract["amendment"] else "تمدید: " if contract["renewal"] else ""
        span = f"{contract['start_date']} تا {contract['end_date'] or 'نامحدود'}"
        if contract["docstatus"] == 1:
            add("contract", contract["start_date"], prefix + span, 3, contract["name"])
        elif contract["docstatus"] == 2:
            add("contract_change", contract["modified"], f"{prefix}ابطال قرارداد {span}", 3, contract["name"])
    if contracts:
        names = [contract["name"] for contract in contracts]
        for row in frappe.get_all("Version", filters={"ref_doctype": "Contract", "docname": ["in", names]},
                                  fields=["docname", "creation", "owner", "data"], order_by="creation desc",
                                  limit_page_length=VERSION_LIMIT):
            changes = [_change(field, HISTORY_FIELD_LABELS[field],
                               *((("امضاشده" if cint(v) else "امضانشده") if field == "is_signed" else str(v or "") or None)
                                 for v in (old, new)))
                       for field, old, new in _changes(row.data) if field in {"start_date", "end_date", "is_signed"}]
            if changes:
                events.append(_event("contract_change", row.creation, changes, order=4, reference=row.docname,
                                     by=frappe.utils.get_fullname(row.owner)))
    from asoud_erp.services.personnel_compensation import can_read_salary_history

    if _has("Salary Structure Assignment") and can_read_salary_history(employee.company, employee.name):
        assignments = frappe.get_all("Salary Structure Assignment",
                                     filters={"employee": employee.name, "company": employee.company,
                                              "docstatus": 1},
                                     fields=["name", "from_date", "salary_structure", "base"])
        dates = [assignment.from_date for assignment in assignments]
        for assignment in assignments:
            details = assignment.salary_structure
            if salary_visible and dates.count(assignment.from_date) == 1:
                details += f" · {flt(assignment.base):,.0f}"
            add("salary", assignment.from_date, details, 4, assignment.name)
    add("relieving" if employee.status in ("Left", "Retired") else "planned_exit",
        employee.relieving_date, order=5)
    if versions_visible:
        events += _version_events(employee.company, versions, labels, bank_visible=bank_visible, skip=promoted)
    events += _chart_history(employee)
    events = sort_history(events)
    return _public(events), truncated or len(events) > HISTORY_LIMIT


def _public(events):
    return [{key: value for key, value in row.items() if key != "order"} for row in events[:HISTORY_LIMIT]]


def _attendance(employee, today):
    if not employee or not _has("Attendance"):
        return None
    from asoud_erp.services.jalali import gregorian_to_jalali, jalali_to_gregorian

    year, month, _day = gregorian_to_jalali(today)
    start = jalali_to_gregorian(year, month, 1)
    rows = frappe.get_all("Attendance", filters={"employee": employee.name, "docstatus": 1,
                                                 "attendance_date": ["between", [start, today]]},
                          fields=["status", "late_entry", "early_exit"])
    checkins = frappe.db.count("Employee Checkin", {
        "employee": employee.name, "time": ["between", [start, today]]}) if _has("Employee Checkin") else 0
    counts: dict = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    last = frappe.get_all("Employee Checkin", filters={"employee": employee.name}, fields=["time", "log_type"],
                          order_by="time desc", limit_page_length=1) if _has("Employee Checkin") else []
    return {
        "from_date": str(start), "to_date": str(today), "by_status": counts, "checkins": checkins,
        "present": counts.get("Present", 0) + counts.get("Work From Home", 0),
        "absent": counts.get("Absent", 0), "on_leave": counts.get("On Leave", 0),
        "half_day": counts.get("Half Day", 0),
        "late_entries": sum(1 for row in rows if row.late_entry),
        "early_exits": sum(1 for row in rows if row.early_exit),
        "last_checkin": {"time": str(last[0].time), "log_type": last[0].log_type} if last else None,
    }


def _leave(employee, today, section_states=None):
    if not employee or not _has("Leave Application"):
        if section_states is not None:
            section_states["leave"] = "unavailable"
        return []
    from hrms.hr.doctype.leave_application.leave_application import get_leave_details

    messages = list(frappe.local.message_log or [])
    try:
        details = get_leave_details(employee.name, today)
    except (frappe.PermissionError, frappe.ValidationError) as error:
        # Native HRMS may deny the leave section even when the file is readable.
        frappe.local.message_log = messages
        if section_states is not None:
            section_states["leave"] = "forbidden" if isinstance(error, frappe.PermissionError) else "error"
        return []
    return [{"leave_type": leave_type, **values}
            for leave_type, values in (details.get("leave_allocation") or {}).items()]


RECORD_ACTIVITY = {"document": "ثبت مدرک", "photo": "تغییر تصویر", "attendance": "ثبت حضور",
                   "evaluation": "ثبت ارزیابی", "history": "یادداشت پرسنلی"}

ACTIVITY_GROUPS = (
    ("photo", "تغییر تصویر", {"image"}),
    ("employment", "تغییر اطلاعات استخدامی", {
        "status", "employment_type", "date_of_joining", "relieving_date",
        "final_confirmation_date", "contract_end_date", "notice_number_of_days",
    }),
    ("organization", "تغییر اطلاعات سازمانی", {"designation", "department", "reports_to", "branch"}),
    ("personal", "ویرایش اطلاعات فردی", set(EMPLOYEE_FIELD_LABELS) - {
        "image", "bank_name", "bank_ac_no", "iban",
    }),
)


def _activity(person, employee):
    items = []

    def by(user):
        return frappe.utils.get_fullname(user) if user else ""

    if employee:
        for version in frappe.get_all("Version", filters={"ref_doctype": "Employee", "docname": employee.name},
                                      fields=["data", "creation", "owner"], order_by="creation desc",
                                      limit_page_length=ACTIVITY_LIMIT):
            changed = frappe.parse_json(version.data or "{}").get("changed", [])
            fields = {field for field, *_ in changed}
            groups = [(kind, title) for kind, title, allowed in ACTIVITY_GROUPS[:-1] if fields & allowed]
            remaining = ACTIVITY_GROUPS[-1][2].difference(*(entry[2] for entry in ACTIVITY_GROUPS[:-1]))
            if fields & remaining:
                groups.append(ACTIVITY_GROUPS[-1][:2])
            if groups:
                kind, title = groups[0] if len(groups) == 1 else ("history", " · ".join(t for _, t in groups))
                items.append({"date": str(version.creation), "kind": kind, "title": title,
                              "details": "", "by": by(version.owner)})
        for contract in frappe.get_all("Contract", filters={"party_type": "Employee", "party_name": employee.name},
                                       fields=["name", "creation", "owner", "start_date"],
                                       order_by="creation desc", limit_page_length=ACTIVITY_LIMIT):
            items.append({"date": str(contract.creation), "kind": "contract", "title": "ثبت قرارداد",
                          "details": str(contract.start_date or ""), "by": by(contract.owner)})
    filters = {"party": person.name, "company": person.company}
    if not personnel_documents.can_see_financial(person.company):
        filters["document_category"] = ["!=", personnel_documents.FINANCIAL]
    records = [] if person.get("native_subject") else frappe.get_all(
        "ASOUD Personnel Record", filters=filters, fields=["kind", "title", "creation", "owner"],
        order_by="creation desc", limit_page_length=ACTIVITY_LIMIT,
    )
    for record in records:
        items.append({"date": str(record.creation), "kind": record.kind,
                      "title": RECORD_ACTIVITY.get(record.kind, "ثبت سابقه"),
                      "details": record.title or "", "by": by(record.owner)})
    items.sort(key=lambda item: item["date"], reverse=True)
    return items[:ACTIVITY_LIMIT]


def _section(name, read, fallback, states):
    """A section that cannot be read says so instead of looking empty."""
    messages = list(frappe.local.message_log or [])
    try:
        return read(), None
    except frappe.PermissionError:
        frappe.local.message_log = messages
        states[name] = "forbidden"
        return fallback, "not_permitted"
    except Exception as error:
        frappe.local.message_log = messages
        frappe.logger("asoud.personnel").warning("Could not read the personnel %s section (%s)",
                                                   name, type(error).__name__)
        states[name] = "error"
        return fallback, "error"


def _failed(failure):
    if failure == "not_permitted":
        return failed_card("not_permitted")
    return failed_card("unavailable", "error")


def build_file(profile_name: str, *, include_detail: bool = False) -> dict:
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_native import NATIVE_TYPES, record_access

    person = personnel_api._person(profile_name)
    manager = personnel_api._financial_manager(person.company)
    employee = employee_for(person) if person.get("employee") else None
    row = personnel_api._row(person, include_financial=manager)
    today = getdate()

    def can_read(doctype):
        return hr_subject_access(person.company, person.employee, doctype)

    documents_read = can_read('ASOUD Personnel Record')
    attendance_read = can_read('Attendance') and can_read('Employee Checkin')
    leave_read = can_read('Leave Application')
    requests_read = can_read('ASOUD Workflow Request')
    contracts_visible = personnel_api.can_read_personnel_contract(person.company, employee.user_id if employee else None)
    versions_visible = record_access(person, "Version", linked=False)
    states = {
        "documents": "ready" if documents_read else "forbidden",
        "attendance": "unavailable" if not employee else "ready" if attendance_read else "forbidden",
        "leave": "unavailable" if not employee else "ready" if leave_read else "forbidden",
        "contracts": "forbidden" if not contracts_visible else "ready" if employee else "unavailable",
    }
    standing = _standing(person, employee, row, today)
    versions = _employee_versions(employee)

    documents, documents_failure = _section(
        "documents", lambda: _documents(person, employee, today), [], states
    ) if documents_read else ([], "not_permitted")
    leave, leave_failure = _section(
        "leave", lambda: _leave(employee, today, states), [], states) if leave_read else ([], "not_permitted")
    attendance, attendance_failure = _section(
        "attendance", lambda: _attendance(employee, today), None, states
    ) if attendance_read else (None, "not_permitted")
    contracts, contracts_failure = _section(
        "contracts", lambda: _contracts(employee, today, include_cancelled=True), [], states
    ) if contracts_visible else ([], "not_permitted")
    salary, _ = _section("salary", lambda: _salary(employee, row, manager, today), {
        "visible": True, "currency": None, "current": None, "history": [], "latest_slip": None,
        "legacy": None, "state": "unavailable", "conflict": False, "conflict_date": None, "conflicts": []}, states)
    salary["employment_status"] = standing["status"]
    employment = _employment(person, employee, row, today, standing, versions)
    if not contracts_visible:
        employment.pop("contract_end_date", None)
    organization, _ = _section("organization", lambda: _organization(
        employee, row, versions if versions_visible else (), personnel_api._manager(person.company, "read")),
        {"state": "unavailable"}, states)
    history_result, history_failure = _section("history", lambda: _history(
        person, employee, manager and salary["visible"], today, contracts=contracts, versions=versions,
        versions_visible=versions_visible, bank_visible=manager), ([], False), states)
    history, history_truncated = history_result
    if contracts_failure == "error" and not history_failure:
        states["history"] = "partial"
    history = [event for event in history
               if (contracts_visible or event["kind"] not in {"contract", "contract_change"})
               and (salary["visible"] or event["kind"] != "salary")]
    contracts = [contract for contract in contracts if contract["docstatus"] < 2]

    activity_visibility = {kind: record_access(person, resource) for kind, resource in NATIVE_TYPES.items()}
    activity, activity_failure = _section("activity", lambda: [
        event for event in _activity(person, employee)
        if (contracts_visible or event['kind'] != 'contract')
        and activity_visibility.get(event['kind'], True)], [], states)
    if requests_read:
        requests, _failure = _section(
            "open_requests", lambda: _open_personnel_requests(employee), {"state": "error"}, states)
    else:
        requests = {"state": "forbidden"}
    followup = sum(item["status"] in {"expiring", "expired"} for item in documents)

    cards = {"tenure": tenure_card(standing["length"], standing["reason"])}
    if not contracts_visible or contracts_failure:
        cards["contract_end"] = _failed(contracts_failure)
    elif not employee:
        cards["contract_end"] = failed_card("unavailable", "not_linked")
    else:
        cards["contract_end"] = contract_card(contracts, employment.get("contract_end_date"), today)
    for name, doctype, allowed, failure in (("attendance", "Attendance", attendance_read, attendance_failure),
                                            ("leave", "Leave Application", leave_read, leave_failure)):
        if not employee:
            cards[name] = failed_card("unavailable", "not_linked")
        elif not _has(doctype) or (name == "leave" and not frappe.db.count("Leave Type")):
            cards[name] = failed_card("not_configured")
        elif not allowed or states[name] == "forbidden":
            cards[name] = failed_card("not_permitted")
        elif failure or states[name] == "error":
            cards[name] = failed_card("unavailable", "error")
        else:
            cards[name] = attendance_card(attendance) if name == "attendance" else leave_card(leave)
    if requests["state"] == "ready":
        cards["open_requests"] = count_card(requests["count"])
    elif requests["state"] == "forbidden":
        cards["open_requests"] = failed_card("not_permitted")
    else:
        cards["open_requests"] = failed_card("unavailable", "not_linked" if not employee else "error")
    cards["documents_followup"] = (_failed(documents_failure) if documents_failure
                                   else count_card(followup, total=len(documents)))
    if activity_failure:
        cards["activity"] = _failed(activity_failure)
    elif not activity and not versions_visible:
        cards["activity"] = failed_card("not_permitted")
    else:
        cards["activity"] = count_card(len(activity), total=len(activity))

    from asoud_erp.services.personnel_dossier_metadata import FAMILY_FIELD

    detail = personnel_api.personnel_detail(person, row) if include_detail else None
    return {
        **{key: row[key] for key in ("profile_id", "employee_id", "person_id", "shared_person_code",
                                    "personnel_number", "company_id", "branch_id", "user_id", "record_state")},
        "effective_personnel_number": row.get("effective_personnel_number"),
        "identity_link_conflict": bool(row.get("identity_link_conflict")),
        **({"detail": detail} if detail is not None else {}),
        "background_available": bool(employee),
        "family_available": bool(employee and employee.meta.has_field(FAMILY_FIELD)),
        "can_edit": detail["can_edit"] if detail is not None else personnel_api._manager(person.company),
        "revision": row["revision"],
        "header": _header(person, employee, row, standing),
        "personal": _personal(employee, row),
        "organization": organization,
        "employment": employment,
        "contracts": contracts,
        "contracts_visible": contracts_visible,
        "salary": salary,
        "documents": documents,
        "section_states": states,
        "cards": cards,
        "document_followup_count": followup,
        "open_requests": requests,
        "history": history,
        "history_truncated": history_truncated,
        "attendance": attendance,
        "leave": leave,
        "activity": activity,
    }


def _open_personnel_requests(employee):
    from asoud_erp.services.daily_work import _pending_requests
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.request_status import group_keys

    if not employee or not frappe.db.has_column("ASOUD Workflow Request", "requester_employee"):
        return {"state": "unavailable"}
    user = frappe.session.user
    if not company_access(employee.company, user):
        return {"state": "forbidden"}
    messages = list(frappe.local.message_log or [])
    try:
        if employee.user_id == user:
            # The self-service request list authorizes the owner explicitly; a raw
            # Desk list may apply additional native linked-record User Permissions.
            return {"state": "ready", "count": _pending_requests(employee.company, user, employee.name)}
        # Use the request's own permission-query hook, not the broader personnel ACL.
        count = frappe.get_list("ASOUD Workflow Request", filters={"company": employee.company,
            "requester_employee": employee.name, "status_key": ["in", group_keys("pending")]},
            fields=["count(name) as total"], order_by="", limit_page_length=1)
    except frappe.PermissionError:
        frappe.local.message_log = messages
        return {"state": "forbidden"}
    except Exception as error:
        frappe.local.message_log = messages
        frappe.logger("asoud.personnel").warning("Could not read the personnel request summary (%s)",
                                                   type(error).__name__)
        return {"state": "error"}
    return {"state": "ready", "count": int(count[0].total) if count else 0}


@frappe.whitelist()
def get_personnel_file(name: str) -> dict:
    """The full personnel file by Employee or profile ID (HR, or the employee themselves)."""
    return success(build_file(name, include_detail=True))


@frappe.whitelist(methods=["GET", "POST"])
def get_background(name: str, section: str) -> dict:
    from asoud_erp.services.personnel_background import read_background

    return success(read_background(personnel_api._person(name), section))


@frappe.whitelist(methods=["POST"])
def save_background(name: str, section: str, change, revision: str, request_id: str) -> dict:
    from asoud_erp.services.personnel_background import save_background as save

    return success(save(name, section, change, revision, request_id))


@frappe.whitelist(methods=["GET", "POST"])
def get_insurance(name: str) -> dict:
    """Read standard Employee insurance within the caller's personnel scope."""
    from asoud_erp.services.personnel_insurance import get_insurance as read

    return success(read(personnel_api._person(name)))


@frappe.whitelist(methods=["GET", "POST"])
def get_personnel_catalog(company: str, kind: str, search=None, start=0, manage=False) -> dict:
    from asoud_erp.services.personnel_catalog import list_catalog

    return success(list_catalog(company, kind, search, start, manage=manage))


@frappe.whitelist(methods=["POST"])
def save_personnel_catalog(company: str, kind: str, label: str | None = None, name=None, native_level=None, rank=None,
                           active=None, action=None, restricted=None, allowed=None) -> dict:
    from asoud_erp.services.personnel_catalog import save_option

    return success(save_option(company, kind, label, name, native_level, rank, active=active,
                               action=action, restricted=restricted, allowed=allowed))


@frappe.whitelist(methods=["POST"])
def save_insurance(name: str, values, revision: str, request_id: str) -> dict:
    """Save a partial insurance edit under an HR write grant and revision."""
    from asoud_erp.services.personnel_insurance import save_insurance as save

    return success(save(name, values, revision, request_id))


@frappe.whitelist(methods=["POST"])
def save_insurance_workplace(name: str, scope: str, values, revision: str, request_id: str) -> dict:
    from asoud_erp.services.personnel_insurance import save_workplace

    return success(save_workplace(name, scope, values, revision, request_id))


@frappe.whitelist()
def get_my_personnel_file(complete_first_office: bool = False) -> dict:
    """Read-only own dossier. Retain the old parameter for client compatibility."""
    user = frappe.session.user
    person = own_admin_person(user)
    if person:
        from asoud_erp.services.request_access import company_access

        if not person.company:
            frappe.throw("دفتر این پرونده هنوز مشخص نشده است.", frappe.ValidationError)
        if not company_access(person.company, user):
            frappe.throw("به دفتر این پرونده دسترسی ندارید.", frappe.PermissionError)
        if person.employee:
            from asoud_erp.services.form_execution.exit import ended_employees

            employee = frappe.db.get_value("Employee", {
                "name": person.employee, "company": person.company,
            }, ["name", "user_id"], as_dict=True)
            if not employee or employee.user_id not in (None, "", user):
                frappe.throw("ارتباط پرونده با رکورد پرسنلی معتبر نیست.", frappe.PermissionError)
            if ended_employees(person.company, [employee.name]) and not personnel_api._manager(person.company, "read"):
                frappe.throw("به این پرونده دسترسی ندارید.", frappe.PermissionError)
        return success(_read_only_self_file(person.name) | {"admin_identity": True})
    return success(_read_only_self_file(_my_profile()))


def _read_only_self_file(profile):
    data = build_file(profile, include_detail=True)
    flags = {key: False for key in ("can_edit", "can_add_records", "can_add_portrait",
                                    "can_remove_portrait", "can_complete_employment")}
    return {**data, "can_edit": False, "detail": {**data["detail"], **flags}}


# ---------------------------------------------------------------- attendance

@frappe.whitelist()
def get_attendance(name: str | None = None, from_date: str | None = None, to_date: str | None = None, start: int = 0,
                   page_length: int = 50, query: str | None = None, company: str | None = None,
                   department: str | None = None, review_only: int = 0, include_summary: int = 1,
                   day_filter: str | None = None) -> dict:
    """Attendance and check-ins of one person per day, newest first, in a bounded date range."""
    from asoud_erp.services.jalali import gregorian_to_jalali, jalali_to_gregorian
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.personnel_attendance import REASONS, audit_for, can_create, shift_assignments

    person = personnel_api._person(name) if name else None
    if person is None:
        personnel_api._company(company)
    elif company and person.company != company:
        frappe.throw("دفتر پرونده با دفتر انتخاب‌شده مطابقت ندارد.", frappe.PermissionError)
    today = getdate()
    year, month, _day = gregorian_to_jalali(today)
    try:
        first = as_date(from_date) or jalali_to_gregorian(year, month, 1)
        last = as_date(to_date) or today
    except (TypeError, ValueError):
        frappe.throw("تاریخ بازه معتبر نیست.")
    if last < first:
        frappe.throw("تاریخ پایان بازه نباید قبل از تاریخ شروع باشد.")
    if (last - first).days >= ATTENDANCE_MAX_DAYS:
        frappe.throw("بازهٔ تاریخ نباید بیشتر از یک سال باشد.")
    start, length = max(cint(start), 0), min(max(cint(page_length), 1), 100)
    if day_filter not in (None, '', 'all', 'excess', 'deficit', 'review'):
        frappe.throw('فیلتر روزهای کارکرد معتبر نیست.')
    if person is None:
        from asoud_erp.services.personnel_attendance import attendance_directory

        return success(attendance_directory(company, first, last, start, length, query, department,
            bool(cint(review_only)), bool(cint(include_summary))))
    result = {"state": "ok", "from_date": str(first), "to_date": str(last), "rows": [], "total": 0,
              "today": str(today),
              "start": start, "page_length": length, "summary": None,
              # Filled only after native attendance and approved requests are resolved.
              "overtime": {"state": "not_configured", "value": None}}
    if not person.get("employee"):
        return success({**result, "state": "unavailable"})
    if not _has("Attendance") or not _has("Employee Checkin"):
        return success({**result, "state": "not_configured"})
    if not all(hr_subject_access(person.company, person.employee, doctype)
               and frappe.has_permission(doctype, 'read')
               for doctype in ("Attendance", "Employee Checkin")):
        return success({**result, "state": "not_permitted"})
    employee = employee_for(person)
    personnel_api._employee_permission(employee.name, employee.company, employee=employee)
    if can_create(employee):
        result["manual_reasons"] = REASONS
    result["company"] = employee.company
    from asoud_erp.services.form_execution.exit import live_employee_links

    own_links = live_employee_links(frappe.session.user, employee.company)
    result["can_request"] = (employee.user_id == frappe.session.user and len(own_links) == 1
                             and own_links[0].name == employee.name)
    result["workplace"] = _label("Branch", employee.branch, "branch") or employee.company
    result["default_shift"] = employee.get("default_shift")
    result["shifts"] = shift_assignments(employee, first, last)
    from asoud_erp.services.personnel_attendance import work_reports

    report = work_reports(employee.company, [employee], first, last)[employee.name]
    days = {row['date']: row for row in report['rows']}
    result['work_summary'] = report['work_summary']
    result['request_warnings'] = report['request_warnings']
    result['overtime'] = {'state': 'partial' if report['work_summary']['partial'] else 'ok',
                          'value': report['work_summary']['approved_minutes']}
    result['person'] = personnel_api._row(person, employee=employee)
    # Existing manual audit details remain available only to authorized HR staff.
    manual_logs = frappe.get_all('Employee Checkin', filters={
        'employee': employee.name, 'device_id': 'ASOUD HR manual',
        'time': ['between', [first, last + timedelta(days=2)]]},
        fields=['name', 'time', 'device_id'], limit_page_length=0)
    audit = audit_for(employee, manual_logs)
    by_time = {str(row.time): audit.get(row.name, {}) for row in manual_logs}
    for row in days.values():
        for event in row['checkins']:
            event.update(by_time.get(event['time'], {}))
    statuses = [row['status'] for row in days.values()]
    from asoud_erp.services.digits import normalize_numeric_text

    search = (normalize_numeric_text(str(query or "")) or "").strip().casefold()[:120]
    matching = []
    for key in sorted(days, reverse=True):
        row = days[key]
        if ((day_filter == 'excess' and not (row.get('excess_minutes') or 0) > 0)
                or (day_filter == 'deficit' and not (row.get('deficit_minutes') or 0) > 0)
                or (day_filter == 'review' and not row.get('needs_review'))):
            continue
        jalali = gregorian_to_jalali(getdate(key))
        date_text = f"{jalali[0]:04d}/{jalali[1]:02d}/{jalali[2]:02d}"
        haystack = " ".join(str(value or "") for value in [
            row["date"], date_text, row["status_label"],
            "تأخیر" if row["late_entry"] else "",
            "خروج زودهنگام" if row["early_exit"] else "",
            *(f"{event['log_type_label']} {event['time']} {event['shift'] or ''}" for event in row["checkins"]),
        ])
        if not search or search in haystack.casefold():
            matching.append(row)
    result.update(
        rows=matching[start:start + length], total=len(matching),
        state="ok" if days else "not_recorded",
        summary={"present": statuses.count("Present") + statuses.count("Work From Home"),
                 "absent": statuses.count("Absent"), "on_leave": statuses.count("On Leave"),
                 "half_day": statuses.count("Half Day"),
                 "late_entries": sum(1 for row in days.values() if row["late_entry"]),
                 "early_exits": sum(1 for row in days.values() if row["early_exit"]),
                 "unprocessed_days": sum(1 for row in days.values() if row["status"] is None)} if days else None)
    return success(result)


@frappe.whitelist(methods=["POST"])
def create_manual_checkins(name: str, values, request_id: str) -> dict:
    from asoud_erp.services.personnel_attendance import create

    _person, employee = _employee_of(name)
    return success(create(employee, values, request_id))


# ---------------------------------------------------------------- HR writes

def _employee_of(profile_name: str):
    _require_manager()
    person = personnel_api._person(profile_name, write=True)
    return person, employee_for(person, lock=True)


def _attach(doctype: str, name: str, content_base64: str, filename: str | None):
    if not isinstance(content_base64, str) or len(content_base64) > 4 * ((MAX_FILE_BYTES + 2) // 3):
        frappe.throw("حجم فایل از ۵ مگابایت بیشتر است.")
    try:
        raw = base64.b64decode(content_base64 or "", validate=True)
    except (ValueError, TypeError):
        frappe.throw(_("The attachment is not valid base64"))
    if not raw or len(raw) > MAX_FILE_BYTES:
        frappe.throw(_("The attachment must be between 1 byte and 5 MB"))
    if raw.startswith(b"%PDF-"):
        suffix = ".pdf"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix = ".png"
    elif raw.startswith(b"\xff\xd8\xff"):
        suffix = ".jpg"
    else:
        frappe.throw(_("Only PDF, PNG and JPEG attachments are accepted"))
    stem = PurePosixPath(str(filename or "contract").replace("\\", "/")).stem or "contract"
    from asoud_erp.services.workflow_attachment_content import content_matches_extension, valid_filename

    if not valid_filename(stem + suffix) or not content_matches_extension(raw, suffix):
        frappe.throw("نام یا محتوای فایل معتبر نیست.")
    return frappe.get_doc({"doctype": "File", "file_name": stem + suffix, "content": raw, "is_private": 1,
                           "attached_to_doctype": doctype, "attached_to_name": name}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def save_contract(name: str, start_date: str, terms: str, end_date: str | None = None, contract: str | None = None,
                  is_signed: int = 0, file: str | None = None, filename: str | None = None,
                  submit: int = 0, external_number: str | None = None, signed_on: str | None = None,
                  external_revision: str | None = None, signature_method: str | None = None,
                  overlap_confirmation: str | None = None) -> dict:
    """Creates or edits (while draft) an ERPNext Contract with the employee as party.

    ``file`` is an optional base64 PDF/PNG/JPEG of the signed contract, stored privately.
    Submitting locks the contract; ERPNext derives its status from the signature and dates.
    """
    _require_manager()
    person = personnel_api._person(name, write=True)
    if not person.get("employee"):
        values = personnel_api._row(person)
        missing = missing_employment_fields({"office": person.company, "employee_link": person.employee, **{
            key: values.get(key) for key in ("employee_gender", "birth_date", "date_of_joining")}})
        frappe.throw("برای ثبت قرارداد، ابتدا پرونده پرسنلی را تکمیل کنید تا به پرونده استخدامی متصل شود. "
                     "موارد ناقص: " + "، ".join(row["label"] for row in missing))
    employee = employee_for(person, lock=True)
    if not (terms or "").strip():
        frappe.throw("شرح قرارداد الزامی است.")
    if not start_date:
        frappe.throw("تاریخ شروع قرارداد الزامی است.")
    start = getdate(start_date)
    end = getdate(end_date) if end_date else None
    if end and end < start:
        frappe.throw("تاریخ پایان قرارداد نباید قبل از تاریخ شروع باشد.")
    if contract:
        doc = frappe.get_doc("Contract", contract, for_update=True)
        if doc.party_type != "Employee" or doc.party_name != employee.name:
            frappe.throw(_("This contract belongs to another party"), frappe.PermissionError)
        if doc.docstatus != 0:
            frappe.throw(_("A submitted contract cannot be edited; cancel and amend it in ERPNext"))
        if external_revision is not None and external_revision != str(doc.modified):
            frappe.throw("پیش‌نویس قرارداد تغییر کرده است. آن را دوباره بارگیری کنید.", frappe.TimestampMismatchError)
        offices = _contract_offices(doc.name)
        if offices and offices != {employee.company}:
            frappe.throw("دفتر قرارداد و دفتر پرسنل یکسان نیستند.", frappe.PermissionError)
        if offices:
            frappe.throw(_("پیش‌نویس این سند را از فرم صدور قرارداد ویرایش کنید."))
    else:
        doc = frappe.new_doc("Contract")
        doc.update({"party_type": "Employee", "party_name": employee.name})
    if external_number is not None:
        external_number = external_number.strip()
        if not external_number or len(external_number) > 140 or not doc.meta.has_field("custom_asoud_external_number"):
            frappe.throw("شمارهٔ قرارداد خارجی معتبر نیست یا فیلد آن هنوز نصب نشده است.")
        if frappe.db.get_value("Contract", {"party_type": "Employee", "party_name": employee.name,
            "custom_asoud_external_number": external_number, "docstatus": ["<", 2], "name": ["!=", contract or ""]},
            "name", for_update=True):
            frappe.throw("این شمارهٔ قرارداد خارجی برای همین پرسنل قبلاً ثبت شده است.")
        doc.custom_asoud_external_number = external_number
    if cint(is_signed):
        if not signed_on:
            frappe.throw("تاریخ واقعی امضای قرارداد را ثبت کنید.")
        try:
            actual_date = as_date(signed_on)
        except (ValueError, TypeError):
            actual_date = None
        if not actual_date or actual_date > getdate():
            frappe.throw("تاریخ واقعی امضا معتبر نیست یا در آینده است.")
        method = signature_method or contract_signature_method(doc) or "physical"
        if method not in {"physical", "digital"}:
            frappe.throw("روش امضا باید فیزیکی یا دیجیتال باشد.")
        if method == "digital" and not doc.meta.has_field("custom_asoud_external_signature_method"):
            frappe.throw("ثبت امضای دیجیتال به نصب فیلد روش امضا نیاز دارد.")
        if doc.meta.has_field("custom_asoud_external_signature_method"):
            doc.custom_asoud_external_signature_method = method
        if doc.meta.has_field("custom_asoud_physical_signature"):
            doc.custom_asoud_physical_signature = int(method == "physical")
        doc.signed_on = actual_date
        doc.signee = doc.signee or employee.employee_name
    elif signed_on or signature_method:
        frappe.throw("تاریخ و روش امضا را فقط برای قرارداد امضاشده وارد کنید.")
    elif doc.is_signed:
        if doc.meta.has_field("custom_asoud_external_signature_method"):
            doc.custom_asoud_external_signature_method = ""
        if doc.meta.has_field("custom_asoud_physical_signature"):
            doc.custom_asoud_physical_signature = 0
        doc.signed_on = None
        doc.signee = None
    # Editing other text of an existing record must not be blocked by older duplicates.
    if not contract or (as_date(doc.start_date), as_date(doc.end_date)) != (start, end):
        warning = contract_overlap_confirmation(employee.company, employee.name, start, end, contract, overlap_confirmation)
        if warning:
            return success(warning)
    doc.update({
        "start_date": start, "end_date": end,
        "contract_terms": html.escape(terms.strip()).replace("\n", "<br>"),
        "is_signed": cint(is_signed), "party_full_name": employee.employee_name,
    })
    doc.save()
    if file:
        _attach("Contract", doc.name, file, filename)
    if cint(submit):
        doc.submit()
    contracts = _contracts(employee, getdate())
    if doc.end_date and cint(submit):
        # A future renewal or an attachment-only addendum must not move this cache forward.
        current = next((row for row in contracts if row["state"] == "active"), None)
        if current and current["end_date"] and str(employee.contract_end_date or "") != current["end_date"]:
            frappe.db.set_value("Employee", employee.name, "contract_end_date", current["end_date"])
    overlaps = next((row["overlaps"] for row in contracts if row["name"] == doc.name), [])
    warnings = [{"code": "contract_overlap", "message": "بازهٔ این قرارداد با قرارداد دیگری هم‌پوشانی دارد.",
                 "contracts": overlaps}] if overlaps else []
    return success(contracts, meta={"warnings": warnings} if warnings else None)


@frappe.whitelist()
def get_contract_file(contract: str) -> dict:
    """The newest private attachment of a contract, as base64, for its HR or its employee."""
    doc = frappe.get_doc("Contract", contract)
    if doc.party_type != "Employee":
        frappe.throw(_("Not a personnel contract"), frappe.PermissionError)
    employee = frappe.db.get_value("Employee", doc.party_name, ["company", "user_id"], as_dict=True)
    if not employee:
        frappe.throw(_("Employee has no personnel file"), frappe.PermissionError)
    personnel_api._employee_subject(doc.party_name)
    offices = _contract_offices(doc.name)
    if offices and offices != {employee.company}:
        frappe.throw("دفتر قرارداد و دفتر پرسنل یکسان نیستند.", frappe.PermissionError)
    if not personnel_api.can_read_personnel_contract(employee.company, employee.user_id):
        frappe.throw("مجوز مشاهدهٔ قرارداد پرسنلی در این دفتر وجود ندارد.", frappe.PermissionError)
    if doc.docstatus == 0 and not personnel_api._manager(employee.company, "read"):
        doc.check_permission("read")
    row = _contract_file(doc.name)
    if not row:
        frappe.throw(_("This contract has no attachment"), frappe.DoesNotExistError)
    file = frappe.get_doc("File", row["id"])
    from asoud_erp.services.request_attachments import private_content

    if file.attached_to_doctype != "Contract" or file.attached_to_name != doc.name:
        frappe.throw("پیوست متعلق به این قرارداد نیست.", frappe.PermissionError)
    content = private_content(file, MAX_FILE_BYTES)
    return success({"filename": file.file_name, "content_base64": base64.b64encode(content).decode()})


@frappe.whitelist(methods=["POST"])
def add_promotion(name: str, promotion_date: str, designation: str | None = None, department: str | None = None,
                  branch: str | None = None, remarks: str | None = None, position_code: str | None = None,
                  manager_mode: str | None = None, manager: str | None = None, employment_type: str | None = None) -> dict:
    """Records an HRMS Employee Promotion; when it is due (today or earlier) it is
    submitted and HRMS applies the new designation/department/branch to the Employee."""
    from asoud_erp.services.personnel_employee import chart_assignment, chart_jobs, resolve_link

    _require_manager()
    scoped = personnel_api._person(name, write=True)
    # Same lock order as chart editing and the profile editor.
    frappe.db.sql("select name from tabCompany where name=%s for update", scoped.company)
    person, employee = _employee_of(name)
    try:
        effective = as_date(promotion_date)
    except (TypeError, ValueError):
        effective = None
    if not effective:
        frappe.throw("تاریخ مؤثر تغییر معتبر نیست.")
    if employee.date_of_joining and effective < getdate(employee.date_of_joining):
        frappe.throw("تاریخ مؤثر نمی‌تواند پیش از شروع همکاری باشد.")
    if employee.relieving_date and effective > getdate(employee.relieving_date):
        frappe.throw("تاریخ مؤثر نمی‌تواند پس از پایان همکاری باشد.")
    if employment_type:
        if designation or department or branch or position_code or manager_mode:
            frappe.throw("تغییر نوع همکاری را جدا از انتساب سازمانی ثبت کنید.")
        employment_type = resolve_link("employment_type", employment_type, employee.company)
    if position_code or manager_mode:
        if designation or department or branch:
            frappe.throw("تغییر انتساب چارت و تغییر مستقل سمت، واحد یا شعبه را جدا ثبت کنید.")
        if not (remarks or "").strip():
            frappe.throw("دلیل تغییر سازمانی را ثبت کنید.")
        return _change_chart_assignment(employee, effective, position_code, manager_mode, manager, remarks)
    if designation or department:
        if chart_assignment(employee.company, employee.name):
            frappe.throw("برای تغییر واحد یا جایگاه این پرسنل از مدیریت انتساب در ساختار سازمانی استفاده کنید.")
        designation = resolve_link("job_title", designation, employee.company)
        department = resolve_link("department", department, employee.company)
    unit, title = department or employee.department, designation or employee.designation
    if ((department and department != employee.department) or (designation and designation != employee.designation)) \
            and pair_contradicts(chart_jobs(employee.company), title, unit):
        frappe.throw("این سمت در ساختار سازمانی برای واحد انتخاب‌شده تعریف نشده است.")
    if branch:
        branch = resolve_link("branch", branch, employee.company)
    changes = {key: value for key, value in {"designation": designation, "department": department,
                                              "branch": branch, "employment_type": employment_type}.items() if value}
    try:
        rows = promotion_rows({field: employee.get(field) for field in changes}, changes)
    except ValueError as error:
        frappe.throw(_(str(error)))
    if department and frappe.db.get_value("Department", department, "company") not in (None, employee.company):
        frappe.throw(_("The department belongs to another company"))
    if not (remarks or "").strip():
        frappe.throw("دلیل تغییر را ثبت کنید.")
    if employment_type:
        pending = frappe.db.sql("""
            select p.name, d.`new` from `tabEmployee Promotion` p join `tabEmployee Property History` d on d.parent=p.name
            where p.employee=%s and p.company=%s and p.promotion_date=%s and p.docstatus=0
              and d.parenttype='Employee Promotion' and d.fieldname='employment_type'
        """, (employee.name, employee.company, effective), as_dict=True)
        if pending:
            if len(pending) == 1 and pending[0].new == employment_type:
                return success({"name": pending[0].name, "docstatus": 0, "promotion_date": str(effective), "changes": rows})
            frappe.throw("برای این تاریخ، تغییر دیگری در نوع همکاری ثبت شده است.")
    doc = frappe.get_doc({"doctype": "Employee Promotion", "employee": employee.name, "company": employee.company,
                          "promotion_date": effective, "promotion_details": rows})
    doc.insert()
    if remarks and remarks.strip():
        doc.add_comment("Comment", html.escape(remarks.strip()))
    if doc.promotion_date <= getdate():
        doc.submit()
    return success({"name": doc.name, "docstatus": doc.docstatus, "promotion_date": str(doc.promotion_date),
                    "changes": rows})


def _change_chart_assignment(employee, effective, destination, mode, manager, remarks):
    from asoud_erp.api.v1.organization import get_chart, save_chart

    snapshot = get_chart(employee.company)["data"]
    rows = snapshot["rows"]
    key = f"employee:{employee.name}"
    current = next((row for row in rows if key in row.get("occupants", []) or row.get("employee") == key), None)
    target = next((row for row in rows if row["code"] == destination), None) if destination else current
    if not target:
        frappe.throw("جایگاه مقصد باید در چارت این دفتر معتبر باشد.")
    if current is None:
        if effective > getdate():
            frappe.throw("اولین انتساب جایگاه با تاریخ آینده از این فرم قابل ثبت نیست.")
        if "occupants" not in target:
            target["occupants"] = [target["employee"]] if target.get("employee") else []
        target["occupants"].append(key)
        current = target
    for row in (current, target):
        if "occupants" not in row:
            row["occupants"] = [row["employee"]] if row.get("employee") else []
    future = effective > getdate()
    if target is not current and not future:
        current["occupants"].remove(key)
        target["occupants"].append(key)
    receiving = current if future else target
    receiving["reporting_changes"] = [{
        "employee": key, "mode": mode or "keep", "manager": manager,
        "reason": remarks, "effective_date": str(effective), "target_position": target["code"],
    }]
    result = save_chart({"company": employee.company, "revision": snapshot["revision"], "rows": rows})["data"]
    return success({"name": result["revision"], "docstatus": int(not future), "promotion_date": str(effective)})


# ---------------------------------------------------------------- employee panel

def _unread_notifications(user):
    from asoud_erp.services.daily_work import notifications

    return notifications(None, user, limit=0)["unread"]


def _announcements(limit=ANNOUNCEMENT_LIMIT, company=None, start=0):
    from asoud_erp.services.announcement_access import listing

    return listing(limit=limit, company=company, start=start)


@frappe.whitelist()
def list_announcements(company: str | None = None, start: int = 0) -> dict:
    """Public company announcements (Frappe Note), newest first, not expired."""
    if frappe.session.user == "Guest":
        frappe.throw(_("Sign in required"), frappe.PermissionError)
    if company:
        from asoud_erp.services.request_access import require_company

        require_company(company)
    return success(_announcements(limit=50, company=company, start=start))


@frappe.whitelist(methods=["POST"])
def create_announcement(title: str, content: str, expire_on: str | None = None,
                        company: str | None = None, scope: str | None = None, department=None,
                        roles=None, users=None, starts_on=None, status="Published", important=0) -> dict:
    if frappe.session.user == "Guest":
        frappe.throw("برای مدیریت اطلاعیه وارد حساب شوید.", frappe.PermissionError)
    from asoud_erp.services.announcement_access import apply
    from asoud_erp.services.communication_access import office

    selected = company or office(frappe.session.user)
    # Legacy global publication is still restricted by Note.validate to the designated administrator.
    scope = scope or ("Company" if selected else "Global")
    note = apply(frappe.new_doc("Note"), dict(title=title, content=content, expire_on=expire_on,
        company=selected, scope=scope, department=department,
        roles=roles, users=users, starts_on=starts_on, status=status, important=important))
    note.insert(ignore_permissions=True)  # Note validate enforces office and publication grants.
    return success(_announcements(limit=50), meta={"created_note": note.name, "revision": str(note.modified)})


@frappe.whitelist(methods=["POST"])
def update_announcement(name: str, payload, revision: str) -> dict:
    if frappe.session.user == "Guest":
        frappe.throw("برای مدیریت اطلاعیه وارد حساب شوید.", frappe.PermissionError)
    from asoud_erp.services.announcement_access import FIELDS, apply, can_manage

    if not isinstance(name, str) or not frappe.db.exists("Note", name):
        frappe.throw("اطلاعیه در دسترس نیست.", frappe.PermissionError)
    note = frappe.get_doc("Note", name, for_update=True)
    if not can_manage(note, "write"):
        frappe.throw("مجوز ویرایش اطلاعیه وجود ندارد.", frappe.PermissionError)
    if str(note.modified) != revision:
        frappe.throw("اطلاعیه تغییر کرده است؛ نسخه جدید را دریافت کنید.")
    values = frappe.parse_json(payload) if isinstance(payload, str) else payload
    apply(note, values).save(ignore_permissions=True)
    return success({"name": note.name, "revision": str(note.modified), "status": note.get(FIELDS["status"])})


@frappe.whitelist()
def get_announcement(name: str) -> dict:
    if frappe.session.user == "Guest":
        frappe.throw("برای مشاهده اطلاعیه وارد حساب شوید.", frappe.PermissionError)
    from asoud_erp.services.announcement_access import detail

    return success(detail(name))


@frappe.whitelist(methods=["POST"])
def mark_announcement_read(name: str) -> dict:
    if frappe.session.user == "Guest":
        frappe.throw("برای مشاهده اطلاعیه وارد حساب شوید.", frappe.PermissionError)
    from asoud_erp.services.announcement_access import mark_read

    return success(mark_read(name))


@frappe.whitelist()
def get_my_home(company: str | None = None) -> dict:
    """Everything the employee's home screen shows: greeting, counts and announcements."""
    if company is not None:
        from asoud_erp.services.daily_work import overview

        return success(overview(company))
    from asoud_erp.services.form_execution.exit import live_employee_links

    user = frappe.session.user
    rows = live_employee_links(user)
    if len(rows) != 1:
        person = own_admin_person(user)
        if not person:
            frappe.throw(_("No active Employee is linked to this user"), frappe.PermissionError)
        return success({
            "profile_id": person.name,
            "name": person.display_name,
            "admin_identity": True,
            "designation": "مدیر کل سیستم",
            "company": person.company or frappe.defaults.get_user_default("company", user=user),
            "date": str(getdate()),
            "counts": {
                "open_requests": frappe.db.count("ASOUD Workflow Instance", {"started_by": user, "status": "Running"}),
                "open_tasks": frappe.db.count("ASOUD Workflow Task", {"assigned_to": user, "status": "Open"}),
                "unread_notifications": _unread_notifications(user),
            },
            "announcements": _announcements(),
        })
    from asoud_erp.services.self_service import active_employee

    employee = active_employee()
    subject = personnel_api._employee_subject(employee.name)
    row = personnel_api._row(subject)
    photo = row["photo_record"]
    today = getdate()
    states: dict = {}
    leave = _leave(employee, today, states)
    counts = {
        "open_requests": frappe.db.count("ASOUD Workflow Instance", {"started_by": user, "status": "Running"}),
        "open_tasks": frappe.db.count("ASOUD Workflow Task", {"assigned_to": user, "status": "Open"}),
        "unread_notifications": _unread_notifications(user),
        "pending_leave_applications": frappe.db.count("Leave Application", {"employee": employee.name,
                                                                             "status": "Open", "docstatus": 0})
        if _has("Leave Application") else 0,
        "leave_remaining": flt(sum(flt(row.get("remaining_leaves")) for row in leave)),
    }
    attendance = _attendance(employee, today)
    return success({
        "profile_id": row["profile_id"],
        "employee_id": row["employee_id"],
        "employee": employee.name,
        "name": employee.employee_name,
        "designation": employee.designation or "",
        "department_name": organization_label(_label("Department", employee.department, "department_name")),
        "designation_label": organization_label(employee.designation),
        "leave_state": {"forbidden": "not_permitted", "unavailable": "unavailable",
                        "error": "unavailable"}.get(states.get("leave")) or leave_card(leave)["state"],
        "company": employee.company,
        "photo_record": photo,
        "date": str(today),
        "counts": counts,
        "last_checkin": attendance["last_checkin"] if attendance else None,
        "announcements": _announcements(),
    })
