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
from pathlib import PurePosixPath

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, strip_html

from asoud_erp.api.v1 import personnel as personnel_api
from asoud_erp.api.v1.responses import success
from asoud_erp.services.onboarding import own_admin_person
from asoud_erp.services.personnel_employee import EMPLOYEE_FIELD_LABELS, employee_for, profile_revision
from asoud_erp.services.personnel_file import (
    HISTORY_TITLES,
    as_date,
    contract_state,
    days_remaining,
    document_status,
    promotion_rows,
    service_length,
    sort_history,
)

ACTIVITY_LIMIT = 15
ANNOUNCEMENT_LIMIT = 5
MAX_FILE_BYTES = 5 * 1024 * 1024


def _label(doctype: str, name: str | None, field: str) -> str:
    if not name:
        return ""
    return frappe.db.get_value(doctype, name, field) or name


def _has(doctype: str) -> bool:
    return bool(frappe.db.exists("DocType", doctype))


def _my_profile() -> str:
    from asoud_erp.services.form_execution.exit import live_employee_links

    rows = live_employee_links(frappe.session.user)
    if len(rows) != 1:
        frappe.throw(_("No active Employee is linked to this user"), frappe.PermissionError)
    employee = rows[0]
    profile = frappe.db.get_value("ASOUD Party Profile", {"employee": employee.name, "company": employee.company},
                                  "name")
    if not profile:
        frappe.throw(_("HR has not created a personnel file for you yet"), frappe.DoesNotExistError)
    return profile


def _require_manager():
    if not personnel_api._manager():
        frappe.throw(_("Only HR managers can change the personnel file"), frappe.PermissionError)


# ---------------------------------------------------------------- sections

def _header(person, employee, row, today):
    return {
        "name": row.get("display_name") or person.get("display_name") or "",
        "employee_code": employee.name if employee else None,
        "shared_person_code": row.get("shared_person_code"),
        "designation": row.get("job_title") or "",
        "designation_label": row.get("job_title_label") or "",
        "department": row.get("department") or "",
        "department_name": row.get("department_label") or "",
        "company": person.company,
        "status": employee.status if employee else "",
        "photo_record": row.get("photo_record"),
        "employment_type": row.get("employment_type") or "",
        "date_of_joining": row.get("date_of_joining") or "",
        "service_length": service_length(row.get("date_of_joining"), today,
                                         employee.relieving_date if employee else None,
                                         status=employee.status if employee else None),
        "linked": bool(employee),
    }


def _personal(employee, row):
    data = {key: row.get(key) or "" for key in (
        "national_id", "father_name", "birth_date", "employee_gender", "marital_status", "blood_group",
        "mobile", "phone", "email", "company_email", "address_line", "province", "city", "postal_code")}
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


def _organization(employee, row):
    if not employee:
        return {"department": row.get("department") or "", "designation": row.get("job_title") or ""}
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
            path.insert(0, values.department_name)
        current = values.parent_department
    manager = None
    if employee.reports_to:
        values = frappe.db.get_value("Employee", {"name": employee.reports_to, "company": employee.company},
                                     ["name", "employee_name", "designation", "department"], as_dict=True)
        if values:
            manager = {"employee": values.name, "name": values.employee_name,
                       "designation": values.designation or "",
                       "department_name": _label("Department", values.department, "department_name"),
                       "photo_record": _manager_photo(values.name, employee.company)}
    return {
        "company": employee.company,
        "department": department or "",
        "department_name": _label("Department", department, "department_name") or "",
        "department_path": path,
        "designation": assigned.get("designation") or employee.designation or "",
        "position_id": assigned.get("position_id"),
        "position_label": assigned.get("title"),
        "manager_mode": assigned.get("manager_mode"),
        "branch": employee.branch or "",
        "employee_number": row.get("shared_person_code") or "ثبت نشده",
        "reports_to": manager,
        "direct_reports": frappe.db.count("Employee", {
            "reports_to": employee.name, "company": employee.company, "status": "Active",
        }),
    }


