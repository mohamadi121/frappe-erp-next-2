"""Batch design drafts through the existing Form Excel receipts and workflow APIs."""
import base64
import binascii
import hmac
import json
import re
from collections import defaultdict

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import form_excel_origin as origin
from asoud_erp.services import workflow_excel_workbook as codec
from asoud_erp.services.form_excel_workbook import MAX_BYTES, WorkbookError
from asoud_erp.services.workflow_contract import is_system_workflow
from asoud_erp.services.workflow_template_copy import rebind

DEFINITION = "ASOUD Workflow Definition"
STAGE = "ASOUD Workflow Stage"
EDGE = "ASOUD Workflow Transition"
START_FIELDS = {"trigger_type", "initiator_roles", "submission_source", "allow_manager_restart", "require_manual_reason", "source_route"}


def _scope(company, *, lock=False):
    from asoud_erp.services.erp_documents import require_roles
    from asoud_erp.services.request_access import require_company
    from asoud_erp.services.secretariat_routing import office_matches

    require_roles(("System Manager", "Accounts Manager"), company)
    require_company(company)
    if not office_matches(company, frappe.session.user, lock=lock):
        frappe.throw("دفتر جاری تغییر کرده یا انتخاب نشده است.", frappe.PermissionError)


def _key():
    from asoud_erp.api.v1.form_excel import _key as form_excel_key

    return hmac.digest(form_excel_key(), b"asoud/workflow-excel/v1", "sha256")


def _issue(company, purpose, sources, *, key=None):
    return origin.issue_origin(key or _key(), site=frappe.local.site, company=company,
                               purpose=purpose, sources=sources)


def _editable_source(company, name, *, lock=False):
    doc = frappe.get_doc(DEFINITION, name, for_update=lock)
    if doc.company != company or is_system_workflow(doc.as_dict()) or doc.status == "Archived":
        frappe.throw("گردش‌کار در دفتر جاری قابل انتقال نیست.", frappe.PermissionError)
    doc.check_permission("write")
    return doc


def _graph(doc, *, lock=False):
    """Return one bounded graph in identity order for signing or a locked recheck."""
    from asoud_erp.api.v1.form_excel import _canonical, _hash

    specs = (
        (STAGE, ["name", "stage_key", "stage_type", "stage_title", "stage_subtype", "sequence_no",
                 "position_x", "position_y", "config_json", "configuration_status"], 200),
        (EDGE, ["name", "from_stage", "to_stage", "transition_label", "condition_json", "sequence_no"], 1000),
    )
    parts = []
    for doctype, columns, limit in specs:
        if not frappe.has_permission(doctype, "read"):
            frappe.throw("مجوز خواندن طراحی گردش‌کار وجود ندارد.", frappe.PermissionError)
        statement = (f"select {', '.join(columns)} from `tab{doctype}` "
                     f"where workflow_definition=%s order by name limit {limit + 1}")
        rows = frappe.db.sql(statement + (" for update" if lock else ""), (doc.name,), as_dict=True)
        if len(rows) > limit:
            frappe.throw("اندازهٔ طراحی از ظرفیت قالب بیشتر است.")
        parts.append(rows)
    stamp = [doc.name, str(doc.modified), doc.version_no, doc.status, doc.source_form, doc.source_revision]
    normalized = [[[str(row[column]) for column in columns] for row in rows]
                  for (_, columns, _), rows in zip(specs, parts, strict=True)]
    return *parts, _hash(_canonical([stamp, normalized]).encode())


def _form(company, name, *, lock=False):
    from asoud_erp.api.v1.forms import load

    if frappe.db.get_value("ASOUD Form", name, "company") != company:
        frappe.throw("فرم مرجع باید به دفتر جاری تعلق داشته باشد.", frappe.PermissionError)
    doc = load(name, edit=True)
    if doc.disabled:
        frappe.throw("فرم مرجع در این دفتر غیرفعال است.")
    if lock:
        doc = load(name, edit=True, lock=True)
        if doc.company != company or doc.disabled:
            frappe.throw("دسترسی یا وضعیت فرم مرجع تغییر کرده است.", frappe.PermissionError)
    return doc


