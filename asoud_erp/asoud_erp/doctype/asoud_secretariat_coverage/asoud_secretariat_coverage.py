import frappe
from frappe.model.document import Document


class ASOUDSecretariatCoverage(Document):
    # Parent Document uses db_insert/db_update for its child table. Standalone
    # saves/inserts/deletes must not bypass the parent's rules and Version.
    def validate(self):
        frappe.throw("پوشش را از صفحه حوزه فعالیت دبیرخانه تغییر دهید.", frappe.PermissionError)

    def on_trash(self):
        frappe.throw("پوشش را از صفحه حوزه فعالیت دبیرخانه تغییر دهید.", frappe.PermissionError)