def _employment(employee, row, today):
    data = {
        "employment_type": row.get("employment_type") or "",
        "date_of_joining": row.get("date_of_joining") or "",
        "status": employee.status if employee else "",
        "service_length": service_length(row.get("date_of_joining"), today,
                                         employee.relieving_date if employee else None,
                                         status=employee.status if employee else None),
    }
    if employee:
        from asoud_erp.services.office_permission_scope import hr_subject_access

        versions = frappe.get_all(
            "Version", filters={"ref_doctype": "Employee", "docname": employee.name,
                                "data": ["like", '%"status"%']},
            fields=["creation", "data"], order_by="creation desc", limit_page_length=50,
        )
        status_changed_at = next((str(version.creation)[:10] for version in versions
                                  if any(isinstance(change, list) and len(change) == 3
                                         and change[0] == "status" and change[2] == employee.status
                                         and change[1] != change[2]
                                         for change in (frappe.parse_json(version.data or "{}").get("changed") or []))),
                                 "")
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
            "notice_number_of_days": cint(employee.notice_number_of_days),
            "relieving_date": str(employee.relieving_date or ""),
            "status_changed_at": status_changed_at,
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
    rows = frappe.get_all("Contract", filters=filters,
                          fields=["name", "start_date", "end_date", "status", "is_signed", "signed_on",
                                  "docstatus", "contract_terms", "creation"],
                          order_by="start_date desc, creation desc")
    snapshots = {}
    if rows:
        for entry in frappe.get_all("ASOUD Form Entry", filters={"company": employee.company,
            "reference_doctype": "Contract", "reference_name": ["in", [row.name for row in rows]]},
            fields=["reference_name", "values_json", "creation"],
            order_by="creation asc, name asc", limit_page_length=0):
            try:
                data = json.loads(entry.values_json or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict):
                snapshots[entry.reference_name] = {**data, "registered_on": str(entry.creation)[:10]}
    renewed = {data.get("renewed_from") for data in snapshots.values() if data.get("status") != "rejected"}
    return [{
        "name": row.name, "start_date": str(row.start_date or ""), "end_date": str(row.end_date or ""),
        "status": row.status, "is_signed": cint(row.is_signed), "signed_on": str(row.signed_on or ""),
        "docstatus": row.docstatus,
        "number": snapshots.get(row.name, {}).get("contract_number") if row.docstatus in (1, 2) else None,
        "registered_on": snapshots.get(row.name, {}).get("registered_on"),
        "creation": str(row.creation),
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
        "terms": strip_html(row.contract_terms or "")[:500],
        "file": _contract_file(row.name),
    } for row in rows]