def catalog(company, start):
    from asoud_erp.api.v1.form_excel import _PAGE, _page

    _scope(company)
    rows = frappe.get_list(DEFINITION, filters={
        "company": company, "status": ["!=", "Archived"], "is_system_template": 0,
    }, fields=["name", "workflow_title", "version_no", "status", "published_version", "template_key", "workflow_code"],
        order_by="name asc", limit_start=_page(start), limit_page_length=_PAGE + 1)
    return success({"items": [{"name": row.name, "title": row.workflow_title, "draft_version": row.version_no,
                             "published": bool(row.published_version or row.status == "Active"), "kind": "Workflow"}
                             for row in rows[:_PAGE] if not is_system_workflow(row)], "has_more": len(rows) > _PAGE})


def _download(filename, ticket, rows=()):
    return success({"filename": filename, "content": base64.b64encode(codec.write(ticket, rows)).decode("ascii")})


def template(company):
    _scope(company)
    return _download("ASOUD-Workflow-Template.xlsx", _issue(company, "template", []))


def export(company, selections, basis):
    _scope(company)
    selections = frappe.parse_json(selections) if isinstance(selections, str) else selections
    if (basis not in ("draft", "published") or not isinstance(selections, list)
            or not 1 <= len(selections) <= codec.LIMITS["Workflows"]
            or any(not isinstance(item, str) or not item or len(item) > 140 for item in selections)
            or len(set(selections)) != len(selections)):
        frappe.throw("فهرست گردش‌کارهای انتخاب‌شده معتبر نیست.")
    tables = defaultdict(list)
    sources = []
    for index, name in enumerate(selections, 1):
        doc = _editable_source(company, name)
        if basis == "published" and not (doc.published_version or doc.status == "Active"):
            frappe.throw("گردش‌کار انتخاب‌شده نسخهٔ منتشرشده ندارد.")
        ref = f"w{index:03}"
        item = {"workflow_ref": ref}
        tables["Workflows"].append({**item, "title": doc.workflow_title, "module": doc.module_key,
                                    "target": doc.target_doctype, "description": doc.process_description})
        stages, edges, revision = _graph(doc)
        sources.append({"ref": ref, "form": name, "basis": basis, "version": revision})
        for stage in sorted(stages, key=lambda row: (row.sequence_no, row.name)):
            settings = json.loads(stage.config_json or "{}")
            row = {**item, "stage_ref": stage.name}
            tables["Stages"].append({**row, "type": stage.stage_type, "title": stage.stage_title,
                "order": stage.sequence_no, "x": stage.position_x, "y": stage.position_y})
            if stage.stage_type == "Start":
                tables["Start"].append({**item, "settings": {key: value for key, value in settings.items() if key in START_FIELDS}})
            else:
                tables["StageSettings"].append({**row, "settings": settings})
        for edge in sorted(edges, key=lambda row: (row.sequence_no, row.name)):
            tables["Routes"].append({**item, "route_ref": edge.name, "from_stage": edge.from_stage, "to_stage": edge.to_stage,
                "label": edge.transition_label, "condition": json.loads(edge.condition_json or "{}")})
    if any(len(rows) > codec.LIMITS[sheet] for sheet, rows in tables.items()):
        frappe.throw("تعداد سطرهای انتخابی بیش از ظرفیت قالب است.")
    return _download("ASOUD-Workflow-Export.xlsx", _issue(company, "export", sources), tables.items())


def _parse(company, content):
    from asoud_erp.api.v1.form_excel import _hash

    if not isinstance(content, str) or len(content) > ((MAX_BYTES + 2) // 3) * 4:
        raise WorkbookError("اندازه فایل اکسل بیش از حد مجاز است.")
    try:
        raw = base64.b64decode(content, validate=True)
    except binascii.Error as error:
        raise WorkbookError("فایل اکسل قابل خواندن نیست.") from error
    ticket, sheets = codec.read(raw)
    claims = origin.verify_origin(_key(), ticket, site=frappe.local.site, company=company)
    return sheets, {row["ref"]: row for row in claims["sources"]}, _hash(raw)


def _text(row, key, limit=140):
    value = row[key]
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        codec.failure(row, key, "مقدار این ستون معتبر نیست.")
    return value.strip()


def _groups(rows, key, *, unique=False):
    items = defaultdict(list)
    for row in rows:
        identity = _text(row, key)
        if unique and identity in items:
            codec.failure(row, key, "شناسهٔ تکراری است.")
        items[identity].append(row)
    return items


def _at_cell(row, column, operation):
    try:
        return operation()
    except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError, ValueError) as error:
        if isinstance(error, WorkbookError):
            raise
        codec.failure(row, column, str(error) or "تنظیمات یا مرجع این سلول معتبر نیست.")


