"""Employment Contracts API: versioned template builder and personnel contracts issuance."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import personnel_bank
from asoud_erp.services.employment_contract import (
    ADDENDUM_FIELDS,
    DEFAULT_CLAUSES,
    DEFAULT_SALARY_ROWS,
    addendum_clauses,
    build_company_context,
    build_personnel_context,
    calculate_salary_items,
    contract_overlap_confirmation,
    contract_signature_method,
    contract_terms_at,
    generate_contract_print_data,
    get_field_catalog,
    mask_contract_salary,
    normalize_addendum,
    normalize_search_term,
    published_template_schema,
    render_contract_articles_with_findings,
    validate_contract_template,
    visible_contract_terms,
)
from asoud_erp.services.erp_documents import has_roles, require_roles
from asoud_erp.services.hr_template_identity import template_name
from asoud_erp.services.jalali import gregorian_to_jalali
from asoud_erp.services.person_identity import MISSING_CODE, employee_code, employee_codes
from asoud_erp.services.personnel_file import missing_employment_fields
from asoud_erp.services.request_access import require_company

TEMPLATE_DESIGNERS = ("System Manager", "HR Manager")
HR_OPERATIONAL_ROLES = ("System Manager", "HR Manager", "HR User")
PAYROLL_ROLES = ("System Manager", "Payroll Manager", "Accounts Manager")


def _has_payroll_permission(company: str) -> bool:
    if frappe.session.user == "Administrator":
        return True
    roles = set(frappe.get_roles())
    if roles & set(PAYROLL_ROLES):
        return True
    from asoud_erp.services.office_access import office_roles

    return bool(set(PAYROLL_ROLES) & office_roles(frappe.session.user, company))


def _contract_salary_source(company, employee, effective):
    """Resolve the same submitted HRMS source for preview and draft snapshots."""
    currency = frappe.get_cached_value("Company", company, "default_currency")
    assignments = frappe.get_all(
        "Salary Structure Assignment",
        filters={"employee": employee, "company": company, "docstatus": 1,
                 "from_date": ["<=", effective]},
        fields=["base", "currency", "from_date"],
        order_by="from_date desc, creation desc", limit_page_length=2,
    )
    if not assignments or len(assignments) > 1 and assignments[0].from_date == assignments[1].from_date:
        return {}, currency
    assignment = assignments[0]
    return {"payroll.base_salary": assignment.base}, assignment.currency or currency


def _template_name(company: str) -> str:
    return template_name("contract", company)


def _format_jalali(d: Any) -> str:
    if not d:
        return ""
    try:
        dt = getdate(d)
        y, m, day = gregorian_to_jalali(dt)
        return f"{y}/{m:02d}/{day:02d}"
    except Exception:
        return str(d)


def _letterhead(company: str) -> str | None:
    name = frappe.db.get_value("Company", company, "default_letter_head")
    head = frappe.db.get_value("Letter Head", name, ["disabled", "source", "content", "image"], as_dict=True) if name else None
    if not head or head.disabled:
        return None
    if head.source == "Image" and head.image:
        file_name = frappe.db.get_value("File", {"file_url": head.image}, "name")
        if file_name:
            data = frappe.get_doc("File", file_name).get_content()
            data = data.encode() if isinstance(data, str) else data
            return '<img style="max-height:80px" src="data:image/png;base64,' + base64.b64encode(data).decode() + '">'
    return head.content or None


def _published_template(company: str, *, revision=None, version=None) -> dict | None:
    name = _template_name(company)
    if not frappe.db.exists("ASOUD Form", name):
        return None
    doc = frappe.get_doc("ASOUD Form", name)
    if doc.company != company or doc.kind != "Document" or doc.module_key != "HR":
        return None
    revision = revision or (frappe.db.get_value("ASOUD Form Revision", {"form": name, "version": version}, "name")
                            if version else doc.active_revision)
    if not revision or not frappe.db.exists("ASOUD Form Revision", revision):
        return None
    rev = frappe.get_doc("ASOUD Form Revision", revision)
    if rev.form != name or not rev.published_on or not rev.version:
        return None
    try:
        schema = published_template_schema(rev.schema_json)
    except (TypeError, ValueError):
        return None
    return {**schema, "template_id": name, "company": company, "version": rev.version,
            "published_revision": rev.name, "is_published": True}


def _required_template(company, *, revision=None, version=None):
    template = _published_template(company, revision=revision, version=version)
    if not template:
        frappe.throw(_("برای صدور قرارداد، ابتدا یک قالب معتبر در فرمساز منتشر کنید."),
                     title="PUBLISHED_CONTRACT_TEMPLATE_REQUIRED")
    return template


@frappe.whitelist()
def get_contract_template(company: str, template_id: str | None = None,
                          published_only: int = 0, version: int | None = None) -> dict:
    require_company(company)
    require_roles(HR_OPERATIONAL_ROLES, company=company)

    name = template_id or _template_name(company)
    designer = has_roles(TEMPLATE_DESIGNERS, company)
    if cint(published_only):
        if name != _template_name(company):
            frappe.throw(_("دسترسی به قالب این شرکت مجاز نیست."), frappe.PermissionError)
        published = _published_template(company, version=version)
        return success({"template_id": name, "company": company, "can_edit_template": designer,
                        "version": 0, "clauses": [], "salary_rows": [], "is_published": False,
                        **(published or {})})

    if frappe.db.exists("ASOUD Form", name):
        doc = frappe.get_doc("ASOUD Form", name)
        if doc.company != company:
            frappe.throw(_("دسترسی به قالب این شرکت مجاز نیست."), frappe.PermissionError)

        has_draft = bool(doc.draft_json)
        draft_version = doc.draft_version or 1
        active_version = 0

        clauses = DEFAULT_CLAUSES
        salary_rows = DEFAULT_SALARY_ROWS
        title = doc.title or "قالب قرارداد کار"

        if doc.active_revision:
            rev = frappe.get_doc("ASOUD Form Revision", doc.active_revision)
            active_version = rev.version
            if not (designer and has_draft):
                try:
                    schema = json.loads(rev.schema_json)
                    clauses = schema.get("clauses", clauses)
                    salary_rows = schema.get("salary_rows", salary_rows)
                    title = schema.get("title", title)
                except Exception:
                    pass

        if designer and has_draft:
            try:
                schema = json.loads(doc.draft_json)
                clauses = schema.get("clauses", clauses)
                salary_rows = schema.get("salary_rows", salary_rows)
                title = schema.get("title", title)
            except Exception:
                pass

        return success({
            "template_id": doc.name,
            "title": title,
            "company": company,
            "version": active_version or 1,
            "draft_version": draft_version,
            "has_draft": has_draft,
            "can_edit_template": designer,
            "clauses": clauses,
            "salary_rows": salary_rows,
        })

    return success({
        "template_id": name,
        "title": "قالب قرارداد کار",
        "company": company,
        "version": 0,
        "draft_version": 0,
        "has_draft": False,
        "can_edit_template": designer,
        "is_published": False,
        "clauses": [],
        "salary_rows": [],
    })


@frappe.whitelist()
def save_contract_template(company: str, clauses: Any, salary_rows: Any, title: str = "قالب قرارداد کار",
                           expected_version: int = 0, client_id: str | None = None,
                           workflow: str | None = None) -> dict:
    require_company(company)
    require_roles(TEMPLATE_DESIGNERS, company=company)
    frappe.db.get_value("Company", company, "name", for_update=True)

    if isinstance(clauses, str):
        try:
            clauses = json.loads(clauses)
        except Exception:
            frappe.throw(_("فرمت اطلاعات مواد قرارداد نامعتبر است."))
    if isinstance(salary_rows, str):
        try:
            salary_rows = json.loads(salary_rows)
        except Exception:
            frappe.throw(_("فرمت اطلاعات اقلام حقوقی نامعتبر است."))

    if workflow:
        from asoud_erp.services.employment_contract_workflow import validate_workflow
        validate_workflow(workflow, company)

    try:
        normalized = validate_contract_template(clauses, salary_rows, title, workflow=workflow)
    except ValueError as err:
        frappe.throw(str(err))

    name = _template_name(company)
    encoded = json.dumps(normalized, ensure_ascii=False, sort_keys=True)

    if frappe.db.exists("ASOUD Form", name):
        doc = frappe.get_doc("ASOUD Form", name)
        if doc.company != company:
            frappe.throw(_("دسترسی به قالب این شرکت مجاز نیست."), frappe.PermissionError)
        if int(expected_version) != 0 and int(expected_version) != doc.draft_version:
            frappe.throw(_("نسخه پیش‌نویس قالب تغییر کرده است؛ لطفاً صفحه را تازه‌سازی کنید."))
        doc.draft_json = encoded
        doc.draft_version = (doc.draft_version or 1) + 1
        doc.title = normalized["title"]
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.save()
    else:
        doc = frappe.get_doc({
            "doctype": "ASOUD Form",
            "name": name,
            "company": company,
            "kind": "Document",
            "module_key": "HR",
            "title": normalized["title"],
            "draft_json": encoded,
            "draft_version": 1,
        })
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.insert(set_name=name)

    return success({
        "template_id": doc.name,
        "company": company,
        "title": doc.title,
        "draft_version": doc.draft_version,
        "clauses": normalized["clauses"],
        "salary_rows": normalized["salary_rows"],
    })


@frappe.whitelist()
def publish_contract_template(company: str, template_id: str | None = None, expected_version: int = 0,
                              change_note: str = "") -> dict:
    require_company(company)
    require_roles(TEMPLATE_DESIGNERS, company=company)
    frappe.db.get_value("Company", company, "name", for_update=True)

    name = template_id or _template_name(company)
    if not frappe.db.exists("ASOUD Form", name):
        frappe.throw(_("ابتدا پیش‌نویس قالب قرارداد را در فرمساز ذخیره کنید."))

    doc = frappe.get_doc("ASOUD Form", name, for_update=True)
    if doc.company != company or name != _template_name(company) or doc.kind != "Document" or doc.module_key != "HR":
        frappe.throw(_("دسترسی به قالب این شرکت مجاز نیست."), frappe.PermissionError)

    if int(expected_version) != 0 and int(expected_version) != doc.draft_version:
        frappe.throw(_("نسخه پیش‌نویس قالب تغییر کرده است؛ لطفاً صفحه را تازه‌سازی کنید."))

    try:
        schema_json = json.dumps(published_template_schema(doc.draft_json), ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        frappe.throw(_("پیش‌نویس معتبر قالب قرارداد را در فرمساز ذخیره کنید."))

    version = int(frappe.db.count("ASOUD Form Revision", {"form": doc.name})) + 1
    rev = frappe.get_doc({
        "doctype": "ASOUD Form Revision",
        "form": doc.name,
        "version": version,
        "schema_json": schema_json,
        "published_by": frappe.session.user,
        "published_on": now_datetime(),
        "change_note": (change_note or "")[:500],
    })
    rev.flags.form_service = True
    rev.flags.ignore_permissions = True
    rev.insert()

    doc.active_revision = rev.name
    doc.draft_version = (doc.draft_version or 1) + 1
    doc.flags.form_service = True
    doc.flags.ignore_permissions = True
    doc.save()

    return success({
        "template_id": doc.name,
        "version": rev.version,
        "draft_version": doc.draft_version,
        "published_on": str(rev.published_on),
    })


@frappe.whitelist()
def get_contract_field_catalog(company: str) -> dict:
    require_company(company)
    require_roles(HR_OPERATIONAL_ROLES, company=company)
    has_payroll = _has_payroll_permission(company)
    return success(get_field_catalog(has_payroll_permission=has_payroll))


def _employee_for_contract(employee):
    # Optional identity columns differ across HRMS installations.
    meta = frappe.get_meta("Employee")
    fields = ["employee_name", "first_name", "last_name", "father_name", "national_id",
              "department", "designation", "date_of_joining", "cell_number", "current_address",
              "current_postal_code", "company", "employment_type"]
    return personnel_bank.with_contract_iban(frappe.db.get_value("Employee", employee,
                               ["name", *(field for field in fields if meta.has_field(field))], as_dict=True))


@frappe.whitelist()
def prepare_contract(company: str, employee: str, template_version: int | None = None,
                     start_date: str | None = None) -> dict:
    require_company(company)
    require_roles(HR_OPERATIONAL_ROLES, company=company)

    if not frappe.db.exists("Employee", employee):
        frappe.throw(_("پرسنل مورد نظر در سیستم یافت نشد."))

    emp = _employee_for_contract(employee)
    if emp.company != company:
        frappe.throw(_("این پرسنل متعلق به شرکت دیگری است."), frappe.PermissionError)
    _require_contract_read(company, employee)

    comp = frappe.db.get_value(
        "Company", company,
        ["company_name", "tax_id", "phone_no", "email"],
        as_dict=True,
    )

    template_data = _required_template(company, version=template_version)
    clauses = template_data["clauses"]
    salary_rows = template_data["salary_rows"]

    has_payroll = _has_payroll_permission(company)
    salary_values: dict[str, Any] = {}
    currency = frappe.get_cached_value("Company", company, "default_currency")
    effective = getdate(start_date) if start_date else getdate()

    if has_payroll:
        salary_values, currency = _contract_salary_source(company, employee, effective)

    salary_calc = calculate_salary_items(salary_rows if has_payroll else [], salary_values, currency=currency)

    context = {
        "personnel": build_personnel_context(emp, employee_code(company, employee)),
        "company": build_company_context(comp, company),
        "contract": {
            "contract_type": "مدت‌معین",
            "start_date": _format_jalali(effective),
            "end_date": "",
            "work_location": comp.company_name or "",
            "creation_date": _format_jalali(nowdate()),
        },
    }

    rendered_clauses, findings = render_contract_articles_with_findings(clauses, context)

    return success({
        "employee_info": context["personnel"],
        "company_info": context["company"],
        "template_version": template_data.get("version", 1),
        "rendered_clauses": rendered_clauses,
        "missing_fields": findings["missing_fields"],
        "missing_employment_fields": missing_employment_fields({
            key: emp.get(source) for key, source in (
                ("national_id", "national_id"), ("department", "department"), ("job_title", "designation"),
                ("date_of_joining", "date_of_joining"), ("employment_type", "employment_type"))
            if frappe.get_meta("Employee").has_field(source)}),
        "unknown_tokens": findings["unknown_tokens"],
        "salary_table": salary_calc["items"],
        "total_monthly": salary_calc["total_monthly"],
        "formatted_total_monthly": salary_calc["formatted_total_monthly"],
    })


@frappe.whitelist()
def list_contracts(company: str, search: str | None = None, status: str | None = None,
                   start: int = 0, page_length: int = 20, employee: str | None = None,
                   from_date: str | None = None, to_date: str | None = None) -> dict:
    require_company(company)
    require_roles(HR_OPERATIONAL_ROLES, company=company)
    if employee and not frappe.db.exists("Employee", {"company": company, "name": employee}):
        frappe.throw(_("پرسنل انتخاب‌شده در این شرکت در دسترس نیست."), frappe.PermissionError)
    _require_contract_read(company, employee)
    from asoud_erp.services.personnel_contract import dossier_date_range

    lower, upper = dossier_date_range(from_date, to_date)
    company_employees = [employee] if employee else frappe.get_all("Employee", filters={"company": company}, pluck="name")
    if not company_employees:
        return success([], meta={"total": 0, "start": int(start), "page_length": int(page_length)})

    filters: dict[str, Any] = {
        "party_type": "Employee",
        "party_name": ["in", company_employees],
    }

    status_str = (status or "all").strip().lower()
    if status_str in {"draft", "پیش‌نویس"}:
        filters["docstatus"] = 0
        filters["status"] = ["!=", "In Progress"]
    elif status_str in {"in_progress", "در جریان"}:
        filters["docstatus"] = 0
        filters["status"] = "In Progress"
    elif status_str in {"final", "نهایی"}:
        filters["docstatus"] = 1
    elif status_str in {"rejected", "ردشده"}:
        filters["docstatus"] = 0
        filters["status"] = "Rejected"
    elif status_str == "cancelled":
        filters["docstatus"] = 2
    elif not employee:
        filters["docstatus"] = ["<", 2]
    if upper:
        filters["start_date"] = ["<=", upper]

    contract_meta = frappe.get_meta("Contract")
    optional_fields = [field for field in ("custom_asoud_external_number", "custom_asoud_physical_signature",
                                           "custom_asoud_external_signature_method")
                       if contract_meta.has_field(field)]
    contracts = frappe.get_all(
        "Contract",
        filters=filters,
        or_filters=[["end_date", ">=", lower], ["end_date", "is", "not set"]] if lower else None,
        fields=["name", "party_name", "party_full_name", "start_date", "end_date",
                "status", "is_signed", "signed_on", "docstatus", "creation", *optional_fields],
        order_by="creation desc",
    )

    # Link each contract with its snapshot in ASOUD Form Entry if available
    contract_names = [c.name for c in contracts]
    entries, entry_offices = {}, {}
    if contract_names:
        raw_entries = frappe.get_all(
            "ASOUD Form Entry",
            filters={"reference_doctype": "Contract", "reference_name": ["in", contract_names]},
            fields=["company", "reference_name", "values_json", "revision"],
        )
        for e in raw_entries:
            entry_offices.setdefault(e.reference_name, set()).add(e.company)
            if e.company != company:
                continue
            try:
                entries[e.reference_name] = json.loads(e.values_json)
            except Exception:
                entries[e.reference_name] = {}

    norm_query = normalize_search_term(search)
    codes = employee_codes(company, {c.party_name for c in contracts})

    rows = []
    for c in contracts:
        if entry_offices.get(c.name, {company}) != {company}:
            continue
        snap = entries.get(c.name, {})
        contract_number = c.get("custom_asoud_external_number") or snap.get("contract_number") or c.name

        employee_id = c.party_name or ""
        emp_code = codes.get(employee_id) or ""
        emp_name = c.party_full_name or ""

        if norm_query:
            searchable = f"{normalize_search_term(emp_name)} {normalize_search_term(emp_code)} {normalize_search_term(contract_number)}"
            if norm_query not in searchable:
                continue

        status_label = "پیش‌نویس"
        status_code = "draft"
        if c.docstatus == 1:
            status_label = "نهایی"
            status_code = "final"
        elif c.docstatus == 2:
            status_label = "لغوشده"
            status_code = "cancelled"
        elif c.status == "In Progress":
            status_label = "در جریان"
            status_code = "in_progress"
        elif c.status == "Rejected":
            status_label = "ردشده"
            status_code = "rejected"

        rows.append({
            "name": contract_number,
            "contract_id": c.name,
            "employee": employee_id,
            "employee_code": emp_code or MISSING_CODE,
            "employee_name": emp_name,
            "contract_type": snap.get("contract_type"),
            "start_date": str(c.start_date or ""),
            "end_date": str(c.end_date or ""),
            "jalali_start_date": _format_jalali(c.start_date),
            "jalali_end_date": _format_jalali(c.end_date),
            "status": status_label,
            "status_code": status_code,
            "docstatus": c.docstatus,
            "is_signed": cint(c.is_signed),
            "signed_on": str(c.signed_on or ""),
            "signature_method": contract_signature_method(c),
            "external_record": c.name not in entries,
            "renewed_from": snap.get("renewed_from"),
            "can_renew": c.docstatus == 1 and bool(c.is_signed and c.end_date and snap.get("status") == "final" and not snap.get("addendum")),
            "can_addendum": c.docstatus == 1 and bool(c.is_signed and snap.get("status") == "final" and not snap.get("addendum")),
            "addendum": ({"parent": snap["addendum"]["parent"]} if snap.get("addendum") else None),
            "template_version": snap.get("template_version", 1),
        })

    total = len(rows)
    start_idx = max(0, int(start))
    limit = max(1, int(page_length))
    paginated = rows[start_idx: start_idx + limit]

    return success(paginated, meta={"total": total, "start": start_idx, "page_length": limit})


def _renewal_parent(company, employee, name, start_date, *, lock=False):
    # Validate both the current Employee link and the original office recorded at issuance.
    parent = frappe.db.get_value("Contract", name,
        ["party_type", "party_name", "docstatus", "is_signed", "end_date"], as_dict=True, for_update=lock)
    if not parent or parent.party_type != "Employee" or parent.party_name != employee:
        frappe.throw(_("قرارداد مبنای تمدید برای این پرسنل معتبر نیست."), frappe.PermissionError)
    entries = frappe.get_all("ASOUD Form Entry",
        filters={"reference_doctype": "Contract", "reference_name": name}, fields=["company", "values_json"],
        limit_page_length=2)
    if len(entries) != 1 or entries[0].company != company:
        frappe.throw(_("دفتر قرارداد مبنا قابل تأیید نیست."), frappe.PermissionError)
    snapshot = json.loads(entries[0].values_json or "{}")
    if parent.docstatus != 1 or not parent.is_signed or not parent.end_date or snapshot.get("status") != "final" or snapshot.get("addendum"):
        frappe.throw(_("فقط قرارداد نهایی مدت‌دار قابل تمدید است."))
    if getdate(start_date) <= getdate(parent.end_date):
        frappe.throw(_("شروع تمدید باید پس از پایان دورهٔ قرارداد مبنا باشد."))
    return snapshot


def _addendum_base(company, employee, parent, effective, *, lock=False):
    doc = frappe.db.get_value("Contract", {"name": parent, "party_type": "Employee", "party_name": employee},
        ["party_type", "party_name", "docstatus", "is_signed", "start_date", "end_date"], as_dict=True, for_update=lock)
    entries = frappe.get_all("ASOUD Form Entry",
        filters={"reference_doctype": "Contract", "reference_name": parent},
        fields=["company", "form", "values_json"], limit_page_length=2)
    if (not doc or doc.party_type != "Employee" or doc.party_name != employee
            or len(entries) != 1 or entries[0].company != company):
        frappe.throw(_("قرارداد مبنای الحاقیه برای این پرسنل و دفتر معتبر نیست."), frappe.PermissionError)
    base = json.loads(entries[0].values_json or "{}")
    if doc.docstatus != 1 or not doc.is_signed or base.get("status") != "final" or base.get("addendum"):
        frappe.throw(_("الحاقیه فقط به قرارداد معتبر و نهایی متصل می‌شود."))
    if effective < getdate(doc.start_date) or (doc.end_date and effective > getdate(doc.end_date)):
        frappe.throw(_("تاریخ اثر الحاقیه باید در دورهٔ قرارداد مبنا باشد."))
    return {**base, "_template_form": entries[0].form}, doc.end_date


def _contract_addenda(company, employee, parent, *, lock=False):
    locking = " for update" if lock else ""
    rows = frappe.db.sql("""
        select c.name, c.docstatus, c.is_signed, e.creation, e.values_json
        from `tabASOUD Form Entry` e join tabContract c on c.name=e.reference_name
        where e.company=%s and e.reference_doctype='Contract' and c.party_type='Employee'
          and c.party_name=%s and c.docstatus<2
          and JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(e.values_json),e.values_json,'{}'), '$.addendum.parent'))=%s
    """ + locking, (company, employee, parent), as_dict=True)
    result = []
    for row in rows:
        data = json.loads(row.values_json or "{}")
        item = data.get("addendum") or {}
        if item.get("parent") != parent:
            continue
        final = row.docstatus == 1 and row.is_signed and data.get("status") == "final"
        result.append({**item, "id": row.name, "number": data.get("contract_number") if final else None,
                       "status": "final" if final else data.get("status", "draft") if data.get("status") != "final" else "draft",
                       "status_label": data.get("status_label") or "پیش‌نویس", "registered_on": str(row.creation)[:10]})
    return result


def _addendum_changes(base, siblings, effective, proposed, *, final=False, exclude=None):
    if final and any(row["id"] != exclude and row["status"] == "final"
                     and row["effective_date"] == effective and proposed.keys() & row["changes"].keys()
                     for row in siblings):
        frappe.throw(_("برای این شرط در همین تاریخ اثر، الحاقیهٔ تأییدشده وجود دارد."))
    previous = contract_terms_at(base, siblings, effective, before=True, exclude=exclude)
    return {key: {"old": previous.get(key), "new": value} for key, value in proposed.items()}


@frappe.whitelist()
def save_contract_draft(company: str, employee: str, start_date: str, end_date: str | None = None,
                        contract_type: str = "مدت‌معین", work_location: str | None = None,
                        subject: str | None = None, notes: str | None = None,
                        salary_values: Any = None, contract_id: str | None = None,
                        client_id: str | None = None, revision: int = 0,
                        workflow: str | None = None, renewed_from: str | None = None,
                        addendum: dict | str | None = None, template_version: int | None = None,
                        overlap_confirmation: str | None = None) -> dict:
    require_company(company)
    require_roles(HR_OPERATIONAL_ROLES, company=company)
    from asoud_erp.services.office_permission_scope import hr_subject_access

    if not hr_subject_access(company, employee, "Contract", "write" if contract_id else "create"):
        frappe.throw(_("مجوز ذخیرهٔ قرارداد پرسنلی در این دفتر وجود ندارد."), frappe.PermissionError)

    if len(str(notes or "")) > 10000:
        frappe.throw(_("طول یادداشت قرارداد بیش از حد مجاز است."))
    if len(str(work_location or "")) > 500:
        frappe.throw(_("طول محل کار بیش از حد مجاز است."))

    if not frappe.db.get_value("Employee", {"name": employee, "company": company}, "name", for_update=True):
        frappe.throw(_("پرسنل مورد نظر در این شرکت یافت نشد."), frappe.PermissionError)
    emp = _employee_for_contract(employee)
    if emp.company != company:
        frappe.throw(_("این پرسنل متعلق به شرکت دیگری است."), frappe.PermissionError)
    preceding_data = {}
    if contract_id:
        contract = frappe.get_doc("Contract", contract_id, for_update=True)
        if contract.party_type != "Employee" or contract.party_name != employee:
            frappe.throw(_("این قرارداد متعلق به این پرسنل نیست."), frappe.PermissionError)
        if contract.docstatus != 0:
            frappe.throw(_("قرارداد نهایی‌شده قابل ویرایش نیست."))
        preceding = frappe.db.get_value("ASOUD Form Entry", {"company": company,
            "reference_doctype": "Contract", "reference_name": contract_id}, "values_json", for_update=True)
        preceding_data = json.loads(preceding or "{}")
        if not preceding_data:
            frappe.throw(_("پیش‌نویس صدور قرارداد در این شرکت یافت نشد."), frappe.PermissionError)
        existing_parent = preceding_data.get("renewed_from")
        if renewed_from and renewed_from != existing_parent:
            frappe.throw(_("قرارداد مبنای پیش‌نویس قابل تغییر نیست."))
        renewed_from = existing_parent
    else:
        contract = frappe.new_doc("Contract")
        contract.party_type = "Employee"
        contract.party_name = employee

    renewal_key = None
    parent_number = None
    amendment = None
    if addendum is not None or preceding_data.get("addendum"):
        if renewed_from or end_date or workflow is not None:
            frappe.throw(_("مدت قرارداد، تمدید و تغییر گردش تأیید در الحاقیه مجاز نیست."))
        can_payroll = _has_payroll_permission(company)
        if not can_payroll and any(key.startswith("payroll.") for key in (preceding_data.get("addendum") or {}).get("changes", {})):
            frappe.throw(_("مجوز تغییر شروط مالی قرارداد را ندارید."), frappe.PermissionError)
        try:
            proposed = normalize_addendum(json.loads(addendum) if isinstance(addendum, str) else addendum,
                                         can_payroll)
            effective = date.fromisoformat(start_date)
        except PermissionError as error:
            frappe.throw(str(error), frappe.PermissionError)
        except (TypeError, ValueError) as error:
            frappe.throw(str(error))
        if contract_id and (preceding_data.get("addendum") or {}).get("parent") != proposed["parent"]:
            frappe.throw(_("قرارداد مبنای پیش‌نویس الحاقیه قابل تغییر نیست."))
        base, end_date = _addendum_base(company, employee, proposed["parent"], effective, lock=True)
        if contract_id:
            locked = frappe.db.get_value("ASOUD Form Entry", {"company": company,
                "reference_doctype": "Contract", "reference_name": contract_id}, "values_json", for_update=True)
            current = json.loads(locked or "{}")
            if (current.get("addendum", {}).get("parent") != proposed["parent"] or current.get("status") not in {"draft", "failed"}
                    or (revision and int(revision) != current.get("revision", 1))):
                frappe.throw(_("الحاقیه در وضعیت قابل ویرایش نیست یا هم‌زمان تغییر کرده است."))
        effective = str(effective)
        siblings = _contract_addenda(company, employee, proposed["parent"], lock=True)
        digest = hashlib.sha256(json.dumps([effective, proposed], sort_keys=True).encode()).hexdigest()
        if not contract_id:
            if not (client_id or "").strip():
                frappe.throw(_("شناسهٔ درخواست ثبت الحاقیه الزامی است."))
            renewal_key = hashlib.sha256(json.dumps(["contract-addendum", company, employee, client_id]).encode()).hexdigest()
            duplicate = frappe.db.get_value("ASOUD Form Entry", {"request_key": renewal_key},
                                             ["reference_name", "values_json"], as_dict=True, for_update=True)
            if duplicate:
                if json.loads(duplicate.values_json or "{}").get("addendum", {}).get("digest") != digest:
                    frappe.throw(_("این شناسهٔ درخواست قبلاً برای الحاقیهٔ دیگری ثبت شده است."))
                return get_contract(duplicate.reference_name)
            for other in siblings:
                if other.get("digest") == digest and other["status"] not in {"rejected", "failed", "cancelled"}:
                    return get_contract(other["id"])
        amendment = {"parent": proposed["parent"], "parent_number": base.get("contract_number"),
            "reason": proposed["reason"], "effective_date": effective, "digest": digest,
            "changes": _addendum_changes(base, siblings, effective, proposed["changes"], exclude=contract_id)}
        contract_type, work_location, notes = base.get("contract_type"), base.get("work_location"), ""
    if renewed_from:
        parent = _renewal_parent(company, employee, renewed_from, start_date, lock=True)
        if not end_date or getdate(end_date) < getdate(start_date):
            frappe.throw(_("دورهٔ تمدید باید تاریخ پایان معتبر داشته باشد."))
        parent_number = parent.get("contract_number")
        if not contract_id:
            if not (client_id or "").strip():
                frappe.throw(_("شناسهٔ درخواست ثبت تمدید الزامی است."))
            renewal_key = hashlib.sha256(json.dumps(["contract-renewal", company, employee, renewed_from, client_id]).encode()).hexdigest()
            duplicate = frappe.db.get_value("ASOUD Form Entry", {"request_key": renewal_key}, "reference_name", for_update=True)
            if duplicate:
                dates = frappe.db.get_value("Contract", duplicate, ["start_date", "end_date"])
                if tuple(dates or ()) != (getdate(start_date), getdate(end_date)):
                    frappe.throw(_("این درخواست تمدید قبلاً با دورهٔ دیگری ثبت شده است."))
                return get_contract(duplicate)
            # The parent row serializes competing submissions for the same period chain.
            siblings = frappe.db.sql("""
                select e.values_json from `tabASOUD Form Entry` e
                join tabContract c on c.name=e.reference_name
                where e.company=%s and e.reference_doctype='Contract' and c.party_type='Employee'
                  and c.party_name=%s and c.docstatus<2 and e.values_json like '%%renewed_from%%'
                for update
            """, (company, employee), pluck=True)
            for value in siblings:
                sibling = json.loads(value or "{}")
                if sibling.get("renewed_from") == renewed_from and sibling.get("status") != "rejected":
                    frappe.throw(_("برای این قرارداد قبلاً تمدید ثبت شده است."))
    comp = frappe.db.get_value(
        "Company", company,
        ["company_name", "tax_id", "phone_no", "email"],
        as_dict=True,
    )

    if client_id and not contract_id and not renewed_from and not amendment:
        existing_entry = frappe.db.get_value(
            "ASOUD Form Entry",
            {"fingerprint": client_id, "company": company, "reference_doctype": "Contract"},
            ["reference_name"],
            as_dict=True, for_update=True,
        )
        if existing_entry:
            existing = frappe.db.get_value("Contract", {"name": existing_entry.reference_name,
                "party_type": "Employee", "party_name": employee}, ["start_date", "end_date"],
                for_update=True)
            if not existing or tuple(existing) != (getdate(start_date), getdate(end_date) if end_date else None):
                frappe.throw(_("شناسهٔ این درخواست قبلاً برای قرارداد دیگری ثبت شده است."))
            return get_contract(existing_entry.reference_name)

    start = getdate(start_date) if start_date else None
    end = getdate(end_date) if end_date else None
    if not start or (end and end < start):
        frappe.throw(_("بازهٔ تاریخ قرارداد معتبر نیست."))

    # Stored amounts are resolved at the effective date; client amounts are never authoritative.
    if amendment:
        template_data = _published_template(company) or {
            "template_id": base["_template_form"], "version": base.get("template_version", 1),
            "published_revision": base.get("template_snapshot", {}).get("revision"),
            "workflow": base.get("template_snapshot", {}).get("workflow") or base.get("workflow"),
        }
        template_data.update(clauses=[], salary_rows=[])
    else:
        pinned = preceding_data.get("template_snapshot", {}).get("revision")
        template_data = _required_template(company, revision=pinned)
        if template_version and int(template_version) != template_data["version"]:
            frappe.throw(_("نسخهٔ منتشرشدهٔ قالب تغییر کرده است؛ قرارداد را دوباره بارگیری کنید."))

    same_period = contract_id and contract.start_date and (getdate(contract.start_date),
        getdate(contract.end_date) if contract.end_date else None) == (start, end)
    if not amendment and not same_period:
        warning = contract_overlap_confirmation(company, employee, start, end, contract_id, overlap_confirmation)
        if warning:
            return success(warning)

    clauses = template_data["clauses"]
    salary_rows = template_data["salary_rows"]

    salary_values, currency = ({}, None) if amendment else _contract_salary_source(
        company, employee, getdate(start_date),
    )
    salary_calc = calculate_salary_items(salary_rows, salary_values, currency=currency)

    context = {
        "personnel": build_personnel_context(emp, employee_code(company, employee)),
        "company": build_company_context(comp, company),
        "contract": {
            "contract_type": contract_type or "مدت‌معین",
            "start_date": _format_jalali(start_date),
            "end_date": _format_jalali(end_date),
            "work_location": work_location or company,
            "creation_date": _format_jalali(nowdate()),
        },
    }
    rendered_clauses, _findings = render_contract_articles_with_findings(clauses, context)
    if amendment:
        rendered_clauses = []  # Amounts are rendered from the classified delta, not persisted as text.

    contract.update({
        "party_full_name": emp.employee_name,
        "start_date": getdate(start_date),
        "end_date": getdate(end_date) if end_date else None,
        "is_signed": 0,
        "status": "Unsigned",
    })

    print_data = generate_contract_print_data(
        is_draft=True,
        contract_number="شماره پس از صدور",
        issue_date=_format_jalali(nowdate()),
        employee_name=emp.employee_name,
        rendered_clauses=addendum_clauses(amendment, False) if amendment else rendered_clauses,
        salary_table=salary_calc["items"],
        total_monthly_formatted=salary_calc["formatted_total_monthly"],
        company_name=company,
        renewal_parent_number=parent_number,
        addendum_info=amendment,
    )
    contract.contract_terms = print_data["html"]
    contract.flags.ignore_permissions = True
    contract.save()

    contract_wf = workflow or template_data.get("workflow", "")
    if contract_wf:
        from asoud_erp.services.employment_contract_workflow import validate_workflow
        validate_workflow(contract_wf, company)

    snapshot = {
        "contract_id": contract.name,
        "contract_number": "پیش‌نویس",
        "contract_type": contract_type or "مدت‌معین",
        "work_location": work_location or company,
        "notes": notes or "",
        "template_version": template_data.get("version", 1),
        "template_snapshot": {"workflow": contract_wf, "revision": template_data.get("published_revision")},
        "workflow": contract_wf,
        "rendered_clauses": rendered_clauses,
        "salary_table": salary_calc["items"],
        "total_monthly": salary_calc["total_monthly"],
        "formatted_total_monthly": salary_calc["formatted_total_monthly"],
        "salary_values": salary_values,
        "is_draft": True,
    }
    if renewed_from:
        snapshot.update(renewed_from=renewed_from, renewal_parent_number=parent_number)
    if amendment:
        snapshot["addendum"] = amendment

    template_name = template_data["template_id"]
    existing_entry_name = frappe.db.get_value(
        "ASOUD Form Entry",
        {"reference_doctype": "Contract", "reference_name": contract.name},
        "name",
    )
    current_rev = 1
    if existing_entry_name:
        prev_data = json.loads(frappe.db.get_value("ASOUD Form Entry", existing_entry_name, "values_json") or "{}")
        if prev_data.get("status") in {"final", "pending", "in_progress"}:
            frappe.throw(_("قرارداد نهایی‌شده قابل ویرایش نیست."))
        if revision and int(revision) != 0 and prev_data.get("revision", 1) != int(revision):
            frappe.throw(_("این قرارداد توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید."))
        current_rev = prev_data.get("revision", 1) + 1

    snapshot["revision"] = current_rev
    snapshot["status"] = "draft"

    if existing_entry_name:
        frappe.db.set_value("ASOUD Form Entry", existing_entry_name, "values_json", json.dumps(snapshot, ensure_ascii=False))
    else:
        entry = frappe.get_doc({
            "doctype": "ASOUD Form Entry",
            "form": template_name,
            "company": company,
            "subject": (f"الحاقیه قرارداد کار {emp.employee_name}" if amendment else subject
                        or (f"تمدید قرارداد کار {emp.employee_name}" if renewed_from else f"قرارداد کار {emp.employee_name}")),
            "values_json": json.dumps(snapshot, ensure_ascii=False),
            "reference_doctype": "Contract",
            "reference_name": contract.name,
            "fingerprint": client_id,
            "request_key": renewal_key,
        })
        entry.flags.form_service = True
        entry.flags.ignore_permissions = True
        entry.insert()

    return success({
        "contract_id": contract.name,
        "contract_number": "پیش‌نویس",
        "employee": employee,
        "employee_name": emp.employee_name,
        "start_date": str(contract.start_date),
        "end_date": str(contract.end_date or ""),
        "status": "پیش‌نویس",
        "is_draft": True,
        "revision": current_rev,
        "template_version": template_data["version"],
        "published_revision": template_data.get("published_revision"),
        "renewed_from": renewed_from,
        "addendum": ({**amendment, "changes": visible_contract_terms(amendment["changes"], _has_payroll_permission(company))}
                     if amendment else None),
    })


@frappe.whitelist()
def finalize_contract(contract_id: str, client_id: str | None = None,
                      revision: int | None = None, request_id: str | None = None) -> dict:
    if not frappe.db.exists("Contract", contract_id):
        frappe.throw(_("قرارداد مورد نظر یافت نشد."))

    contract = frappe.get_doc("Contract", contract_id)
    emp_company = frappe.db.get_value("Employee", contract.party_name, "company")
    require_company(emp_company)
    require_roles(HR_OPERATIONAL_ROLES, company=emp_company)
    from asoud_erp.services.office_permission_scope import hr_subject_access

    if not hr_subject_access(emp_company, contract.party_name, "Contract", "submit"):
        frappe.throw(_("مجوز ارسال یا نهایی‌کردن قرارداد در این دفتر وجود ندارد."), frappe.PermissionError)

    if not frappe.db.get_value("Employee", {"name": contract.party_name, "company": emp_company}, "name", for_update=True):
        frappe.throw(_("پرسنل مورد نظر در این شرکت یافت نشد."), frappe.PermissionError)
    entry = frappe.db.get_value("ASOUD Form Entry",
        {"reference_doctype": "Contract", "reference_name": contract_id},
        ["company", "values_json"], as_dict=True)
    if not entry or entry.company != emp_company or contract.party_type != "Employee":
        frappe.throw(_("این سند از مسیر صدور قرارداد این دفتر ایجاد نشده است."), frappe.PermissionError)
    snapshot = json.loads(entry.values_json or "{}")
    if (contract.docstatus == 0 and not snapshot.get("addendum")
            and snapshot.get("status") not in {"final", "pending", "in_progress", "rejected"}):
        pinned = (snapshot.get("template_snapshot") or {}).get("revision")
        if not pinned or not _published_template(emp_company, revision=pinned):
            frappe.throw(_("پیش‌نویس قرارداد را پس از انتشار قالب معتبر دوباره در فرم صدور ذخیره کنید."),
                         title="PUBLISHED_CONTRACT_TEMPLATE_REQUIRED")

    from asoud_erp.services.employment_contract_workflow import submit

    res = submit(contract_id, revision=revision, request_id=request_id or client_id)
    return success(res)


@frappe.whitelist()
def send_contract_for_review(contract_id: str, revision: int | None = None, request_id: str | None = None) -> dict:
    return finalize_contract(contract_id=contract_id, revision=revision, request_id=request_id)


@frappe.whitelist()
def get_contract(contract_id: str) -> dict:
    if not frappe.db.exists("Contract", contract_id):
        frappe.throw(_("قرارداد مورد نظر یافت نشد."))

    contract = frappe.get_doc("Contract", contract_id)
    if contract.party_type != "Employee":
        frappe.throw(_("قرارداد پرسنلی معتبر نیست."), frappe.PermissionError)
    emp_company = frappe.db.get_value("Employee", contract.party_name, "company")
    require_company(emp_company)
    require_roles(HR_OPERATIONAL_ROLES, company=emp_company)
    _require_contract_read(emp_company, contract.party_name)

    entry = frappe.db.get_value(
        "ASOUD Form Entry",
        {"reference_doctype": "Contract", "reference_name": contract.name},
        ["company", "values_json"], as_dict=True,
    )
    snapshot = {}
    if entry:
        if entry.company != emp_company:
            frappe.throw(_("دفتر قرارداد و دفتر پرسنل یکسان نیستند."), frappe.PermissionError)
        try:
            snapshot = json.loads(entry.values_json or "{}")
        except Exception:
            snapshot = {}

    can_payroll = _has_payroll_permission(emp_company)
    if not can_payroll:
        snapshot = mask_contract_salary(snapshot)
    amendment = snapshot.get("addendum")
    can_addendum = bool(entry and contract.docstatus == 1 and contract.is_signed and snapshot.get("status") == "final" and not amendment)
    related = _contract_addenda(emp_company, contract.party_name, contract.name) if can_addendum else []
    effective_at = min(getdate(), getdate(contract.end_date)) if contract.end_date else getdate()
    values = visible_contract_terms(contract_terms_at(snapshot, related, str(effective_at)), can_payroll) if can_addendum else {}
    related_view = [{key: row.get(key) for key in ("id", "number", "registered_on", "effective_date", "status_label")}
                    for row in sorted(related, key=lambda row: (row["effective_date"], row["id"]))]
    clauses = addendum_clauses(amendment, can_payroll) if amendment else snapshot.get("rendered_clauses", [])
    external_terms = None
    if not entry:
        from frappe.utils import strip_html

        external_text = strip_html(contract.contract_terms or "")
        masked = personnel_bank.hide_contract_iban(emp_company, contract.party_name, external_text)
        if masked:
            clauses = [{"title": "شرح قرارداد ثبت‌شده", "body": masked}]
        if contract.docstatus == 0 and masked == external_text and frappe.has_permission("Contract", "write", doc=contract):
            external_terms = external_text

    is_draft = contract.docstatus == 0
    from asoud_erp.services.hr_document_print import final_letterhead

    head, missing = final_letterhead(snapshot, "letterhead_snapshot", "letterhead_html") if not is_draft else (_letterhead(emp_company), False)
    contract_number = contract.get("custom_asoud_external_number") or (
        snapshot.get("contract_number") if not is_draft else "پیش‌نویس")

    print_payload = generate_contract_print_data(
        is_draft=is_draft,
        contract_number=contract_number,
        issue_date=snapshot.get("issue_date", _format_jalali(contract.creation)),
        employee_name=snapshot.get("employee_name", contract.party_full_name),
        rendered_clauses=clauses,
        salary_table=snapshot.get("salary_table", []),
        total_monthly_formatted=snapshot.get("formatted_total_monthly", ""),
        letterhead_html=head,
        company_name=emp_company,
        renewal_parent_number=snapshot.get("renewal_parent_number"),
        addendum_info=amendment,
    )

    print_payload["letterhead_missing"] = missing
    return success(personnel_bank.hide_contract_iban(emp_company, contract.party_name, {
        "letterhead_missing": missing,
        "contract_id": contract.name,
        "contract_number": contract_number,
        "employee": contract.party_name,
        "employee_code": employee_code(emp_company, contract.party_name) or MISSING_CODE,
        "renewed_from": snapshot.get("renewed_from"),
        "renewal_parent_number": snapshot.get("renewal_parent_number"),
        "contract_type": snapshot.get("contract_type"),
        "work_location": snapshot.get("work_location"),
        "notes": snapshot.get("notes"),
        "can_addendum": can_addendum,
        "addendum_fields": [{"key": key, **field, "value": values.get(key)}
                             for key, field in visible_contract_terms(ADDENDUM_FIELDS, can_payroll).items()] if can_addendum else [],
        "related_addenda": related_view,
        "effective_terms_on": str(effective_at) if can_addendum else None,
        "addendum": ({key: value for key, value in amendment.items() if key != "digest"}
                     | {"changes": visible_contract_terms(amendment["changes"], can_payroll)} if amendment else None),
        "employee_name": contract.party_full_name,
        "company": emp_company,
        "start_date": str(contract.start_date or ""),
        "end_date": str(contract.end_date or ""),
        "jalali_start_date": _format_jalali(contract.start_date),
        "jalali_end_date": _format_jalali(contract.end_date),
        "status": "نهایی" if contract.docstatus == 1 else (snapshot.get("status_label") or ("در جریان" if contract.status == "In Progress" else ("ردشده" if contract.status == "Rejected" else "پیش‌نویس"))),
        "docstatus": contract.docstatus,
        "is_signed": cint(contract.is_signed),
        "signed_on": str(contract.signed_on or ""),
        "signature_method": contract_signature_method(contract),
        "external_record": not bool(entry),
        "external_terms": external_terms,
        "external_revision": str(contract.modified) if external_terms is not None else None,
        "revision": snapshot.get("revision", 1),
        "template_version": snapshot.get("template_version", 1),
        "published_revision": (snapshot.get("template_snapshot") or {}).get("revision"),
        "rendered_clauses": clauses,
        "salary_table": snapshot.get("salary_table", []),
        "total_monthly": snapshot.get("total_monthly", 0),
        "formatted_total_monthly": snapshot.get("formatted_total_monthly", ""),
        "print_payload": print_payload,
    }))


@frappe.whitelist()
def get_contract_print(contract_id: str) -> dict:
    detail = get_contract(contract_id)
    data = detail["data"]
    return success({**data["print_payload"], "related_addenda": data["related_addenda"],
                    "addendum_fields": data["addendum_fields"], "effective_terms_on": data["effective_terms_on"]})


def _require_contract_read(company, employee=None):
    from asoud_erp.api.v1.personnel import can_read_personnel_contract

    employee_user = frappe.db.get_value("Employee", employee, "user_id") if employee else None
    if not can_read_personnel_contract(company, employee_user):
        frappe.throw(_("مجوز مشاهدهٔ قرارداد پرسنلی در این دفتر وجود ندارد."), frappe.PermissionError)