def _salary(employee, row, manager, today):
    result = {"visible": True, "currency": None, "current": None, "history": [], "latest_slip": None,
              "legacy": None}
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    scoped = user != "Administrator" and managed(user) and employee and employee.user_id != user
    if scoped and not has_grant(user, employee.company, "Salary Structure Assignment", "read"):
        return {**result, "visible": False}
    if manager and not employee:
        result["legacy"] = {key: row.get(key) for key in personnel_api.FINANCIAL_FIELDS}
    if not employee or not _has("Salary Structure Assignment"):
        return result
    if not frappe.has_permission("Salary Structure Assignment", "read") and employee.user_id != user:
        return {**result, "visible": False}
    result["currency"] = frappe.get_cached_value("Company", employee.company, "default_currency")
    assignments = frappe.get_all("Salary Structure Assignment",
                                 filters={"employee": employee.name, "company": employee.company, "docstatus": 1},
                                 fields=["name", "salary_structure", "from_date", "base", "variable", "currency"],
                                 order_by="from_date desc, creation desc")
    history = [{"name": a.name, "salary_structure": a.salary_structure, "from_date": str(a.from_date),
                "base": flt(a.base), "variable": flt(a.variable), "currency": a.currency} for a in assignments]
    result["history"] = history
    result["current"] = next((a for a in history if as_date(a["from_date"]) <= today), None)
    if manager and not history:
        from asoud_erp.api.v1.payroll import _existing_assignment, can_start_initial_assignment

        if can_start_initial_assignment(employee.company, employee):
            existing = _existing_assignment(employee.company, employee.name)
            result["initial_assignment_state"] = "draft" if existing == 0 else (
                "available" if existing is None else "unavailable"
            )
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
    rows = []
    records = frappe.get_all(
        "ASOUD Personnel Record",
        filters={"party": person.name, "company": person.company, "kind": "document"},
        fields=["name", "title", "record_date", "document_category", "document_number",
                "expiry_date", "native_doctype", "native_name"],
        order_by="record_date desc, creation desc",
        limit_page_length=0,
    )
    linked = {record.native_name for record in records if record.native_doctype == "File" and record.native_name}
    filenames = {row.name: row.file_name for row in frappe.get_all(
        "File", filters={"name": ["in", sorted(linked)]}, fields=["name", "file_name"], limit_page_length=0,
    )} if linked else {}
    for record in records:
        filename = filenames.get(record.native_name, "") if record.native_doctype == "File" else ""
        rows.append({"id": record.name, "title": record.title, "category": record.document_category or "",
                     "document_number": record.document_number or "", "issue_date": str(record.record_date or ""),
                     "expiry_date": str(record.expiry_date or ""),
                     "status": document_status(record.expiry_date, today), "filename": filename})
    if employee:
        image = employee.image
        for file in frappe.get_all("File", filters={"attached_to_doctype": "Employee",
                                                    "attached_to_name": employee.name, "is_private": 1},
                                   fields=["name", "file_name", "file_url", "attached_to_field", "creation"],
                                   order_by="creation desc"):
            if file.name in linked or file.attached_to_field == "image" or file.file_url == image:
                continue
            rows.append({"id": f"native:File:{file.name}", "title": file.file_name, "category": "",
                         "document_number": "", "issue_date": str(file.creation)[:10], "expiry_date": "",
                         "status": "no_expiry", "filename": file.file_name})
    return rows


def _history(employee, salary_visible, today):
    if not employee:
        return []
    events = []

    def add(kind, day, details="", order=0, reference=None):
        if day:
            events.append({"kind": kind, "title": HISTORY_TITLES[kind], "date": str(day)[:10],
                           "details": details, "order": order, "reference": reference})

    add("joining", employee.date_of_joining, " · ".join(filter(None, [
        employee.designation, _label("Department", employee.department, "department_name")])))
    for row in employee.internal_work_history:
        add("internal", row.from_date, " · ".join(filter(None, [
            row.designation, _label("Department", row.department, "department_name"), row.branch])), order=1)
    if _has("Employee Promotion"):
        for promotion in frappe.get_all("Employee Promotion", filters={"employee": employee.name, "docstatus": 1},
                                        fields=["name", "promotion_date"]):
            details = frappe.get_all("Employee Property History",
                                     filters={"parent": promotion.name, "parenttype": "Employee Promotion"},
                                     fields=["property", "current", "new"], order_by="idx asc")
            add("promotion", promotion.promotion_date,
                "، ".join(f"{d.property}: {d.current or '—'} ← {d.new}" for d in details), 2, promotion.name)
    if _has("Employee Transfer"):
        for transfer in frappe.get_all("Employee Transfer", filters={"employee": employee.name, "docstatus": 1},
                                       fields=["name", "transfer_date", "new_company"]):
            add("transfer", transfer.transfer_date, transfer.new_company or "", 2, transfer.name)
    for contract in frappe.get_all("Contract", filters={"party_type": "Employee", "party_name": employee.name,
                                                        "docstatus": 1},
                                   fields=["name", "start_date", "end_date"]):
        add("contract", contract.start_date,
            f"{contract.start_date or ''} تا {contract.end_date or 'نامحدود'}", 3, contract.name)
    if _has("Salary Structure Assignment"):
        for assignment in frappe.get_all("Salary Structure Assignment",
                                         filters={"employee": employee.name, "company": employee.company, "docstatus": 1},
                                         fields=["name", "from_date", "salary_structure", "base"]):
            details = assignment.salary_structure
            if salary_visible:
                details += f" · {flt(assignment.base):,.0f}"
            add("salary", assignment.from_date, details, 4, assignment.name)
    add("relieving" if employee.status in ("Left", "Retired") else "planned_exit",
        employee.relieving_date, order=5)
    return [{key: value for key, value in row.items() if key != "order"} for row in sort_history(events)]


