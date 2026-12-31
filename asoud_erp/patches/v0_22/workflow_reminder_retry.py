"""Initialize retry metadata for existing tasks; do not resend successful reminders."""

import frappe


def execute():
    frappe.db.sql("UPDATE `tabASOUD Workflow Task` SET reminder_attempts=0 WHERE reminder_attempts IS NULL")

    frappe.db.add_index("ASOUD Workflow Task", ["workflow_instance", "assigned_to"], "asoud_notif_run_user")
    frappe.db.add_index("ASOUD Workflow Activity", ["workflow_instance", "actor"], "asoud_notif_run_actor")
    frappe.db.add_index("ASOUD Workflow Instance", ["reference_doctype", "reference_name", "creation"],
                        "asoud_notif_source")
