def execute():
    import frappe

    from asoud_erp.services.insurance_metadata import ensure_insurance_fields

    ensure_insurance_fields()
    frappe.db.add_unique("ASOUD Office Insurance Provider", ["company", "provider"], "asoud_insurer_office_provider")
