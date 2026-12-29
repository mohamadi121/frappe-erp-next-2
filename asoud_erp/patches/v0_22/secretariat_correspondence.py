def execute():
    import frappe

    frappe.reload_doc('asoud_erp', 'doctype', 'asoud_internal_communication')
    from asoud_erp.asoud_erp.doctype.asoud_internal_communication.asoud_internal_communication import (
        on_doctype_update,
    )

    on_doctype_update()
