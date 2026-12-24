from frappe.model.document import Document


class ASOUDPersonnelRecord(Document):
    def validate(self):
        from asoud_erp.services.personnel_documents import track_version

        track_version(self)
