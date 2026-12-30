"""Add protected ownership/native-grant provenance without choosing an owner."""
import frappe


def execute():
    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_account_state')
    from asoud_erp.services.site_operational_grants import reconcile
    reconcile()
