"""Published lineage for existing workflow definitions and their design drafts."""
import frappe
from frappe.utils import cint, now_datetime

from asoud_erp.api.v1.responses import success
from asoud_erp.services.erp_documents import has_roles, require_roles
from asoud_erp.services.request_access import require_company
from asoud_erp.services.workflow_contract import is_system_workflow

DEFINITION = "ASOUD Workflow Definition"
ROLES = ("System Manager", "Accounts Manager")


def _doc(name, permission="read", *, lock=False):
    doc = frappe.get_doc(DEFINITION, name, for_update=lock)
    if not doc.company:
        frappe.throw("دفتر گردش‌کار مشخص نیست.", frappe.PermissionError)
    require_company(doc.company)
    doc.check_permission(permission)
    return doc


def _family(root, company):
    return frappe.db.sql("""
        select name, company, status, published_version, workflow_title, version_no, modified
        from `tabASOUD Workflow Definition`
        where company=%s and (name=%s or version_root=%s)
        order by published_version desc, name asc for update
    """, (company, root, root), as_dict=True)


@frappe.whitelist()
def get_versions(definition):
    doc = _doc(definition)
    root = doc.version_root or doc.name
    rows = frappe.get_list(DEFINITION, filters={"company": doc.company},
        or_filters={"name": root, "version_root": root},
        fields=["name", "workflow_title", "status", "version_root", "published_version", "version_no", "modified"],
        order_by="published_version desc, name asc", limit_page_length=0)
    for row in rows:
        row.modified = str(row.modified)
        # Only persisted versions are published; migration repairs old roots.
    return success({"items": rows, "can_manage": not is_system_workflow(doc.as_dict()) and
                    has_roles(ROLES, doc.company) and doc.has_permission("write")})


@frappe.whitelist(methods=["POST"])
def create_draft(definition, source_modified, request_id):
    return _create_draft(definition, source_modified, request_id)


def _create_draft(definition, source_modified, request_id, *, copy_maps=None):
    from asoud_erp.api.v1.workflow_operations import run_design
    from asoud_erp.services.workflow_templates import create_from_template

    doc = _doc(definition, "write")
    require_roles(ROLES, doc.company)
    if is_system_workflow(doc.as_dict()) or not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
        frappe.throw("گردش‌کار یا شناسهٔ درخواست برای ایجاد نسخه معتبر نیست.")
    def mutate():
        from asoud_erp.api.v1 import forms

        # Lock the source form before the family, as publication/submission do.
        if doc.source_form:
            form = forms.load(doc.source_form, edit=True, lock=True)
            if form.company != doc.company:
                frappe.throw("فرم مبدأ به دفتر گردش‌کار تعلق ندارد.", frappe.PermissionError)
        root = doc.version_root or doc.name
        _doc(root, "write", lock=True)
        if any(row.name != root and not row.published_version and row.status != "Archived"
               for row in _family(root, doc.company)):
            frappe.throw("برای این گردش‌کار از قبل پیش‌نویس نسخه وجود دارد.")
        return success(create_from_template(doc.company, doc.name, source_modified, doc.workflow_title,
            doc.process_description or "", doc.icon_key or "hub", doc.color_hex or "#315CF5",
            version_root=root, copy_maps=copy_maps))

    result = run_design(doc.company, "version-draft", request_id, [definition, source_modified], mutate)
    _doc(result["data"]["name"])
    return result


@frappe.whitelist(methods=["POST"])
def publish_version(definition, version_no):
    import json

    from asoud_erp.api.v1 import forms
    from asoud_erp.services.workflow_contract import serialize_workflow
    from asoud_erp.services.workflow_submission_source import bind

    target = _doc(definition, "write")
    require_roles(ROLES, target.company)
    if not target.version_root or is_system_workflow(target.as_dict()):
        frappe.throw("برای انتشار، ابتدا پیش‌نویس نسخهٔ جدید را بسازید.")
    start_name, raw = frappe.db.get_value("ASOUD Workflow Stage",
        {"workflow_definition": definition, "stage_type": "Start"}, ["name", "config_json"]) or (None, None)
    settings = json.loads(raw or "{}")
    source = (settings.get("submission_source") or {}).get("form")
    if source:
        if frappe.db.get_value("ASOUD Form", source, "company") != target.company:
            frappe.throw("فرم مبدأ به دفتر گردش‌کار تعلق ندارد.", frappe.PermissionError)
        forms.load(source, edit=True)
        forms.load(source, edit=True, lock=True)
    root = _doc(target.version_root, "write", lock=True)
    if root.company != target.company:
        frappe.throw("خانوادهٔ گردش‌کار به دفتر دیگری تعلق دارد.", frappe.PermissionError)
    target = _doc(definition, "write", lock=True)
    if target.published_version and target.status == "Active":
        return success(serialize_workflow(target.as_dict()))
    if target.status != "Inactive" or target.published_version or cint(version_no) != target.version_no:
        frappe.throw("پیش‌نویس گردش‌کار تغییر کرده است؛ آن را دوباره بارگیری کنید.", frappe.TimestampMismatchError)
    start_name, current_raw = frappe.db.get_value("ASOUD Workflow Stage",
        {"workflow_definition": definition, "stage_type": "Start"},
        ["name", "config_json"], for_update=True) or (None, None)
    settings = json.loads(current_raw or "{}")
    if not start_name or source != (settings.get("submission_source") or {}).get("form"):
        frappe.throw("فرم مبدأ پیش‌نویس تغییر کرده است.", frappe.TimestampMismatchError)
    siblings = _family(target.version_root, target.company)
    frappe.db.savepoint("workflow_version_publication")
    try:
        # Never assign a publication number to a never-published root merely
        # because a draft was copied from it. Legacy active roots are version 1.
        version = max((cint(row.published_version) or int(row.status == "Active")
                       for row in siblings), default=0) + 1
        for row in siblings:
            if row.name == target.name or row.status == "Archived" or (
                    row.status != "Active" and row.name != target.version_root and not row.published_version):
                continue
            previous = _doc(row.name, "write", lock=True)
            if previous.source_form and previous.source_form != source:
                frappe.throw("نسخهٔ جدید باید با فرم متصل به نسخهٔ فعلی سازگار باشد.")
            previous.flags.workflow_version_service = True
            if previous.status == "Active" and not previous.published_version:
                previous.published_version = 1
            previous.status, previous.archived_on = "Archived", now_datetime()
            previous.save()
        if source:
            bind(target.name, start_name, settings)
            start = frappe.get_doc("ASOUD Workflow Stage", start_name)
            start.config_json = json.dumps(settings, ensure_ascii=False)
            start.save()
            target.reload()
        target.flags.workflow_version_service = True
        target.published_version, target.status = version, "Active"
        target.save()
    except Exception:
        frappe.db.rollback(save_point="workflow_version_publication")
        raise
    return success(serialize_workflow(target.as_dict()))