def _attendance(employee, today):
    if not employee or not _has("Attendance"):
        return None
    from asoud_erp.services.jalali import gregorian_to_jalali, jalali_to_gregorian

    year, month, _day = gregorian_to_jalali(today)
    start = jalali_to_gregorian(year, month, 1)
    rows = frappe.get_all("Attendance", filters={"employee": employee.name, "docstatus": 1,
                                                 "attendance_date": ["between", [start, today]]},
                          fields=["status", "late_entry", "early_exit"])
    counts: dict = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    last = frappe.get_all("Employee Checkin", filters={"employee": employee.name}, fields=["time", "log_type"],
                          order_by="time desc", limit_page_length=1) if _has("Employee Checkin") else []
    return {
        "from_date": str(start), "to_date": str(today), "by_status": counts,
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
    for record in frappe.get_all("ASOUD Personnel Record", filters={"party": person.name, "company": person.company},
                                 fields=["kind", "title", "creation", "owner"], order_by="creation desc",
                                 limit_page_length=ACTIVITY_LIMIT):
        items.append({"date": str(record.creation), "kind": record.kind,
                      "title": RECORD_ACTIVITY.get(record.kind, "ثبت سابقه"),
                      "details": record.title or "", "by": by(record.owner)})
    items.sort(key=lambda item: item["date"], reverse=True)
    return items[:ACTIVITY_LIMIT]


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
    section_states = {
        "documents": "ready" if documents_read else "forbidden",
        "attendance": "unavailable" if not employee else "ready" if attendance_read else "forbidden",
        "leave": "unavailable" if not employee else "ready" if leave_read else "forbidden",
    }
    documents = _documents(person, employee, today) if documents_read else []
    leave = _leave(employee, today, section_states) if leave_read else []
    salary = _salary(employee, row, manager, today)
    contracts_visible = personnel_api.can_read_personnel_contract(person.company, employee.user_id if employee else None)
    employment = _employment(employee, row, today)
    if not contracts_visible:
        employment.pop("contract_end_date", None)
    history = _history(employee, manager and salary["visible"], today)
    activity_visibility = {kind: record_access(person, resource) for kind, resource in NATIVE_TYPES.items()}
    return {
        "profile_id": person.name,
        **({"detail": personnel_api.personnel_detail(person, row)} if include_detail else {}),
        "can_edit": personnel_api._manager(person.company),
        "revision": profile_revision(person),
        "header": _header(person, employee, row, today),
        "personal": _personal(employee, row),
        "organization": _organization(employee, row),
        "employment": employment,
        "contracts": _contracts(employee, today) if contracts_visible else [],
        "contracts_visible": contracts_visible,
        "salary": salary,
        "documents": documents,
        "section_states": section_states,
        "document_followup_count": sum(item["status"] in {"expiring", "expired"} for item in documents),
        "open_requests": _open_personnel_requests(employee) if can_read('ASOUD Workflow Request') else {"state": "forbidden"},
        "history": [event for event in history
                    if (contracts_visible or event["kind"] != "contract") and (salary["visible"] or event["kind"] != "salary")],
        "attendance": _attendance(employee, today) if attendance_read else None,
        "leave": leave,
        "activity": [event for event in _activity(person, employee)
                     if (contracts_visible or event['kind'] != 'contract')
                     and activity_visibility.get(event['kind'], True)],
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
        return {"state": "forbidden"}
    except Exception:
        frappe.logger("asoud.personnel").warning("Could not read the personnel request summary", exc_info=True)
        return {"state": "error"}
    return {"state": "ready", "count": int(count[0].total) if count else 0}


@frappe.whitelist()
def get_personnel_file(name: str) -> dict:
    """The full personnel file of a profile (HR, or the employee themselves)."""
    return success(build_file(name, include_detail=True))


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
    flags = {key: False for key in ("can_edit", "can_add_portrait",
                                    "can_remove_portrait", "can_complete_employment")}
    return {**data, "can_edit": False, "detail": {**data["detail"], **flags}}


# ---------------------------------------------------------------- HR writes

def _employee_of(profile_name: str):
    _require_manager()
    person = personnel_api._person(profile_name, write=True)
    return person, employee_for(person, lock=True)


def _attach(doctype: str, name: str, content_base64: str, filename: str | None):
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
    return frappe.get_doc({"doctype": "File", "file_name": stem + suffix, "content": raw, "is_private": 1,
                           "attached_to_doctype": doctype, "attached_to_name": name}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def save_contract(name: str, start_date: str, terms: str, end_date: str | None = None, contract: str | None = None,
                  is_signed: int = 0, file: str | None = None, filename: str | None = None,
                  submit: int = 0) -> dict:
    """Creates or edits (while draft) an ERPNext Contract with the employee as party.

    ``file`` is an optional base64 PDF/PNG/JPEG of the signed contract, stored privately.
    Submitting locks the contract; ERPNext derives its status from the signature and dates.
    """
    _require_manager()
    person = personnel_api._person(name, write=True)
    if not person.get("employee"):
        frappe.throw("برای ثبت قرارداد، ابتدا پرونده پرسنلی را تکمیل کنید تا به پرونده استخدامی متصل شود.")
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
        doc = frappe.get_doc("Contract", contract)
        if doc.party_type != "Employee" or doc.party_name != employee.name:
            frappe.throw(_("This contract belongs to another party"), frappe.PermissionError)
        if doc.docstatus != 0:
            frappe.throw(_("A submitted contract cannot be edited; cancel and amend it in ERPNext"))
        existing = frappe.db.get_value("ASOUD Form Entry", {"company": employee.company,
            "reference_doctype": "Contract", "reference_name": doc.name}, "values_json")
        snapshot = json.loads(existing or "{}")
        if snapshot.get("addendum"):
            frappe.throw(_("پیش‌نویس الحاقیه را از فرم صدور قرارداد ویرایش کنید."))
        if snapshot.get("renewed_from"):
            frappe.throw(_("پیش‌نویس تمدید را از فرم صدور قرارداد ویرایش کنید."))
    else:
        doc = frappe.new_doc("Contract")
        doc.update({"party_type": "Employee", "party_name": employee.name})
    doc.update({
        "start_date": start, "end_date": end,
        "contract_terms": html.escape(terms.strip()).replace("\n", "<br>"),
        "is_signed": cint(is_signed), "party_full_name": employee.employee_name,
    })
    if cint(is_signed) and not doc.signee:
        doc.signee = employee.employee_name
        doc.signed_on = frappe.utils.now_datetime()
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
    return success(contracts)


@frappe.whitelist()
def get_contract_file(contract: str) -> dict:
    """The newest private attachment of a contract, as base64, for its HR or its employee."""
    doc = frappe.get_doc("Contract", contract)
    if doc.party_type != "Employee":
        frappe.throw(_("Not a personnel contract"), frappe.PermissionError)
    employee = frappe.db.get_value("Employee", doc.party_name, ["company", "user_id"], as_dict=True)
    if not employee:
        frappe.throw(_("Employee has no personnel file"), frappe.PermissionError)
    profile = frappe.db.get_value("ASOUD Party Profile", {"employee": doc.party_name, "company": employee.company}, "name")
    if not profile:
        frappe.throw(_("Employee has no personnel file"), frappe.PermissionError)
    personnel_api._person(profile)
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
    content = file.get_content()
    if isinstance(content, str):
        content = content.encode()
    return success({"filename": file.file_name, "content_base64": base64.b64encode(content).decode()})


@frappe.whitelist(methods=["POST"])
def add_promotion(name: str, promotion_date: str, designation: str | None = None, department: str | None = None,
                  branch: str | None = None, remarks: str | None = None, position_code: str | None = None,
                  manager_mode: str | None = None, manager: str | None = None, employment_type: str | None = None) -> dict:
    """Records an HRMS Employee Promotion; when it is due (today or earlier) it is
    submitted and HRMS applies the new designation/department/branch to the Employee."""
    from asoud_erp.services.personnel_employee import chart_assignment, resolve_link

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

def _announcements(limit=ANNOUNCEMENT_LIMIT):
    today = getdate()
    rows = frappe.get_all("Note", filters={"public": 1},
                          or_filters=[["expire_notification_on", ">=", today],
                                      ["expire_notification_on", "is", "not set"]],
                          fields=["name", "title", "content", "modified", "expire_notification_on"],
                          order_by="modified desc", limit_page_length=limit)
    return [{"name": row.name, "title": row.title, "summary": strip_html(row.content or "")[:280],
             "date": str(row.modified), "expires_on": str(row.expire_notification_on or "")} for row in rows]


@frappe.whitelist()
def list_announcements() -> dict:
    """Public company announcements (Frappe Note), newest first, not expired."""
    if frappe.session.user == "Guest":
        frappe.throw(_("Sign in required"), frappe.PermissionError)
    return success(_announcements(limit=50))


@frappe.whitelist(methods=["POST"])
def create_announcement(title: str, content: str, expire_on: str | None = None) -> dict:
    """A public announcement shown on every employee's home screen (HR managers)."""
    _require_manager()
    if not 3 <= len((title or "").strip()) <= 140:
        frappe.throw(_("Title must contain 3 to 140 characters"))
    note = frappe.get_doc({"doctype": "Note", "title": title.strip(), "public": 1, "notify_on_login": 0,
                           "content": html.escape((content or "").strip()).replace("\n", "<br>"),
                           "expire_notification_on": getdate(expire_on) if expire_on else None})
    note.insert(ignore_permissions=True)
    return success(_announcements(limit=50))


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
                "unread_notifications": frappe.db.count("Notification Log", {"for_user": user, "read": 0}),
            },
            "announcements": _announcements(),
        })
    employee = frappe.get_doc("Employee", rows[0].name)
    profile = frappe.db.get_value("ASOUD Party Profile", {"employee": employee.name, "company": employee.company},
                                  "name")
    photo = None
    if profile:
        photo = personnel_api._row(frappe.get_doc("ASOUD Party Profile", profile)).get("photo_record")
    today = getdate()
    leave = _leave(employee, today)
    counts = {
        "open_requests": frappe.db.count("ASOUD Workflow Instance", {"started_by": user, "status": "Running"}),
        "open_tasks": frappe.db.count("ASOUD Workflow Task", {"assigned_to": user, "status": "Open"}),
        "unread_notifications": frappe.db.count("Notification Log", {"for_user": user, "read": 0}),
        "pending_leave_applications": frappe.db.count("Leave Application", {"employee": employee.name,
                                                                             "status": "Open", "docstatus": 0})
        if _has("Leave Application") else 0,
        "leave_remaining": flt(sum(flt(row.get("remaining_leaves")) for row in leave)),
    }
    attendance = _attendance(employee, today)
    return success({
        "profile_id": profile,
        "employee": employee.name,
        "name": employee.employee_name,
        "designation": employee.designation or "",
        "department_name": _label("Department", employee.department, "department_name"),
        "company": employee.company,
        "photo_record": photo,
        "date": str(today),
        "counts": counts,
        "last_checkin": attendance["last_checkin"] if attendance else None,
        "announcements": _announcements(),
    })
