"""ASOUD extensions for recording Iranian coverage and shared workplaces."""

COVERAGE_FIELDS = {
    "coverage_type": "custom_asoud_insurance_type",
    "coverage_status": "custom_asoud_insurance_status",
    "coverage_start": "custom_asoud_insurance_start",
    "coverage_end": "custom_asoud_insurance_end",
    "coverage_reason": "custom_asoud_insurance_reason",
}
WORKPLACE_FIELDS = {
    "workshop_code": "custom_asoud_insurance_workshop",
    "insurance_branch_code": "custom_asoud_insurance_branch_code",
}
COVERAGE_STATUSES = ("Active", "Suspended", "Ended")
PROVIDER_DISABLED = "custom_asoud_insurer_disabled"
PROVIDER_OFFICE = "custom_asoud_insurer_office"
PROVIDER_RESTRICTED = "custom_asoud_insurers_restricted"


def _field(fieldname, label, fieldtype, insert_after, **options):
    return dict(fieldname=fieldname, label=label, fieldtype=fieldtype, insert_after=insert_after,
                module="ASOUD ERP", no_copy=1, **options)


def ensure_insurance_fields():
    """Install the optional schema without rewriting any existing values."""
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    coverage = [
        _field(COVERAGE_FIELDS["coverage_type"], "Insurance Coverage Type", "Data", "health_insurance_no"),
        _field(COVERAGE_FIELDS["coverage_status"], "Insurance Coverage Status", "Select",
               COVERAGE_FIELDS["coverage_type"], options="\n" + "\n".join(COVERAGE_STATUSES)),
        _field(COVERAGE_FIELDS["coverage_start"], "Insurance Coverage Start", "Date", COVERAGE_FIELDS["coverage_status"]),
        _field(COVERAGE_FIELDS["coverage_end"], "Insurance Coverage End", "Date", COVERAGE_FIELDS["coverage_start"]),
        _field(COVERAGE_FIELDS["coverage_reason"], "Insurance Coverage End or Suspension Reason", "Data",
               COVERAGE_FIELDS["coverage_end"], report_hide=1),
    ]
    settings = {
        doctype: [
            _field(WORKPLACE_FIELDS["workshop_code"], "Insurance Workshop Code", "Data", anchor),
            _field(WORKPLACE_FIELDS["insurance_branch_code"], "Insurance Branch Code", "Data",
                   WORKPLACE_FIELDS["workshop_code"]),
        ] for doctype, anchor in (("Company", "company_name"), ("Branch", "branch"))
    }
    settings["Employee"] = coverage
    settings["Company"].append(_field(
        PROVIDER_RESTRICTED, "Restrict Personnel Insurers", "Check",
        WORKPLACE_FIELDS["insurance_branch_code"], default="0", hidden=1,
    ))
    settings["Employee Health Insurance"] = [
        _field(PROVIDER_OFFICE, "Insurer Office", "Link", "health_insurance_name",
               options="Company", read_only=1, search_index=1),
        _field(PROVIDER_DISABLED, "Disabled for New Personnel Assignments", "Check", PROVIDER_OFFICE, default="0"),
    ]
    available = {doctype: fields for doctype, fields in settings.items()
                 if frappe.db.exists("DocType", doctype)}
    if any(not frappe.db.has_column(doctype, field["fieldname"])
           for doctype, fields in available.items() for field in fields):
        create_custom_fields(available)
