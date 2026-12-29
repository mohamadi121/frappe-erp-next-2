import frappe
from frappe import _
from frappe.model.document import Document

from asoud_erp.services import person_identity
from asoud_erp.services.request_access import require_company
from asoud_erp.services.reset_scope import delete_allowed


class ASOUDFloatingDetail(Document):
    def on_trash(self):
        if _individual(self.linked_doctype, self.linked_document):
            profile = frappe.get_doc(person_identity.PARTY, self.linked_document)
            require_company(profile.company)
            if profile.person_identity and not delete_allowed(
                    self.doctype, self.name, profile.company):
                frappe.throw("تفصیلی تخصیص‌یافته به هویت شخص را غیرفعال کنید؛ حذف آن مجاز نیست.",
                             frappe.PermissionError)

    def validate(self):
        from asoud_erp.services.person_policy import assert_shared_code_available

        if self.linked_document and not self.linked_doctype:
            frappe.throw(_("Linked DocType is required when a linked document is selected"))
        before = self.get_doc_before_save()
        if not before or before.detail_group != self.detail_group:
            group = frappe.get_doc("ASOUD Detail Group", self.detail_group)
            if group.disabled or frappe.db.exists("ASOUD Detail Group", {"parent_group": group.name, "disabled": 0}):
                frappe.throw("برای تخصیص کد، گروه تفصیلی فعال بدون زیرگروه انتخاب کنید.")
            if not self.flags.ignore_permissions:
                group.check_permission("read")
        if self.linked_doctype == person_identity.PARTY and (not before or (
            before.linked_doctype, before.linked_document
        ) != (self.linked_doctype, self.linked_document)):
            target = frappe.get_doc(person_identity.PARTY, self.linked_document)
            require_company(target.company)
            if target.disabled:
                frappe.throw("اتصال کد جدید به شخص غیرفعال مجاز نیست.")
            if not self.flags.ignore_permissions:
                from asoud_erp.services.party_directory import is_registration

                target.check_permission("create" if is_registration(target) else "write")
        if before and _individual(before.linked_doctype, before.linked_document):
            require_company(frappe.db.get_value(person_identity.PARTY, before.linked_document, "company"))
            if any(before.get(field) != self.get(field)
                   for field in ("detail_code", "detail_group", "linked_doctype", "linked_document")):
                frappe.throw("کد، گروه اولیه و پیوند تفصیلی شخص قابل تغییر نیست.")
            if before.disabled and not self.disabled:
                assert_shared_code_available(frappe.get_doc(person_identity.PARTY, self.linked_document), self.detail_code)
            return
        if not _individual(self.linked_doctype, self.linked_document):
            return
        profile = frappe.get_doc(person_identity.PARTY, self.linked_document, for_update=True)
        if not profile.company or profile.identity_review_required:
            frappe.throw("ابتدا دفتر و وضعیت هویت شخص را بررسی کنید.")
        require_company(profile.company)
        assert_shared_code_available(profile, self.detail_code)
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

