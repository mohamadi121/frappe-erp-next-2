import frappe


def execute():
    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_internal_communication')
