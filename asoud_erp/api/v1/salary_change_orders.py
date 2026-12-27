"""Read, template, issuance, and payroll-application APIs for Salary Change Orders."""

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import erp_documents
from asoud_erp.services.jalali import gregorian_to_jalali
from asoud_erp.services.person_identity import MISSING_CODE, employee_code, employee_codes
from asoud_erp.services.request_access import require_company
from asoud_erp.services.salary_change_orders import (
    MISSING_MESSAGE,
    calculate_comparison_table,
    default_template,
    format_salary_change_order_print,
    normalize_search,
    validate_template,
)
from asoud_erp.services.transaction_lines import paging

HR_ROLES = ("System Manager", "HR Manager")
PAYROLL_ROLES = ("System Manager", "Payroll Manager", "Accounts Manager")
VIEW_ROLES = ("System Manager", "HR Manager", "Payroll Manager", "Accounts Manager")
REASONS_MAP = {
    "annual": "افزایش سالانه",
    "promotion": "ارتقای شغلی",
    "adjustment": "اصلاح یا تعدیل حقوق",
    "benefits": "تغییر مزایا",
    "other": "سایر",
}


def _permissions(company, order=None):
    hr = erp_documents.has_roles(HR_ROLES, company)
    return {'view': erp_documents.has_roles(VIEW_ROLES, company),
            'issue': hr, 'edit': hr, 'design': hr,
            'approve': hr and not (order or {}).get('workflow_instance'),
            'reject': hr, 'apply_financial': erp_documents.has_roles(PAYROLL_ROLES, company)}


def _template_form_name(company: str) -> str | None:
    return frappe.db.get_value(
        "ASOUD Form",
        {"company": company, "module_key": "salary_change_order"},
        "name",
    )


def _format_jalali(d: Any) -> str:
    if not d:
        return ""
    try:
        dt = getdate(d)
        y, m, day = gregorian_to_jalali(dt)
        return f"{y:04d}/{m:02d}/{day:02d}"
    except Exception:
        return str(d)


def _letterhead(company: str) -> str | None:
    import base64

    name = frappe.db.get_value("Company", company, "default_letter_head")
    head = (
        frappe.db.get_value(
            "Letter Head",
            name,
            ["disabled", "source", "content", "image"],
            as_dict=True,
        )
        if name
        else None
    )
    if not head or head.disabled:
        return None
    if head.source == "Image" and head.image:
        file_name = frappe.db.get_value("File", {"file_url": head.image}, "name")
        if file_name:
            data = frappe.get_doc("File", file_name).get_content()
            data = data.encode() if isinstance(data, str) else data
            return (
                '<img style="max-height:80px" src="data:image/png;base64,'
                + base64.b64encode(data).decode()
                + '">'
            )
    return head.content or None


@frappe.whitelist()
def get_salary_change_order_template(company: str, draft: int = 0) -> dict:
    erp_documents.require_roles(HR_ROLES, company)
    require_company(company)
    name = _template_form_name(company)
    if not name or not frappe.db.exists("ASOUD Form", name):
        return success({"template": None, "permissions": _permissions(company)})
    doc = frappe.get_doc("ASOUD Form", name)
    if cint(draft):
        schema = json.loads(doc.draft_json) if doc.draft_json else None
        if schema is not None:
            schema["revision"] = doc.draft_version
        return success({"template": schema, "permissions": _permissions(company)})
    if not doc.active_revision:
        return success({"template": None, "permissions": _permissions(company)})
    rev = frappe.get_doc("ASOUD Form Revision", doc.active_revision)
    if rev.form != doc.name:
        frappe.throw(_("نسخهٔ منتشرشده متعلق به این قالب نیست."))
    schema = json.loads(rev.schema_json)
    schema["revision"] = rev.version
    return success({"template": schema, "permissions": _permissions(company)})


