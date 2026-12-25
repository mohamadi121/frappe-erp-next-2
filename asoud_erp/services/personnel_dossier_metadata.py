"""Add only missing dossier fields to the native Employee records."""

FAMILY_FIELD = "custom_asoud_family_members"
SUPPLEMENTARY_FIELD = "custom_asoud_supplementary_insurance"
MARRIAGE_FIELD = "custom_asoud_marriage_date"
EDUCATION_EXTENSIONS = {
    "start_year": "custom_asoud_start_year",
    "study_status": "custom_asoud_study_status",
    "grade_scale": "custom_asoud_grade_scale",
    "document_id": "custom_asoud_education_document",
}
EDUCATION_YEAR_BASIS = "custom_asoud_education_year_basis"


def ensure_dossier_fields():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    from asoud_erp.services.insurance_metadata import _field

    settings = {
        "Employee": [
            _field(MARRIAGE_FIELD, "Marriage Date", "Date", "marital_status", report_hide=1),
            _field(FAMILY_FIELD, "Family Members", "Table", "family_background",
                   options="ASOUD Personnel Family Member", report_hide=1),
            _field(SUPPLEMENTARY_FIELD, "Supplementary Insurance", "Table", "health_insurance_no",
                   options="ASOUD Supplementary Insurance", report_hide=1),
        ],
        "Employee Education": [
            _field(EDUCATION_EXTENSIONS["start_year"], "Start Year (Solar Hijri)", "Int", "level"),
            _field(EDUCATION_YEAR_BASIS, "Passing Year Calendar", "Data", "year_of_passing", hidden=1),
            _field(EDUCATION_EXTENSIONS["study_status"], "Study Status", "Select", "year_of_passing",
                   options="\nIn Progress\nCompleted\nDiscontinued"),
            _field(EDUCATION_EXTENSIONS["grade_scale"], "Grade Scale", "Data", "class_per"),
            _field(EDUCATION_EXTENSIONS["document_id"], "Personnel Document", "Data", "class_per", report_hide=1),
        ],
    }
    available = {doctype: fields for doctype, fields in settings.items() if frappe.db.exists("DocType", doctype)}
    if any(not frappe.get_meta(doctype).has_field(field["fieldname"])
           for doctype, fields in available.items() for field in fields):
        create_custom_fields(available)