def _planned_checks(company, target, source, start, stages, edges, stage_cells, start_cell):
    from asoud_erp.api.v1 import forms
    from asoud_erp.api.v1.workflow import _validate_supplementary_binding
    from asoud_erp.services import automatic_action_metadata as automatic
    from asoud_erp.services.form_schema import fields
    from asoud_erp.services.workflow_stage_policy import ROLE_BASED_TYPES
    from asoud_erp.services.workflow_user_action import validate_design
    from asoud_erp.services.workflow_condition_binding import catalog, validate_bindings
    from asoud_erp.services.workflow_wait import validate_design as validate_wait
    from asoud_erp.services.user_task_output import validate_target
    from asoud_erp.services.form_execution.stage_validation import validate_for_workflow
    from asoud_erp.services.workflow_submission_source import entry_condition
    from asoud_erp.services.workflow_user_action_policy import condition_fields as action_fields

    binding = start.get("submission_source") or {}
    name = source["form"] if source else "__workflow_workbook__"
    workflow = frappe._dict(name=name, company=company, target_doctype=target,
                            source_form=binding.get("form"), source_revision=binding.get("revision"))
    request_fields = []
    if binding:
        form = _at_cell(start_cell, "settings", lambda: _form(company, binding["form"]))
        revision = _at_cell(start_cell, "settings", lambda: forms.revision(form, binding["revision"]))
        request_fields = fields(json.loads(revision.schema_json))
    else:
        start_id = next((row["name"] for row in stages if row["stage_type"] == "Start"), None)
        first_id = next((row["to_stage"] for row in edges if row["from_stage"] == start_id), None)
        first = next((row for row in stages if row["name"] == first_id and row["stage_type"] == "User Task"), None)
        if first:
            request_fields = json.loads(first["config_json"]).get("form_fields", [])
    staged = {row["name"]: frappe._dict({**row, "workflow_definition": name}) for row in stages}
    planned = {"workflow": workflow, "stages": staged, "transitions": edges, "request_fields": request_fields}

    def validate_stage(stage):
        config = json.loads(stage.config_json)
        kind = stage.stage_type
        prefix = {"User Task": "assignee", "Approval": "approver"}.get(kind)
        roles = config.get(ROLE_BASED_TYPES.get(kind, "target_roles"), [])
        rule = config.get("assignment_rule") or {}
        role_names = {*roles, rule.get("role")} - {None, ""}
        if any(not frappe.db.exists("Role", {"name": role, "disabled": 0}) for role in role_names):
            raise ValueError("نقش تعیین‌شده وجود ندارد یا غیرفعال است.")
        departments = {*(config.get(f"{prefix}_departments", []) if prefix else []),
                       rule.get("department")} - {None, ""}
        if any(not frappe.db.exists("Department", {"name": unit, "company": company, "disabled": 0})
               for unit in departments):
            raise ValueError("واحد سازمانی باید فعال و متعلق به همین دفتر باشد.")
        employees = {*(config.get(f"{prefix}_employees", []) if prefix else []), rule.get("person")} - {None, ""}
        if any(not frappe.db.exists("Employee", {"name": employee, "company": company,
                   "status": "Active", "user_id": ["is", "set"]}) for employee in employees):
            raise ValueError("کارمند تعیین‌شده باید فعال، دارای حساب و متعلق به همین دفتر باشد.")
        if rule.get("person") and rule.get("department") and not frappe.db.exists(
                "Employee", {"name": rule["person"], "department": rule["department"]}):
            raise ValueError("پرسنل تعیین‌شده به واحد سازمانی انتخاب‌شده تعلق ندارد.")
        for key in ("supplementary_form", "result_form"):
            reference = config.get(key)
            if isinstance(reference, dict) and reference.get("form"):
                form = _form(company, reference["form"])
                if reference.get("revision"):
                    forms.revision(form, reference["revision"])
        if "supplementary_form" in config:
            if kind != "Approval":
                raise ValueError("فرم تکمیلی فقط برای مرحلهٔ تأیید قابل تنظیم است.")
            supplementary = _validate_supplementary_binding(name, config, company=company)
            if supplementary and (config.get("form_fields") or config.get("form_layout")):
                raise ValueError("فرم تکمیلی همراه فیلدهای درون‌خطی مرحله پشتیبانی نمی‌شود.")
        if kind == "User Task":
            if config.get("submission_source"):
                raise ValueError("اتصال فرم فقط از تنظیمات شروع گردش‌کار انجام می‌شود.")
            validate_target(name, config, company=company)
        if source and config.get("form_fields"):
            validate_for_workflow(name, config["form_fields"])
        if kind == "User Task" and config.get("action_contract_version") == 1:
            source_fields = {field["key"] for field in request_fields if binding
                and field.get("type") == "Link" and field.get("source") == "Employee" and not field.get("sensitive")}
            validate_design(name, config, company=company, source_fields=source_fields)
            stage.config_json = json.dumps(config, ensure_ascii=False)
        return config

    def validate_action(stage, config):
        kind = stage.stage_type
        if kind == "System Action" and config.get("schema_version") == 2:
            normalized = automatic.validate_config(name, stage.name, config, planned=planned)
            automatic.validate_permissions(name, stage.name, normalized, planned=planned)
        elif kind == "System Action":
            automatic.service_user(company)
            if config.get("action_type") == "Create Document":
                template = frappe.db.get_value("ASOUD Document Template", config["document_template"],
                                               ["company", "status"], as_dict=True)
                if not template or template.company != company or template.status != "Active":
                    raise ValueError("قالب سند انتخاب‌شده برای این دفتر فعال نیست.")
        elif kind == "Condition":
            if config.get("condition_version") == 2:
                validate_bindings(config, catalog(name, stage.name, planned=planned), check_reference_permissions=True)
            elif config["source_kind"] == "Document":
                field = frappe.get_meta(target).get_field(config["source_field"])
                if not field or field.hidden or field.fieldtype not in {
                        "Data", "Select", "Link", "Int", "Float", "Currency", "Check", "Date", "Datetime"}:
                    raise ValueError("فیلد شرط انتخاب‌شده مجاز نیست.")
            else:
                prior_configs = [json.loads(row.config_json or "{}") for row in staged.values()
                                 if row.stage_type == "User Task" and row.sequence_no < stage.sequence_no]
                keys = {field.get("key") for row in prior_configs for field in row.get("form_fields", [])}
                keys.update(field["fieldname"] for row in prior_configs for field in action_fields(row))
                if binding:
                    keys.update(row["key"] for row in request_fields if not row.get("sensitive"))
                if config["source_field"] not in keys:
                    raise ValueError("فیلد فرم انتخاب‌شده در این گردش‌کار وجود ندارد.")
        elif kind == "Wait":
            validate_wait(name, stage.name, config, planned=planned)

    configs = {stage.name: _at_cell(stage_cells[stage.name],
        "settings" if stage_cells[stage.name]["_sheet"] == "StageSettings" else "type",
        lambda: validate_stage(stage)) for stage in staged.values() if stage.stage_type != "Start"}
    for stage in staged.values():
        if stage.stage_type in {"System Action", "Condition", "Wait"}:
            row = stage_cells[stage.name]
            _at_cell(row, "settings" if row["_sheet"] == "StageSettings" else "type",
                      lambda: validate_action(stage, configs[stage.name]))
    if start.get("source_route") == "Conditional":
        starts = [stage for stage in staged.values() if stage.stage_type == "Start"]
        outgoing = [frappe._dict(edge) for edge in edges if len(starts) == 1 and edge["from_stage"] == starts[0].name]
        def check_entry():
            gate = staged.get(outgoing[0].to_stage) if len(outgoing) == 1 else None
            available = catalog(name, gate.name, planned=planned) if gate and gate.stage_type == "Condition" else []
            entry_condition(name, stages=list(staged.values()), edges=outgoing, available=available)
        _at_cell(start_cell, "settings", check_entry)


