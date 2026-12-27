"""Add guarded provenance metadata without attributing or modifying old grants."""
import frappe


def execute():
    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_access_assignment')
    frappe.db.add_index('ASOUD Access Assignment', ['company', 'managed_role', 'user'], 'profile_accounts')
    frappe.db.add_index('Employee', ['company', 'employee_name', 'name'], 'access_directory')
    from asoud_erp.services.office_permission_profiles import migrate_legacy_profiles

    original = frappe.session.user
    try:
        frappe.set_user('Administrator')
        migrate_legacy_profiles()
    finally:
        frappe.set_user(original)
