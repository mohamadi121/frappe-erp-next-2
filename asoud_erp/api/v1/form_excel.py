"""Batch XLSX for general request and document definitions; never issues or publishes."""

import base64
import binascii
import hashlib
import hmac
import json
import secrets

import frappe

from asoud_erp.api.v1 import forms
from asoud_erp.api.v1.responses import success
from asoud_erp.services import form_excel_origin as origin
from asoud_erp.services import form_excel_workbook as codec
from asoud_erp.services import form_schema
from asoud_erp.services.erp_documents import has_roles, require_roles
from asoud_erp.services.hr_template_identity import template_family
from asoud_erp.services.office_permission_scope import managed, native_roles
from asoud_erp.services.request_access import require_company
from asoud_erp.services.secretariat_routing import office_matches

_RECEIPT = "ASOUD API Request"
_FORM = "ASOUD Form"
_PAGE = 30


def _role_here(user, company):
    return user == "Administrator" or not managed(user) or bool(set(native_roles(user, company)).intersection(forms.DESIGNERS))


def available_for_catalog(company):
    """Only for an already authorized management catalog. A hint, never a grant."""
    key = frappe.conf.get("asoud_form_excel_origin_key")
    user = frappe.session.user
    return (isinstance(key, str) and len(key.encode("utf-8")) >= 32
            and _role_here(user, company) and office_matches(company, user))


def _scope(company, *, lock=False):
    user = frappe.session.user
    require_roles(forms.DESIGNERS)
    require_company(company)
    if not _role_here(user, company):
        frappe.throw("در این دفتر مجوز مدیریت فرم‌ها را ندارید.", frappe.PermissionError)
    if not office_matches(company, user, lock=lock):
        frappe.throw("دفتر جاری تغییر کرده یا انتخاب نشده است.", frappe.PermissionError)


def _key():
    value = frappe.conf.get("asoud_form_excel_origin_key")
    if not isinstance(value, str) or len(value.encode("utf-8")) < 32:
        frappe.throw("کلید منشأ اکسل در این سایت تنظیم نشده است.")
    return value.encode("utf-8")


def _site():
    return frappe.local.site


def _hash(value):
    return hashlib.sha256(value).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _receipt_method(company, mode="batch"):
    return f"forms-xlsx-{mode}:" + _hash(_canonical([_site(), company]).encode())


def _page(start):
    try:
        return max(0, min(int(start), 100_000))
    except (ValueError, TypeError):
        frappe.throw("صفحه انتخاب‌شده معتبر نیست.")


def _error(error):
    frappe.throw(str(error))


def _guard_literals(schema):
    for field in form_schema.fields(schema):
        for node in [field, *field.get("columns", [])]:
            if (node.get("sensitive") or node.get("type") == "Link") and node.get("default") not in (None, "", []):
                forms.fail("تعریف دارای مقدار ثابت پیوند یا فیلد محرمانه است و قابل انتقال نیست.")


def _download(filename, **args):
    try:
        dictionary = codec.catalog_rows(vars(form_schema), forms.NATIVE, forms.CHILDREN)
        version = "0.4" if any('hr_template' in row['schema'] for row in args.get('forms', [])) else "0.3"
        content = codec.write_workbook(version=version, dictionary=dictionary, **args)
    except (codec.WorkbookError, origin.OriginError) as error:
        _error(error)
    except (KeyError, TypeError, ValueError):
        frappe.throw("ساختار تعریف ذخیره‌شده با خروجی اکسل سازگار نیست.")
    return success({"filename": filename, "content": base64.b64encode(content).decode("ascii")})


