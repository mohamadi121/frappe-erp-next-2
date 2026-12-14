import frappe
from frappe import _
from frappe.model.document import Document

from asoud_erp.services import person_identity
from asoud_erp.services.request_access import require_company


class ASOUDFloatingDetail(Document):
    def on_trash(self):
        if _individual(self.linked_doctype, self.linked_document):
            profile = frappe.get_doc(person_identity.PARTY, self.linked_document)
            require_company(profile.company)
            if profile.person_identity and not _reset_in_scope(self, profile.company):
                frappe.throw("تفصیلی تخصیص‌یافته به هویت شخص را غیرفعال کنید؛ حذف آن مجاز نیست.",
                             frappe.PermissionError)

    def validate(self):
        if self.linked_document and not self.linked_doctype:
            frappe.throw(_("Linked DocType is required when a linked document is selected"))
        before = self.get_doc_before_save()
        if before and _individual(before.linked_doctype, before.linked_document):
            require_company(frappe.db.get_value(person_identity.PARTY, before.linked_document, "company"))
            if any(before.get(field) != self.get(field)
                   for field in ("detail_code", "detail_group", "linked_doctype", "linked_document")):
                frappe.throw("کد، گروه اولیه و پیوند تفصیلی شخص قابل تغییر نیست.")
            return
        if not _individual(self.linked_doctype, self.linked_document):
            return
        profile = frappe.get_doc(person_identity.PARTY, self.linked_document, for_update=True)
        if not profile.company or profile.identity_review_required:
            frappe.throw("ابتدا دفتر و وضعیت هویت شخص را بررسی کنید.")
        require_company(profile.company)
        if profile.person_identity:
            # One lock for siblings in different offices; do not query or expose
            # the other office's records through the public controller.
            frappe.db.get_value(person_identity.IDENTITY, profile.person_identity, "name", for_update=True)
        existing = person_identity._accounting_details(profile.company, [profile.name], current=True)
        if any(row.name != self.name or self.is_new() for row in existing):
            frappe.throw("این شخص تفصیلی موجود دارد؛ ایجاد یا اتصال تفصیلی دوم مجاز نیست.")


def _individual(linked_doctype, linked_document):
    return bool(linked_doctype == person_identity.PARTY and linked_document and frappe.db.get_value(
        person_identity.PARTY, linked_document, "party_type",
    ) == "Individual")


def _reset_in_scope(detail, company):
    # The verified office reset and the demo seed may delete their own
    # identified details; every other delete stays refused.
    scope = getattr(frappe.flags, "asoud_setup_reset_scope", None)
    if isinstance(scope, dict):
        targets = scope.get("targets") or {}
        return (detail.name in targets.get("ASOUD Floating Detail", ())
                and company in (scope.get("companies") or ()))
    from asoud_erp.demo import markers as m

    return bool(getattr(frappe.flags, "asoud_demo_reset", False)) and company == m.COMPANY

