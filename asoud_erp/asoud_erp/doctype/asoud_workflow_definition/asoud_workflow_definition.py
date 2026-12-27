import json

import frappe
from frappe import _
from frappe.model.document import Document


class ASOUDWorkflowDefinition(Document):
    def validate(self) -> None:
        # Runs before Frappe's Select check: a legacy module key from any insert
        # path (fixtures, template seeding, old clients) is stored canonically.
        from asoud_erp.services.modules import normalize_module_key

        self.module_key = normalize_module_key(self.module_key) or self.module_key
        before = self.get_doc_before_save()
        identity = (self.get("version_root") or "", int(self.get("published_version") or 0))
        old_identity = (before.get("version_root") or "", int(before.get("published_version") or 0)) if before else ("", 0)
        if not self.flags.workflow_version_service:
            if identity != old_identity:
                frappe.throw(_("Workflow versions can only be changed through publication"))
            if before and before.status != "Active" and self.status == "Active" and (
                    identity[0] or identity[1] or frappe.db.exists("ASOUD Workflow Definition",
                        {"version_root": self.name, "published_version": [">", 0]})):
                frappe.throw(_("Publish this workflow draft through its version menu"))
            if before and old_identity[1] and any(
                self.get(field) != before.get(field) for field in
                ("workflow_title", "module_key", "target_doctype", "process_description", "company")
            ):
                frappe.throw(_("Design a new version to edit a published workflow"))
        changed_source = (before and (before.get('source_form'), before.get('source_revision')) !=
            (self.get('source_form'), self.get('source_revision'))) or (
                not before and bool(self.get('source_form') or self.get('source_revision')))
        if changed_source and not self.flags.submission_source_service:
            frappe.throw('اتصال درخواست یا سند فقط از تنظیمات مرحله قابل تغییر است.')
        same_form_rebind = bool(before and self.flags.form_revision_rebind and before.source_form == self.source_form)
        if changed_source and before and not same_form_rebind and frappe.db.sql('select name from `tabASOUD Workflow Instance` '
                'where workflow_definition=%s and status=%s limit 1 for update', (self.name, 'Running')):
            frappe.throw('تا پایان گردش‌های در حال اجرا، تغییر منبع این گردش‌کار مجاز نیست.')
        activating = bool(before and before.status != 'Active' and self.status == 'Active')
        if activating:
            from asoud_erp.services.workflow_lifecycle import require_activation_ready

            require_activation_ready(self)
            self.readiness_status = 'Ready'
            self.pending_reason = ''
            self.missing_requirements_json = '[]'
        if self.get('source_form') and self.status != 'Archived' and (changed_source or activating):
            form = frappe.get_doc('ASOUD Form', self.source_form, for_update=True)
            if form.company != self.company or form.disabled or form.active_revision != self.source_revision:
                frappe.throw('منبع گردش‌کار باید فعال و نسخهٔ منتشرشدهٔ همین دفتر باشد.')
        if self.status == "Active" and self.readiness_status != "Ready":
            frappe.throw(_("A workflow with incomplete prerequisites cannot be activated"))
        if self.template_key and frappe.db.exists("ASOUD Workflow Definition", {
                "company": self.company, "template_key": self.template_key, "name": ["!=", self.name]}):
            frappe.throw(_("This company already has a request type for template {0}").format(self.template_key))
        if self.frappe_workflow:
            workflow_doctype = frappe.db.get_value("Workflow", self.frappe_workflow, "document_type")
            if workflow_doctype != self.target_doctype:
                frappe.throw(_("The linked Workflow belongs to another DocType"))
        self.missing_requirements_json = json.dumps(
            _parse_requirements(self.missing_requirements_json), ensure_ascii=False
        )

    def on_trash(self):
        from asoud_erp.services.workflow_lifecycle import delete_definition

        delete_definition(self)


def _parse_requirements(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    values = json.loads(value) if isinstance(value, str) else value
    return list(dict.fromkeys(str(item).strip() for item in values if str(item).strip()))