def _validate(company, sheets, sources, *, check_version=True):
    from asoud_erp.api.v1.workflow import MODULE_DOCTYPES
    from asoud_erp.services.modules import normalize_module_key
    from asoud_erp.services.workflow_check import referenced_forms, validate_workflow
    from asoud_erp.services.secretariat_workflow_guard import KEY, BLOCKED
    from asoud_erp.services.workflow_routes import action_code
    from asoud_erp.services.workflow_stage_policy import normalize_stage_config, resolve_document_access
    from asoud_erp.services.workflow_start_policy import normalize_settings
    from asoud_erp.services.workflow_start_settings import validate_selection

    work = _groups(sheets["Workflows"], "workflow_ref", unique=True)
    if not work:
        raise WorkbookError("حداقل یک گردش‌کار وارد کنید.", "Workflows", 2, "workflow_ref")
    groups = {name: _groups(rows, "workflow_ref", unique=name == "Start")
              for name, rows in sheets.items() if name != "Workflows"}
    for group in groups.values():
        for ref, rows in group.items():
            if ref not in work:
                codec.failure(rows[0], "workflow_ref", "شناسهٔ گردش‌کار شناخته نشده است.")
    definitions = []
    defaults = set()
    for ref, (row,) in work.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,59}", ref) or (sources and ref not in sources):
            codec.failure(row, "workflow_ref", "شناسهٔ گردش‌کار با فایل صادرشده سازگار نیست.")
        title = _text(row, "title")
        description = row["description"] or ""
        module = normalize_module_key(_text(row, "module"))
        target = _text(row, "target")
        if (len(title) < 3 or not isinstance(description, str) or len(description) > 2000
                or module not in MODULE_DOCTYPES or
                (target != "ASOUD Workflow Request" and target not in MODULE_DOCTYPES[module])
                or not frappe.db.exists("DocType", target)):
            codec.failure(row, "target", "عنوان یا مرجع گردش‌کار معتبر نیست.")
        source = sources.get(ref)
        new_version = False
        stored_stages = {}
        if source:
            doc = _at_cell(row, "workflow_ref", lambda: _editable_source(company, source["form"]))
            new_version = bool(doc.published_version or doc.status == "Active")
            if new_version and frappe.db.exists(DEFINITION, {
                    "version_root": doc.version_root or doc.name,
                    "published_version": 0, "status": ["!=", "Archived"]}):
                codec.failure(row, "workflow_ref", "برای این گردش‌کار پیش‌نویس نسخه وجود دارد؛ از همان پیش‌نویس خروجی بگیرید.")
            graph = _at_cell(row, "workflow_ref", lambda: _graph(doc))
            stored_stages = {stage.name: stage for stage in graph[0]}
            if (check_version and graph[2] != source["version"]) or doc.target_doctype != target or doc.module_key != module:
                codec.failure(row, "workflow_ref", "نسخهٔ مبدأ یا نوع سند تغییر کرده است؛ دوباره خروجی بگیرید.")
        starts = groups["Start"].get(ref, [])
        if len(starts) != 1:
            codec.failure(row, "workflow_ref", "تنظیمات شروع لازم است.")
        start = codec.object_value(starts[0], "settings")
        try:
            start_config = normalize_settings(start)
            binding = start_config.get("submission_source")
            validate_selection(company, start, definition=source["form"] if source else None, check_gate=False)
            if binding and start_config.get("source_route") == "Default":
                if binding["form"] in defaults:
                    codec.failure(starts[0], "source_route", "دو گردش‌کار پیش‌فرض برای یک فرم در این فایل تعریف شده است.")
                defaults.add(binding["form"])
        except (ValueError, frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError) as error:
            if isinstance(error, WorkbookError):
                raise
            codec.failure(starts[0], "settings", str(error))
        stages, edges, route_cells = [], [], []
        configs = _groups(groups["StageSettings"].get(ref, []), "stage_ref", unique=True)
        stage_rows = _groups(groups["Stages"].get(ref, []), "stage_ref", unique=True)
        if set(configs) - set(stage_rows) or not 2 <= len(stage_rows) <= 200:
            codec.failure(row, "workflow_ref", "تعداد یا شناسهٔ مراحل معتبر نیست.")
        for stage_id, (stage,) in stage_rows.items():
            kind = _text(stage, "type")
            if kind not in codec.STAGES or (kind == "Start" and stage_id in configs):
                codec.failure(stage, "type", "نوع ایستگاه یا برگهٔ تنظیمات آن معتبر نیست.")
            label = _text(stage, "title")
            settings = configs.get(stage_id)
            config = start_config if kind == "Start" else codec.object_value(settings[0], "settings") if settings else {}
            try:
                if kind != "Start":
                    if KEY in config:
                        raise ValueError(BLOCKED)
                    raw = config
                    old = stored_stages.get(stage_id)
                    stored = json.loads(old.config_json or "{}") if old and old.stage_type == kind else {}
                    if kind == "Condition" and stored.get("condition_version") == 2 and raw.get("condition_version") != 2:
                        raise ValueError("برای حفظ شروط ترکیبی، تنظیمات شرط نسخهٔ ۲ را حفظ کنید.")
                    config = normalize_stage_config(kind, {"title": label, **raw})
                    if kind in {"User Task", "Approval"}:
                        # Unlike an old mobile client, an Excel cell is the actual
                        # requested choice; an unchanged legacy value is preserved.
                        chosen = raw.get("document_access")
                        config["document_access"] = resolve_document_access(
                            stored.get("document_access"), chosen, changed=chosen is not None)
                        if chosen is not None:
                            config["document_access_changed"] = True
                    # The normalizer owns general settings; supplementary binding
                    # is owned by the existing dedicated validator, not discarded.
                    if "supplementary_form" in raw:
                        config["supplementary_form"] = raw["supplementary_form"]
                order = int(stage["order"])
                x, y = (float(stage[key] or 0) for key in ("x", "y"))
                if not 0 <= order <= 200 or not -100_000 <= x <= 100_000 or not -100_000 <= y <= 100_000:
                    raise ValueError
            except (TypeError, ValueError, OverflowError) as error:
                codec.failure(settings[0] if settings else stage, "settings" if settings else "order",
                              str(error) or "تنظیمات یا جایگاه مرحله معتبر نیست.")
            stages.append({"name": stage_id, "stage_type": kind, "stage_title": label,
                           "sequence_no": order, "position_x": x, "position_y": y,
                           "config_json": json.dumps(config, ensure_ascii=False), "configuration_status": "Complete"})
        route_refs = set()
        for i, route in enumerate(groups["Routes"].get(ref, [])):
            origin_id, destination = (_text(route, key) for key in ("from_stage", "to_stage"))
            if origin_id not in stage_rows or destination not in stage_rows:
                codec.failure(route, "to_stage", "مبدأ یا مقصد مسیر شناخته نشده است.")
            condition = codec.object_value(route, "condition")
            if "action" in condition:
                condition["action"] = action_code(condition["action"])
            route_ref = _text(route, "route_ref") if route["route_ref"] else None
            if route_ref and route_ref in route_refs:
                codec.failure(route, "route_ref", "شناسهٔ مسیر تکراری است.")
            if route_ref:
                route_refs.add(route_ref)
            edges.append({"name": route_ref, "from_stage": origin_id, "to_stage": destination,
                          "transition_label": _text(route, "label") if route["label"] else "",
                          "condition_json": json.dumps(condition), "sequence_no": i})
            route_cells.append(route)
        stage_cells = {identity: (configs.get(identity) or rows)[0] for identity, rows in stage_rows.items()}
        issues = [issue for issue in validate_workflow(stages, edges)["issues"] if issue["severity"] == "error"]
        if issues:
            issue = issues[0]
            cell = stage_cells.get(issue.get("stage"), row)
            codec.failure(cell, "stage_ref" if cell["_sheet"] != "Workflows" else "workflow_ref", issue["message"])
        _planned_checks(company, target, source, start_config, stages, edges, stage_cells, starts[0])
        definitions.append({"title": title, "description": description, "module": module, "target": target,
                            "source": source, "new_version": new_version, "start": start, "stages": stages, "edges": edges,
                            "origin_row": row, "start_cell": starts[0], "stage_cells": stage_cells,
                            "route_cells": route_cells})
        for stage in stages:
            stage_meta = (configs.get(stage["name"]) or stage_rows[stage["name"]])[0]
            for name in sorted(referenced_forms([stage])):
                try:
                    _form(company, name)
                except (frappe.PermissionError, frappe.ValidationError) as error:
                    codec.failure(stage_meta, "settings", str(error))
    return definitions


