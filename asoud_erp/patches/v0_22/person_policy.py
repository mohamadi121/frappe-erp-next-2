"""Ensure schema on upgrades without changing stored setup values."""


def execute():
    import frappe

    if not frappe.db.has_column("ASOUD Company Setup", "person_code_policy"):
        frappe.reload_doc("asoud_erp", "doctype", "asoud_company_setup", force=True)
