import frappe
from frappe.model.document import Document

from asoud_erp.services.party_validation import normalize_numeric
from asoud_erp.services.personnel_contract import validate_financial
from asoud_erp.services.reset_scope import delete_allowed


def on_doctype_update():
    frappe.db.add_unique("ASOUD Party Profile", ["company", "person_identity"], "unique_party_office_identity")


class ASOUDPartyProfile(Document):
    def validate(self):
        previous = self.get_doc_before_save()
        issued = self.flags.asoud_identity_creation if not previous else None
        if issued:
            # Frappe strips higher-permlevel fields before validate. Restore
            # only the values issued internally after Party/office authorization.
            self.update(issued)
        reviewed = self.flags.asoud_identity_review if previous and not previous.person_identity else None
        initial_office = (self.flags.asoud_first_office_binding if previous and not previous.company
                          and not previous.person_identity and previous.user == self.user and self.company else None)
        if initial_office:
            self.update(initial_office)
        if reviewed:
            self.person_identity = reviewed
            self.identity_review_required = 0
            self.identity_review_national_id = None
        for field in ("person_identity", "identity_review_required", "identity_request_key", "identity_request_hash",
                      "identity_review_national_id"):
            initial = previous.get(field) if previous else None
            if (self.get(field) or None) != (initial or None) and not (
                issued and field in issued and self.get(field) == issued[field]
            ) and not (reviewed and field in {"person_identity", "identity_review_required", "identity_review_national_id"}
                       ) and not (initial_office and field in initial_office):
                frappe.throw("اطلاعات هویت مشترک از این مسیر قابل تغییر نیست.", frappe.PermissionError)
        if self.get("person_identity") and (
            self.party_type != "Individual" or (previous and previous.company != self.company and not initial_office)
        ):
            frappe.throw("تغییر نوع یا دفتر پروندهٔ متصل به هویت مشترک مجاز نیست.", frappe.PermissionError)
        if (previous and previous.person_identity
                and normalize_numeric(previous.national_id) != normalize_numeric(self.national_id)
                and frappe.db.get_value("ASOUD Person Identity", previous.person_identity,
                                        "verification_status", for_update=True) == "Verified"):
            frappe.throw("کد ملی هویت تأییدشده از فرم پرونده قابل تغییر نیست.", frappe.PermissionError)
        if self.employee and (not previous or previous.employee != self.employee):
            self._validate_employee_link()
        if previous and previous.employee and previous.employee != self.employee and self.person_identity:
            frappe.throw("تغییر رابطهٔ استخدامی اصلی به بازبینی هویت نیاز دارد.", frappe.PermissionError)
        validate_financial(self.as_dict())

    def _validate_employee_link(self):
        from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

        fields = ["name"]
        if frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK):
            fields.append(EMPLOYEE_PROFILE_LINK)
        employee = frappe.db.get_value("Employee", {"name": self.employee, "company": self.company},
                                       fields, as_dict=True, for_update=True)
        existing = frappe.db.get_value("ASOUD Party Profile", {"employee": self.employee,
            "name": ["!=", self.name]}, "name", for_update=True)
        if not employee or existing or employee.get(EMPLOYEE_PROFILE_LINK) not in (None, "", self.name):
            frappe.throw("پیوند هویت پرسنل نیازمند بازبینی است.", frappe.PermissionError)

    def on_trash(self):
        if (self.get("identity_request_key") or self.get("person_identity")) and not delete_allowed(
                self.doctype, self.name, self.company):
            frappe.throw("پروندهٔ دارای سابقهٔ تخصیص هویت را غیرفعال کنید؛ حذف آن مجاز نیست.", frappe.PermissionError)
