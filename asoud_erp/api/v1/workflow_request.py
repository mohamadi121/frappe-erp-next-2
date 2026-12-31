import base64
import hashlib
import json

import frappe
from frappe import _
from frappe.utils import get_fullname, getdate, now_datetime, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.api.v1.workflow_runtime import _next_stage, start_workflow_instance
from asoud_erp.services import (
    attachment_retention,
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


def _matching_uploads(uploads, entries):
    """Resolve metadata in one query, then compare bounded bytes of candidates."""
    if not uploads or not entries:
        return {}
    rows = {row.name: row for row in frappe.get_all("File",
        filters={"name": ["in", [entry["name"] for entry in entries]]},
        fields=["name", "file_name", "file_url", "file_size", "is_private"], limit_page_length=0)}
    matching = {}
    for upload in uploads:
        for entry in entries:
            row = rows.get(entry["name"])
            if (not row or entry["filename"] != upload.filename
                    or int(row.file_size or 0) != len(upload.content)):
                continue
            file = frappe.get_doc({"doctype": "File", **dict(row)})
            if attachment_retention.read_content(file) == upload.content:
                matching[upload.key] = entry["file_url"]
                break
    return matching


def _store_new_files(doc, uploads, existing_entries, removed_names, matching=None):
    """Reuse exact retained uploads; save only the remaining native Files."""
    urls = dict(matching if matching is not None else _matching_uploads(
        uploads, [entry for entry in existing_entries if entry["name"] not in removed_names]))
    entries = []
    for stored in files.store_uploads(doc.name, [upload for upload in uploads if upload.key not in urls]):
        upload = stored["upload"]
        urls[upload.key] = stored["file_url"]
        entries.append({"name": stored["name"], "filename": upload.filename, "file_url": stored["file_url"],
                        "size": stored["size"]})
    return urls, entries


def _entries_with_scopes(entries, fields, values) -> list[dict]:
    scopes = files.file_scopes(attachment_references(fields, values), {})
    return [files.entry(item["name"], item["filename"], item["file_url"], item.get("size") or 0,
                        scopes.get(item["file_url"], item.get("scope") or "general")) for item in entries]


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


def _request_file_rows(doc, stored):
    if not stored:
        return {}
    urls = {item["name"]: item["file_url"] for item in stored}
    rows = frappe.get_all("File", filters={"name": ["in", list(urls)], "is_private": 1,
        "attached_to_doctype": REQUEST_DOCTYPE, "attached_to_name": doc.name},
        fields=["name", "file_url", "file_size", "attached_to_field", attachment_retention.DELETED], limit_page_length=0)
    return {row.name: row for row in rows if not row.get(attachment_retention.DELETED) and row.file_url == urls[row.name]
            and str(row.file_url).startswith("/private/files/")
            and row.attached_to_field not in {certificate_access.FIELD, "asoud_request_detached"}}


def _detail(doc, *, include_related_files=True) -> dict:
    instance = _instance_row(doc.workflow_instance)
    instance_status = instance.status if instance else None
    end_outcome = _end_outcomes([doc.workflow_instance]).get(doc.workflow_instance) if doc.workflow_instance else None
    fields = confidential_fields(doc.name, _fields_by_name(doc.workflow_definition))
    values = effective_values(doc.name)
    stored = json.loads(doc.attachments_json or "[]")
    actual = _request_file_rows(doc, stored)
    entries = _entries_with_scopes(
        [{**item, "size": actual[item["name"]].file_size or item.get("size") or 0}
         for item in stored if item["name"] in actual], fields, values)
    owner = doc.owner == frappe.session.user
    running = instance_status == "Running"
    form_stage = form_stage_name(doc.workflow_definition) if instance else None
    status = _status_fields(doc, instance_status, end_outcome)
    returned = running and status["status_key"] == "returned"
    can_edit = owner and running and (
        bool(frappe.db.exists('ASOUD Workflow Task', {'workflow_instance': instance.name,
             'workflow_stage': form_stage, 'status': 'Open', 'assigned_to': frappe.session.user}))
        if returned else not _has_acted(instance.name, form_stage))
    privileged = bool(MANAGER_ROLES & set(frappe.get_roles()))
    # Approved policy (PA-055): only FULL viewers (owner, privileged manager, current
    # assignee) see confidential values and files; a previous assignee who acted (MASKED)
    # reads the request but with confidential values masked and files hidden.
    level = request_access.request_level(doc)
    can_view = level == request_access_policy.FULL
    visible_values = request_serializer.mask_sensitive_values(values, fields, can_view)
    hidden = request_serializer.hidden_file_urls(values, fields, can_view)
    entries = [entry for entry in entries if entry["file_url"] not in hidden
               and not attachment_retention.aliases_denied(frappe.get_doc("File", entry["name"]), api=True)]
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
        related = {"request_attachments": metadata, "attachments_incomplete": incomplete or len(actual) != len(stored)}
    deleted_entries = []
    if can_edit and can_view:
        spec = _spec_for(frappe.get_doc('ASOUD Workflow Definition', doc.workflow_definition))
        limits = files.limits_from(spec.attachments if spec else None)
        active = [{**item, 'size': actual[item['name']].file_size or item.get('size') or 0}
                  for item in stored if item['name'] in actual]
        for row in frappe.get_all('File', filters={
                'attached_to_doctype': REQUEST_DOCTYPE, 'attached_to_name': doc.name,
                attachment_retention.DELETED: 1}, fields=['name']):
            file = frappe.get_doc('File', row.name)
            entry = attachment_retention.policy(file).get('entry')
            if not isinstance(entry, dict) or entry.get('name') != file.name:
                continue
            messages = list(frappe.local.message_log or [])
            try:
                if attachment_retention.aliases_denied(file, api=True, include_deleted=False):
                    continue
                actions = []
                if len(actual) == len(stored):
                    attachment_retention.restore(doc, [row.name], limits, active, check_only=True)
                    actions.append('restore')
            except (frappe.PermissionError, frappe.DoesNotExistError):
                continue
            except frappe.ValidationError:
                actions = []
            finally:
                frappe.local.message_log = messages
            deleted_entries.append({**entry, 'allowed_actions': actions})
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
        "deleted_attachments": deleted_entries,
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
    attachment_retention.capture(doc, confidential_fields(doc.name, fields), final, json.loads(doc.attachments_json))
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
    candidate = frappe.get_doc(REQUEST_DOCTYPE, name)
    if candidate.owner != frappe.session.user:
        frappe.throw("فقط درخواست‌کننده می‌تواند این درخواست را تغییر دهد.", frappe.PermissionError)
    require_company(candidate.company)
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
                   remove_attachments: str | list = "[]", restore_attachments: str | list = "[]",
                   apply_edits: int | str = 0):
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
    restore = set(str(item) for item in _json_list(restore_attachments, "فهرست بازیابی معتبر نیست.", "ATTACHMENT_INVALID"))
    # A recovery request is not an edit or a resubmission. Older clients also
    # sent subject and values when restoring; deliberately ignore those here.
    if restore and str(apply_edits).lower() not in {"1", "true"}:
        if (_json_list(remove_attachments, "فهرست پیوست‌ها نامعتبر است.", "ATTACHMENT_INVALID")
                or _json_list(attachments, "پیوست درخواست نامعتبر است.", "ATTACHMENT_INVALID")):
            templates.throw_error("ATTACHMENT_INVALID")
        if request_access.request_level(doc) != request_access_policy.FULL:
            frappe.throw(attachment_retention.DENIED, frappe.PermissionError)
        stored = json.loads(doc.attachments_json or "[]")
        actual = _request_file_rows(doc, stored)
        if len(actual) != len(stored):
            templates.throw_error("ATTACHMENT_INVALID", "یکی از پیوست‌های قبلی ناقص است.")
        active = [{**item, "size": actual[item["name"]].file_size or item.get("size") or 0}
                  for item in stored]
        recovered = attachment_retention.restore(
            doc, sorted(restore), files.limits_from(spec.attachments if spec else None), active)
        if recovered:
            doc.db_set("attachments_json", json.dumps(active + recovered, ensure_ascii=False))
        return success(_detail(doc))
    raw = _parse_json(values, "مقادیر درخواست نامعتبر است.")
    if not isinstance(raw, dict):
        frappe.throw(_("مقادیر درخواست نامعتبر است."))
    fields = json.loads(form_stage.config_json or "{}").get("form_fields", [])
    previous = effective_values(doc.name)
    stored = json.loads(doc.attachments_json or "[]")
    if stored:
        sizes = dict(frappe.get_all("File", filters={"name": ["in", [item["name"] for item in stored]]},
                                    fields=["name", "file_size"], as_list=True))
        stored = [{**item, "size": int(sizes.get(item["name"]) or item.get("size") or 0)} for item in stored]
    attachment_retention.capture(doc, confidential_fields(doc.name, fields), previous, stored)
    by_name = {item["name"]: item for item in stored}
    remove = set(str(item) for item in _json_list(remove_attachments, "فهرست پیوست‌ها نامعتبر است.", "ATTACHMENT_INVALID"))
    for file_name in remove - set(by_name):
        # Already removed by an earlier attempt is fine; any other File is not this request's.
        if frappe.db.exists("File", file_name):
            previous_file = frappe.get_doc("File", file_name)
            if (previous_file.attached_to_doctype != REQUEST_DOCTYPE or previous_file.attached_to_name != doc.name
                    or not previous_file.get(attachment_retention.DELETED)):
                templates.throw_error("ATTACHMENT_INVALID")
    removed_urls = {by_name[file_name]["file_url"] for file_name in remove if file_name in by_name}
    actual = _request_file_rows(doc, stored)
    if any(item["name"] not in actual and item["name"] not in remove for item in stored):
        templates.throw_error("ATTACHMENT_INVALID", "یکی از پیوست‌های قبلی ناقص است.")
    kept = [{**item, "size": actual[item["name"]].file_size or item.get("size") or 0}
            for item in stored if item["name"] not in remove]
    limits = files.limits_from(spec.attachments if spec else None)
    restore = set(str(item) for item in _json_list(restore_attachments, "فهرست بازیابی معتبر نیست.", "ATTACHMENT_INVALID"))
    if remove & restore:
        templates.throw_error("ATTACHMENT_INVALID")
    kept += attachment_retention.restore(doc, sorted(restore), limits, kept)
    try:
        uploads = files.parse_uploads(
            _json_list(attachments, "پیوست درخواست نامعتبر است.", "ATTACHMENT_INVALID"), **limits)
        # Exact retries are recognized before capacity checks, under the request lock.
        matching = _matching_uploads(uploads, kept)
        novel = [upload for upload in uploads if upload.key not in matching]
        if len(kept) + len(novel) > limits["max_files"] or (
                sum(int(item.get("size") or 0) for item in kept) + sum(len(item.content) for item in novel)
                > files.MAX_TOTAL_BYTES):
            raise files.AttachmentError("تعداد یا مجموع حجم پیوست‌ها بیش از حد مجاز است.")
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
    subject = (subject or "").strip() or doc.subject
    header = _header(spec, normalized, subject, doc.priority, doc.required_by, doc.project, doc.department)
    _check_subject(header["subject"])
    urls, added = _store_new_files(doc, uploads, kept, remove, matching=matching)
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
    attachment_retention.capture(doc, flagged, final, json.loads(doc.attachments_json))
    doc.save(ignore_permissions=True)
    instance.subject = doc.subject
    instance.save(ignore_permissions=True)
    task = frappe.db.get_value("ASOUD Workflow Task", {
        "workflow_instance": instance.name, "workflow_stage": form_stage.name,
        "status": "Completed"}, "name", order_by="completed_on desc")
    if task and not resubmit:
        frappe.db.set_value("ASOUD Workflow Task", task, "response_json",
                            json.dumps(final, ensure_ascii=False))
    files.delete_files([name for name in remove if name in actual])
    if resubmit:
        changes = request_resubmit.diff_values(previous, final, flagged)
        _activity(instance, "Resubmitted", before={row["key"]: row["before"] for row in changes},
                  after={row["key"]: row["after"] for row in changes},
                  labels={row["key"]: row["label"] for row in changes})
        # The flow restarts at the first stage after the form; earlier decisions stay in the history.
        _submit_form_task(definition, instance.name, final, doc.name)
    else:
        _activity(instance, "Edited")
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
                                     exact_status, sort_order, limit_start, limit_page_length, cursor)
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


