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
from asoud_erp.services.workflow_contract import activation_requirements, is_system_workflow
from asoud_erp.services.workflow_template_copy import rebind

DEFINITION = "ASOUD Workflow Definition"
STAGE = "ASOUD Workflow Stage"
EDGE = "ASOUD Workflow Transition"
START_FIELDS = {"trigger_type", "initiator_roles", "submission_source", "allow_manager_restart", "source_route"}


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
        sources.append({"ref": ref, "form": name, "basis": basis, "version": str(doc.modified)})
        for stage in frappe.get_list(STAGE, filters={"workflow_definition": name},
            fields=["name", "stage_type", "stage_title", "sequence_no", "position_x", "position_y", "config_json"],
            order_by="sequence_no asc, name asc", limit_page_length=201):
            settings = json.loads(stage.config_json or "{}")
            row = {**item, "stage_ref": stage.name}
            tables["Stages"].append({**row, "type": stage.stage_type, "title": stage.stage_title,
                "order": stage.sequence_no, "x": stage.position_x, "y": stage.position_y})
            if stage.stage_type == "Start":
                tables["Start"].append({**item, "settings": {key: value for key, value in settings.items() if key in START_FIELDS}})
            else:
                tables["StageSettings"].append({**row, "settings": settings})
        for edge in frappe.get_list(EDGE, filters={"workflow_definition": name},
            fields=["from_stage", "to_stage", "transition_label", "condition_json"],
            order_by="sequence_no asc, name asc", limit_page_length=1001):
            tables["Routes"].append({**item, "from_stage": edge.from_stage, "to_stage": edge.to_stage,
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


def _validate(company, sheets, sources, *, check_version=True):
    from asoud_erp.api.v1.workflow import MODULE_DOCTYPES
    from asoud_erp.services.modules import normalize_module_key
    from asoud_erp.services.workflow_check import referenced_forms
    from asoud_erp.services.workflow_routes import action_code
    from asoud_erp.services.workflow_stage_policy import normalize_stage_config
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
        if source:
            doc = _editable_source(company, source["form"])
            if (check_version and str(doc.modified) != source["version"]) or doc.target_doctype != target or doc.module_key != module:
                codec.failure(row, "workflow_ref", "نسخهٔ مبدأ یا نوع سند تغییر کرده است؛ دوباره خروجی بگیرید.")
        starts = groups["Start"].get(ref, [])
        if len(starts) != 1:
            codec.failure(row, "workflow_ref", "تنظیمات شروع لازم است.")
        start = codec.object_value(starts[0], "settings")
        try:
            start_config = normalize_settings(start)
            binding = start_config.get("submission_source")
            # A cloned version is checked against its family during bind/publication.
            if binding:
                validate_selection(company, {**start, "source_route": "Available"})
            else:
                validate_selection(company, start)
        except (ValueError, frappe.ValidationError) as error:
            codec.failure(starts[0], "settings", str(error))
        stages, edges = [], []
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
                    normalize_stage_config(kind, {"title": label, **config})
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
        for i, route in enumerate(groups["Routes"].get(ref, [])):
            origin_id, destination = (_text(route, key) for key in ("from_stage", "to_stage"))
            if origin_id not in stage_rows or destination not in stage_rows:
                codec.failure(route, "to_stage", "مبدأ یا مقصد مسیر شناخته نشده است.")
            condition = codec.object_value(route, "condition")
            if "action" in condition:
                condition["action"] = action_code(condition["action"])
            edges.append({"from_stage": origin_id, "to_stage": destination,
                          "transition_label": _text(route, "label") if route["label"] else "",
                          "condition_json": json.dumps(condition), "sequence_no": i})
        issues = activation_requirements(stages, edges)
        if issues:
            codec.failure(row, "workflow_ref", " ".join(issues))
        definitions.append({"title": title, "description": description, "module": module, "target": target,
                            "source": source, "start": start, "stages": stages, "edges": edges,
                            "origin_row": row})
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
        "action": "update" if item["source"] else "create"} for item in definitions], "errors": [],
        "confirmation": _issue(company, "template", [], key=_confirmation_key(fingerprint))})


def _replace_graph(company, item, request_key):
    from asoud_erp.api.v1 import workflow, workflow_versions
    from asoud_erp.services.workflow_condition_binding import assert_editable
    from asoud_erp.services.workflow_lifecycle import require_activation_ready
    from asoud_erp.services.workflow_start_settings import save as save_start

    source = item["source"]
    if source:
        original = _editable_source(company, source["form"])
        if str(original.modified) != source["version"]:
            frappe.throw("نسخهٔ مبدأ تغییر کرده است؛ دوباره خروجی بگیرید.", frappe.TimestampMismatchError)
        if original.status == "Active" or original.published_version:
            name = workflow_versions.create_draft(original.name, source["version"], request_key)["data"]["name"]
        else:
            name = original.name
    else:
        name = workflow.create_workflow_draft(item["title"], item["module"], item["target"],
            company=company, process_description=item["description"])["data"]["name"]
    assert_editable(name)
    doc = _editable_source(company, name, lock=True)
    if source and name == source["form"] and str(doc.modified) != source["version"]:
        frappe.throw("نسخهٔ مبدأ تغییر کرده است؛ دوباره خروجی بگیرید.", frappe.TimestampMismatchError)
    stored = {row.name: row for row in frappe.get_all(STAGE, filters={"workflow_definition": name},
        fields=["name", "stage_type"], limit_page_length=201)}
    if len(stored) > 200:
        frappe.throw("تعداد مراحل پیش‌نویس از ظرفیت ورود بیشتر است.")
    start = next((row.name for row in stored.values() if row.stage_type == "Start"), None)
    mapping = {}
    for row in item["stages"]:
        identity = row["name"]
        if row["stage_type"] == "Start":
            mapping[identity] = start
        elif identity in stored and stored[identity].stage_type == row["stage_type"]:
            mapping[identity] = identity
        else:
            mapping[identity] = frappe.generate_hash(length=20)
    for edge in frappe.get_all(EDGE, filters={"workflow_definition": name}, pluck="name", limit_page_length=0):
        frappe.delete_doc(EDGE, edge)
    for identity in stored.keys() - set(mapping.values()):
        frappe.delete_doc(STAGE, identity)
    for row in item["stages"]:
        identity = mapping[row["name"]]
        stage = frappe.get_doc(STAGE, identity) if identity in stored else frappe.new_doc(STAGE)
        stage.update({key: row[key] for key in ("stage_type", "stage_title", "sequence_no", "position_x", "position_y")})
        if stage.is_new():
            stage.update({"workflow_definition": name, "stage_key": f"xlsx-{frappe.generate_hash(length=24)}"})
            stage.insert(set_name=identity)
        else:
            stage.save()
    for route in item["edges"]:
        edge = {**route, "from_stage": mapping[route["from_stage"]], "to_stage": mapping[route["to_stage"]],
                "condition_json": json.dumps(rebind(json.loads(route["condition_json"]), mapping))}
        frappe.get_doc({"doctype": EDGE, "workflow_definition": name, **edge}).insert()
    save_start(name, rebind(item["start"], mapping))
    for row in item["stages"]:
        if row["stage_type"] != "Start":
            config = rebind(json.loads(row["config_json"]), mapping)
            workflow.save_stage_settings(name, mapping[row["name"]], {"title": row["stage_title"], **config})
    doc.reload()
    doc.workflow_title, doc.process_description = item["title"], item["description"]
    doc.steps_count = len(mapping) - 1
    doc.version_no += 1
    doc.save()
    require_activation_ready(doc)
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
        frappe.throw(str(error))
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
