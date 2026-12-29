import base64
import hashlib
import json

import frappe
from frappe import _
from frappe.utils import get_fullname, getdate, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.api.v1.workflow_runtime import _next_stage, start_workflow_instance
from asoud_erp.services import (
    certificate_access,
    comment_visibility,
    request_access,
    request_access_policy,
    request_comments,
    request_execution,
    request_lookup,
    request_resubmit,
    request_serializer,
    request_timeline,
)
from asoud_erp.services import request_attachments as files
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.form_execution.certificate_issue import number_of
from asoud_erp.services.request_access import certificate_permission, require_company
from asoud_erp.services.request_link_values import validate_link_values
from asoud_erp.services.request_status import (
    GROUP_NAMES,
    PRIORITY_LABELS,
    compute_status_key,
    group_keys,
    status_label,
    tab_counts,
)
from asoud_erp.services.request_status import (
    status_group as group_of_status,
)
from asoud_erp.services.request_templates import base as templates
from asoud_erp.services.request_viewer import build_viewer
from asoud_erp.services.workflow_end import _end_outcomes
from asoud_erp.services.workflow_history import merge_completed_responses
from asoud_erp.services.workflow_response import (
    attachment_references,
    map_attachment_values,
    normalize_form_response,
)

REQUEST_DOCTYPE = "ASOUD Workflow Request"
ALLOWED_EXTENSIONS = {"." + extension for extension in files.DEFAULT_EXTENSIONS}
MAX_ATTACHMENT_BYTES = files.MAX_FILE_BYTES
PENDING_PREFIX = "/private/files/pending/"
HEADER_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
LIST_MAX_PAGE_LENGTH = 100
MANAGER_ROLES = {"System Manager", "HR Manager"}
# Required-by-setting name -> (Company custom field, error code).
SETTING_RULES = {"request_cost_center_required": ("asoud_request_cost_center_required", "COST_CENTER_REQUIRED")}
DEFAULT_DAILY_HOURS = 8.0


# ------------------------------------------------------------------ definition and form


def _definition(name):
    definition = frappe.get_doc("ASOUD Workflow Definition", name)
    if (definition.status != "Active" or definition.readiness_status != "Ready"
            or definition.target_doctype != REQUEST_DOCTYPE):
        frappe.throw(_("گردش‌کار انتخاب‌شده هنوز آمادهٔ استفاده نیست."))
    if not definition.allow_user_submission:
        frappe.throw(_("کاربران نمی‌توانند این نوع درخواست را ثبت کنند."), frappe.PermissionError)
    return definition


def _may_submit(definition_name, user_roles):
    """The Start stage's initiator roles limit who may submit; none means everyone."""
    config = frappe.db.get_value("ASOUD Workflow Stage",
        {"workflow_definition": definition_name, "stage_type": "Start"}, "config_json")
    roles = json.loads(config or "{}").get("initiator_roles") or []
    return not roles or "System Manager" in user_roles or bool(set(roles) & set(user_roles))


def _form_stage_or_none(definition_name):
    """The request form: the user task right after Start (None when the workflow has none)."""
    start = frappe.db.get_value("ASOUD Workflow Stage",
        {"workflow_definition": definition_name, "stage_type": "Start"}, "name")
    stage = _next_stage(frappe._dict(workflow_definition=definition_name), start) if start else None
    return stage if stage and stage.stage_type == "User Task" else None


def form_stage_name(definition_name):
    """Name of the form stage of a definition, or None."""
    stage = _form_stage_or_none(definition_name)
    return stage.name if stage else None


def _form_stage(definition):
    stage = _form_stage_or_none(definition.name)
    if not stage:
        frappe.throw(_("درخواست‌های عمومی به یک فرم وظیفهٔ کاربر بلافاصله پس از شروع نیاز دارند."))
    return stage


def _fields(definition):
    return json.loads(_form_stage(definition).config_json or "{}").get("form_fields", [])


def _fields_by_name(definition_name):
    """Form fields of a definition by name; empty when it has no request form."""
    stage = _form_stage_or_none(definition_name)
    return json.loads(stage.config_json or "{}").get("form_fields", []) if stage else []


def confidential_fields(request_name, fields):
    """`fields` where the form-builder `sensitive` flag of the request's form entry is carried over."""
    revision = frappe.db.get_value("ASOUD Form Entry", {
        "reference_doctype": REQUEST_DOCTYPE, "reference_name": request_name}, "revision")
    schema = frappe.db.get_value("ASOUD Form Revision", revision, "schema_json") if revision else None
    if not schema:
        return fields
    return request_serializer.overlay_sensitive(fields, request_serializer.schema_fields(json.loads(schema)))


def request_fields(request_name):
    """The request form fields with every confidentiality flag, for outputs that must mask."""
    definition = frappe.db.get_value(REQUEST_DOCTYPE, request_name, "workflow_definition")
    return confidential_fields(request_name, _fields_by_name(definition)) if definition else []


def mask_request_values(request_name, values):
    """``values`` masked for the signed-in user, exactly as ``_detail`` does (PA-055).

    FULL viewers get the values unchanged; MASKED viewers get confidential values replaced
    by «محرمانه» and confidential file urls removed. Used by the runtime task/instance
    endpoints so a previous assignee cannot read unmasked values through the task API.
    """
    doc = frappe.get_doc(REQUEST_DOCTYPE, request_name)
    if request_access.request_level(doc) == request_access_policy.FULL:
        return values
    fields = request_fields(request_name)
    masked = request_serializer.mask_sensitive_values(values, fields, False)
    hidden = request_serializer.hidden_file_urls(values, fields, False)
    if hidden:
        masked = _strip_hidden_refs(masked, hidden)
    return masked


def _strip_hidden_refs(values, hidden):
    """A copy of ``values`` with any string that is a hidden confidential file url removed."""
    result = {}
    for key, value in (values or {}).items():
        if isinstance(value, str) and value in hidden:
            continue
        if isinstance(value, list):
            result[key] = [_strip_hidden_refs(row, hidden) if isinstance(row, dict) else row
                           for row in value]
        else:
            result[key] = value
    return result


def mask_previous_data(request_name, sections):
    """``previous_data`` (completed task responses) masked for the signed-in user (PA-055).

    The form task is completed with the full request values, so a MASKED viewer would
    otherwise read the confidential value through a previous task's response.
    """
    doc = frappe.get_doc(REQUEST_DOCTYPE, request_name)
    if request_access.request_level(doc) == request_access_policy.FULL:
        return sections
    masked = []
    for section in sections or []:
        by_key = {item.get("key"): item.get("value") for item in section.get("values", [])}
        safe = mask_request_values(request_name, by_key)
        masked.append({**section, "values": [
            {"key": item.get("key"), "label": item.get("label"), "value": safe.get(item.get("key"))}
            for item in section.get("values", [])]})
    return masked


def refresh_search_text(request_name):
    """Rebuilds `search_text` once the form entry (which can mark fields confidential) exists."""
    doc = frappe.get_doc(REQUEST_DOCTYPE, request_name)
    doc.db_set("search_text", _search_text(
        doc.name, doc.subject, _requester_name(doc.owner), doc.department, doc.project,
        json.loads(doc.values_json or "{}"), request_fields(doc.name)), update_modified=False)


def _spec_for(definition):
    """The TemplateSpec of a system template definition; None for custom request types."""
    if not definition.template_key:
        return None
    spec = templates.get(definition.template_key)
    if not spec:
        templates.throw_error("TEMPLATE_NOT_AVAILABLE")
    return spec


def company_settings(company):
    """Per-company request settings kept on Company (Desk-edited custom fields)."""
    meta = frappe.get_meta("Company")
    names = [field for field in ("asoud_request_cost_center_required", "asoud_daily_working_hours")
             if meta.has_field(field)]
    row = (frappe.db.get_value("Company", company, names, as_dict=True) if names else None) or {}
    return {"cost_center_required": bool(row.get("asoud_request_cost_center_required")),
            "daily_working_hours": float(row.get("asoud_daily_working_hours") or DEFAULT_DAILY_HOURS)}


def _employee_of(company, user):
    from asoud_erp.services.form_execution.exit import ended_employees

    employee = frappe.db.get_value("Employee", {"user_id": user, "company": company, "status": "Active"},
                                   ["name", "employee_name", "department", "branch"], as_dict=True)
    return employee if employee and not ended_employees(company, [employee.name]) else None


def effective_values(name):
    """Request values: `values_json` overlaid with what the form task was completed with.

    After a Return the requester corrects the form through the cartable; that response is
    newer than `values_json`, which only the creation and `update_request` write.
    """
    row = frappe.db.get_value(REQUEST_DOCTYPE, name,
        ["values_json", "workflow_instance", "workflow_definition"], as_dict=True)
    if not row:
        return {}
    values = json.loads(row.values_json or "{}")
    stage = form_stage_name(row.workflow_definition) if row.workflow_instance else None
    if stage:
        tasks = frappe.get_all("ASOUD Workflow Task", filters={
            "workflow_instance": row.workflow_instance, "workflow_stage": stage, "status": "Completed"},
            fields=["response_json"], order_by="completed_on asc, creation asc", limit_page_length=0)
        values.update(merge_completed_responses(tasks))
    return values


def _submit_form_task(definition, instance: str, values: dict, request_name: str) -> None:
    """Submitting the request fills the form stage when that task is the requester's own."""
    from asoud_erp.api.v1.workflow_runtime import complete_workflow_task

    task = frappe.db.get_value("ASOUD Workflow Task", {
        "workflow_instance": instance, "status": "Open", "assigned_to": frappe.session.user,
        "workflow_stage": _form_stage(definition).name}, "name")
    if task:
        # The values were validated by create_request; do not run the template rules twice.
        frappe.flags.asoud_request_form_validated = request_name
        try:
            complete_workflow_task(task, "Complete", response=values)
        finally:
            frappe.flags.asoud_request_form_validated = None


# ------------------------------------------------------------------ engine rules


def _apply_locked_defaults(fields, raw: dict, user: str) -> dict:
    """The requester field is the session user; a different value is refused."""
    result = dict(raw)
    for field in fields:
        if field.get("default_source") == "session_user" and field.get("editable") is False:
            key = field["key"]
            if result.get(key) in (None, ""):
                result[key] = user
            elif result[key] != user:
                templates.throw_error("REQUESTER_MISMATCH")
    return result


def _engine_checks(fields, values: dict, company: str, previous: dict | None) -> None:
    """Rules every form field with these attributes gets, whatever the template does on top."""
    needed = [field for field in fields if field.get("required_by_setting") or field.get("min_date")]
    if not needed:
        return
    settings = company_settings(company)
    today = getdate(nowdate())
    for field in needed:
        value = values.get(field["key"])
        rule = SETTING_RULES.get(field.get("required_by_setting"))
        if rule and settings["cost_center_required"] and value in (None, "", []):
            templates.throw_error(rule[1])
        if field.get("min_date") == "today" and value and getdate(value) < today and (
                previous is None or previous.get(field["key"]) != value):
            templates.throw_error("DATE_IN_PAST")


def _normalize(fields, raw_values, mapper):
    try:
        return normalize_form_response(fields, map_attachment_values(fields, raw_values, mapper))
    except ValueError as error:
        frappe.throw(_(str(error)))