@frappe.whitelist(methods=["GET", "POST"])
def get_catalog(company, start=0, mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import catalog

        return catalog(company, start)
    _scope(company)
    # Selector authorizes each candidate explicitly; never rely on selected IDs on export.
    matches = frappe.get_all(_FORM, filters={"company": company, "kind": ["in", codec.GENERAL_KINDS]},
                             fields=["name", "title", "kind", "draft_version", "active_revision", "module_key"],
                             order_by="name asc", limit_start=_page(start), limit_page_length=_PAGE + 1)
    rows = [{"name": r.name, "title": r.title, "kind": r.kind, "draft_version": r.draft_version,
             "published": bool(r.active_revision)} for r in matches[:_PAGE]
            if not template_family(company, r.name, r.module_key) or (
                template_family(company, r.name, r.module_key) in codec.HR_FAMILIES and _hr_allowed(company))]
    return success({"items": rows, "has_more": len(matches) > _PAGE})


@frappe.whitelist(methods=["GET", "POST"])
def get_template(company, include_hr=0, mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import template

        return template(company)
    _scope(company)
    ticket = origin.issue_origin(_key(), site=_site(), company=company, purpose="template", sources=[])
    payload = []
    if str(include_hr) == '1':
        require_roles(('System Manager', 'HR Manager'), company)
        from asoud_erp.services import employment_certificates, hiring_orders, personnel_introduction_letters
        from asoud_erp.services.employment_contract import (
            DEFAULT_CLAUSES,
            DEFAULT_SALARY_ROWS,
            validate_contract_template,
        )
        from asoud_erp.services.salary_change_orders import default_template
        templates = [('contract', validate_contract_template(DEFAULT_CLAUSES, DEFAULT_SALARY_ROWS), 'قالب قرارداد، تمدید و الحاقیه'),
                     ('salary', default_template(), 'قالب تغییر حقوق و مزایا'),
                     ('certificate', employment_certificates.validate_template(employment_certificates.DEFAULT_TEMPLATE), 'قالب گواهی اشتغال'),
                     ('introduction', personnel_introduction_letters.validate_template(personnel_introduction_letters.DEFAULT_TEMPLATE), 'قالب معرفی‌نامه'),
                     ('hiring', hiring_orders.default_template(), 'قالب حکم استخدام')]
        payload = [{'ref': family, 'schema': codec.encode_hr_template(family, template, title,
                    _hr_version(company, family))} for family, template, title in templates]
    return _download("ASOUD-Form-Template.xlsx", forms=payload, kind="template", ticket=ticket)


@frappe.whitelist(methods=["POST"])
def export_workbook(company, selections, basis="draft", mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import export

        return export(company, selections, basis)
    _scope(company)
    if isinstance(selections, str):
        try:
            selections = json.loads(selections)
        except ValueError:
            frappe.throw("فهرست فرم‌های انتخاب‌شده معتبر نیست.")
    if (basis not in ("draft", "published") or not isinstance(selections, list)
            or not 1 <= len(selections) <= codec.LIMITS["Forms"]
            or any(not isinstance(x, str) or not x or len(x) > 140 for x in selections)
            or len(set(selections)) != len(selections)):
        frappe.throw("فهرست فرم‌ها یا نسخهٔ انتخاب‌شده معتبر نیست.")
    rows = frappe.get_all(_FORM, filters={"name": ["in", selections], "company": company,
                                         "kind": ["in", codec.GENERAL_KINDS]},
                          fields=["name", "title", "kind", "module_key", "draft_json", "draft_version", "active_revision"],
                          limit_page_length=len(selections))
    by_name = {r.name: r for r in rows if not template_family(company, r.name, r.module_key) or (
        template_family(company, r.name, r.module_key) in codec.HR_FAMILIES and _hr_allowed(company))}
    if set(by_name) != set(selections):
        frappe.throw("یک یا چند فرم در این دفتر قابل دریافت نیست.", frappe.PermissionError)
    published = {}
    if basis == "published":
        ids = [r.active_revision for r in rows if r.active_revision]
        for rev in frappe.get_all("ASOUD Form Revision", filters={"name": ["in", ids or [""]]},
                                  fields=["name", "form", "version", "schema_json"], limit_page_length=len(selections)):
            published[rev.form] = rev
        if any(name not in published or published[name].name != by_name[name].active_revision for name in selections):
            frappe.throw("یک یا چند فرم نسخهٔ منتشرشده ندارد.")
    payload, sources, notes = [], [], []
    for i, name in enumerate(selections, 1):
        r = by_name[name]
        ref = f"r{i:03}"
        try:
            schema = json.loads(r.draft_json if basis == "draft" else published[name].schema_json)
        except (TypeError, ValueError):
            frappe.throw("تعریف ذخیره‌شدهٔ یکی از فرم‌ها قابل خواندن نیست.")
        family = template_family(company, name, r.module_key)
        if family:
            schema = codec.encode_hr_template(family, schema, r.title, r.draft_version)
        if not isinstance(schema, dict) or schema.get("kind") != r.kind or (not family and template_family(
            company, name, schema.get("module")
        )):
            frappe.throw("تعریف تخصصی یا غیرعمومی قابل خروجی نیست.")
        _guard_literals(schema)
        payload.append({"ref": ref, "schema": schema})
        sources.append({"ref": ref, "form": name, "basis": basis,
                        "version": str(r.draft_version if basis == "draft" else published[name].name)})
        version = r.draft_version if basis == "draft" else published[name].version
        label = "پیش‌نویس مبدأ" if basis == "draft" else "نسخهٔ منتشرشدهٔ مبدأ"
        notes.append((ref, f"{label}، شماره {version}"))
    ticket = origin.issue_origin(_key(), site=_site(), company=company, purpose="export", sources=sources)
    return _download("ASOUD-Form-Export.xlsx", forms=payload, kind="export", ticket=ticket, source_notes=notes)


def _decode(content, company):
    if not isinstance(content, str) or len(content) > ((codec.MAX_BYTES + 2) // 3) * 4:
        raise codec.WorkbookError("اندازه فایل اکسل بیش از حد مجاز است.")
    try:
        raw = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError):
        raise codec.WorkbookError("فایل اکسل قابل خواندن نیست.") from None
    metadata, rows = codec.read_workbook(raw)
    claims = origin.verify_origin(_key(), metadata.get("origin_ticket"), site=_site(), company=company)
    if metadata.get("source_kind") != claims["purpose"]:
        raise codec.WorkbookError("نوع فایل با رسید منشأ آن هم‌خوانی ندارد.", column="source_kind")
    if claims["purpose"] == "export" and {r["ref"] for r in rows} - {r["ref"] for r in claims["sources"]}:
        raise codec.WorkbookError("برای افزودن تعریف جدید از قالب خالی همان دفتر استفاده کنید.", "Forms")
    return rows, _hash(raw)


def _confirmation_key(content_id):
    # Separate audience/key from origin. A preview is tied to both account and live session.
    message = _canonical(["form-excel-preview-0.2", frappe.session.user, frappe.session.sid, content_id])
    return hmac.digest(_key(), message.encode(), "sha256")


def _validate(company, rows, *, check_versions=True):
    errors = []
    if not rows:
        return [{"sheet": "Forms", "row": 7, "column": "form_ref", "message": "حداقل یک فرم وارد کنید."}]
    used = set()
    families = set()
    departments = set()
    roles = set()
    for row in rows:
        schema = row["schema"]
        access = schema.get("access", {})
        if isinstance(access, dict):
            if isinstance(access.get("departments"), list):
                departments.update(x for x in access["departments"] if isinstance(x, str))
            if isinstance(access.get("roles"), list):
                roles.update(x for x in access["roles"] if isinstance(x, str))
    units = set(frappe.get_list("Department", filters={"company": company, "disabled": 0, "name": ["in", list(departments)]},
                                pluck="name", limit_page_length=len(departments))) if departments else set()
    enabled = set(frappe.get_all("Role", filters={"disabled": 0, "name": ["in", list(roles)]},
                                 pluck="name", limit_page_length=len(roles))) if roles else set()
    for row in rows:
        schema = row["schema"]
        try:
            if 'hr_template' in schema:
                family, _, _ = _hr_validate(company, schema, check_version=check_versions)
                if family in families:
                    forms.fail('در هر دسته فقط یک تعریف از هر قالب تخصصی مجاز است.')
                families.add(family)
                row['fingerprint'] = _hash(_canonical(schema).encode())
                continue
            if schema.get("kind") not in codec.GENERAL_KINDS:
                forms.fail("فقط تعریف درخواست و سند عمومی قابل ورود است.")
            if schema.get("schema_version") != 2:
                forms.fail("ثبت گروهی به شِمای نسخه ۲ نیاز دارد؛ تعریف قدیمی را ابتدا در طراح استاندارد بررسی کنید.")
            access = schema.get("access", {})
            if not isinstance(access, dict) or set(access) - {"mode", "roles", "departments"}:
                forms.fail("ساختار دسترسی فرم معتبر نیست.")
            if schema.get("workflow") is not None and (
                not isinstance(schema["workflow"], str) or len(schema["workflow"]) > 140
            ):
                forms.fail("شناسه گردش‌کار معتبر نیست.")
            if template_family(company, None, schema.get("module")):
                forms.fail(forms.HR_TEMPLATE_ERROR)
            normalized = form_schema.validate_schema(schema)
            _guard_literals(schema)
            if _canonical(normalized) != _canonical(schema):
                forms.fail("اعتبارسنجی ساختار تعریف را تغییر داد؛ ورود بدون اتلاف ممکن نیست.")
            if schema.get("workflow"):
                wf = frappe.db.get_value(
                    "ASOUD Workflow Definition", {"name": schema["workflow"], "company": company,
                                                  "status": "Active", "readiness_status": "Ready"}, "name"
                )
                if not wf:
                    forms.fail("مرجع گردش‌کار در این دفتر فعال و مجاز نیست.")
            if schema["kind"] == "Document":
                forms.native_mapping(schema)
            else:
                forms.workflow_mapping(schema, company)
            if set(access.get("departments", [])) - units or set(access.get("roles", [])) - enabled:
                forms.fail("واحد یا نقش در این دفتر معتبر نیست.")
            fingerprint = _hash(_canonical(schema).encode())
            if fingerprint in used:
                forms.fail("تعریف تکراری در فایل وجود دارد.")
            used.add(fingerprint)
            row["fingerprint"] = fingerprint
        except (frappe.ValidationError, ValueError, TypeError, AttributeError) as error:
            text = str(error) if isinstance(error, frappe.ValidationError) else "ساختار تعریف یا مرجع فرم معتبر نیست."
            errors.append({"sheet": "Forms", "row": row["row"], "column": "form_ref", "message": text})
    return errors


@frappe.whitelist(methods=["POST"])
def preview_workbook(company, content, mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import preview

        return preview(company, content)
    _scope(company)
    try:
        rows, fingerprint = _decode(content, company)
    except (codec.WorkbookError, origin.OriginError) as error:
        result = error.details if isinstance(error, codec.WorkbookError) else {
            "sheet": "Manifest", "row": 7, "column": "origin_ticket", "message": str(error)
        }
        return success({"forms": [], "errors": [result], "confirmation": None})
    errors = _validate(company, rows)
    confirmation = None if errors else origin.issue_origin(
        _confirmation_key(fingerprint), site=_site(), company=company, purpose="template", sources=[]
    )
    return success({"forms": [{"title": r["schema"]["title"], "schema": r["schema"]} for r in rows] if not errors else [],
                    "errors": errors, "confirmation": confirmation})


def _receipt(key, method, fingerprint, result):
    frappe.get_doc({"doctype": _RECEIPT, "request_key": key, "method": method, "status": "Completed",
                    "payload_hash": fingerprint, "response_json": _canonical(result)}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def commit_workbook(company, content, confirmation, mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import commit

        return commit(company, content, confirmation)
    _scope(company)
    try:
        rows, fingerprint = _decode(content, company)
        origin.verify_origin(_confirmation_key(fingerprint), confirmation, site=_site(), company=company)
    except (codec.WorkbookError, origin.OriginError) as error:
        _error(error)
    # Serialize batch and per-form receipts inside this Company; retain standard form save and its own guards.
    if not frappe.db.get_value("Company", company, "name", for_update=True):
        frappe.throw("دفتر کار معتبر نیست.")
    frappe.get_doc("User", frappe.session.user, for_update=True)
    _scope(company, lock=True)
    errors = _validate(company, rows, check_versions=False)
    if errors:
        frappe.throw(errors[0]["message"])
    method = _receipt_method(company)
    fingerprints = [r["fingerprint"] for r in rows]
    batch = _hash(_canonical([method, sorted(fingerprints)]).encode())
    old = frappe.db.get_value(_RECEIPT, batch, ["owner", "method", "response_json"], as_dict=True, for_update=True)
    if old:
        if old.method != method or old.owner != frappe.session.user:
            frappe.throw("این دسته قبلاً برای این دفتر ثبت شده است.")
        return success({**json.loads(old.response_json), "replayed": True})
    single_method = _receipt_method(company, "definition")
    single_keys = [_hash(_canonical([single_method, f]).encode()) for f in fingerprints]
    for key in single_keys:
        if frappe.db.get_value(_RECEIPT, key, "name", for_update=True):
            frappe.throw("حداقل یکی از تعریف‌ها قبلاً به این دفتر وارد شده است.")
    savepoint = "asoud_bulk_form_excel"
    frappe.db.savepoint(savepoint)
    try:
        created = []
        for row, single in zip(rows, single_keys, strict=True):
            schema = row["schema"]
            # Random per-create client id; no incoming name, preset identity or revision is reused.
            client_id = "xlsx-" + secrets.token_hex(24)
            expected = _hash(f"{company}:{frappe.session.user}:{client_id}".encode())[:32]
            if frappe.db.exists(_FORM, expected):
                frappe.throw("شناسه پیش‌نویس تکراری است؛ دوباره تلاش کنید.")
            item = (_hr_save(company, schema) if 'hr_template' in schema else
                    forms.save_form(company, schema, client_id=client_id)["data"])
            created.append({"name": item["name"], "title": schema["title"]})
            _receipt(single, single_method, row["fingerprint"], {})
        result = {"id": batch, "forms": created}
        _receipt(batch, method, fingerprint, result)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise
    return success({**result, "replayed": False})


@frappe.whitelist(methods=["GET", "POST"])
def list_history(company, start=0, mode=None):
    if mode == "workflow":
        from asoud_erp.services.workflow_excel import history

        return history(company, start)
    _scope(company)
    receipts = frappe.get_all(_RECEIPT, filters={"method": _receipt_method(company), "status": "Completed",
                                                 "owner": frappe.session.user},
                              fields=["name", "creation", "response_json"],
                              order_by="creation desc, name desc", limit_start=_page(start), limit_page_length=_PAGE + 1)
    return success({"items": [{"id": r.name, "created_at": str(r.creation),
                              "count": len(json.loads(r.response_json)["forms"])} for r in receipts[:_PAGE]],
                    "has_more": len(receipts) > _PAGE})


def _hr_allowed(company):
    return has_roles(('System Manager', 'HR Manager'), company)


def _hr_name(company, family):
    from asoud_erp.api.v1 import hiring_orders, salary_change_orders
    from asoud_erp.services.hr_template_identity import template_name
    if family == 'hiring':
        return hiring_orders._template_form_name(company)
    return (template_name(family, company) if family != 'salary'
            else salary_change_orders._template_form_name(company))


def _hr_version(company, family):
    name = _hr_name(company, family)
    return int(frappe.db.get_value(_FORM, {'name': name, 'company': company}, 'draft_version') or 0) if name else 0


def _hr_validate(company, schema, *, check_version=True):
    require_roles(('System Manager', 'HR Manager'), company)
    family, template, version = codec.decode_hr_template(schema)
    if family in forms._ambiguous_hr_templates(company):
        forms.fail('بیش از یک قالب تخصصی هم‌نوع وجود دارد؛ ابتدا تعیین تکلیف کنید.')
    if check_version and _hr_version(company, family) != version:
        forms.fail('نسخهٔ قالب تخصصی تغییر کرده است؛ اکسل را دوباره از همین دفتر دریافت کنید.')
    normalized = _hr_normalize(company, family, template)
    if _canonical(template) != _canonical(normalized):
        forms.fail('تعریف تخصصی بدون اتلاف قابل ورود نیست؛ تنظیمات و ترتیب مواد را بررسی کنید.')
    return family, template, version


def _hr_normalize(company, family, template):
    if family == 'contract':
        from asoud_erp.services.employment_contract import validate_contract_template
        from asoud_erp.services.employment_contract_workflow import validate_workflow
        normalized = validate_contract_template(template['clauses'], template['salary_rows'],
                                                 template['title'], workflow=template.get('workflow'))
    elif family == 'certificate':
        from asoud_erp.services.employment_certificate_workflow import validate_workflow
        from asoud_erp.services.employment_certificates import validate_template
        normalized = validate_template(template)
    elif family == 'introduction':
        from asoud_erp.services.personnel_introduction_letter_workflow import validate_workflow
        from asoud_erp.services.personnel_introduction_letters import validate_template
        normalized = validate_template(template)
    elif family == 'hiring':
        from asoud_erp.services.hiring_order_workflow import validate_workflow
        from asoud_erp.services.hiring_orders import validate_template
        normalized = validate_template(template)
        allowed_refs = {'base', 'variable'} | {
            f'component.{name}' for name in frappe.get_all('Salary Component', filters={'disabled': 0}, pluck='name')
        }
        if any(row['field_ref'] not in allowed_refs for row in normalized['payroll_rows']):
            forms.fail('قلم حقوق از فهرست معتبر انتخاب نشده است.')
    else:
        from asoud_erp.services.salary_change_order_workflow import validate_workflow
        from asoud_erp.services.salary_change_orders import validate_template
        normalized = validate_template(template)
    if normalized.get('workflow'):
        validate_workflow(normalized['workflow'], company)
    return normalized


def _hr_save(company, schema, *, editor=False):
    from asoud_erp.api.v1 import employment_contracts, salary_change_orders
    frappe.db.get_value("Company", company, "name", for_update=True)
    family, template, version = _hr_validate(company, schema)
    if family == 'contract':
        response = employment_contracts.save_contract_template(company, template['clauses'], template['salary_rows'],
            template['title'], expected_version=version, workflow=template.get('workflow'))
        name = response['data']['template_id']
    elif family in ('certificate', 'introduction'):
        from asoud_erp.api.v1 import employment_certificates, personnel_introduction_letters
        service = employment_certificates if family == 'certificate' else personnel_introduction_letters
        response = service.save_template_draft(company, revision=version, **template)
        name = response['data']['name']
    else:
        if family == 'hiring':
            from asoud_erp.api.v1 import hiring_orders
            response = hiring_orders.save_hiring_order_template(company, revision=version, template=template)
        else:
            response = salary_change_orders.save_salary_change_order_template(company, revision=version, template=template)
        name = _hr_name(company, family)
    return response if editor else {'name': name}


def save_specialist_design(company, family, template, expected_version, name=None):
    """Adapt the existing typed editor to the same lossless schema as Excel."""
    require_company(company)
    require_roles(('System Manager', 'HR Manager'), company)
    if family not in codec.HR_FAMILIES or not isinstance(template, dict):
        forms.fail('نوع قالب تخصصی معتبر نیست.')
    frappe.db.get_value("Company", company, "name", for_update=True)
    if family in forms._ambiguous_hr_templates(company):
        forms.fail('قالب تخصصی تکراری است.')
    current_name = _hr_name(company, family)
    if name and name != current_name:
        forms.fail('قالب متعلق به این دفتر نیست.')
    version = _hr_version(company, family)
    if int(expected_version) != version:
        forms.fail('نسخهٔ قالب تغییر کرده است؛ پیش‌نویس را تازه‌سازی کنید.')
    # The existing contract and certificate editors don't expose the workflow
    # option; an omitted setting must not silently erase the saved binding.
    if 'workflow' not in template and version:
        stored = json.loads(frappe.db.get_value(_FORM, current_name, 'draft_json') or '{}')
        template = {**template, 'workflow': stored.get('workflow', '')}
    try:
        normalized = _hr_normalize(company, family, template)
        title = normalized.get('title') or (frappe.db.get_value(_FORM, current_name, 'title') if current_name else None)
        schema = codec.encode_hr_template(family, normalized, title or 'قالب سند منابع انسانی', version)
        return _hr_save(company, schema, editor=True)
    except (ValueError, KeyError, TypeError) as error:
        forms.fail(str(error))


def publish_specialist_design(company, family, expected_version, name=None, note=''):
    """Only specialist publishers may activate their own immutable revision."""
    require_company(company)
    require_roles(('System Manager', 'HR Manager'), company)
    if family not in codec.HR_FAMILIES:
        forms.fail('نوع قالب تخصصی معتبر نیست.')
    frappe.db.get_value("Company", company, "name", for_update=True)
    if family in forms._ambiguous_hr_templates(company):
        forms.fail('قالب تخصصی تکراری است.')
    current = _hr_name(company, family)
    if not current or (name and name != current) or not frappe.db.exists(_FORM, {'name': current, 'company': company}):
        forms.fail('ابتدا پیش‌نویس قالب را ذخیره کنید.')
    doc = frappe.get_doc(_FORM, current, for_update=True)
    version = int(doc.draft_version or 0)
    if int(expected_version) != version:
        forms.fail('نسخهٔ قالب تغییر کرده است؛ پیش‌نویس را تازه‌سازی کنید.')
    # Validate exactly the saved schema before publication; no re-save or extra revision.
    schema = codec.encode_hr_template(family, json.loads(doc.draft_json), doc.title, version)
    _hr_validate(company, schema)
    from asoud_erp.api.v1 import employment_contracts, employment_certificates, personnel_introduction_letters, hiring_orders, salary_change_orders
    if family == 'contract':
        return employment_contracts.publish_contract_template(company, current, version, note)
    if family == 'certificate':
        return employment_certificates.publish_template(company, version)
    if family == 'introduction':
        return personnel_introduction_letters.publish_template(company, version)
    if family == 'hiring':
        return hiring_orders.publish_hiring_order_template(company, version)
    return salary_change_orders.publish_salary_change_order_template(company, version)
