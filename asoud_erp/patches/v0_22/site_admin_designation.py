"""Add explicit designation only: never elevate existing System Manager accounts."""
import frappe


def execute():
    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_account_state')

    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_form')
