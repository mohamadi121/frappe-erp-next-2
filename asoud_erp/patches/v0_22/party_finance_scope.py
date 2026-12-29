def execute():
    import frappe

    from asoud_erp.services.native_bank_access import ensure_native_bank_permissions

    frappe.reload_doc("asoud_erp", "doctype", "asoud_party_profile")
    frappe.db.add_unique("ASOUD Party Profile", ["company", "nationality", "foreign_identifier"], "party_foreign_identity")
    ensure_native_bank_permissions()
    frappe.db.add_index("ASOUD Party Profile", ["company", "disabled", "modified"], "party_directory_page")
    frappe.db.add_index("ASOUD Floating Detail", ["linked_doctype", "linked_document", "disabled"], "party_detail_lookup")
