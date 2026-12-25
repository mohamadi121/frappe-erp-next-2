"""Opt-in Persian metadata templates for native salary setup drafts."""

import frappe

from asoud_erp.services.person_identity import _lock_series

COMPONENTS = (
    ("حقوق پایه", "ASOUD_BASE", "Earning"),
    ("حق مسکن", "ASOUD_HOUSING", "Earning"),
    ("بن کارگری", "ASOUD_FOOD", "Earning"),
    ("حق اولاد", "ASOUD_CHILD", "Earning"),
    ("حق تأهل", "ASOUD_MARRIED", "Earning"),
    ("سنوات", "ASOUD_SENIORITY", "Earning"),
    ("ایاب‌وذهاب", "ASOUD_COMMUTE", "Earning"),
    ("فوق‌العاده مسئولیت", "ASOUD_RESPONSIBILITY", "Earning"),
    ("سایر مزایا", "ASOUD_OTHER", "Earning"),
    ("کسورات توافقی", "ASOUD_AGREED_DEDUCTION", "Deduction"),
)
PRESET = "persian_monthly"


def can_create():
    return all(frappe.has_permission(doctype, "create") for doctype in ("Salary Structure", "Salary Component"))


def options():
    return [{"id": PRESET, "label": "الگوی پایهٔ حقوق و مزایای ماهانه",
             "components": [{"label": label, "type": kind} for label, _, kind in COMPONENTS]}]


def create_draft(company, title, preset):
    if not can_create():
        frappe.throw("مجوز ایجاد ساختار و اقلام حقوق را ندارید.", frappe.PermissionError)
    if preset != PRESET or not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        frappe.throw("الگوی معتبر و نام ساختار حقوق را وارد کنید.")
    title = title.strip()
    _lock_series("ASOUD-SALARY-PRESET-SETUP")
    if frappe.db.get_value("Salary Structure", title, "name", for_update=True):
        frappe.throw("ساختار حقوقی با این عنوان وجود دارد. همان ساختار یا عنوان دیگری را انتخاب کنید.")
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not currency:
        frappe.throw("ابتدا واحد پول شرکت را ثبت کنید.")

    frappe.db.savepoint("asoud_salary_setup_draft")
    try:
        rows = {"Earning": [], "Deduction": []}
        for label, abbreviation, kind in COMPONENTS:
            component = frappe.db.get_value("Salary Component", {"salary_component": label},
                ["name", "type", "disabled", "statistical_component", "is_income_tax_component",
                 "amount_based_on_formula", "formula", "condition", "depends_on_payment_days",
                 "is_flexible_benefit", "salary_component_abbr"], as_dict=True, for_update=True)
            if component:
                if (component.type != kind or any(component.get(field) for field in (
                    "disabled", "statistical_component", "is_income_tax_component", "amount_based_on_formula",
                    "formula", "condition", "depends_on_payment_days", "is_flexible_benefit",
                ))):
                    frappe.throw(f"مؤلفهٔ «{label}» از قبل با تنظیمات دیگری وجود دارد. آن را در تنظیمات بومی بررسی کنید.")
                if not frappe.has_permission("Salary Component", "read", doc=component.name):
                    frappe.throw("مجوز استفاده از مؤلفهٔ موجود حقوق را ندارید.", frappe.PermissionError)
            else:
                component = frappe.get_doc({"doctype": "Salary Component", "salary_component": label,
                    "salary_component_abbr": abbreviation, "type": kind, "depends_on_payment_days": 0}).insert()
            rows[kind].append({"salary_component": component.name, "abbr": component.salary_component_abbr})
        draft = frappe.get_doc({"doctype": "Salary Structure", "name": title, "company": company,
            "currency": currency, "is_active": "No", "payroll_frequency": "Monthly",
            "earnings": rows["Earning"], "deductions": rows["Deduction"]}).insert(set_name=title)
    except Exception:
        frappe.db.rollback(save_point="asoud_salary_setup_draft")
        raise
    return {"name": draft.name, "company": draft.company, "docstatus": 0, "is_active": draft.is_active}