@frappe.whitelist()
def save_salary_change_order_template(
    company: str, revision: int = 0, template: Any = None
) -> dict:
    erp_documents.require_roles(HR_ROLES, company)
    require_company(company)
    if isinstance(template, str):
        try:
            template = json.loads(template)
        except Exception:
            frappe.throw(_("فرمت اطلاعات قالب حکم افزایش حقوق نامعتبر است."))
    template = template or default_template()
    try:
        validated = validate_template(template)
    except ValueError as err:
        frappe.throw(str(err))
    from asoud_erp.services.salary_change_order_workflow import validate_workflow

    validate_workflow(validated.get("workflow"), company)
    name = _template_form_name(company)
    encoded = json.dumps(validated, ensure_ascii=False)

    if name and frappe.db.exists("ASOUD Form", name):
        doc = frappe.get_doc("ASOUD Form", name)
        if int(revision) != 0 and int(revision) != doc.draft_version:
            frappe.throw(
                _("این قالب توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
            )
        doc.draft_json = encoded
        doc.draft_version = (doc.draft_version or 1) + 1
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.save()
    else:
        doc = frappe.get_doc({
            "doctype": "ASOUD Form",
            "title": "قالب حکم افزایش یا تغییر حقوق و مزایا",
            "company": company,
            "kind": "Document",
            "module_key": "salary_change_order",
            "draft_json": encoded,
            "draft_version": 1,
        })
        doc.flags.form_service = True
        doc.flags.ignore_permissions = True
        doc.insert()
    return success({"revision": doc.draft_version, "template": validated})


@frappe.whitelist()
def publish_salary_change_order_template(company: str, revision: int = 0) -> dict:
    erp_documents.require_roles(HR_ROLES, company)
    require_company(company)
    name = _template_form_name(company)
    if not name or not frappe.db.exists("ASOUD Form", name):
        frappe.throw(_("ابتدا قالب حکم را در فرم‌ساز مرکزی طراحی و ذخیره کنید."))
    doc = frappe.get_doc("ASOUD Form", name)
    if int(revision) != 0 and int(revision) != doc.draft_version:
        frappe.throw(
            _("این قالب توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if not doc.draft_json:
        frappe.throw(_("پیش‌نویس قالب حکم ثبت نشده است."))
    schema_json = doc.draft_json
    version = int(frappe.db.count("ASOUD Form Revision", {"form": doc.name})) + 1
    rev = frappe.get_doc({
        "doctype": "ASOUD Form Revision",
        "form": doc.name,
        "version": version,
        "schema_json": schema_json,
        "published_by": frappe.session.user,
        "published_on": now_datetime(),
    })
    rev.flags.form_service = True
    rev.flags.ignore_permissions = True
    rev.insert()
    doc.active_revision = rev.name
    doc.flags.form_service = True
    doc.flags.ignore_permissions = True
    doc.save()
    published = json.loads(rev.schema_json)
    published["revision"] = rev.version
    return success({"revision": rev.version, "template": published})


@frappe.whitelist()
def list_salary_change_order_people(
    company: str,
    search: str = "",
    limit_start: int = 0,
    limit_page_length: int = 20,
) -> dict:
    erp_documents.require_roles(HR_ROLES, company)
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=100)
    rows = frappe.get_all(
        "Employee",
        filters={"company": company, "status": "Active"},
        fields=["name", "employee_name", "employee_number", "department", "designation"],
        order_by="employee_name asc",
    )
    codes = employee_codes(company, [row.name for row in rows])
    needle = normalize_search(search)
    if needle:
        rows = [
            row
            for row in rows
            if needle
            in normalize_search(f"{row.employee_name or ''} {codes.get(row.name, '')}")
        ]
    page = rows[start : start + length]
    return success(
        [
            {
                "name": row.name,
                "display_name": row.employee_name or "پرسنل منتسب",
                "employee_number": codes.get(row.name) or MISSING_CODE,
                "department": row.department or "",
                "designation": row.designation or "",
            }
            for row in page
        ],
        meta={
            "limit_start": start,
            "limit_page_length": length,
            "count": len(page),
            "total": len(rows),
        },
    )


@frappe.whitelist()
def get_salary_change_order_payroll(
    company: str, employee: str, effective_date: str
) -> dict:
    erp_documents.require_roles(PAYROLL_ROLES, company)
    require_company(company)
    if not frappe.db.exists("Employee", {"name": employee, "company": company}):
        frappe.throw(
            _("پرسنل انتخاب‌شده در این شرکت یافت نشد."), frappe.DoesNotExistError
        )
    effective = getdate(effective_date)
    assignment = frappe.get_all(
        "Salary Structure Assignment",
        filters={
            "employee": employee,
            "company": company,
            "docstatus": 1,
            "from_date": ["<=", effective],
        },
        fields=["name", "base", "variable", "currency"],
        order_by="from_date desc, creation desc",
        limit_page_length=1,
    )
    default_curr = frappe.db.get_value("Company", company, "default_currency") or "IRR"
    if not assignment:
        # Return explicit missing state, never silent 0
        missing_rows = [
            {
                "id": "base_salary",
                "title": "حقوق پایه",
                "period": "monthly",
                "old_ref": "payroll.base_salary",
                "new_ref": "document.new.base_salary",
                "previous_amount": None,
                "state": "missing",
                "message": MISSING_MESSAGE,
            },
            {
                "id": "housing",
                "title": "حق مسکن",
                "period": "monthly",
                "old_ref": "payroll.housing",
                "new_ref": "document.new.housing",
                "previous_amount": None,
                "state": "missing",
                "message": MISSING_MESSAGE,
            },
            {
                "id": "food",
                "title": "بن خواربار",
                "period": "monthly",
                "old_ref": "payroll.food",
                "new_ref": "document.new.food",
                "previous_amount": None,
                "state": "missing",
                "message": MISSING_MESSAGE,
            },
        ]
        return success({
            "currency": default_curr,
            "rows": missing_rows,
            "message": MISSING_MESSAGE,
        })

    row = assignment[0]
    base_amount = int(row.base) if row.base is not None else None
    var_amount = int(row.variable) if row.variable is not None else None

    rows = [
        {
            "id": "base_salary",
            "title": "حقوق پایه",
            "period": "monthly",
            "old_ref": "payroll.base_salary",
            "new_ref": "document.new.base_salary",
            "previous_amount": base_amount,
            "state": "available" if base_amount is not None else "missing",
        },
        {
            "id": "housing",
            "title": "حق مسکن",
            "period": "monthly",
            "old_ref": "payroll.housing",
            "new_ref": "document.new.housing",
            "previous_amount": None,
            "state": "missing",
            "message": MISSING_MESSAGE,
        },
        {
            "id": "food",
            "title": "بن خواربار",
            "period": "monthly",
            "old_ref": "payroll.food",
            "new_ref": "document.new.food",
            "previous_amount": None,
            "state": "missing",
            "message": MISSING_MESSAGE,
        },
    ]
    if var_amount is not None:
        rows.append({
            "id": "variable_pay",
            "title": "مزایای متغیر",
            "period": "monthly",
            "old_ref": "payroll.variable",
            "new_ref": "document.new.variable",
            "previous_amount": var_amount,
            "state": "available",
        })

    return success({
        "currency": row.currency or default_curr,
        "rows": rows,
    })


@frappe.whitelist()
def list_salary_change_orders(
    company: str,
    search: str = "",
    status: str = "",
    application_status: str = "",
    limit_start: int = 0,
    limit_page_length: int = 20,
    employee: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict:
    erp_documents.require_roles(VIEW_ROLES, company)
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=100)
    if employee:
        _require_order_employee(company, employee)
    from asoud_erp.services.personnel_contract import dossier_date_range

    start_date, end_date = dossier_date_range(from_date, to_date)

    filters = {"company": company, "reference_doctype": "ASOUD Salary Change Order"}
    if employee:
        filters["values_json"] = ["like", f"%{employee}%"]
    entries = frappe.get_all(
        "ASOUD Form Entry",
        filters=filters,
        fields=["name", "values_json", "modified", "subject"],
        order_by="modified desc, name asc",
    )

    items = []
    needle = normalize_search(search)
    for entry in entries:
        try:
            data = json.loads(entry.values_json or "{}")
        except Exception:
            continue
        if not isinstance(data, dict) or (employee and data.get("employee") != employee):
            continue
        effective = str(data.get("effective_date") or "")
        if ((start_date or end_date) and not effective
                or start_date and effective < start_date or end_date and effective > end_date):
            continue

        order_status = data.get("status") or "draft"
        if status and status != "all" and order_status != status:
            continue

        order_app_status = data.get("application_status") or "not_applied"
        if application_status and application_status != "all" and order_app_status != application_status:
            continue

        emp_name = data.get("employee_name") or ""
        emp_num = data.get("employee_number") or ""
        order_num = data.get("number") or ""
        name = entry.name

        if needle:
            haystack = normalize_search(f"{emp_name} {emp_num} {order_num} {entry.subject or ''} "
                                        f"{data.get('description') or ''} {name}")
            if needle not in haystack:
                continue

        status_labels = {
            "draft": "پیش‌نویس",
            "pending": "در جریان",
            "final": "نهایی",
            "rejected": "رد شده",
        }
        app_status_labels = {
            "not_applied": "اعمال‌نشده",
            "applied": "اعمال‌شده",
            "failed": "ناموفق",
        }

        items.append({
            "name": name,
            "number": order_num,
            "employee": data.get("employee") or "",
            "employee_name": emp_name,
            "status": order_status,
            "status_label": status_labels.get(order_status, order_status),
            "application_status": order_app_status,
            "application_status_label": app_status_labels.get(order_app_status, order_app_status),
            "effective_date": data.get("effective_date") or "",
            "issue_date": data.get("issue_date") or "",
            "drafted_on": data.get("drafted_on") or "",
            "reason": data.get("reason") or "annual",
            "reason_label": REASONS_MAP.get(data.get("reason"), data.get("reason")),
            "revision": data.get("revision", 1),
        })

    page = items[start : start + length]
    return success(
        {"items": page, "permissions": _permissions(company)},
        meta={
            "limit_start": start,
            "limit_page_length": length,
            "count": len(page),
            "total": len(items),
        },
    )


@frappe.whitelist()
def get_salary_change_order(name: str, employee: str | None = None) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    if entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("نوع سند برای این عملیات معتبر نیست."))
    erp_documents.require_roles(VIEW_ROLES, entry.company)
    data = json.loads(entry.values_json or "{}")
    if employee:
        _require_order_employee(entry.company, employee)
        if data.get("employee") != employee:
            frappe.throw(_("این حکم به پرسنل انتخاب‌شده تعلق ندارد."), frappe.PermissionError)
    try:
        erp_documents.require_roles(PAYROLL_ROLES, entry.company)
    except frappe.PermissionError:
        data["comparison_table"] = {}
        data["values"] = {}
        if data.get("template_snapshot"):
            data["template_snapshot"]["comparison_rows"] = []
    data["name"] = entry.name
    data["company"] = entry.company
    data["permissions"] = _permissions(entry.company, data)
    return success(data)


def _require_order_employee(company, employee):
    from asoud_erp.services.office_permission_scope import hr_subject_access

    if (not frappe.db.exists("Employee", {"company": company, "name": employee})
            or not hr_subject_access(company, employee, "Employee")):
        frappe.throw(_("پرسنل انتخاب‌شده در این شرکت در دسترس نیست."), frappe.PermissionError)


@frappe.whitelist()
def save_salary_change_order(
    company: str,
    request_id: str,
    revision: int = 0,
    order: str | None = None,
    employee: str = "",
    effective_date: str = "",
    reason: str = "annual",
    description: str = "",
    issue_date: str | None = None,
    drafted_on: str | None = None,
    values: Any = None,
    comparison_rows: Any = None,
    scope_employee: str | None = None,
    amends: str | None = None,
) -> dict:
    erp_documents.require_roles(HR_ROLES, company)
    require_company(company)
    if scope_employee:
        _require_order_employee(company, scope_employee)
        if employee != scope_employee:
            frappe.throw(_("پرسنل انتخاب‌شده در مسیر پرونده قابل تغییر نیست."), frappe.PermissionError)
    if not frappe.db.get_value("Employee", {"company": company, "name": employee}, "name", for_update=True):
        frappe.throw(_("پرسنل انتخاب‌شده در این شرکت در دسترس نیست."), frappe.PermissionError)

    # Idempotency check with request_id
    if request_id and not order:
        existing = frappe.db.get_value(
            "ASOUD Form Entry",
            {
                "fingerprint": request_id,
                "company": company,
                "reference_doctype": "ASOUD Salary Change Order",
            },
            "name", for_update=True,
        )
        if existing:
            return get_salary_change_order(existing, employee=employee)

    emp = frappe.db.get_value(
        "Employee",
        {"name": employee, "company": company},
        ["name", "employee_name", "employee_number", "department", "designation"],
        as_dict=True,
    )
    if not emp:
        frappe.throw(
            _("پرسنل انتخاب‌شده در این شرکت یافت نشد."), frappe.DoesNotExistError
        )

    entry = frappe.get_doc("ASOUD Form Entry", order, for_update=True) if order else None
    prev_data = {}
    if entry:
        if entry.company != company or entry.reference_doctype != "ASOUD Salary Change Order":
            frappe.throw(_("این حکم متعلق به شرکت انتخاب‌شده نیست."), frappe.PermissionError)
        prev_data = json.loads(entry.values_json or "{}")
        if prev_data.get("employee") != employee:
            frappe.throw(_("پرسنل حکم موجود قابل تغییر نیست."), frappe.PermissionError)
        if not revision or int(revision) <= 0 or prev_data.get("revision") != int(revision):
            frappe.throw(_("این حکم تغییر کرده است. اطلاعات را تازه‌سازی کنید."))
        if prev_data.get("status") != "draft":
            frappe.throw(_("فقط پیش‌نویس حکم قابل ویرایش است."))
        if amends and amends != prev_data.get("amends"):
            frappe.throw(_("مرجع اصلاحیهٔ ثبت‌شده قابل تغییر نیست."))
        amends = prev_data.get("amends")
    amendment_base = {}
    if amends:
        source = frappe.db.get_value("ASOUD Form Entry",
            {"name": amends, "company": company, "reference_doctype": "ASOUD Salary Change Order"},
            "values_json", for_update=True)
        amendment_base = json.loads(source or "{}")
        if amendment_base.get("employee") != employee or amendment_base.get("status") != "final":
            frappe.throw(_("مرجع اصلاحیه باید حکم نهایی همین پرسنل باشد."), frappe.PermissionError)

    t_name = _template_form_name(company)
    retained = (prev_data or amendment_base).get("template_snapshot")
    if isinstance(retained, dict) and retained:
        template_snapshot = retained
    elif t_name and frappe.db.exists("ASOUD Form", t_name):
        form_doc = frappe.get_doc("ASOUD Form", t_name)
        if form_doc.active_revision:
            rev_doc = frappe.get_doc("ASOUD Form Revision", form_doc.active_revision)
            if rev_doc.form != form_doc.name:
                frappe.throw(_("نسخهٔ منتشرشده متعلق به این قالب نیست."))
            template_snapshot = json.loads(rev_doc.schema_json)
            template_snapshot["revision"] = rev_doc.version
        else:
            frappe.throw(_("برای صدور حکم جدید، قالب حکم را در فرم‌ساز مرکزی منتشر کنید."))
    else:
        frappe.throw(_("برای صدور حکم جدید، قالب حکم را در فرم‌ساز مرکزی منتشر کنید."))

    if isinstance(values, str):
        try:
            values = json.loads(values)
        except Exception:
            frappe.throw(_("فرمت اطلاعات مقادیر حکم نامعتبر است."))
    values = values or {}
    if isinstance(comparison_rows, str):
        try:
            comparison_rows = json.loads(comparison_rows)
        except Exception:
            frappe.throw(_("فرمت اطلاعات ردیف‌های مقایسه نامعتبر است."))
    if len(str(description or "")) > 10000:
        frappe.throw(_("طول شرح حکم بیش از حد مجاز است."))

    effective = getdate(effective_date) if effective_date else getdate(nowdate())
    assignment = frappe.get_all(
        "Salary Structure Assignment",
        filters={
            "employee": employee,
            "company": company,
            "docstatus": 1,
            "from_date": ["<=", effective],
        },
        fields=["name", "base", "variable", "currency", "salary_structure"],
        order_by="from_date desc, creation desc",
        limit_page_length=1,
    )
    payroll_prev_map = {}
    if assignment:
        row = assignment[0]
        if row.base is not None:
            payroll_prev_map["base_salary"] = int(row.base)
            payroll_prev_map["payroll.base_salary"] = int(row.base)
        if row.variable is not None:
            payroll_prev_map["variable"] = int(row.variable)
            payroll_prev_map["variable_pay"] = int(row.variable)
            payroll_prev_map["payroll.variable"] = int(row.variable)
        try:
            from asoud_erp.services.hiring_order_payroll import component_amounts
            comp_amounts = component_amounts(company, employee, row, effective)
            for c_name, c_amt in comp_amounts.items():
                payroll_prev_map[c_name] = int(c_amt)
                payroll_prev_map[f"component.{c_name}"] = int(c_amt)
                payroll_prev_map[f"payroll.{c_name}"] = int(c_amt)
        except Exception:
            pass

    client_proposed = {}
    if comparison_rows:
        if isinstance(comparison_rows, str):
            comparison_rows = json.loads(comparison_rows)
        for cr in comparison_rows:
            if isinstance(cr, dict):
                rid = cr.get("id") or cr.get("new_ref") or cr.get("old_ref") or ""
                val = cr.get("new_amount") if "new_amount" in cr else cr.get("new")
                if rid and val is not None:
                    client_proposed[rid] = val

    canonical_rows = template_snapshot.get("comparison_rows") or []
    if not canonical_rows and comparison_rows:
        canonical_rows = comparison_rows

    resolved_rows = []
    for r in canonical_rows:
        rid = r.get("id") or ""
        old_ref = r.get("old_ref") or ""
        new_ref = r.get("new_ref") or ""

        server_prev = payroll_prev_map.get(rid)
        if server_prev is None and old_ref:
            server_prev = payroll_prev_map.get(old_ref)
        if server_prev is None and ("base" in old_ref or rid == "base_salary"):
            server_prev = payroll_prev_map.get("base_salary")
        if server_prev is None and ("variable" in old_ref or rid in ("variable", "variable_pay")):
            server_prev = payroll_prev_map.get("variable")

        proposed = client_proposed.get(rid)
        if proposed is None and new_ref:
            proposed = client_proposed.get(new_ref)
        if proposed is None and old_ref:
            proposed = client_proposed.get(old_ref)
        if proposed is None and "new_amount" in r:
            proposed = r.get("new_amount")
        elif proposed is None and "new" in r:
            proposed = r.get("new")

        resolved_rows.append({
            "id": rid,
            "title": r.get("title") or rid,
            "period": r.get("period", "monthly"),
            "old_ref": old_ref,
            "new_ref": new_ref,
            "previous_amount": server_prev,
            "new_amount": proposed,
        })

    comparison_table = calculate_comparison_table(resolved_rows)

    today_jalali = _format_jalali(nowdate())

    if order:
        current_rev = prev_data.get("revision", 1) + 1
        status = prev_data.get("status", "draft")
        app_status = prev_data.get("application_status", "not_applied")
        number = prev_data.get("number", "")
    else:
        current_rev = 1
        status = "draft"
        app_status = "not_applied"
        number = ""

    status_labels = {
        "draft": "پیش‌نویس",
        "pending": "در جریان",
        "final": "نهایی",
        "rejected": "رد شده",
    }
    app_status_labels = {
        "not_applied": "اعمال‌نشده",
        "applied": "اعمال‌شده",
        "failed": "ناموفق",
    }

    order_data = {
        **({"amends": amends} if amends else {}),
        "company": company,
        "company_name": frappe.db.get_value("Company", company, "company_name")
        or company,
        "employee": emp.name,
        "employee_name": emp.employee_name or "پرسنل منتسب",
        "employee_number": employee_code(company, emp.name) or MISSING_CODE,
        "status": status,
        "status_label": status_labels.get(status, status),
        "application_status": app_status,
        "application_status_label": app_status_labels.get(app_status, app_status),
        "number": number,
        "effective_date": effective_date,
        "issue_date": issue_date or "",
        "drafted_on": drafted_on or today_jalali,
        "reason": reason,
        "reason_label": REASONS_MAP.get(reason, reason),
        "description": description,
        "department": values.get("unit") or emp.department or "",
        "designation": values.get("position") or emp.designation or "",
        "values": values,
        "template_snapshot": template_snapshot,
        "comparison_table": comparison_table,
        "revision": current_rev,
    }

    encoded = json.dumps(order_data, ensure_ascii=False)
    if order:
        frappe.db.set_value("ASOUD Form Entry", order, "values_json", encoded)
        entry_name = order
    else:
        form_name = t_name or ""
        active_rev = ""
        if t_name and frappe.db.exists("ASOUD Form", t_name):
            f_doc = frappe.get_doc("ASOUD Form", t_name)
            form_name = f_doc.name
            active_rev = f_doc.active_revision or ""

        entry = frappe.get_doc({
            "doctype": "ASOUD Form Entry",
            "form": form_name,
            "revision": active_rev,
            "company": company,
            "subject": f"حکم افزایش/تغییر حقوق — {emp.employee_name or emp.name}",
            "reference_doctype": "ASOUD Salary Change Order",
            "request_key": request_id,
            "fingerprint": request_id,
            "values_json": encoded,
        })
        entry.flags.form_service = True
        entry.flags.ignore_permissions = True
        entry.insert()
        entry_name = entry.name
        order_data["name"] = entry_name
        frappe.db.set_value(
            "ASOUD Form Entry",
            entry_name,
            "values_json",
            json.dumps(order_data, ensure_ascii=False),
        )

    return get_salary_change_order(entry_name)


@frappe.whitelist()
def send_salary_change_order_for_review(
    name: str, revision: int, request_id: str
) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    erp_documents.require_roles(HR_ROLES, entry.company)

    from asoud_erp.services.salary_change_order_workflow import submit

    submit(entry.name, revision, request_id)
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def approve_salary_change_order(name: str, revision: int, request_id: str) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    erp_documents.require_roles(HR_ROLES, entry.company)
    data = json.loads(entry.values_json or "{}")

    if not revision or int(revision) <= 0 or data.get("revision") != int(revision):
        frappe.throw(
            _("این حکم توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if data.get("status") != "pending":
        frappe.throw(_("تنها احکام در جریان بررسی قابل تأیید نهایی هستند."))

    if data.get("workflow_instance"):
        frappe.throw(_("تأیید نهایی حکم دارای گردش‌کار تنها از طریق تکمیل رویداد گردش‌کار امکان‌پذیر است."))

    from asoud_erp.services.salary_change_order_workflow import _finalize

    _finalize(data, entry)
    data["revision"] = data.get("revision", 1) + 1
    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def reject_salary_change_order(name: str, revision: int, reason: str = "") -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    erp_documents.require_roles(HR_ROLES, entry.company)
    data = json.loads(entry.values_json or "{}")

    if not revision or int(revision) <= 0 or data.get("revision") != int(revision):
        frappe.throw(
            _("این حکم توسط کاربر دیگری تغییر کرده است؛ اطلاعات را تازه کنید.")
        )
    if data.get("status") not in ("draft", "pending"):
        frappe.throw(_("وضعیت حکم برای رد شدن معتبر نیست."))

    data["status"] = "rejected"
    data["status_label"] = "رد شده"
    data["rejection_reason"] = reason
    data["rejected_by"] = frappe.session.user
    data["rejected_on"] = str(now_datetime())
    data["revision"] = data.get("revision", 1) + 1
    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def apply_salary_change_order_to_payroll(name: str, operation_id: str) -> dict:
    """Applies the approved salary change to the payroll subsystem idempotently with audit trail."""
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)

    # Permission check: MUST have payroll executor role
    erp_documents.require_roles(PAYROLL_ROLES, entry.company)
    company = entry.company
    entry = frappe.get_doc("ASOUD Form Entry", name, for_update=True)
    if entry.company != company or entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("سند در این دفتر حکم معتبر تغییر حقوق نیست."), frappe.PermissionError)

    data = json.loads(entry.values_json or "{}")

    # CRITICAL: order MUST be approved (final)
    if data.get("status") != "final":
        frappe.throw(
            _("اعمال بر سیستم حقوق و دستمزد تنها پس از تأیید نهایی حکم مجاز است.")
        )

    # One posted assignment per order, even when a client retries with a new operation ID.
    if data.get("application_status") == "applied":
        return get_salary_change_order(entry.name)

    emp_id = data.get("employee")
    if not emp_id or not frappe.db.get_value("Employee", {"name": emp_id, "company": company}, "name", for_update=True):
        frappe.throw(_("پرسنل حکم متعلق به این دفتر نیست."), frappe.PermissionError)
    if not data.get("effective_date"):
        frappe.throw(_("تاریخ اثر حکم حقوق ثبت نشده است."))
    effective_dt = getdate(data["effective_date"])

    new_base = None
    new_var = None
    comp_table = data.get("comparison_table") or {}
    for r in comp_table.get("rows", []):
        row_id = r.get("id") or ""
        old_ref = r.get("old_ref") or ""
        if row_id == "base_salary" or "base" in old_ref:
            new_base = r.get("new_amount")
        elif row_id in ("variable", "bonus") or "variable" in old_ref:
            new_var = r.get("new_amount")

    # Retrieve existing assignment for structural configuration (salary_structure & payable account)
    existing_assignments = frappe.get_all(
        "Salary Structure Assignment",
        filters={"employee": emp_id, "company": entry.company, "docstatus": 1, "from_date": ["<=", effective_dt]},
        fields=["name", "salary_structure", "payroll_payable_account", "currency", "base", "variable"],
        order_by="from_date desc, creation desc",
        limit_page_length=1,
    )
    if not existing_assignments or not existing_assignments[0].salary_structure:
        frappe.throw(_("در تاریخ اثر حکم، ساختار حقوق معتبر برای این پرسنل ثبت نشده است."))
    previous = existing_assignments[0]
    new_assign = frappe.get_doc({
        "doctype": "Salary Structure Assignment", "employee": emp_id, "company": entry.company,
        "salary_structure": previous.salary_structure, "from_date": effective_dt,
        "base": previous.base if new_base is None else new_base,
        "variable": previous.variable if new_var is None else new_var,
        "currency": previous.currency, "payroll_payable_account": previous.payroll_payable_account,
    })
    new_assign.flags.ignore_permissions = True
    erp_documents.insert(new_assign, submit_now=True)

    data["application_status"] = "applied"
    data["application_status_label"] = "اعمال‌شده بر حقوق"
    data["applied_operation_id"] = operation_id
    data["applied_salary_assignment"] = new_assign.name
    data["applied_by"] = frappe.session.user
    data["applied_on"] = str(now_datetime())
    data["revision"] = data.get("revision", 1) + 1

    frappe.db.set_value(
        "ASOUD Form Entry", entry.name, "values_json", json.dumps(data, ensure_ascii=False)
    )
    return get_salary_change_order(entry.name)


@frappe.whitelist()
def print_salary_change_order(name: str) -> dict:
    if not frappe.db.exists("ASOUD Form Entry", name):
        frappe.throw(_("حکم مورد نظر یافت نشد."), frappe.DoesNotExistError)
    entry = frappe.get_doc("ASOUD Form Entry", name)
    require_company(entry.company)
    if entry.reference_doctype != "ASOUD Salary Change Order":
        frappe.throw(_("نوع سند برای این عملیات معتبر نیست."))
    erp_documents.require_roles(VIEW_ROLES, entry.company)
    data = json.loads(entry.values_json or "{}")
    try:
        erp_documents.require_roles(PAYROLL_ROLES, entry.company)
    except frappe.PermissionError:
        data["comparison_table"] = {}
        data["values"] = {}
        if data.get("template_snapshot"):
            data["template_snapshot"]["comparison_rows"] = []
    data["name"] = entry.name
    data["company"] = entry.company
    data["company_name"] = (
        frappe.db.get_value("Company", entry.company, "company_name") or entry.company
    )

    from asoud_erp.services.hr_document_print import final_letterhead

    is_final = data.get("status") == "final"
    head, missing = final_letterhead(data, "letterhead_snapshot") if is_final else (_letterhead(entry.company), False)
    html = format_salary_change_order_print(data, letterhead_html=head)
    return success({
        "html": html,
        "status": data.get("status"),
        "number": data.get("number") or "—",
        "draft_banner": data.get("status") != "final",
        "letterhead_missing": missing,
    })