def _document_workflow_stages(request_name, company):
    if not request_name:
        return []
    try:
        request = _readable_request(request_name)
        if request.company == company and request.workflow_instance:
            return [{key: stage[key] for key in ("title", "status", "assignee_names", "completed_on")}
                    for stage in _stage_rows(request.workflow_definition, request.workflow_instance)]
    except (frappe.DoesNotExistError, frappe.PermissionError):
        pass
    return []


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
        for item in personnel_file._contracts(employee, today, include_cancelled=True, detail_name=contract_id):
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
                   **({"terms": item["terms"], "stages": _document_workflow_stages(item["workflow_request"], company)}
                      if document_id else {})}
    if not document_id or document_id.startswith("certificate:"):
        # A versioned form may not have a classic template_key. The actual
        # result and the canonical private attachment identify the issued PDF.
        filters = {"company": company, "requester_employee": employee.name,
                   "native_doctype": "File", "native_status": "Created"}
        if document_id:
            filters["name"] = document_id.removeprefix("certificate:")
        for row in frappe.get_all(REQUEST_DOCTYPE, filters=filters,
                fields=["name", "owner", "company", "creation", "native_name"], limit_page_length=0):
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
                   **({"stages": _document_workflow_stages(row.name, company)} if document_id else {})}


def _my_document_workspace(company, group, search, module, type_key, exact, order, offset, length,
                           date_from, date_to, valid_on, document_id):
    if (group not in {"all", "processing", "correction", "resolved"} or order not in {"newest", "oldest"}
            or exact not in {"", *_DOCUMENT_STATUSES}):
        frappe.throw(_("فیلتر سند نامعتبر است."))
    rows = list(_personal_document_rows(company, document_id))
    if document_id:
        if not rows:
            frappe.throw(_("سند در دسترس نیست."), frappe.PermissionError)
        return success(rows, meta={"workspace": 2})
    offset, length = max(0, int(offset)), max(1, min(int(length), LIST_MAX_PAGE_LENGTH))
    start, end, valid = [getdate(day) if day else None for day in (date_from, date_to, valid_on)]
    terms = _workspace_search(search).split()
    counts = dict.fromkeys(("all", "processing", "correction", "resolved"), 0)
    options, visible = {}, []
    for row in rows:
        status = row["status_key"]
        groups = {"all"}
        if status in {"draft", "issuing"}:
            groups.add("processing")
        if status == "issued":
            groups.add("resolved")
        if row["needs_action"]:
            groups.add("correction")
        for key in groups:
            counts[key] += 1
        options[(row["module_key"], row["type_key"])] = {
            key: row[key] for key in ("module_key", "module_label", "type_key", "request_type")}
        if (group not in groups or (module and row["module_key"] != module)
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
            visible.append(row)
    visible.sort(key=lambda row: (row.get("issued_on") or row["creation"], row["name"]), reverse=order == "newest")
    return success(visible[offset:offset + length], meta={
        "total": len(visible), "counts": counts, "filter_options": list(options.values()),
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


def _my_request_workspace(company, group, search, module, type_key, exact, order, offset, length, cursor=None):
    """Same personal endpoint; merge only authorized metadata, never entry values."""
    from asoud_erp.services.hr_form_catalog import builtin_key
    from asoud_erp.services.workflow_graph_snapshot import load as snapshot_graph

    if (group not in {"all", "processing", "correction", "resolved"}
            or order not in {"newest", "oldest"}
            or exact not in {"", "draft", "submitted", "in_review", "returned", "approved", "done",
                             "rejected", "cancelled", "failed"}):
        frappe.throw(_("فیلتر درخواست نامعتبر است."))
    offset = max(0, int(offset))
    length = max(1, min(int(length), LIST_MAX_PAGE_LENGTH))
    owner = frappe.session.user
    terms = _workspace_search(search).split()
    scope = hashlib.sha256(json.dumps([owner, company, group, terms, module, type_key, exact, order]).encode()).hexdigest()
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
    requests = frappe.get_all(REQUEST_DOCTYPE, filters={"company": company, "owner": owner},
        fields=["name", "subject", "request_type", "workflow_definition", "workflow_instance", "template_key", "requester_employee",
                "status", "status_key", "display_status", "native_status", "creation"], limit_page_length=0)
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
    """, (company, owner), as_dict=True)
    entries.sort(key=lambda row: (row.creation, row.name), reverse=True)
    own_requests = {row.name for row in requests}
    linked, standalone, orphan_references = {}, [], set()
    for entry in entries:
        if entry.reference_doctype == REQUEST_DOCTYPE and entry.reference_name in own_requests:
            linked.setdefault(entry.reference_name, entry)
        else:
            # A request revision may point to a native output or have a legacy
            # reference with no visible primary request. Keep its own metadata.
            if entry.reference_doctype == REQUEST_DOCTYPE and entry.reference_name:
                if entry.reference_name in orphan_references:
                    continue
                orphan_references.add(entry.reference_name)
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
    def applicant_key(row, entry=None):
        explicit = entry.applicant_employee if entry and builtin_key(company, entry.form) else None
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
        builtin = builtin_key(company, entry.form) if entry else None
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
    counts = dict.fromkeys(("all", "processing", "correction", "resolved"), 0)
    counts["all"] = len(rows)
    options = {}
    for row in rows:
        if row["workspace_group"]:
            counts[row["workspace_group"]] += 1
        if row["type_key"]:
            options[(row["module_key"], row["type_key"])] = {
                key: row[key] for key in ("module_key", "module_label", "type_key", "request_type")}
    visible = []
    for row in rows:
        if ((module and row["module_key"] != module) or (type_key and row["type_key"] != type_key)
                or (exact and row["workspace_status"] != exact)
                or (group != "all" and row["workspace_group"] != group)):
            continue
        haystack = _workspace_search(" ".join(row[k] or "" for k in (
            "subject", "request_type", "number", "display_number", "module_key", "module_label", "stage_title")))
        if all(term in haystack for term in terms):
            visible.append(row)
    def key(row):
        return row["creation"], row["name"]

    newest = order == "newest"
    visible.sort(key=key, reverse=newest)
    total = len(visible)
    if after is not None:
        remaining = [row for row in visible if (key(row) < after if newest else key(row) > after)]
    else:
        remaining = visible[offset:]
    page = remaining[:length]
    next_cursor = None
    if len(remaining) > length:
        next_cursor = base64.urlsafe_b64encode(json.dumps([scope, *key(page[-1])]).encode()).decode()
    return success(page, meta={
        "total": total, "counts": counts, "filter_options": list(options.values()), "workspace": 1,
        "limit_start": offset if after is None else 0, "limit_page_length": length, "next_cursor": next_cursor})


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
    if file.attached_to_doctype not in {"ASOUD Workflow Task", "ASOUD Form Entry",
                                      "ASOUD Internal Communication", "Employee", "Contract", "Salary Structure Assignment"}:
        return False
    if file.attached_to_doctype in {'Employee', 'Contract', 'Salary Structure Assignment'}:
        parent = frappe.get_doc(file.attached_to_doctype, file.attached_to_name)
        from asoud_erp.services.office_permission_scope import document_company

        company = document_company(parent)
        if file.attached_to_doctype == 'Salary Structure Assignment':
            company = frappe.db.get_value('Employee', parent.employee, 'company') if parent.employee else None
        if not company or not request_access.company_access(company) or not parent.has_permission('read'):
            return False
    return (request_access.file_permission(file, permission_type="read") is not False
            and file.has_permission("read") and file.is_downloadable())


def _attachment_readable(file, entry_name=None):
    """Same domain authorization for listing, thumbnails and actual download."""
    if (not file.is_private or not str(file.file_url or '').startswith('/private/files/')
            or attachment_retention.aliases_denied(file, api=True)):
        return False
    if file.attached_to_doctype == REQUEST_DOCTYPE:
        if not file.attached_to_name:
            return False
        request = _readable_request(file.attached_to_name)
        if file.attached_to_field == certificate_access.FIELD and not certificate_permission(request):
            return False
        if request_access.request_level(request) != request_access_policy.FULL:
            fields = confidential_fields(request.name, _fields_by_name(request.workflow_definition))
            if str(file.file_url) in request_serializer.hidden_file_urls(effective_values(request.name), fields, False):
                return False
        return True
    origin = attachment_retention.policy(file)
    own_temporary = False
    if (origin.get('temporary') is True and origin.get('owner') == file.owner == frappe.session.user
            and origin.get('company') and request_access.company_access(origin['company'])
            and frappe.db.exists('ASOUD Form', {'name': origin.get('form'), 'company': origin['company']})):
        from asoud_erp.api.v1.forms import _register_allowed, _upload_scope, load, migrate_schema, revision

        form = load(origin['form'])
        rev = revision(form)
        own_temporary = (not form.disabled and attachment_retention.valid_temporary(
            file, form.company, form.name, rev.name, frappe.session.user, _upload_scope(form))
            and _register_allowed(form, migrate_schema(json.loads(rev.schema_json)), action='submit')
            and file.has_permission('read') and file.is_downloadable())
    return (_downloadable_entry_attachment(file) or own_temporary
            or _downloadable_unbound_entry_file(file, entry_name))


@frappe.whitelist()
def get_attachment_inventory(company: str, module: str = "request", search: str = "", offset: int = 0,
                             file_type: str = "", owner: str = "", date_from: str = "", date_to: str = "",
                             status: str = "all", cursor: str | None = None, include_summary: int | str = 1):
    return _attachment_inventory(company, module, search, offset, file_type, owner, date_from, date_to,
                                 status, cursor, include_summary)


def _salary_attachment_order(company, assignment):
    # No association by employee or date alone. The issued order stores the
    # exact native assignment generated by payroll application.
    names = frappe.db.sql("""SELECT name FROM `tabASOUD Form Entry`
        WHERE company=%s AND reference_doctype='ASOUD Salary Change Order'
          AND JSON_VALID(values_json)
          AND JSON_UNQUOTE(JSON_EXTRACT(values_json,'$.applied_salary_assignment'))=%s
        LIMIT 2""", (company, assignment), pluck=True)
    if len(names) != 1:
        return None
    from asoud_erp.api.v1.salary_change_orders import get_salary_change_order

    employee = frappe.db.get_value('Salary Structure Assignment', assignment, 'employee')
    if not employee:
        return None
    try:
        get_salary_change_order(names[0], employee=employee)
    except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
        return None
    return names[0]


def _attachment_modules():
    from asoud_erp.services.communication_access import COMMUNICATION

    parents = {"request": REQUEST_DOCTYPE, "communication": COMMUNICATION, "directive": COMMUNICATION,
               "form": "ASOUD Form Entry", "personnel": "Employee", "contract": "Contract",
               "task": "ASOUD Workflow Task", "temporary": "ASOUD Form",
               "salary": "Salary Structure Assignment"}
    return {key: parent for key, parent in parents.items() if frappe.db.exists('DocType', parent)
            and (key not in {'salary', 'contract'} or frappe.db.exists('DocType', 'Employee'))}


def _attachment_inventory(company, module="request", search="", offset=0, file_type="", owner="",
                          date_from="", date_to="", status="all", cursor=None, include_summary=1,
                          usage=None):
    from pathlib import Path

    from asoud_erp.services.office_permission_scope import has_action_permission
    from asoud_erp.services.communication_access import COMMUNICATION

    require_company(company)
    if not has_action_permission(frappe.session.user, company, "attachments.inventory.read"):
        frappe.throw("مجوز مشاهده مرکز پیوست‌های این دفتر را ندارید.", frappe.PermissionError)
    parents = _attachment_modules()
    summary = str(include_summary).lower() in {'1', 'true'}
    try:
        offset = int(offset)
    except (ValueError, TypeError):
        frappe.throw("شماره صفحه معتبر نیست.")
    if (module not in parents or offset < 0 or len(search) > 140 or len(owner) > 140
            or file_type not in {"", "pdf", "png", "jpg", "jpeg", "doc", "docx", "xls", "xlsx", "csv"}
            or status not in {"all", "pending", "attached", "deleted", "review"}):
        frappe.throw("فیلتر یا صفحه معتبر نیست.")
    parent = parents[module]
    filters = []
    args = dict(company=company, parent=parent, term=search.strip(), actor=frappe.session.user)
    if file_type:
        filters.append("LOWER(SUBSTRING_INDEX(`tabFile`.file_name, '.', -1)) = %(file_type)s")
        args['file_type'] = file_type
    if owner:
        filters.append("LOCATE(%(owner)s, COALESCE(u.full_name, '')) > 0")
        args['owner'] = owner.strip()
    try:
        if date_from:
            args['date_from'] = str(getdate(date_from))
            filters.append("`tabFile`.creation >= %(date_from)s")
        if date_to:
            args['date_to'] = str(getdate(date_to))
            filters.append("`tabFile`.creation < DATE_ADD(%(date_to)s, INTERVAL 1 DAY)")
        if date_from and date_to and getdate(date_from) > getdate(date_to):
            raise ValueError()
    except (ValueError, TypeError):
        frappe.throw("بازه تاریخ معتبر نیست.")
    origin = "CASE WHEN JSON_VALID(`tabFile`.asoud_attachment_policy) THEN `tabFile`.asoud_attachment_policy ELSE '{}' END"
    deleted = "COALESCE(`tabFile`.asoud_attachment_deleted,0)=1"
    pending = "(COALESCE(`tabFile`.attached_to_name,'')='' OR COALESCE(`tabFile`.attached_to_field,'')='directive_pending')"
    if module == 'form':
        # The form join below proves the entry_name relation for unbound rows.
        pending = "(COALESCE(`tabFile`.attached_to_field,'')='directive_pending')"
    review = "COALESCE(JSON_EXTRACT(" + origin + ", '$.expired')=true,0)=1"
    if status == 'deleted':
        filters.extend([deleted, 'NOT (' + review + ')'])
    elif status == 'pending':
        filters.extend([pending, "NOT " + deleted])
    elif status == 'attached':
        filters.extend(["NOT " + pending, "NOT " + deleted])
    elif status == 'review':
        filters.extend([deleted, review])
    parent_match = "p.name = `tabFile`.attached_to_name"
    file_match = "`tabFile`.attached_to_doctype = %(parent)s"
    company_match = "p.company=%(company)s"
    title = "COALESCE(NULLIF(p.subject,''),'رکورد مرتبط')"
    extra_join = ""
    direction = "p.letter_direction" if module == 'communication' else "NULL"
    if module in {'communication', 'directive'}:
        filters.append("COALESCE(p.communication_type,'') " + ("=" if module == 'directive' else "!=") + " 'Directive'")
    if module == 'personnel':
        title = "COALESCE(NULLIF(p.employee_name,''),'پرونده پرسنلی')"
    if module == 'contract':
        extra_join = " INNER JOIN `tabEmployee` employee ON p.party_type='Employee' AND employee.name=p.party_name"
        company_match = "employee.company=%(company)s"
        title = "'قرارداد پرسنلی'"
    if module == 'salary':
        title = "'تخصیص ساختار حقوق'"
        extra_join = " INNER JOIN `tabEmployee` employee ON employee.name=p.employee"
        company_match = "employee.company=%(company)s"
    if module == 'task':
        from asoud_erp.services.open_tasks import instance_office_clause

        company_match = "p.workflow_instance IN (SELECT name FROM `tabASOUD Workflow Instance` WHERE " + instance_office_clause(frappe.session.user, args, company) + ")"
        title = "'وظیفه گردش کار'"
    if module == 'form':
        filters.append("p.owner = %(actor)s")
        origin_entry = "JSON_UNQUOTE(JSON_EXTRACT(" + origin + ", '$.entry_name'))"
        parent_match = ("((`tabFile`.attached_to_doctype = %(parent)s AND p.name = `tabFile`.attached_to_name)"
                        " OR (COALESCE(`tabFile`.attached_to_doctype,'')='' AND "
                        "COALESCE(`tabFile`.attached_to_name,'')='' AND p.name = " + origin_entry + "))")
        file_match = "1=1"
    if module == 'temporary':
        parent_match = "p.name=JSON_UNQUOTE(JSON_EXTRACT(" + origin + ", '$.form'))"
        file_match = "COALESCE(`tabFile`.attached_to_doctype,'')='' AND COALESCE(`tabFile`.attached_to_name,'')=''"
        filters.extend(["`tabFile`.owner=%(actor)s", "JSON_EXTRACT(" + origin + ", '$.temporary')=true",
                        "JSON_UNQUOTE(JSON_EXTRACT(" + origin + ", '$.company'))=%(company)s"])
        title = "COALESCE(NULLIF(p.title,''),'فرم')"
    # SQL is a conservative prefilter, never the final record/alias permission.
    where = f"""FROM `tabFile`
        INNER JOIN `tab{parent}` p ON {parent_match} {extra_join}
        LEFT JOIN `tabUser` u ON u.name = `tabFile`.owner
        WHERE {company_match} AND {file_match} AND `tabFile`.is_private=1
          AND ({request_access.file_query(include_deleted=True)})
          AND (LOCATE(%(term)s, COALESCE(`tabFile`.file_name,'')) > 0
               OR LOCATE(%(term)s, p.name) > 0 OR LOCATE(%(term)s, {title}) > 0)"""
    if filters:
        where += " AND " + " AND ".join(filters)
    # Cursor only restricts candidates; never authorizes or replaces the filters.
    if cursor:
        from frappe.utils import get_datetime

        try:
            if not isinstance(cursor, str) or len(cursor) > 300 or summary or offset:
                raise ValueError()
            date, name = json.loads(cursor)
            if not isinstance(date, str) or not isinstance(name, str) or not name or len(name) > 140:
                raise ValueError()
            date = get_datetime(date)
        except (ValueError, TypeError):
            frappe.throw("نشانه صفحه معتبر نیست.")
        where += " AND (`tabFile`.creation < %(cursor_date)s OR (`tabFile`.creation = %(cursor_date)s AND `tabFile`.name < %(cursor_name)s))"
        args.update(cursor_date=date, cursor_name=name)
    total, logical, measured = 0, 0, 0
    logical_known, physical_known = True, True
    physical_paths, items, parent_details = set(), [], {}
    boundary = None
    more = False
    root = Path(frappe.get_site_path('private', 'files')).resolve() if summary else None
    while True:
        batch_where = where
        if boundary:
            batch_where += " AND (`tabFile`.creation < %(batch_date)s OR (`tabFile`.creation = %(batch_date)s AND `tabFile`.name < %(batch_name)s))"
            args.update(batch_date=boundary[0], batch_name=boundary[1])
        rows = frappe.db.sql(f"""SELECT `tabFile`.*, p.name AS parent_id, {title} AS parent_title,
            {direction} AS parent_direction,
            COALESCE(NULLIF(u.full_name,''),'کاربر') AS author
            {batch_where} ORDER BY `tabFile`.creation DESC, `tabFile`.name DESC LIMIT 100""",
            args, as_dict=True)
        if not rows:
            break
        boundary = (rows[-1].creation, rows[-1].name)
        for row in rows:
            parent_id, parent_title, author = row.pop('parent_id'), row.pop('parent_title'), row.pop('author')
            from asoud_erp.services.secretariat_letter_access import formal

            formal_letter = bool(formal(frappe._dict(letter_direction=row.pop('parent_direction'))))
            file = frappe.get_doc({**row, 'doctype': 'File'})
            removed = bool(file.get(attachment_retention.DELETED))
            messages = list(frappe.local.message_log or [])
            try:
                if removed:
                    if module != 'request':
                        # Expired temporary files remain visible to their uploader;
                        # they are retained for review, never served as active bytes.
                        origin_policy = attachment_retention.policy(file)
                        if (module != 'temporary' or attachment_retention.denied(file, include_deleted=False)
                                or origin_policy.get('owner') != file.owner
                                or not (origin_policy.get('expired') is True or origin_policy.get('temporary_removed') is True)):
                            continue
                        from asoud_erp.api.v1.forms import (
                            _register_allowed, _restore_temporary_attachment, load, migrate_schema, revision)

                        form = load(parent_id)
                        if (form.disabled or origin_policy.get('revision') != revision(form).name
                                or not _register_allowed(form, migrate_schema(json.loads(revision(form).schema_json)),
                                                         action='submit')):
                            continue
                        actions = []
                        try:
                            _restore_temporary_attachment(company, file.name, check_only=True)
                            actions.append('restore_temporary')
                        except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
                            pass
                    else:
                        if parent_id not in parent_details:
                            parent_details[parent_id] = _detail(_readable_request(parent_id))
                        deleted_entry = next((item for item in parent_details[parent_id].get('deleted_attachments', [])
                                              if item['name'] == file.name), None)
                        if not deleted_entry or attachment_retention.aliases_denied(file, api=True, include_deleted=False):
                            continue
                        actions = ['open_request']
                        if 'restore' in deleted_entry.get('allowed_actions', []):
                            actions.append('restore_in_record')
                else:
                    if not _attachment_readable(file, parent_id if module == 'form' else None):
                        continue
                    actions = ['download']
                    if module == 'temporary':
                        from asoud_erp.api.v1.forms import _temporary_attachment_for_edit

                        try:
                            _temporary_attachment_for_edit(company, file.name, lock=False)
                            actions.append('remove_temporary')
                        except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
                            pass
                    if module == 'request':
                        actions.append('open_request')
                    elif module in {'communication', 'directive', 'form', 'task', 'personnel'}:
                        actions.append('open_record')
                    elif module == 'contract':
                        from asoud_erp.api.v1.employment_contracts import HR_OPERATIONAL_ROLES, _require_contract_read

                        try:
                            require_roles(HR_OPERATIONAL_ROLES, company=company)
                            _require_contract_read(company, frappe.db.get_value('Contract', parent_id, 'party_name'))
                            actions.append('open_record')
                        except frappe.PermissionError:
                            pass
                    elif module == 'salary':
                        order_name = _salary_attachment_order(company, parent_id)
                        if order_name:
                            actions.append('open_record')
                    if files.is_image(file.file_name or '') or files.content_type(file.file_name or '') == 'application/pdf':
                        actions.append('preview')
            except (frappe.PermissionError, frappe.DoesNotExistError):
                continue
            finally:
                frappe.local.message_log = messages
            total += 1
            if summary:
                if file.file_size is None:
                    logical_known = False
                else:
                    logical += int(file.file_size)
                identity = None
                physical_size = None
                try:
                    path = Path(file.get_full_path()).resolve()
                    if not str(file.file_url or '').startswith('/private/files/') or not path.is_relative_to(root) or not path.is_file():
                        raise OSError()
                    info = path.stat()
                    identity = (info.st_dev, info.st_ino) if info.st_ino else str(path)
                    physical_size = info.st_size
                    if identity not in physical_paths:
                        physical_paths.add(identity)
                        measured += physical_size
                except (OSError, ValueError, frappe.ValidationError):
                    physical_known = False
                if usage is not None:
                    usage['files'][file.name] = file.file_size
                    if identity is None:
                        usage['physical_known'] = False
                    else:
                        usage['physical'][identity] = physical_size
            if offset < total <= offset + 25:
                is_pending = (module != 'form' and not file.attached_to_name) or file.attached_to_field == 'directive_pending'
                item = dict(name=file.name, filename=file.file_name, size=file.file_size,
                    created=str(file.creation), author=author, author_label=author, parent=parent_id,
                    parent_title=parent_title, parent_label=parent_title, parent_doctype=parent,
                    content_type=files.content_type(file.file_name or ''), is_image=files.is_image(file.file_name or ''),
                    state='review' if removed and attachment_retention.policy(file).get('expired') else 'deleted' if removed else
                        'pending' if is_pending else 'attached',
                    pending=int(is_pending),
                    formal_letter=formal_letter, allowed_actions=actions)
                if module == 'contract':
                    item['employee'] = frappe.db.get_value('Contract', parent_id, 'party_name')
                elif module == 'salary':
                    item['employee'] = frappe.db.get_value('Salary Structure Assignment', parent_id, 'employee')
                    if 'open_record' in actions:
                        item['salary_order'] = order_name
                items.append(item)
            if total > offset + 25:
                more = True
                if not summary:
                    break
        if (more and not summary) or len(rows) < 100:
            break
    return success(dict(items=items, available_modules=list(parents), total=total if summary else None,
        logical_bytes=logical if summary and logical_known else None,
        physical_bytes=measured if summary and physical_known else None,
        known_physical_bytes=measured if summary else None,
        physical_complete=physical_known if summary else None, quota_bytes=None,
        summary_complete=summary, next_cursor=json.dumps([items[-1]['created'], items[-1]['name']]) if more and items else None,
        next_offset=offset + 25 if more else None))


@frappe.whitelist()
def get_attachment_usage(company: str):
    """Explicit, ACL-filtered company report; never sum shared physical paths twice."""
    require_company(company)
    modules = list(_attachment_modules())
    usage = {'files': {}, 'physical': {}, 'physical_known': True}
    breakdown = {}
    for module in modules:
        result = _attachment_inventory(company, module=module, usage=usage)['data']
        breakdown[module] = {key: result[key] for key in ('total', 'logical_bytes', 'physical_bytes')}
    sizes = usage['files'].values()
    measured = sum(usage['physical'].values())
    configured = frappe.conf.get('asoud_attachment_quota_bytes') or {}
    quota = configured.get(company) if isinstance(configured, dict) else None
    if isinstance(quota, bool) or not isinstance(quota, int) or quota <= 0:
        quota = None
    return success(dict(total=len(usage['files']), logical_bytes=sum(int(size) for size in sizes) if
        all(size is not None for size in sizes) else None,
        physical_bytes=measured if usage['physical_known'] else None, known_physical_bytes=measured,
        quota_bytes=quota, quota_enforced=False, modules=breakdown, authorized_only=True))


@frappe.whitelist()
def get_attachment(name, thumbnail: int | str = 0, entry_name: str | None = None):
    if not isinstance(name, str) or not name or not frappe.db.exists("File", name):
        frappe.throw(_("دانلود این پیوست برای شما مجاز نیست."), frappe.PermissionError)
    file = frappe.get_doc("File", name)
    try:
        readable = _attachment_readable(file, entry_name)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        readable = False
    if not readable:
        from asoud_erp.services import security_audit

        security_audit.record("attachment.access_denied", result="denied", target_type="File", target=file.name,
            company=attachment_retention.policy(file).get("company"), details={"record": file.attached_to_name}, commit=True)
        frappe.throw(attachment_retention.DENIED, frappe.PermissionError)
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
        if (not frappe.db.exists(REQUEST_DOCTYPE, entry.reference_name)
                or request_access.request_level(frappe.get_doc(REQUEST_DOCTYPE, entry.reference_name))
                != request_access_policy.FULL):
            return False
    schema, submitted = values(entry)
    return (schema.get("kind") == "Request" and file.name in _entry_file_refs(schema, submitted)
            and _owned_unbound_entry_file(file, entry))


def _attachment_content(file, thumbnail):
    preview = str(thumbnail).lower() in {"1", "true"}
    if preview and not files.is_image(file.file_name or ""):
        frappe.throw("این فایل تصویر نیست.")
    content = files.private_content(file, thumbnail=preview)
    if preview:
        try:
            content = files.thumbnail(content, file.file_name or "")
        except files.AttachmentError as error:
            frappe.throw(str(error))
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
    file = frappe.get_doc("File", row.name)
    if (file.attached_to_doctype != REQUEST_DOCTYPE or file.attached_to_name != doc.name
            or file.attached_to_field != certificate_access.FIELD):
        frappe.throw(_(certificate_access.DENIED), frappe.PermissionError)
    content = files.private_content(file)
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
