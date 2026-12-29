"""Additive scope settings: existing reminders keep at-due delivery only."""
import frappe


def execute():
    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_calendar_scope')