def _confirmation_key(fingerprint):
    from asoud_erp.api.v1.form_excel import _confirmation_key as form_confirmation

    return hmac.digest(_key(), form_confirmation(fingerprint), "sha256")


def preview(company, content):
    _scope(company)
    try:
        sheets, sources, fingerprint = _parse(company, content)
        definitions = _validate(company, sheets, sources)
    except (WorkbookError, origin.OriginError) as error:
        details = error.details if isinstance(error, WorkbookError) else {
            "sheet": "Manifest", "row": 1, "column": "origin_ticket", "message": str(error)}
        return success({"forms": [], "errors": [details], "confirmation": None})
    return success({"forms": [{"title": item["title"], "schema": {"title": item["title"],
        "kind": "Workflow", "module": item["module"]}, "steps_count": len(item["stages"]),
        "action": "update" if item["source"] else "create", "new_version": item["new_version"]} for item in definitions], "errors": [],
        "confirmation": _issue(company, "template", [], key=_confirmation_key(fingerprint))})


def _replace_graph(company, item, request_key):
    from asoud_erp.api.v1 import workflow, workflow_versions
    from asoud_erp.services.workflow_condition_binding import assert_editable
    from asoud_erp.services.workflow_lifecycle import require_activation_ready
    from asoud_erp.services.workflow_start_settings import save as save_start

    source = item["source"]
    copy_maps = {}
    if source:
        original = _editable_source(company, source["form"])
        if original.version_root and original.version_root != original.name:
            lineage = workflow_versions._doc(original.version_root, "write", lock=True)
            if lineage.company != company:
                frappe.throw("نسخه به خانوادهٔ دفتر دیگری تعلق دارد.", frappe.PermissionError)
        original = _editable_source(company, original.name, lock=True)
        if _graph(original, lock=True)[2] != source["version"]:
            frappe.throw("نسخهٔ مبدأ تغییر کرده است؛ دوباره خروجی بگیرید.", frappe.TimestampMismatchError)
        if original.status == "Active" or original.published_version:
            name = workflow_versions._create_draft(original.name, str(original.modified), request_key,
                copy_maps=copy_maps)["data"]["name"]
        else:
            name = original.name
    else:
        name = workflow.create_workflow_draft(item["title"], item["module"], item["target"],
            company=company, process_description=item["description"])["data"]["name"]
    assert_editable(name)
    doc = _editable_source(company, name, lock=True)
    stored = {row.name: row for row in frappe.get_all(STAGE, filters={"workflow_definition": name},
        fields=["name", "stage_type"], limit_page_length=201)}
    if len(stored) > 200:
        frappe.throw("تعداد مراحل پیش‌نویس از ظرفیت ورود بیشتر است.")
    start = next((row.name for row in stored.values() if row.stage_type == "Start"), None)
    original_stages = copy_maps.get("stages", {})
    original_edges = copy_maps.get("routes", {})
    mapping = {}
    for row in item["stages"]:
        identity = row["name"]
        current = original_stages.get(identity, identity)
        if row["stage_type"] == "Start":
            mapping[identity] = start
        elif current in stored and stored[current].stage_type == row["stage_type"]:
            mapping[identity] = current
        else:
            mapping[identity] = frappe.generate_hash(length=20)
    declared_edges = {original_edges.get(edge["name"], edge["name"]) for edge in item["edges"] if edge["name"]}
    stored_edges = set(frappe.get_all(EDGE, filters={"workflow_definition": name}, pluck="name", limit_page_length=0))
    for edge in stored_edges - declared_edges:
        frappe.delete_doc(EDGE, edge)
    for row in item["stages"]:
        identity = mapping[row["name"]]
        stage = frappe.get_doc(STAGE, identity) if identity in stored else frappe.new_doc(STAGE)
        stage.update({key: row[key] for key in ("stage_type", "stage_title", "sequence_no", "position_x", "position_y")})
        if stage.is_new():
            stage.update({"workflow_definition": name, "stage_key": f"xlsx-{frappe.generate_hash(length=24)}"})
            _at_cell(item["stage_cells"][row["name"]], "stage_ref", lambda: stage.insert(set_name=identity))
        else:
            _at_cell(item["stage_cells"][row["name"]], "stage_ref", stage.save)
    for route, cell in zip(item["edges"], item["route_cells"], strict=True):
        edge = {**{key: value for key, value in route.items() if key != "name"},
                "from_stage": mapping[route["from_stage"]], "to_stage": mapping[route["to_stage"]],
                "condition_json": json.dumps(rebind(json.loads(route["condition_json"]), mapping))}
        current = original_edges.get(route["name"], route["name"])
        if current in stored_edges:
            doc_edge = frappe.get_doc(EDGE, current, for_update=True)
            doc_edge.update(edge)
            _at_cell(cell, "condition", doc_edge.save)
        else:
            doc_edge = frappe.get_doc({"doctype": EDGE, "workflow_definition": name, **edge})
            _at_cell(cell, "condition", doc_edge.insert)
    for identity in stored.keys() - set(mapping.values()):
        frappe.delete_doc(STAGE, identity)
    _at_cell(item["start_cell"], "settings", lambda: save_start(name, rebind(item["start"], mapping)))
    for row in sorted(item["stages"], key=lambda stage: (
            stage["stage_type"] in {"Condition", "Wait", "System Action"}, stage["sequence_no"])):
        if row["stage_type"] != "Start":
            config = rebind(json.loads(row["config_json"]), mapping)
            cell = item["stage_cells"][row["name"]]
            def save_settings():
                result = workflow.save_stage_settings(name, mapping[row["name"]],
                    {"title": row["stage_title"], **config})
                notice = (result.get("data") or {}).get("notice")
                if notice:
                    raise ValueError(notice)
            _at_cell(cell, "settings" if cell["_sheet"] == "StageSettings" else "type", save_settings)
    doc.reload()
    doc.workflow_title, doc.process_description = item["title"], item["description"]
    doc.steps_count = len(mapping) - 1
    doc.version_no += 1
    doc.save()
    _at_cell(item["origin_row"], "workflow_ref", lambda: require_activation_ready(doc))
    return {"name": name, "title": item["title"]}