def _parse_json(value, message: str, code: str | None = None):
    """A JSON argument given as text or already parsed; malformed text is a validation error."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        if code:
            templates.throw_error(code)
        frappe.throw(_(message))


def _pending_url(key: str) -> str:
    return PENDING_PREFIX + key


def _search_text(name, subject, requester_name, department, project, values, fields=()) -> str:
    """Sensitive values never enter the searchable text: a search must not reveal them."""
    values = request_serializer.mask_sensitive_values(values, list(fields), False)
    department_name = (frappe.db.get_value("Department", department, "department_name")
                       if department else "") or department or ""
    return request_serializer.build_search_text(
        name, subject, requester_name, department_name, project or "", request_serializer.item_rows_of(values))


def _header(spec, values: dict, subject: str, priority, required_by, project, department) -> dict:
    """Priority, required-by date, project, department and subject of the request row.

    A system template derives them from the validated values; a client value that
    conflicts is ignored. Custom request types use what the client sent.
    """
    if not spec:
        return {"subject": subject.strip(), "priority": priority, "required_by": required_by,
                "project": (project or "").strip(), "department": (department or "").strip()}
    derived = spec.denormalize(values)
    built = spec.build_subject(values) if spec.subject_mode == "generated" and spec.build_subject else subject
    if not (built or "").strip():
        built = spec.short_title or spec.title
    return {"subject": (built or "").strip(), "priority": derived.get("priority") or "Normal",
            "required_by": derived.get("required_by") or None, "project": derived.get("project") or "",
            "department": derived.get("department") or ""}


def _check_subject(subject: str) -> None:
    if not 3 <= len(subject) <= 140:
        frappe.throw(_("عنوان درخواست باید بین ۳ تا ۱۴۰ نویسه باشد."))


def _store_new_files(doc, uploads, existing_entries, removed_names):
    """Saves uploads and returns `(key -> file_url, new entries without scope)`.

    A file already attached to the request with the same name, size and content hash is
    reused, so replaying an update never duplicates it.
    """
    urls: dict[str, str] = {}
    entries: list[dict] = []
    existing = {}
    if existing_entries:
        hashes = dict(frappe.get_all("File", filters={"name": ["in", [e["name"] for e in existing_entries]]},
                                     fields=["name", "content_hash"], as_list=True))
        existing = {(e["filename"], int(e.get("size") or 0), hashes.get(e["name"])): e
                    for e in existing_entries if e["name"] not in removed_names}
    for upload in uploads:
        digest = hashlib.md5(upload.content, usedforsecurity=False).hexdigest()
        match = existing.get((upload.filename, len(upload.content), digest))
        if match:
            urls[upload.key] = match["file_url"]
            continue
        stored = files.store_uploads(doc.name, [upload])[0]
        urls[upload.key] = stored["file_url"]
        entries.append({"name": stored["name"], "filename": upload.filename, "file_url": stored["file_url"],
                        "size": stored["size"]})
    return urls, entries


def _entries_with_scopes(entries, fields, values) -> list[dict]:
    scopes = files.file_scopes(attachment_references(fields, values), {})
    return [files.entry(item["name"], item["filename"], item["file_url"], item.get("size") or 0,
                        scopes.get(item["file_url"], "general")) for item in entries]


# ------------------------------------------------------------------ status and detail


def _instance_row(instance_name):
    if not instance_name:
        return None
    return frappe.db.get_value("ASOUD Workflow Instance", instance_name,
                               ["name", "status", "current_stage", "started_by", "workflow_definition", "graph_snapshot_json"], as_dict=True)


def _status_fields(doc, instance_status, end_outcome=None) -> dict:
    key = doc.status_key or compute_status_key(instance_status, doc.status)
    return {"status": instance_status or doc.status, "display_status": doc.display_status or "",
            "status_key": key, "status_label": status_label(key, doc.display_status, instance_status),
            "status_group": group_of_status(key), "end_outcome": end_outcome}


def _has_acted(instance_name, form_stage) -> bool:
    filters = {"workflow_instance": instance_name, "status": ["in", ["Completed", "Rejected"]]}
    if form_stage:
        filters["workflow_stage"] = ["!=", form_stage]
    return bool(frappe.db.exists("ASOUD Workflow Task", filters))


def _rejection_reason(instance_name, actor=None) -> str:
    """Latest rejection comment; with ``actor`` only the one that user recorded themselves."""
    if not instance_name:
        return ""
    filters = {"workflow_instance": instance_name, "status": "Rejected"}
    if actor:
        filters["assigned_to"] = actor
    return frappe.db.get_value("ASOUD Workflow Task", filters, "comment", order_by="completed_on desc") or ""


def _return_reason(instance_name, actor=None) -> str:
    if not instance_name:
        return ""
    filters = {"workflow_instance": instance_name, "action": "Return"}
    if actor:
        filters["assigned_to"] = actor
    return frappe.db.get_value("ASOUD Workflow Task", filters, "comment", order_by="completed_on desc") or ""


def _requester_name(owner: str) -> str:
    return frappe.db.get_value("Employee", {"user_id": owner}, "employee_name") or get_fullname(owner)


def _own_open_tasks(instance_name) -> list[dict]:
    """Open tasks of this instance assigned to the signed-in user only, with their stage rows."""
    if not instance_name:
        return []
    tasks = frappe.get_all("ASOUD Workflow Task", fields=["name", "workflow_stage"], order_by="creation asc",
                           filters={"workflow_instance": instance_name, "status": "Open",
                                    "assigned_to": frappe.session.user})
    if not tasks:
        return []
    stages = {row.name: row for row in frappe.get_all(
        "ASOUD Workflow Stage", fields=["name", "stage_title", "stage_type", "config_json"],
        filters={"name": ["in", [task.workflow_stage for task in tasks]]})}
    return [{"name": task.name, "stage_title": stages[task.workflow_stage].stage_title,
             "stage_type": stages[task.workflow_stage].stage_type,
             "config_json": stages[task.workflow_stage].config_json}
            for task in tasks if task.workflow_stage in stages]


def _stage_rows(definition, instance_name) -> list:
    if not instance_name or not definition:
        return []
    stages = frappe.get_all("ASOUD Workflow Stage", filters={"workflow_definition": definition},
                            fields=["name", "stage_type", "stage_title", "sequence_no"], limit_page_length=0)
    tasks = frappe.get_all("ASOUD Workflow Task", filters={"workflow_instance": instance_name},
                           fields=["workflow_stage", "assigned_to", "status", "action", "comment", "assigned_on",
                                   "completed_on"], limit_page_length=0)
    users = list({task.assigned_to for task in tasks if task.assigned_to})
    names = {row.name: row.full_name for row in frappe.get_all(
        "User", filters={"name": ["in", users]}, fields=["name", "full_name"])} if users else {}
    return request_timeline.build_stages(stages, tasks, names)


def _detail(doc, *, include_related_files=True) -> dict:
    instance = _instance_row(doc.workflow_instance)
    instance_status = instance.status if instance else None
    end_outcome = _end_outcomes([doc.workflow_instance]).get(doc.workflow_instance) if doc.workflow_instance else None
    fields = confidential_fields(doc.name, _fields_by_name(doc.workflow_definition))
    values = effective_values(doc.name)
    stored = json.loads(doc.attachments_json or "[]")
    missing = [item["name"] for item in stored if not item.get("size")]
    sizes = dict(frappe.get_all("File", filters={"name": ["in", missing]}, fields=["name", "file_size"],
                                as_list=True)) if missing else {}
    entries = _entries_with_scopes(
        [{**item, "size": item.get("size") or sizes.get(item["name"]) or 0} for item in stored], fields, values)
    by_url = {entry["file_url"]: entry for entry in entries}
    owner = doc.owner == frappe.session.user
    running = instance_status == "Running"
    form_stage = form_stage_name(doc.workflow_definition) if instance else None
    status = _status_fields(doc, instance_status, end_outcome)
    returned = running and status["status_key"] == "returned"
    can_edit = owner and running and (returned or not _has_acted(instance.name, form_stage))
    privileged = bool(MANAGER_ROLES & set(frappe.get_roles()))
    # Approved policy (PA-055): only FULL viewers (owner, privileged manager, current
    # assignee) see confidential values and files; a previous assignee who acted (MASKED)
    # reads the request but with confidential values masked and files hidden.
    level = request_access.request_level(doc)
    can_view = level == request_access_policy.FULL
    visible_values = request_serializer.mask_sensitive_values(values, fields, can_view)
    hidden = request_serializer.hidden_file_urls(values, fields, can_view)
    entries = [entry for entry in entries if entry["file_url"] not in hidden]
    by_url = {entry["file_url"]: entry for entry in entries}
    # Approved policy (PA-055 close-out): a MASKED previous assignee sees the stage names and
    # statuses but not another actor's comment on a stage. FULL viewers are unchanged.
    stages = _stage_rows(doc.workflow_definition, doc.workflow_instance)
    if not can_view:
        for stage in stages:
            stage["comment"] = ""
        # F-6: a MASKED viewer does not read another actor's decision comment, but does read
        # the reason they recorded themselves (their own action history).
        mine = frappe.session.user
        rejection_reason = _rejection_reason(doc.workflow_instance, actor=mine)
        return_reason = _return_reason(doc.workflow_instance, actor=mine) if returned else ""
    else:
        rejection_reason = _rejection_reason(doc.workflow_instance)
        return_reason = _return_reason(doc.workflow_instance) if returned else ""
    applicant = (doc.owner, doc.requester_employee or "")
    presentation = _request_presentation(doc, instance, end_outcome)
    linked_entry, layout, submitted = None, {}, {}
    if owner and can_view:
        from asoud_erp.services.hr_form_catalog import builtin_key
        from asoud_erp.services.workflow_submission_source import values as entry_values

        link = frappe.db.get_value("ASOUD Form Entry", {"company": doc.company, "owner": doc.owner,
            "reference_doctype": REQUEST_DOCTYPE, "reference_name": doc.name}, "name",
            order_by="creation desc, name desc")
        if link:
            linked_entry = frappe.get_doc("ASOUD Form Entry", link)
            layout, submitted = entry_values(linked_entry)
            if layout.get("kind") != "Request":
                linked_entry, layout, submitted = None, {}, {}
            else:
                module = layout.get("module") or frappe.db.get_value("ASOUD Form", linked_entry.form, "module_key") or ""
                module = "Sales" if module == "Selling" else module
                presentation["module_label"] = _PERSONAL_MODULE_LABELS.get(module, module)
                if builtin_key(doc.company, linked_entry.form):
                    applicant = _applicant_key(doc.owner, submitted, doc.requester_employee)
    related = {}
    if include_related_files and owner and can_view:
        from asoud_erp.api.v1.forms import _entry_attachments

        metadata, incomplete = _entry_attachments(linked_entry, layout, submitted, doc, instance, request_files=entries)
        related = {"request_attachments": metadata, "attachments_incomplete": incomplete}
    return {
        "name": doc.name, "number": doc.name, "company": doc.company, "template_key": doc.template_key or "",
        **presentation,
        "applicant_name": _applicant_names(doc.company, {applicant}).get(applicant, "") if can_view else "",
        "template_version": doc.template_version or 0, "workflow_definition": doc.workflow_definition,
        "request_type": doc.request_type, "subject": doc.subject, "priority": doc.priority,
        "required_by": str(doc.required_by or ""), "project": doc.project or "", "department": doc.department or "",
        "owner": doc.owner, "requester_name": _requester_name(doc.owner),
        "requester_employee": doc.requester_employee or "", "creation": str(doc.creation or ""),
        "workflow_instance": doc.workflow_instance or "", **status,
        "request_id": doc.request_id, "rejection_reason": rejection_reason,
        "return_reason": return_reason,
        "can_edit": bool(can_edit), "can_cancel": bool(owner and running),
        "viewer": build_viewer(owner, _own_open_tasks(doc.workflow_instance) if running else []),
        "item_count": request_serializer.item_count(visible_values), "attachment_count": len(entries),
        "comment_count": request_comments.count_comments(doc.name, level=level),
        "values": request_serializer.with_attachment_refs(visible_values, by_url),
        "attachments": [{**file, "content_type": file.get("content_type") or files.content_type(file["filename"])}
                        for file in entries], "fields": fields, "stages": stages,
        **related,
        "native": {"doctype": doc.native_doctype or "", "name": doc.native_name or "",
                   "status": doc.native_status or "", "error": (doc.native_error or "") if privileged else ""},
        "execution": _execution(doc, instance_status, privileged, end_outcome),
        "certificate": _certificate_summary(doc),
    }


def _certificate_file(request_name):
    return frappe.db.get_value("File", {
        "attached_to_doctype": REQUEST_DOCTYPE, "attached_to_name": request_name,
        "attached_to_field": certificate_access.FIELD}, ["name", "file_name", "creation"], as_dict=True)


def _certificate_summary(doc):
    """`{number, filename, issued_on}` for a viewer who may download the certificate, else None."""
    if not certificate_permission(doc):
        return None
    row = _certificate_file(doc.name)
    return {"number": number_of(row.file_name or ""), "filename": row.file_name or "",
            "issued_on": str(row.creation)} if row else None


def _execution(doc, instance_status, privileged, end_outcome=None) -> dict:
    from asoud_erp.services import request_void as void_rules
    from asoud_erp.services import request_void_actions as void_actions

    created = doc.native_status == "Created" and doc.native_doctype and doc.native_name
    row = frappe.db.get_value(doc.native_doctype, doc.native_name, ["creation", "owner"],
                              as_dict=True) if created else None
    block = request_execution.build_execution(
        instance_status, doc.native_status, has_execution=bool(templates.get(doc.template_key)),
        error=doc.native_error, privileged=privileged, reference=doc.native_name,
        executed_on=str(row.creation) if row else "",
        executed_by_name=get_fullname(row.owner) if row and row.owner != "Administrator" else "")
    block["end_outcome"] = end_outcome
    if doc.native_status == "Needs Review":
        from asoud_erp.services import request_followup_runtime

        block["hr_review"] = request_followup_runtime.hr_review_state(doc)
    hr = "HR Manager" in frappe.get_roles()
    block["can_void"] = hr and void_rules.can_void(instance_status, doc.native_status, doc.native_name)
    voided = doc.native_status == void_rules.VOIDED
    blocked = void_actions.reissue_blocker(doc.workflow_instance) if voided else ""
    block["can_reissue"] = hr and void_rules.can_reissue_now(doc.native_status, doc.template_key, blocked)
    if voided:
        block["void"] = void_actions.last_void(doc.workflow_instance, privileged)
    return block


def _readable_request(name):
    doc = frappe.get_doc(REQUEST_DOCTYPE, name)
    conf = getattr(frappe, "conf", None) or {}
    if frappe.session.user == conf.get("asoud_workflow_service_user"):
        # The service user reads through ordinary DocType permissions, as before.
        if not doc.has_permission("read"):
            frappe.throw(_("مشاهدهٔ این درخواست برای شما مجاز نیست."), frappe.PermissionError)
        return doc
    level = request_access.request_level(doc)
    if level not in (request_access_policy.FULL, request_access_policy.MASKED):
        # A denied read is recorded (PA-055 P7) before the PermissionError rolls the
        # request back; commit=True keeps the row. Only identifiers are stored, never
        # confidential values.
        from asoud_erp.services import security_audit

        security_audit.record("request.read_denied", result="denied",
                              target_type=REQUEST_DOCTYPE, target=name,
                              company=doc.company,
                              details={"endpoint": "get_request"}, commit=True)
        frappe.throw(_("مشاهدهٔ این درخواست برای شما مجاز نیست."), frappe.PermissionError)
    return doc


# ------------------------------------------------------------------ options


def _label(doctype, name, field):
    return (frappe.db.get_value(doctype, name, field) if name else "") or name or ""


def _builtin_default(source, company, user, employee):
    if source == "today":
        return nowdate(), None
    if source == "session_user":
        return user, (employee.employee_name if employee else get_fullname(user))
    if not employee:
        return None, None
    if source == "employee_department" and employee.department:
        return employee.department, _label("Department", employee.department, "department_name")
    if source == "employee_branch" and employee.branch:
        return employee.branch, employee.branch
    return None, None


def _resolve_form_fields(fields, company, user, employee, spec, settings):
    """Fields with default_source and required_by_setting replaced by concrete values."""
    spec_defaults = spec.resolve_defaults(company, user) if spec else {}
    resolved = []
    for field in fields:
        field = dict(field)
        source = field.pop("default_source", None)
        default = spec_defaults.get(field.get("key"))
        if default:
            value, label = default.get("value"), default.get("label")
        else:
            value, label = _builtin_default(source, company, user, employee) if source else (None, None)
        if value is not None:
            field["default_value"] = value
            if label is not None:
                field["default_label"] = label
        rule = SETTING_RULES.get(field.get("required_by_setting"))
        if rule:
            field["required"] = settings["cost_center_required"]
        resolved.append(field)
    return resolved


@frappe.whitelist()
def request_options(company: str | None = None):
    require_company(company)
    filters = {"status": "Active", "readiness_status": "Ready", "target_doctype": REQUEST_DOCTYPE,
               "allow_user_submission": 1}
    if frappe.get_meta("ASOUD Workflow Definition").has_field("source_form"):
        # A definition pinned to a published Form Entry cannot be started
        # through the independent request screen.
        filters["source_form"] = ["is", "not set"]
    if company:
        filters["company"] = ["in", [company, ""]]
    rows = frappe.get_all("ASOUD Workflow Definition", filters=filters,
                          fields=["name", "workflow_code", "workflow_title", "company", "module_key", "target_doctype",
                                  "short_title", "request_category", "process_description", "icon_key",
                                  "color_hex", "show_in_request_list", "template_key", "template_version"],
                          order_by="is_system_template desc, workflow_title asc", limit_page_length=200)
    user, user_roles = frappe.session.user, frappe.get_roles()
    settings = company_settings(company)
    employee = _employee_of(company, user)
    result = []
    for row in rows:
        if not _may_submit(row["name"], user_roles):
            continue
        fields = _fields_by_name(row["name"])
        if not fields:
            continue
        spec = templates.get(row.template_key) if row.template_key else None
        if row.template_key and (not spec or not spec.available_for(company, user)):
            continue
        limits = (spec.attachments if spec else None) or {
            "max_files": files.MAX_FILES, "max_mb": 10, "extensions": list(files.DEFAULT_EXTENSIONS)}
        result.append({
            **row, "template_key": row.template_key or "", "template_version": row.template_version or 0,
            "subject_mode": spec.subject_mode if spec else "input", "subject_label": "عنوان درخواست",
            "number_prefix": spec.number_prefix if spec else "", "settings": settings, "attachments": limits,
            "fields": _resolve_form_fields(fields, company, user, employee, spec, settings)})
    return success(result)


@frappe.whitelist()
def request_field_options(company: str, field_type: str, txt: str = "", item_code: str | None = None,
                          scope: str | None = None, limit_start: int = 0, limit_page_length: int = 20):
    """Choices for User, Department, Item, UOM and System Select fields, from the ERPNext masters."""
    require_company(company)
    return success(request_lookup.search(company, field_type, txt, item_code, scope, limit_start,
                                         limit_page_length))


# ------------------------------------------------------------------ create


@frappe.whitelist(methods=["POST"])
def create_request(company: str, workflow_definition: str | None = None, subject: str = "",
                   request_id: str = "", values: str | dict = "{}", priority: str = "Normal",
                   required_by: str | None = None, project: str = "", department: str = "",
                   attachments: str | list = "[]", template_key: str | None = None):
    # `request_id` follows `subject` to keep the original positional order of this endpoint.
    require_company(company)
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
        frappe.throw(_("شناسهٔ درخواست نامعتبر است."))
    raw_values = _parse_json(values, "مقادیر درخواست نامعتبر است.")
    raw_attachments = _parse_json(attachments, "پیوست درخواست نامعتبر است.", "ATTACHMENT_INVALID")
    payload = dict(company=company, workflow=workflow_definition, subject=subject, values=raw_values,
                   attachments=raw_attachments, priority=priority, required_by=required_by,
                   project=project, department=department)
    if template_key:
        payload["template_key"] = template_key  # absent for old payloads, so their fingerprints still match
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    frappe.get_doc("User", frappe.session.user, for_update=True)
    existing = frappe.db.get_value(REQUEST_DOCTYPE, {"request_id": request_id},
        ["name", "owner", "request_fingerprint"], as_dict=True, for_update=True)
    if existing:
        if existing.owner != frappe.session.user or existing.request_fingerprint != fingerprint:
            templates.throw_error("REQUEST_ID_CONFLICT")
        return success(_detail(_readable_request(existing.name)))
    if template_key:
        workflow_definition = frappe.db.get_value("ASOUD Workflow Definition", {
            "company": company, "template_key": template_key, "status": "Active", "readiness_status": "Ready"},
            "name")
        if not workflow_definition:
            templates.throw_error("TEMPLATE_NOT_AVAILABLE")
    elif not workflow_definition:
        frappe.throw(_("یک نوع درخواست لازم است."))
    definition = _definition(workflow_definition)
    if not _may_submit(definition.name, frappe.get_roles()):
        frappe.throw(_("ثبت این نوع درخواست برای شما مجاز نیست."), frappe.PermissionError)
    if definition.company and definition.company != company:
        frappe.throw(_("شرکت گردش‌کار با شرکت درخواست هم‌خوانی ندارد."))
    spec = _spec_for(definition)
    employee = _employee_of(company, frappe.session.user)
    if spec and not (employee and spec.available_for(company, frappe.session.user)):
        templates.throw_error("EMPLOYEE_NOT_FOUND")
    if not spec:
        if priority not in HEADER_PRIORITIES:
            frappe.throw(_("اولویت درخواست نامعتبر است."))
        if required_by and getdate(required_by) < getdate(nowdate()):
            frappe.throw(_("تاریخ مهلت نمی‌تواند در گذشته باشد."))
    if not isinstance(raw_values, dict):
        frappe.throw(_("مقادیر درخواست نامعتبر است."))
    fields = _fields(definition)
    limits = files.limits_from(spec.attachments if spec else None)
    try:
        uploads = files.parse_uploads(raw_attachments, **limits)
    except files.AttachmentError as error:
        templates.throw_error("ATTACHMENT_INVALID", str(error))
    known = {upload.key for upload in uploads}

    def pending_reference(value):
        if not isinstance(value, str) or value not in known:
            templates.throw_error("ATTACHMENT_INVALID", "فیلد پیوست باید به یک فایل بارگذاری‌شده اشاره کند.")
        return _pending_url(value)

    raw_values = _apply_locked_defaults(fields, raw_values, frappe.session.user)
    normalized = _normalize(fields, raw_values, pending_reference)
    _engine_checks(fields, normalized, company, None)
    validate_link_values(fields, normalized, company)
    if spec:
        normalized = spec.validate(templates.ValidationContext(
            company=company, user=frappe.session.user, employee=employee.name, values=normalized, fields=fields,
            is_update=False, previous=None, definition=definition.name))
    header = _header(spec, normalized, subject, priority, required_by, project, department)
    if not spec:
        for doctype, value in (("Project", header["project"]), ("Department", header["department"])):
            if value and (not frappe.has_permission(doctype, "read", value)
                          or frappe.db.get_value(doctype, value, "company") != company):
                frappe.throw(_("زمینهٔ درخواست نامعتبر یا در دسترس نیست."), frappe.PermissionError)
    _check_subject(header["subject"])
    # Anyone who may submit creates their own request; access is decided by roles and company above.
    doc = frappe.get_doc({
        "doctype": REQUEST_DOCTYPE, "company": company,
        "workflow_definition": definition.name, "request_type": definition.workflow_title,
        "subject": header["subject"], "priority": header["priority"], "required_by": header["required_by"],
        "project": header["project"], "department": header["department"],
        "values_json": json.dumps(normalized, ensure_ascii=False),
        "attachments_json": "[]", "status": "Submitted", "status_key": "submitted",
        "owner": frappe.session.user, "request_id": request_id, "request_fingerprint": fingerprint,
        "template_key": definition.template_key or "", "template_version": definition.template_version or 0,
        "requester_employee": employee.name if employee else None,
    }).insert(ignore_permissions=True)
    urls, entries = _store_new_files(doc, uploads, [], set())
    final = map_attachment_values(fields, normalized, lambda value: urls[value[len(PENDING_PREFIX):]])
    references = attachment_references(fields, final)
    scopes = files.file_scopes(references, {})
    doc.values_json = json.dumps(final, ensure_ascii=False)
    doc.attachments_json = json.dumps([
        files.entry(item["name"], item["filename"], item["file_url"], item["size"],
                    scopes.get(item["file_url"], "general")) for item in entries], ensure_ascii=False)
    doc.search_text = _search_text(doc.name, doc.subject, employee.employee_name if employee else
                                   get_fullname(frappe.session.user), doc.department, doc.project, final, fields)
    doc.save(ignore_permissions=True)
    result = start_workflow_instance(definition=definition.name, subject=doc.subject,
                                     reference_doctype=doc.doctype, reference_name=doc.name)
    instance = result.get("data", {}).get("name", "")
    doc.workflow_instance = instance
    doc.save(ignore_permissions=True)
    if instance:
        _submit_form_task(definition, instance, final, doc.name)
    doc.reload()
    return success(_detail(doc))


# ------------------------------------------------------------------ change and cancel


def _own_running_request(name, not_editable_code: bool = False, *, lock_instance=False):
    if lock_instance:
        from asoud_erp.services.workflow_wait import lock_for_cancellation

        instance = lock_for_cancellation(name)
    doc = frappe.get_doc(REQUEST_DOCTYPE, name, for_update=True)
    if doc.owner != frappe.session.user:
        frappe.throw(_("فقط درخواست‌کننده می‌تواند این درخواست را تغییر دهد."), frappe.PermissionError)
    require_company(doc.company)
    if lock_instance:
        if instance and instance.name != doc.workflow_instance:
            frappe.throw('اجرای درخواست تغییر کرده است؛ صفحه را تازه کنید.')
    else:
        instance = (frappe.get_doc("ASOUD Workflow Instance", doc.workflow_instance)
                    if doc.workflow_instance else None)
    if not instance or instance.status != "Running":
        if not_editable_code:
            templates.throw_error("REQUEST_NOT_EDITABLE")
        frappe.throw(_("فقط درخواستی که در جریان است قابل تغییر است."))
    return doc, instance


def _activity(instance, action: str, comment: str = "", before: dict | None = None,
              after: dict | None = None, labels: dict | None = None) -> None:
    row = {
        "doctype": "ASOUD Workflow Activity", "workflow_instance": instance.name,
        "workflow_stage": instance.current_stage, "actor": frappe.session.user,
        "action": action, "comment": comment[:1000], "created_on": now_datetime(),
    }
    if before or after:
        row["change_json"] = json.dumps({"before": before or {}, "after": after or {}, "labels": labels or {}},
                                        ensure_ascii=False)
    frappe.get_doc(row).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def cancel_request(name: str, reason: str = ""):
    """The requester withdraws a request that is still in progress."""
    doc, instance = _own_running_request(name, lock_instance=True)
    frappe.db.set_value("ASOUD Workflow Task", {"workflow_instance": instance.name, "status": "Open"},
                        "status", "Cancelled", update_modified=False)
    # A withdrawn request must not still fire a queued automatic action in the background.
    from asoud_erp.services.automatic_action_runtime import cancel as cancel_queued_actions

    cancel_queued_actions(instance)
    instance.status = "Cancelled"
    instance.completed_on = now_datetime()
    instance.save(ignore_permissions=True)
    _activity(instance, "Cancelled", (reason or "").strip())
    doc.db_set("status", "Cancelled")
    doc.reload()
    return success(_detail(doc))


def _json_list(value, message, code=None):
    parsed = _parse_json(value, message, code)
    if not isinstance(parsed, list):
        if code:
            templates.throw_error(code)
        frappe.throw(_(message))
    return parsed


@frappe.whitelist(methods=["POST"])
def update_request(name: str, subject: str = "", values: str | dict = "{}", attachments: str | list = "[]",
                   remove_attachments: str | list = "[]"):
    """The requester edits a request until someone else has acted on it.

    `attachments` adds inline files; `remove_attachments` lists File names of this request
    to delete (form values pointing at them are cleared). An attachment key missing from
    `values` keeps its stored file. The form stage's response is updated too, so later
    stages see the corrected values.
    """
    doc, instance = _own_running_request(name, not_editable_code=True, lock_instance=True)
    definition = frappe.get_doc("ASOUD Workflow Definition", doc.workflow_definition)
    form_stage = _form_stage(definition)
    resubmit = doc.status_key == "returned"
    if resubmit:
        # A returned request is edited once: the owner's re-opened form task is what lets them in.
        form_task = frappe.db.get_value("ASOUD Workflow Task", {
            "workflow_instance": instance.name, "workflow_stage": form_stage.name, "status": "Open",
            "assigned_to": frappe.session.user}, "name")
        if not form_task:
            templates.throw_error("REQUEST_NOT_EDITABLE")
    elif _has_acted(instance.name, form_stage.name):
        templates.throw_error("REQUEST_NOT_EDITABLE")
    spec = _spec_for(definition)
    raw = _parse_json(values, "مقادیر درخواست نامعتبر است.")
    if not isinstance(raw, dict):
        frappe.throw(_("مقادیر درخواست نامعتبر است."))
    fields = json.loads(form_stage.config_json or "{}").get("form_fields", [])
    previous = effective_values(doc.name)
    stored = json.loads(doc.attachments_json or "[]")
    by_name = {item["name"]: item for item in stored}
    remove = set(str(item) for item in _json_list(remove_attachments, "فهرست پیوست‌ها نامعتبر است.", "ATTACHMENT_INVALID"))
    for file_name in remove - set(by_name):
        # Already removed by an earlier attempt is fine; any other File is not this request's.
        if frappe.db.exists("File", file_name):
            templates.throw_error("ATTACHMENT_INVALID")
    removed_urls = {by_name[file_name]["file_url"] for file_name in remove if file_name in by_name}
    kept = [item for item in stored if item["name"] not in remove]
    limits = files.limits_from(spec.attachments if spec else None)
    try:
        uploads = files.parse_uploads(
            _json_list(attachments, "پیوست درخواست نامعتبر است.", "ATTACHMENT_INVALID"), **{**limits, "max_files": 10 ** 6},
            existing_bytes=sum(int(item.get("size") or 0) for item in kept))
        total_after = len(kept) + len(uploads)
        if total_after > limits["max_files"]:
            raise files.AttachmentError(f"حداکثر {limits['max_files']} پیوست مجاز است.")
    except files.AttachmentError as error:
        templates.throw_error("ATTACHMENT_INVALID", str(error))
    known = {upload.key for upload in uploads}
    allowed_urls = {item["file_url"] for item in kept}
    attachment_keys = {field["key"] for field in fields if field.get("type") == "Attachment"}
    merged = {**raw, **{key: previous.get(key) for key in attachment_keys if key not in raw}}
    merged = _apply_locked_defaults(fields, merged, doc.owner)
    merged = map_attachment_values(fields, merged, lambda value: None if value in removed_urls else value)
    for field in fields:
        if field.get("type") == "Attachment" and field.get("required") and not merged.get(field["key"]):
            templates.throw_error("ATTACHMENT_INVALID", "فایل الزامی نمی‌تواند حذف شود.")

    def update_reference(value):
        if isinstance(value, str) and value in known:
            return _pending_url(value)
        if not isinstance(value, str) or value not in allowed_urls:
            templates.throw_error("ATTACHMENT_INVALID", "فیلد پیوست باید به یک فایل این درخواست اشاره کند.")
        return value

    normalized = _normalize(fields, merged, update_reference)
    _engine_checks(fields, normalized, doc.company, previous)
    validate_link_values(fields, normalized, doc.company)
    employee = _employee_of(doc.company, doc.owner)
    if spec:
        normalized = spec.validate(templates.ValidationContext(
            company=doc.company, user=doc.owner, employee=employee.name if employee else None,
            values=normalized, fields=fields, is_update=True, previous=previous, request_name=doc.name,
            definition=definition.name))
    linked_name = frappe.db.get_value("ASOUD Form Entry", {"company": doc.company, "owner": doc.owner,
        "reference_doctype": REQUEST_DOCTYPE, "reference_name": doc.name}, "name",
        order_by="creation desc, name desc")
    if linked_name and not resubmit:
        from asoud_erp.api.v1 import forms
        from asoud_erp.services.workflow_submission_source import values as entry_values

        entry = frappe.get_doc("ASOUD Form Entry", linked_name)
        schema, original = entry_values(entry)
        mapping = forms._legacy_edit_mapping(schema, doc, instance)
        if mapping:
            proposed = forms._mapped_request_values(schema, original, normalized, mapping)
            checked = forms._check_submission_values(frappe.get_doc("ASOUD Form", entry.form), schema, proposed)
            for key, target in mapping.items():
                normalized[target] = checked.get(key)
    subject = (subject or "").strip() or doc.subject
    header = _header(spec, normalized, subject, doc.priority, doc.required_by, doc.project, doc.department)
    _check_subject(header["subject"])
    urls, added = _store_new_files(doc, uploads, stored, remove)
    final = map_attachment_values(
        fields, normalized, lambda value: urls[value[len(PENDING_PREFIX):]] if value.startswith(PENDING_PREFIX)
        else value)
    doc.subject = header["subject"]
    if spec:
        doc.priority, doc.required_by = header["priority"], header["required_by"]
        doc.project, doc.department = header["project"], header["department"]
    doc.values_json = json.dumps(final, ensure_ascii=False)
    doc.attachments_json = json.dumps(_entries_with_scopes(
        [{**item, "size": item.get("size") or 0} for item in kept] + added, fields, final), ensure_ascii=False)
    flagged = confidential_fields(doc.name, fields)
    doc.search_text = _search_text(doc.name, doc.subject, _requester_name(doc.owner), doc.department,
                                   doc.project, final, flagged)
    doc.save(ignore_permissions=True)
    instance.subject = doc.subject
    instance.save(ignore_permissions=True)
    task = frappe.db.get_value("ASOUD Workflow Task", {
        "workflow_instance": instance.name, "workflow_stage": form_stage.name,
        "status": "Completed"}, "name", order_by="completed_on desc")
    if task and not resubmit:
        frappe.db.set_value("ASOUD Workflow Task", task, "response_json",
                            json.dumps(final, ensure_ascii=False))
    files.delete_files([file_name for file_name in remove if file_name in by_name])
    if resubmit:
        changes = request_resubmit.diff_values(previous, final, flagged)
        _activity(instance, "Resubmitted", before={row["key"]: row["before"] for row in changes},
                  after={row["key"]: row["after"] for row in changes},
                  labels={row["key"]: row["label"] for row in changes})
        # The flow restarts at the first stage after the form; earlier decisions stay in the history.
        _submit_form_task(definition, instance.name, final, doc.name)
    else:
        changes = request_resubmit.diff_values(previous, final, flagged)
        _activity(instance, "Edited", before={row["key"]: row["before"] for row in changes},
                  after={row["key"]: row["after"] for row in changes},
                  labels={row["key"]: row["label"] for row in changes})
    doc.reload()
    return success(_detail(doc))


# ------------------------------------------------------------------ list and detail


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _names(doctype, names, field, key="name"):
    names = sorted({name for name in names if name})
    if not names:
        return {}
    return {row[key]: row[field] for row in frappe.get_all(
        doctype, filters={key: ["in", names]}, fields=[key, field], limit_page_length=0)}


def _list_item(row, instance_status, owner_names, labels, reasons, end_outcome=None):
    values = json.loads(row.values_json or "{}")
    key = row.status_key or compute_status_key(instance_status, row.status)
    request_row = {**row, "rejection_reason": reasons.get(row.workflow_instance, ""), "_labels": labels}
    spec = templates.get(row.template_key) if row.template_key else None
    try:
        summary = spec.summarize(values, request_row) if spec else request_serializer.default_summary(
            values, request_row, labels)
    except (KeyError, TypeError, ValueError):
        summary = request_serializer.default_summary(values, request_row, labels)
    summary.setdefault("rejection_reason", request_row["rejection_reason"])
    return {
        "name": row.name, "number": row.name, "company": row.company,
        "workflow_definition": row.workflow_definition, "request_type": row.request_type,
        "template_key": row.template_key or "", "subject": row.subject, "priority": row.priority,
        "required_by": str(row.required_by or ""), "project": row.project or "",
        "department": row.department or "", "workflow_instance": row.workflow_instance or "",
        "status": instance_status or row.status, "display_status": row.display_status or "",
        "status_key": key, "status_label": status_label(key, row.display_status, instance_status),
        "status_group": group_of_status(key), "end_outcome": end_outcome, "request_id": row.request_id, "owner": row.owner,
        "requester_name": owner_names.get(row.owner) or get_fullname(row.owner),
        "creation": str(row.creation or ""), "item_count": request_serializer.item_count(values),
        "attachment_count": len(json.loads(row.attachments_json or "[]")), "summary": summary,
        "native_status": row.native_status or "",
    }


@frappe.whitelist()
def list_my_requests(company: str | None = None, template_key: str | None = None, status_group: str = "all",
                     search: str = "", priority: str | None = None, date_from: str | None = None,
                     date_to: str | None = None, limit_start: int = 0, limit_page_length: int = 50,
                     workspace: int = 0, module_key: str = "", type_key: str = "",
                     exact_status: str = "", sort_order: str = "newest",
                     valid_on: str | None = None, document_id: str | None = None, cursor: str | None = None):
    """The caller's own requests, newest first, filtered and paginated in SQL.

    `date_from`/`date_to` bound the request date (creation). `meta.counts` ignores `status_group`.
    """
    require_company(company)
    if workspace == 2:
        return _my_document_workspace(company, status_group, search, module_key, type_key,
                                      exact_status, sort_order, limit_start, limit_page_length,
                                      date_from, date_to, valid_on, document_id)
    if workspace == 1:
        return _my_request_workspace(company, status_group, search, module_key, type_key,
                                     exact_status, sort_order, limit_start, limit_page_length, cursor, date_from, date_to)
    if status_group not in ("all", *GROUP_NAMES):
        frappe.throw(_("گروه وضعیت نامعتبر است."))
    if priority and priority not in PRIORITY_LABELS:
        frappe.throw(_("اولویت درخواست نامعتبر است."))
    try:
        start = max(0, int(limit_start))
        length = max(1, min(int(limit_page_length), LIST_MAX_PAGE_LENGTH))
    except (TypeError, ValueError):
        frappe.throw(_("شمارهٔ صفحه نامعتبر است."))
    filters = [["owner", "=", frappe.session.user]]
    if company:
        filters.append(["company", "=", company])
    if template_key:
        filters.append(["template_key", "=", template_key])
    if priority:
        filters.append(["priority", "=", priority])
    if (search or "").strip():
        filters.append(["search_text", "like", _like(search.strip())])
    if date_from:
        filters.append(["creation", ">=", f"{getdate(date_from)} 00:00:00"])
    if date_to:
        filters.append(["creation", "<=", f"{getdate(date_to)} 23:59:59"])
    grouped = frappe.get_all(REQUEST_DOCTYPE, filters=filters, fields=["status_key", "count(name) as total"],
                             group_by="status_key", limit_page_length=0)
    counts = tab_counts({row["status_key"] or "submitted": row["total"] for row in grouped})
    page_filters = filters + ([["status_key", "in", group_keys(status_group)]] if status_group != "all" else [])
    rows = frappe.get_all(
        REQUEST_DOCTYPE, filters=page_filters,
        fields=["name", "company", "workflow_definition", "request_type", "subject", "priority", "required_by",
                "project", "department", "workflow_instance", "status", "display_status", "request_id", "owner",
                "creation", "template_key", "status_key", "values_json", "attachments_json", "native_status"],
        order_by="creation desc, name desc", limit_start=start, limit_page_length=length)
    instances = [row.workflow_instance for row in rows if row.workflow_instance]
    instance_status = _names("ASOUD Workflow Instance", instances, "status")
    end_outcomes = _end_outcomes(instances)
    owner_names = _names("Employee", [row.owner for row in rows], "employee_name", key="user_id")
    summary_values = [json.loads(row.values_json or "{}") for row in rows]
    labels = {
        "department": _names("Department", [row.department for row in rows] + [
            value.get("org_unit") for value in summary_values], "department_name"),
        "project": _names("Project", [row.project for row in rows] + [
            value.get("project") for value in summary_values], "project_name"),
        "branch": {value.get("location"): value.get("location") for value in summary_values
                   if value.get("location")},
    }
    reasons = {}
    if instances:
        reasons = {key: item["comment"] or "" for key, item in request_serializer.first_per_key(
            frappe.get_all("ASOUD Workflow Task", filters={"workflow_instance": ["in", instances],
                                                           "status": "Rejected"},
                           fields=["workflow_instance", "comment"], order_by="completed_on desc",
                           limit_page_length=0), "workflow_instance").items()}
    data = [_list_item(row, instance_status.get(row.workflow_instance), owner_names, labels, reasons, end_outcomes.get(row.workflow_instance))
            for row in rows]
    return success(data, meta={"total": counts[status_group], "limit_start": start,
                               "limit_page_length": length, "counts": counts})


_PERSONAL_MODULE_LABELS = {
    "HR": "منابع انسانی", "Finance": "مالی", "Purchase": "خرید", "Sales": "فروش",
    "Stock": "انبار", "Admin": "اداری", "IT": "فناوری اطلاعات", "General": "عمومی",
    "Manufacturing": "تولید", "Projects": "پروژه‌ها",
}


def _workspace_search(value):
    from asoud_erp.services.digits import to_ascii_digits

    return to_ascii_digits(str(value or "")).translate(str.maketrans({
        "ي": "ی", "ى": "ی", "ك": "ک", "\u200c": " ", "\u0640": "",
    })).casefold()


_DOCUMENT_STATUSES = {
    "draft": "پیش‌نویس", "issuing": "در حال صدور", "issued": "صادر شده", "rejected": "رد شده",
    "expired": "منقضی", "voided": "باطل شده",
}


def _document_workflow_data(request_name, company):
    if not request_name:
        return {"stages": []}
    try:
        request = _readable_request(request_name)
        if request.company == company and request.workflow_instance:
            stages = [{key: stage[key] for key in ("title", "status", "assignee_names", "completed_on")}
                      for stage in _stage_rows(request.workflow_definition, request.workflow_instance)]
            result = {"stages": stages}
            from asoud_erp.api.v1.workflow_runtime import _assert_instance_access

            instance = frappe.get_doc("ASOUD Workflow Instance", request.workflow_instance)
            _assert_instance_access(instance)
            result["workflow_instance"] = instance.name
            return result
    except (frappe.DoesNotExistError, frappe.PermissionError):
        pass
    return {"stages": []}


def _specialist_document_date(value):
    """Specialist snapshots contain either ISO dates or their Jalali print date."""
    if not value or value == "—":
        return ""
    from asoud_erp.services.jalali import jalali_to_gregorian

    value = str(value).strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    try:
        parts = value.split("/")
        if len(parts) == 3 and int(parts[0]) < 1700:
            return jalali_to_gregorian(*map(int, parts)).isoformat()
        return getdate(value[:10]).isoformat()
    except (ValueError, TypeError, frappe.ValidationError):
        return ""


def _workspace_name_batches(doctype, filters, fields):
    """Stable database keyset across one permission-scoped source."""
    last = None
    while True:
        query = dict(filters)
        if last is not None:
            query["name"] = [">", last]
        batch = frappe.get_all(doctype, filters=query, fields=fields,
            order_by="name asc", limit_page_length=_WORKSPACE_DB_BATCH)
        if not batch:
            break
        yield batch
        if len(batch) < _WORKSPACE_DB_BATCH or "name" in filters:
            break
        last = batch[-1].name


def _specialist_entry_batches(company, doctype, employee, name):
    last = ""
    while True:
        batch = frappe.db.sql("""
            select name, creation, values_json
            from `tabASOUD Form Entry`
            where company=%s and reference_doctype=%s
              and json_value(values_json, '$.employee')=%s
              and lower(json_value(values_json, '$.status')) in ('final', 'voided', 'cancelled', 'rejected')
              and (%s='' or name=%s) and name > %s
            order by name asc limit %s
        """, (company, doctype, employee, name, name, last, _WORKSPACE_DB_BATCH), as_dict=True)
        if not batch:
            break
        yield from batch
        if len(batch) < _WORKSPACE_DB_BATCH or name:
            break
        last = batch[-1].name


def _personal_specialist_documents(company, employee, detail_id, common, today):
    """Read issued specialist snapshots through the existing personal-file grant.

    Never use entry owner as the beneficiary. Drafts created by HR are not
    personal documents. Financial documents retain the original payroll policy.
    """
    from asoud_erp.api.v1 import employment_certificates, hiring_orders, personnel
    from asoud_erp.api.v1 import personnel_introduction_letters, salary_change_orders
    from asoud_erp.services import erp_documents
    from asoud_erp.services.hr_document_print import final_letterhead
    from asoud_erp.services.salary_setup_templates import permitted

    try:
        personnel._employee_subject(employee.name)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        return

    families = {
        "certificate_direct": (employment_certificates.CERT_DOCTYPE, "employment_certificate", "گواهی اشتغال به کار"),
        "introduction": (personnel_introduction_letters.INTRO_DOCTYPE, "introduction", "معرفی‌نامه پرسنل"),
        "hiring": ("ASOUD Hiring Order", "hiring", "حکم استخدام"),
        "salary": ("ASOUD Salary Change Order", "salary", "حکم تغییر حقوق و مزایا"),
    }
    selected = detail_id.split(":", 1)[0] if detail_id else None
    if selected and selected not in families:
        return
    can_salary = salary_change_orders._permissions(company)["view"] and permitted(company, "Salary Structure Assignment", "read")
    if can_salary:
        try:
            salary_change_orders._require_order_employee(company, employee.name)
        except frappe.PermissionError:
            can_salary = False
    can_hiring_payroll = erp_documents.has_roles(hiring_orders.PAYROLL_ROLES, company)
    for source, (doctype, type_key, title) in families.items():
        if (selected and selected != source) or (source == "salary" and not can_salary):
            continue
        name = detail_id.split(":", 1)[1] if detail_id else ""
        entries = _specialist_entry_batches(company, doctype, employee.name, name)
        for entry in entries:
            try:
                data = json.loads(entry.values_json or "{}")
            except (TypeError, ValueError):
                continue
            if (not isinstance(data, dict) or data.get("employee") != employee.name
                    or not data.get("number") or data["number"] == "—"):
                continue
            issued = _specialist_document_date(data.get("issue_date"))
            valid_from = _specialist_document_date(data.get("effective_date"))
            valid_to = _specialist_document_date(data.get("validity_date"))
            state = ("voided" if str(data.get("status", "")).lower() in {"voided", "cancelled"}
                     else "rejected" if str(data.get("status", "")).lower() == "rejected"
                     else "expired" if valid_to and getdate(valid_to) < today else "issued")
            # An original hiring order includes payroll; without the payroll
            # grant, expose its non-financial metadata but not a misleading PDF.
            has_print = state in {"issued", "expired"} and (source != "hiring" or can_hiring_payroll)
            detail = {}
            if detail_id:
                detail.update(_document_workflow_data(data.get("workflow_request"), company))
                template = data.get("template_snapshot") or {}
                detail["template_version"] = data.get("template_version") or template.get("revision")
                detail["document_revision"] = data.get("revision")
                if has_print:
                    if source == "certificate_direct":
                        detail["print_html"] = employment_certificates._certificate_response(data, company)["data"].get("print_html", "")
                    elif source == "introduction":
                        head, _ = final_letterhead(data, "letterhead_snapshot")
                        detail["print_html"] = personnel_introduction_letters._build_print_html(data, head, True)
                    elif source == "hiring":
                        data["company"] = company
                        data["company_name"] = frappe.db.get_value("Company", company, "company_name") or company
                        head, _ = final_letterhead(data, "letterhead_snapshot")
                        detail["print_html"] = hiring_orders.format_hiring_order_print(data, letterhead_html=head)
                    else:
                        detail["print_html"] = salary_change_orders.print_salary_change_order(entry.name)["data"].get("html", "")
            yield {**common, "name": f"{source}:{entry.name}", "subject": title,
                   "request_type": title, "type_key": type_key, "status_key": state,
                   "status_label": _DOCUMENT_STATUSES[state], "display_number": str(data["number"]),
                   "creation": str(entry.creation), "issued_on": issued,
                   "valid_from": valid_from, "valid_to": valid_to,
                   "native_name": entry.name, "source": source, "filename": "",
                   "has_print": has_print, **detail}



def _personal_document_rows(company, document_id=None):
    """Project existing self-service sources; authorship alone is never a grant."""
    from asoud_erp.api.v1 import personnel, personnel_file
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.person_identity import employee_code

    if not company:
        frappe.throw(_("انتخاب دفتر کار الزامی است."), frappe.PermissionError)
    user = frappe.session.user
    links = live_employee_links(user, company)
    if len(links) != 1:
        return
    employee = links[0]
    today = getdate()
    common = {"module_key": "HR", "module_label": "منابع انسانی",
              "beneficiary": employee.employee_name,
              "personnel_code": employee_code(company, employee.name) or "", "needs_action": False}
    profile = frappe.db.get_value("ASOUD Party Profile", {"employee": employee.name, "company": company}, "name")
    can_read_contracts = False
    if profile and (not document_id or document_id.startswith("contract:")):
        try:
            personnel._person(profile)
            can_read_contracts = personnel.can_read_personnel_contract(company, user)
        except frappe.PermissionError:
            pass
    if can_read_contracts:
        contract_id = document_id.removeprefix("contract:") if document_id else None
        if contract_id:
            contract_batches = (personnel_file._contracts(employee, today, include_cancelled=True,
                                                          detail_name=contract_id),)
        else:
            contract_batches = (personnel_file._contracts(employee, today, include_cancelled=True,
                workspace_names=[row.name for row in batch])
                for batch in _workspace_name_batches("Contract", {"party_type": "Employee",
                    "party_name": employee.name, "docstatus": ["<=", 2]}, ["name"]))
        for item in (item for batch in contract_batches for item in batch):
            name = item["name"]
            key = f"contract:{name}"
            if document_id and document_id != key:
                continue
            offices = personnel_file._contract_offices(name)
            if offices and offices != {company}:
                continue
            issued = item["docstatus"] == 1 and (item["issuance_state"] == "final" or item["is_signed"])
            # The personal-file contract policy is used only for issued records
            # with unambiguous office provenance. Drafts and legacy/void records
            # require actual native read permission in addition.
            if (not offices or not issued) and not frappe.has_permission("Contract", "read", doc=name):
                continue
            state = ("voided" if item["docstatus"] == 2
                     else "expired" if issued and item["end_date"] and getdate(item["end_date"]) < today
                     else "issued" if issued
                     else "issuing" if item["docstatus"] == 1 or item["issuance_state"] in {"pending", "in_progress"}
                     else "rejected" if item["issuance_state"] == "rejected" else "draft")
            type_key, title = (("addendum", "الحاقیه قرارداد کار") if item["amendment"]
                else ("renewal", "تمدید قرارداد کار") if item["renewal"] else ("contract", "قرارداد کار"))
            yield {**common, "name": key, "subject": title, "request_type": title, "type_key": type_key,
                   "status_key": state, "status_label": _DOCUMENT_STATUSES[state],
                   "display_number": item["number"] or "", "creation": item["registered_on"] or item["creation"],
                   "issued_on": item["issued_on"],
                   "signed_on": item["signed_on"], "valid_from": item["start_date"], "valid_to": item["end_date"],
                   "native_name": name, "source": "contract", "contract_type": item["contract_type"],
                   "filename": item["file"]["filename"] if item["file"] else "",
                   **({"terms": item["terms"], "template_version": item.get("template_version"),
                       "last_modified": item.get("modified"),
                       **_document_workflow_data(item["workflow_request"], company)}
                      if document_id else {})}
    if not document_id or document_id.startswith("certificate:"):
        # A versioned form may not have a classic template_key. The actual
        # result and the canonical private attachment identify the issued PDF.
        filters = {"company": company, "requester_employee": employee.name,
                   "native_doctype": "File", "native_status": "Created"}
        if document_id:
            filters["name"] = document_id.removeprefix("certificate:")
        batches = _workspace_name_batches(REQUEST_DOCTYPE, filters,
            ["name", "owner", "company", "creation", "native_name"])
        for row in (row for batch in batches for row in batch):
            if not certificate_permission(row):
                continue
            file = _certificate_file(row.name)
            if (not file or file.name != row.native_name or not (file.file_name or "").endswith(".pdf")
                    or not frappe.db.get_value("File", file.name, "is_private")):
                continue
            title = "گواهی اشتغال به کار"
            yield {**common, "name": f"certificate:{row.name}", "subject": title, "request_type": title,
                   "type_key": "employment_certificate", "status_key": "issued",
                   "status_label": _DOCUMENT_STATUSES["issued"], "display_number": number_of(file.file_name),
                   "creation": str(row.creation), "issued_on": str(file.creation),
                   "native_name": row.name, "source": "certificate", "filename": file.file_name,
                   **(_document_workflow_data(row.name, company) if document_id else {})}
    yield from _personal_specialist_documents(company, employee, document_id, common, today)


def _my_document_workspace(company, group, search, module, type_key, exact, order, offset, length,
                           date_from, date_to, valid_on, document_id):
    if (group not in {"all", "processing", "correction", "resolved"} or order not in {"newest", "oldest"}
            or exact not in {"", *_DOCUMENT_STATUSES}):
        frappe.throw(_("فیلتر سند نامعتبر است."))
    rows = _personal_document_rows(company, document_id)
    if document_id:
        rows = list(rows)
        if not rows:
            frappe.throw(_("سند در دسترس نیست."), frappe.PermissionError)
        return success(rows, meta={"workspace": 2})
    offset, length = max(0, int(offset)), max(1, min(int(length), LIST_MAX_PAGE_LENGTH))
    start, end, valid = [getdate(day) if day else None for day in (date_from, date_to, valid_on)]
    if start and end and start > end:
        frappe.throw(_("بازهٔ تاریخ سند نامعتبر است."))
    terms = _workspace_search(search).split()
    counts = dict.fromkeys(("all", "processing", "correction", "resolved"), 0)
    options = {}
    total = 0

    def filtered():
        nonlocal total
        for row in rows:
            status = row["status_key"]
            groups = {"all"}
            if status in {"draft", "issuing"}:
                groups.add("processing")
            if status in {"issued", "expired", "rejected", "voided"}:
                groups.add("resolved")
            if row["needs_action"]:
                groups.add("correction")
            options[(row["module_key"], row["type_key"])] = {
                key: row[key] for key in ("module_key", "module_label", "type_key", "request_type")}
            if ((module and row["module_key"] != module)
                    or (type_key and row["type_key"] != type_key) or (exact and status != exact)):
                continue
            issued = getdate(row["issued_on"][:10]) if row.get("issued_on") else None
            if (start and (not issued or issued < start)) or (end and (not issued or issued > end)):
                continue
            if valid and (not (row.get("valid_from") or row.get("valid_to"))
                    or (row.get("valid_from") and getdate(row["valid_from"]) > valid)
                    or (row.get("valid_to") and getdate(row["valid_to"]) < valid)):
                continue
            haystack = _workspace_search(" ".join(row[k] or "" for k in (
                "subject", "request_type", "display_number", "module_key", "module_label")))
            if all(term in haystack for term in terms):
                for key in groups:
                    counts[key] += 1
                if group in groups:
                    total += 1
                    yield row
    from heapq import nlargest, nsmallest

    select = nlargest if order == "newest" else nsmallest
    visible = select(offset + length, filtered(),
        key=lambda row: (row.get("issued_on") or row["creation"], row["name"]))
    return success(visible[offset:offset + length], meta={
        "total": total, "counts": counts, "filter_options": list(options.values()),
        "status_options": _DOCUMENT_STATUSES, "workspace": 2,
        "limit_start": offset, "limit_page_length": length})


def _applicant_key(owner, values, employee=None):
    subject = values.get("applicant_employee")
    return owner, (subject if isinstance(subject, str) and subject else employee or "")


def _applicant_names(company, subjects):
    ids = {employee for _, employee in subjects if employee}
    owners = {owner for owner, employee in subjects if owner and not employee}
    named = {row.name: row.employee_name for row in frappe.get_all(
        "Employee", filters={"company": company, "name": ["in", sorted(ids)]},
        fields=["name", "employee_name"], limit_page_length=0)} if ids else {}
    by_user = {}
    if owners:
        for row in frappe.get_all("Employee", filters={"company": company, "user_id": ["in", sorted(owners)]},
                                  fields=["user_id", "employee_name"], limit_page_length=0):
            by_user.setdefault(row.user_id, []).append(row.employee_name)
    # Never substitute the recorder for a missing or foreign explicit reference.
    return {(owner, employee): ((named.get(employee) or "") if employee else
            ((by_user[owner][0] or "") if len(by_user.get(owner, ())) == 1 else ""))
            for owner, employee in subjects}


def _display_tracking_number(name):
    import re

    match = re.fullmatch(r"([A-Z][A-Z0-9-]*)-(\d{4})-(\d{4,})", name or "")
    if match:
        prefix, year, serial = match.groups()
        return f"{year}/{serial} · {prefix}"
    return name if re.fullmatch(r"REQ-\d{5,}", name or "") else ""


def _request_presentation(doc, instance, end_outcome):
    from asoud_erp.services.workflow_graph_snapshot import stage_for

    state = instance.status if instance else doc.status
    status = doc.status_key or compute_status_key(state if instance else None, doc.status)
    spec = templates.get(doc.template_key) if doc.template_key else None
    execution = request_execution.build_execution(state, doc.native_status, has_execution=bool(spec))
    key, lane = _workspace_status(status, state, execution=execution["state"], stopped=end_outcome == "Stopped")
    module = frappe.db.get_value("ASOUD Workflow Definition", doc.workflow_definition, "module_key") or ""
    module = "Sales" if module == "Selling" else module
    stage = stage_for(instance, instance.current_stage) if instance and instance.current_stage else None
    return {"display_number": _display_tracking_number(doc.name), "module_label": _PERSONAL_MODULE_LABELS.get(module, module),
            "workspace_status": key, "workspace_group": lane, "stage_title": stage.stage_title if stage else "",
            "execution_label": execution["label"] if key == "approved" and lane == "processing" else "",
            "tracking_state": "available" if instance else ("not_started" if key == "draft" else "unavailable")}


def _workspace_status(key, state, *, execution="", stopped=False, recorded_only=False):
    if key == "draft":
        return "draft", ""
    if key == "returned" and state not in {"Completed", "Rejected", "Cancelled", "Failed"}:
        return "returned", "correction"
    if state == "Rejected" or key == "rejected":
        return "rejected", "resolved"
    if state == "Cancelled" or key == "cancelled":
        return "cancelled", "resolved"
    if stopped:
        return "failed", "resolved"
    if state == "Running":
        return ("submitted" if key == "submitted" else "in_review"), "processing"
    if state == "Failed" or key == "failed":
        return "failed", "processing"
    if execution == "succeeded":
        return "done", "resolved"
    if state == "Completed" or key == "approved":
        return "approved", "processing" if execution in {"pending", "not_started", "failed", "needs_review"} else "resolved"
    return "submitted", "resolved" if recorded_only else ""


def _recorded_only(workflow_mode, configured_workflow, reference_name, instance_expected):
    # Read the saved revision, not the current catalog or the absence of an instance alone.
    return not instance_expected and not reference_name and (
        workflow_mode == "RecordOnly"
        or not (workflow_mode or configured_workflow)
    )


def _my_request_workspace(company, group, search, module, type_key, exact, order, offset, length, cursor=None,
                          date_from=None, date_to=None):
    """Same personal endpoint; merge only authorized metadata, never entry values."""
    if (group not in {"all", "processing", "correction", "resolved"}
            or order not in {"newest", "oldest"}
            or exact not in {"", "draft", "submitted", "in_review", "returned", "approved", "done",
                             "rejected", "cancelled", "failed"}):
        frappe.throw(_("فیلتر درخواست نامعتبر است."))
    offset = max(0, int(offset))
    length = max(1, min(int(length), LIST_MAX_PAGE_LENGTH))
    owner = frappe.session.user
    terms = _workspace_search(search).split()
    start, end = [getdate(day) if day else None for day in (date_from, date_to)]
    if start and end and start > end:
        frappe.throw(_("بازهٔ تاریخ درخواست نامعتبر است."))
    scope_parts = [owner, company, group, terms, module, type_key, exact, order]
    if start or end:
        scope_parts.extend([str(start or ''), str(end or '')])
    scope = hashlib.sha256(json.dumps(scope_parts).encode()).hexdigest()
    after = None
    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError
            cursor_scope, created, name = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
            if cursor_scope != scope or not all(isinstance(value, str) and value for value in (created, name)):
                raise ValueError
            after = created, name
        except (ValueError, TypeError):
            frappe.throw(_("نشانگر ادامهٔ فهرست درخواست‌ها نامعتبر است."))
    counts = dict.fromkeys(("all", "processing", "correction", "resolved"), 0)
    options, page = {}, []
    total = remaining = 0

    def key(row):
        return row["creation"], row["name"]

    newest = order == "newest"
    for candidates in _workspace_identity_batches(company, owner, start, end, newest):
        rows = _workspace_request_metadata(company, owner, candidates)
        for row in sorted(rows, key=key, reverse=newest):
            if row["type_key"]:
                options[(row["module_key"], row["type_key"])] = {
                    k: row[k] for k in ("module_key", "module_label", "type_key", "request_type")}
            if ((module and row["module_key"] != module) or (type_key and row["type_key"] != type_key)
                    or (exact and row["workspace_status"] != exact)):
                continue
            haystack = _workspace_search(" ".join(row[k] or "" for k in (
                "subject", "request_type", "number", "display_number", "module_key", "module_label", "stage_title")))
            if not all(term in haystack for term in terms):
                continue
            counts["all"] += 1
            if row["workspace_group"]:
                counts[row["workspace_group"]] += 1
            if group != "all" and row["workspace_group"] != group:
                continue
            total += 1
            if after is not None:
                if not (key(row) < after if newest else key(row) > after):
                    continue
            elif total <= offset:
                continue
            remaining += 1
            if len(page) < length:
                page.append(row)
    next_cursor = None
    if remaining > length:
        next_cursor = base64.urlsafe_b64encode(json.dumps([scope, *key(page[-1])]).encode()).decode()
    return success(page, meta={
        "total": total, "counts": counts, "filter_options": list(options.values()), "workspace": 1,
        "limit_start": offset if after is None else 0, "limit_page_length": length, "next_cursor": next_cursor})


_WORKSPACE_DB_BATCH = 200


def _workspace_identity_batches(company, owner, start, end, newest):
    """Select canonical identities before hydration; never load the whole workspace.

    Exact lane counts still require evaluating every matching identity, since
    a returned task and the immutable graph can override a stored status.
    """
    direction = "desc" if newest else "asc"
    comparison = "<" if newest else ">"
    after = None
    while True:
        params = [company, owner, company, owner]
        conditions = []
        if start:
            conditions.append("creation >= %s")
            params.append(start)
        if end:
            conditions.append("creation < date_add(%s, interval 1 day)")
            params.append(end)
        if after:
            conditions.append(f"(creation, name, source) {comparison} (%s, %s, %s)")
            params.extend(after)
        where = "where " + " and ".join(conditions) if conditions else ""
        batch = frappe.db.sql(f"""
            select name, creation, source from (
                select q.name, q.creation, 'request' as source
                from `tabASOUD Workflow Request` q
                where q.company=%s and q.owner=%s
                union all
                select e.name, e.creation, 'entry' as source
                from `tabASOUD Form Entry` e
                inner join `tabASOUD Form` f on f.name=e.form and f.company=e.company
                inner join `tabASOUD Form Revision` r on r.name=e.revision and r.form=e.form
                where e.company=%s and e.owner=%s
                  and json_value(r.schema_json, '$.kind')='Request'
                  and (coalesce(e.reference_doctype, '')!='ASOUD Workflow Request'
                       or coalesce(e.reference_name, '')=''
                       or (not exists (
                           select 1 from `tabASOUD Workflow Request` q
                           where q.name=e.reference_name and q.company=e.company and q.owner=e.owner
                       ) and not exists (
                           select 1 from `tabASOUD Form Entry` newer
                           inner join `tabASOUD Form` nf on nf.name=newer.form and nf.company=newer.company
                           inner join `tabASOUD Form Revision` nr on nr.name=newer.revision and nr.form=newer.form
                           where newer.company=e.company and newer.owner=e.owner
                             and newer.reference_doctype=e.reference_doctype
                             and newer.reference_name=e.reference_name
                             and json_value(nr.schema_json, '$.kind')='Request'
                             and (newer.creation, newer.name) > (e.creation, e.name)
                       )))
            ) candidates {where}
            order by creation {direction}, name {direction}, source {direction}
            limit %s
        """, (*params, _WORKSPACE_DB_BATCH), as_dict=True)
        if not batch:
            break
        yield batch
        if len(batch) < _WORKSPACE_DB_BATCH:
            break
        last = batch[-1]
        after = (last.creation, last.name, last.source)


def _workspace_request_metadata(company, owner, candidates):
    from asoud_erp.services.hr_form_catalog import builtin_key
    from asoud_erp.services.workflow_graph_snapshot import load as snapshot_graph

    request_ids = [row.name for row in candidates if row.source == "request"]
    entry_ids = [row.name for row in candidates if row.source == "entry"]
    requests = frappe.get_all(REQUEST_DOCTYPE, filters={"company": company, "owner": owner,
            "name": ["in", request_ids]},
        fields=["name", "subject", "request_type", "workflow_definition", "workflow_instance", "template_key", "requester_employee",
                "status", "status_key", "display_status", "native_status", "creation"], limit_page_length=0) if request_ids else []
    entries = frappe.db.sql("""
        select e.name, e.form, e.subject, e.creation, e.reference_doctype, e.reference_name,
               f.title, coalesce(nullif(json_value(r.schema_json, '$.module'), ''), f.module_key) as module_key,
               json_value(r.schema_json, '$.workflow_mode') as workflow_mode,
               json_value(r.schema_json, '$.workflow') as configured_workflow,
               json_value(e.values_json, '$.applicant_employee') as applicant_employee
        from `tabASOUD Form Entry` e
        inner join `tabASOUD Form` f on f.name=e.form and f.company=e.company
        inner join `tabASOUD Form Revision` r on r.name=e.revision and r.form=e.form
        where e.company=%s and e.owner=%s
          and json_value(r.schema_json, '$.kind')='Request'
          and (e.name in %s or (e.reference_doctype=%s and e.reference_name in %s))
        order by e.creation desc, e.name desc
    """, (company, owner, tuple(entry_ids or [""]), REQUEST_DOCTYPE, tuple(request_ids or [""])), as_dict=True)
    own_requests = {row.name for row in requests}
    linked, standalone = {}, []
    entry_ids = set(entry_ids)
    for entry in entries:
        if entry.reference_doctype == REQUEST_DOCTYPE and entry.reference_name in own_requests:
            linked.setdefault(entry.reference_name, entry)
        elif entry.name in entry_ids:
            standalone.append(entry)
    stored = frappe.get_all("ASOUD Workflow Instance", filters={"reference_doctype": "ASOUD Form Entry",
        "reference_name": ["in", [r.name for r in standalone] or [""]]},
        fields=["name", "reference_name", "started_by"], order_by="creation desc, name desc",
        limit_page_length=0) if standalone else []
    entry_instances = {}
    for row in stored:
        entry_instances.setdefault(row.reference_name, row.name if row.started_by == owner else None)
    ids = {row.workflow_instance for row in requests if row.workflow_instance} | {name for name in entry_instances.values() if name}
    instances = {row.name: row for row in frappe.get_all("ASOUD Workflow Instance",
        filters={"name": ["in", sorted(ids)]}, fields=["name", "status", "current_stage", "workflow_definition",
        "graph_snapshot_json"], limit_page_length=0)} if ids else {}
    stages = _names("ASOUD Workflow Stage", [row.current_stage for row in instances.values()], "stage_title")
    stage_types = _names("ASOUD Workflow Stage", [row.current_stage for row in instances.values()], "stage_type")
    outcomes = _end_outcomes(sorted(ids))
    definitions = _names("ASOUD Workflow Definition", [row.workflow_definition for row in requests], "module_key")
    active_entries = {name for name in entry_instances.values() if name in instances and instances[name].status == "Running"}
    last_decision = {}
    owned_tasks = set()
    if active_entries:
        for task in frappe.get_all("ASOUD Workflow Task", filters={
            "workflow_instance": ["in", sorted(active_entries)], "action": ["in", ["Approve", "Reject", "Return", "Complete"]]},
            fields=["workflow_instance", "action"], order_by="completed_on desc, name desc", limit_page_length=0):
            last_decision.setdefault(task.workflow_instance, task.action)
        returns = [name for name, action in last_decision.items() if action == "Return"]
        if returns:
            owned_tasks = {(task.workflow_instance, task.workflow_stage) for task in frappe.get_all("ASOUD Workflow Task",
                filters={"workflow_instance": ["in", returns], "assigned_to": owner, "status": "Open"},
                fields=["workflow_instance", "workflow_stage"], limit_page_length=0)}
    builtin_cache = {}
    def entry_builtin(entry):
        if not entry:
            return None
        if entry.form not in builtin_cache:
            builtin_cache[entry.form] = builtin_key(company, entry.form)
        return builtin_cache[entry.form]

    def applicant_key(row, entry=None):
        explicit = entry.applicant_employee if entry_builtin(entry) else None
        return owner, explicit or row.get("requester_employee") or ""

    applicants = _applicant_names(company, {applicant_key(row, linked.get(row.name)) for row in requests}
                                 | {applicant_key(row, row) for row in standalone})
    rows = []

    def add(row, instance, entry=None):
        state = instance.status if instance else (row.get("status") or "")
        stage = ""
        stage_type = ""
        if instance and instance.current_stage:
            graph = snapshot_graph(instance)
            stage_meta = next((item for item in (graph or {}).get("stages", [])
                               if item.get("name") == instance.current_stage), {})
            stage = stage_meta.get("stage_title") or stages.get(instance.current_stage, "")
            stage_type = stage_meta.get("stage_type") or stage_types.get(instance.current_stage, "")
        key = row.get("status_key") or compute_status_key(state if instance else None, row.get("status"))
        if instance and instance.name in active_entries:
            key = "returned" if stage_type == "User Task" and (instance.name, instance.current_stage) in owned_tasks else "in_review"
        spec = templates.get(row.get("template_key")) if row.get("template_key") else None
        execution = request_execution.build_execution(state, row.get("native_status"), has_execution=bool(spec))
        end = outcomes.get(instance.name) if instance else None
        registered_only = bool(entry and row.name == entry.name and not instance and _recorded_only(
            entry.workflow_mode, entry.configured_workflow, entry.reference_name, entry.name in entry_instances))
        status, lane = _workspace_status(key, state, execution=execution["state"], stopped=end == "Stopped",
                                         recorded_only=registered_only)
        mod = (entry.module_key if entry else definitions.get(row.get("workflow_definition"))) or ""
        mod = "Sales" if mod == "Selling" else mod
        name = row.name
        title = row.get("request_type") or (entry.title if entry else "") or row.subject
        number = "" if name == (entry.name if entry else None) else name
        display_number = _display_tracking_number(number)
        builtin = entry_builtin(entry)
        source = "entry" if entry and (name == entry.name or builtin) else "request"
        rows.append({
            "name": name, "number": number, "display_number": display_number, "subject": row.subject, "request_type": title,
            "applicant_name": applicants.get(applicant_key(row, entry), ""),
            "template_key": row.get("template_key") or "", "creation": str(row.creation),
            "type_key": entry.form if entry else (row.get("workflow_definition") or row.get("template_key") or ""),
            "module_key": mod, "module_label": _PERSONAL_MODULE_LABELS.get(mod, mod),
            "workflow_instance": instance.name if instance else "", "stage_title": stage,
            "status": state, "status_key": key, "status_label": status_label(key, row.get("display_status"), state),
            "end_outcome": end or "", "workspace_status": status, "workspace_group": lane,
            "tracking_state": "available" if instance else (
                "recorded_only" if registered_only
                else "not_started" if status == "draft" else "unavailable"),
            "execution_label": execution["label"] if status == "approved" and lane == "processing" else "",
            "source": source, "entry_name": entry.name if source == "entry" else "",
            "builtin_key": builtin or "" if source == "entry" else "",
        })

    for row in requests:
        add(row, instances.get(row.workflow_instance), linked.get(row.name))
    for entry in standalone:
        inst = instances.get(entry_instances.get(entry.name))
        add(entry, inst, entry)
    return rows


@frappe.whitelist()
def get_request(name: str):
    return success(_detail(_readable_request(name)))


# ------------------------------------------------------------------ comments


@frappe.whitelist()
def list_request_comments(name: str, limit_start: int = 0, limit_page_length: int = 50):
    doc = _readable_request(name)
    try:
        start = max(0, int(limit_start))
        length = max(1, min(int(limit_page_length), LIST_MAX_PAGE_LENGTH))
    except (TypeError, ValueError):
        frappe.throw(_("شمارهٔ صفحه نامعتبر است."))
    # Approved policy (F-6): a MASKED previous participant reads only their own comments;
    # the level is decided by the request, exactly like the masked values in the detail.
    level = request_access.request_level(doc)
    comments, total = request_comments.list_comments(doc, start, length, level=level)
    return success(comments, meta={"total": total, "limit_start": start, "limit_page_length": length})


@frappe.whitelist(methods=["POST"])
def add_request_comment(name: str, content: str = ""):
    """A FULL viewer (owner, privileged manager, current assignee) may comment, in any status.

    A MASKED previous participant may not: earlier participation does not keep the thread
    open for them. Replay-safe through sync.execute_mutation.
    """
    doc = _readable_request(name)
    if not comment_visibility.may_add_comment(request_access.request_level(doc)):
        from asoud_erp.services import security_audit

        security_audit.record("request.comment_add_denied", result="denied",
                              target_type=REQUEST_DOCTYPE, target=name,
                              company=doc.company,
                              details={"endpoint": "add_request_comment"}, commit=True)
        frappe.throw(comment_visibility.ADD_DENIED, frappe.PermissionError,
                     title="COMMENT_ADD_DENIED")
    return success(request_comments.add_comment(doc, content))


# ------------------------------------------------------------------ attachments and native documents


def _downloadable_entry_attachment(file):
    if not file.is_private or not str(file.file_url).startswith("/private/files/") or not file.attached_to_name:
        return False
    if file.attached_to_doctype == "ASOUD Workflow Task":
        instance = frappe.db.get_value("ASOUD Workflow Task", file.attached_to_name, "workflow_instance")
        kind = frappe.db.get_value("ASOUD Workflow Instance", instance, "reference_doctype") if instance else None
        if kind not in {"ASOUD Form Entry", REQUEST_DOCTYPE}:
            return False
    elif file.attached_to_doctype != "ASOUD Form Entry":
        return False
    return (request_access.file_permission(file, permission_type="read") is True
            and file.has_permission("read") and file.is_downloadable())


@frappe.whitelist()
def get_attachment(name, thumbnail: int | str = 0, entry_name: str | None = None):
    file = frappe.get_doc("File", name)
    if file.attached_to_doctype != REQUEST_DOCTYPE:
        if not _downloadable_entry_attachment(file) and not _downloadable_unbound_entry_file(file, entry_name):
            frappe.throw(_("دانلود این پیوست برای شما مجاز نیست."), frappe.PermissionError)
        return _attachment_content(file, thumbnail)
    if not file.is_private:
        frappe.throw("پیوست درخواست نامعتبر است.", frappe.PermissionError)
    request = _readable_request(file.attached_to_name)
    if file.attached_to_field == certificate_access.FIELD and not certificate_permission(request):
        frappe.throw(_(certificate_access.DENIED), frappe.PermissionError)
    # A previous assignee who acted (MASKED) may read the request but not download a
    # confidential file (PA-055 P3): the file is confidential when it is one of the urls
    # hidden from non-FULL viewers.
    level = request_access.request_level(request)
    if level != request_access_policy.FULL:
        fields = confidential_fields(request.name, _fields_by_name(request.workflow_definition))
        hidden = request_serializer.hidden_file_urls(effective_values(request.name), fields, False)
        if str(file.file_url) in hidden:
            from asoud_erp.services import security_audit

            security_audit.record("request.attachment_denied", result="denied",
                                  target_type="File", target=file.name,
                                  company=request.company,
                                  details={"endpoint": "get_attachment", "request": request.name},
                                  commit=True)
            frappe.throw(_("دانلود این پیوست برای شما مجاز نیست."), frappe.PermissionError)
    return _attachment_content(file, thumbnail)


def _downloadable_unbound_entry_file(file, entry_name):
    if not entry_name or file.attached_to_doctype or file.attached_to_name or file.owner != frappe.session.user:
        return False
    from asoud_erp.api.v1.forms import _entry_file_refs, _owned_unbound_entry_file
    from asoud_erp.services.workflow_submission_source import values

    entry = frappe.db.get_value("ASOUD Form Entry", entry_name,
        ["name", "owner", "revision", "values_json", "reference_doctype", "reference_name"], as_dict=True)
    if not entry or not request_access.form_entry_file_permission(entry.name, permission_type="read"):
        return False
    if entry.reference_name:
        # A proven standalone submission needs no other source authorization.
        # A linked request must still be readable at full level.
        if entry.reference_doctype != REQUEST_DOCTYPE:
            return False
        if (frappe.db.exists(REQUEST_DOCTYPE, entry.reference_name)
                and request_access.request_level(frappe.get_doc(REQUEST_DOCTYPE, entry.reference_name))
                != request_access_policy.FULL):
            return False
    schema, submitted = values(entry)
    return (schema.get("kind") == "Request" and file.name in _entry_file_refs(schema, submitted)
            and _owned_unbound_entry_file(file, entry))


def _attachment_content(file, thumbnail):
    if not str(file.file_url).startswith("/private/files/"):
        frappe.throw(_("پیوست‌های از راه دور پشتیبانی نمی‌شوند."))
    content = file.get_content()
    if isinstance(content, str):
        content = content.encode()
    if len(content) > MAX_ATTACHMENT_BYTES:
        frappe.throw(_("فایل از حد مجاز دانلود بزرگ‌تر است."))
    if str(thumbnail).lower() in {"1", "true"}:
        content = files.thumbnail(content, file.file_name or "")
    return success({"filename": file.file_name, "content_type": files.content_type(file.file_name or ""),
                    "size": len(content), "content_base64": base64.b64encode(content).decode()})


@frappe.whitelist()
def get_certificate(name: str):
    """The issued employment certificate PDF; requester, HR Managers and System Managers only."""
    doc = frappe.get_doc(REQUEST_DOCTYPE, name)
    if not certificate_permission(doc):
        frappe.throw(_(certificate_access.DENIED), frappe.PermissionError)
    row = _certificate_file(doc.name)
    if not row:
        frappe.throw(_(certificate_access.NOT_ISSUED))
    content = frappe.get_doc("File", row.name).get_content()
    content = content.encode() if isinstance(content, str) else content
    return success({"number": number_of(row.file_name or ""), "filename": row.file_name, "content_type": "application/pdf",
                    "size": len(content), "issued_on": str(row.creation),
                    "content_base64": base64.b64encode(content).decode()})


@frappe.whitelist(methods=["POST"])
def create_native_document(name: str):
    """Retries the native document of an approved request whose first attempt failed."""
    from asoud_erp.services.request_native_documents import _is_hr_review_kind, dispatch

    require_roles(("System Manager", "HR Manager", "Purchase Manager"))
    doc = frappe.get_doc(REQUEST_DOCTYPE, name, for_update=True)
    require_company(doc.company)
    status = frappe.db.get_value("ASOUD Workflow Instance", doc.workflow_instance, "status") \
        if doc.workflow_instance else None
    # B-05: a Needs Review HR-review request is retried to create its task once an officer exists.
    retryable = doc.native_status == "Failed" or (
        doc.native_status == "Needs Review" and _is_hr_review_kind(doc))
    if status != "Completed" or not retryable:
        templates.throw_error("NATIVE_NOT_RETRYABLE")
    dispatch(doc)
    doc.reload()
    return success(_detail(doc))


@frappe.whitelist(methods=["POST"])
def void_native_document(name: str, reason: str = ""):
    """HR Manager voids the executed native document (cancel, never delete) with a reason."""
    from asoud_erp.services import request_void_actions as void_actions

    require_roles(("HR Manager",))
    doc = frappe.get_doc(REQUEST_DOCTYPE, name, for_update=True)
    require_company(doc.company)
    void_actions.void(doc, reason)
    doc.reload()
    return success(_detail(doc))


@frappe.whitelist(methods=["POST"])
def reissue_native_document(name: str):
    """HR Manager runs the executor again after a void; a repeat creates nothing."""
    from asoud_erp.services import request_void_actions as void_actions

    require_roles(("HR Manager",))
    doc = frappe.get_doc(REQUEST_DOCTYPE, name, for_update=True)
    require_company(doc.company)
    void_actions.reissue(doc)
    doc.reload()
    return success(_detail(doc))