def commit(company, content, confirmation):
    from asoud_erp.api.v1.form_excel import _canonical, _hash, _receipt, _receipt_method
    from asoud_erp.services.workflow_check import referenced_forms

    _scope(company)
    try:
        sheets, sources, fingerprint = _parse(company, content)
        origin.verify_origin(_confirmation_key(fingerprint), confirmation, site=frappe.local.site, company=company)
    except (WorkbookError, origin.OriginError) as error:
        frappe.throw(str(error))
    frappe.db.get_value("Company", company, "name", for_update=True)
    frappe.get_doc("User", frappe.session.user, for_update=True)
    _scope(company, lock=True)
    method = _receipt_method(company, "workflow")
    body = {sheet: [{key: value for key, value in row.items() if not key.startswith("_")}
                    for row in rows] for sheet, rows in sheets.items()}
    key = _hash(_canonical([method, body, sources]).encode())
    old = frappe.db.get_value("ASOUD API Request", {"request_key": key, "method": method},
        ["owner", "response_json"], as_dict=True, for_update=True)
    if old:
        if old.owner != frappe.session.user:
            frappe.throw("این دسته قبلاً برای این دفتر ثبت شده است.")
        return success({**json.loads(old.response_json), "replayed": True})
    try:
        definitions = _validate(company, sheets, sources)
    except WorkbookError as error:
        details = error.details
        frappe.throw(f"{details['sheet']} · {details['row']} · {details['column']}: {error}")
    form_names = {name for item in definitions for name in referenced_forms(item["stages"])}
    for source in sources.values():
        old_source = frappe.db.get_value(DEFINITION, source["form"], "source_form")
        if old_source:
            form_names.add(old_source)
    for name in sorted(form_names):
        _form(company, name, lock=True)
    frappe.db.savepoint("workflow_excel_batch")
    try:
        saved = []
        for index, item in enumerate(definitions):
            try:
                saved.append(_replace_graph(company, item, f"{key[:50]}-{index}"))
            except WorkbookError as error:
                details = error.details
                frappe.throw(f"{details['sheet']} · {details['row']} · {details['column']}: {error}")
            except frappe.ValidationError as error:
                origin_row = item["origin_row"]
                frappe.throw(f"{origin_row['_sheet']} · {origin_row['_row']} · workflow_ref: {error}")
        result = {"id": key, "forms": saved}
        _receipt(key, method, fingerprint, result)
    except Exception:
        frappe.db.rollback(save_point="workflow_excel_batch")
        raise
    return success({**result, "replayed": False})


def history(company, start):
    from asoud_erp.api.v1.form_excel import _PAGE, _page, _receipt_method

    _scope(company)
    rows = frappe.get_all("ASOUD API Request", filters={"method": _receipt_method(company, "workflow"),
        "owner": frappe.session.user, "status": "Completed"}, fields=["name", "creation", "response_json"],
        order_by="creation desc, name desc", limit_start=_page(start), limit_page_length=_PAGE + 1)
    return success({"items": [{"id": row.name, "created_at": str(row.creation),
                              "count": len(json.loads(row.response_json)["forms"])} for row in rows[:_PAGE]],
                    "has_more": len(rows) > _PAGE})
