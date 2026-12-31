"""Shared form API. Published schemas are immutable; document posting stays native."""
import base64
import hashlib
import json
from datetime import date

import frappe
from frappe.utils import now_datetime

from asoud_erp.api.v1.responses import success
from asoud_erp.services.erp_documents import has_roles, require_roles
from asoud_erp.services.form_schema import (
    FETCH_ATTRIBUTES,
    LINK_FILTERS,
    SCOPED_SOURCES,
    SOURCES,
    current_employee,
    default_value,
    fail,
    fetch_value,
    fields,
    migrate_schema,
    parse,
    scope_filters,
    validate_schema,
    validate_values,
)
from asoud_erp.services.hr_template_identity import SPECIALTY_MODULES, template_family
from asoud_erp.services.record_labels import LABELS
from asoud_erp.services.request_access import require_company

DESIGNERS = ('System Manager', 'HR Manager', 'Accounts Manager', 'Purchase Manager')
NATIVE = {'Journal Entry': {'voucher_type', 'posting_date', 'user_remark', 'accounts'},
          'Material Request': {'material_request_type', 'schedule_date', 'items'}}
CHILDREN = {'accounts': {'account', 'party_type', 'party', 'cost_center', 'project', 'debit_in_account_currency', 'credit_in_account_currency'},
            'items': {'item_code', 'qty', 'uom', 'warehouse', 'schedule_date', 'description'}}
HR_TEMPLATE_ERROR = 'این قالب تخصصی منابع انسانی است؛ از طراح اختصاصی سند استفاده کنید.'


def _generic_template(company, name, module_key=None):
    if template_family(company, name, module_key):
        fail(HR_TEMPLATE_ERROR)


def _ambiguous_hr_templates(company):
    """The existing module-based designer cannot select a specific duplicate."""
    groups = frappe.get_all('ASOUD Form', filters={'company': company,
        'module_key': ['in', list(SPECIALTY_MODULES)]}, fields=['module_key', 'count(*) as total'],
        group_by='module_key', limit_page_length=0)
    return {SPECIALTY_MODULES[row.module_key] for row in groups if row.total > 1}


def designer():
    return frappe.session.user == 'Administrator' or bool(set(frappe.get_roles()) & set(DESIGNERS))


def store(doc):
    doc.flags.form_service = True
    is_new = doc.is_new() or not doc.name or not frappe.db.exists(doc.doctype, doc.name)
    return doc.insert(ignore_permissions=True, set_name=doc.name if doc.doctype == 'ASOUD Form' else None) if is_new else doc.save(ignore_permissions=True)


def load(name, edit=False, lock=False):
    doc = frappe.get_doc('ASOUD Form', name, for_update=lock)
    require_company(doc.company)
    if edit:
        require_roles(DESIGNERS)
    return doc


def revision(doc, name=None):
    name = name or doc.active_revision
    if not name:
        fail('فرم هنوز منتشر نشده است.')
    rev = frappe.get_doc('ASOUD Form Revision', name)
    if rev.form != doc.name:
        fail('نسخه متعلق به این فرم نیست.')
    return rev


def allowed(schema, company):
    require_company(company)
    department = frappe.db.get_value('Employee', {'user_id': frappe.session.user, 'company': company, 'status': 'Active'}, 'department')
    return matches_access(schema, frappe.get_roles(), department)


def matches_access(schema, user_roles, department):
    """One native form-access rule, shared by reads and assignment filtering."""
    access = schema.get('access', {})
    mode = access.get('mode', 'all')
    roles = bool(set(access.get('roles', [])) & set(user_roles))
    unit = bool(department and department in access.get('departments', []))
    return {'all': True, 'roles': roles, 'departments': unit, 'and': roles and unit, 'or': roles or unit}.get(mode, False)


def _native_create(target, company):
    if target not in NATIVE:
        return False
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    return (not managed(user) or has_grant(user, company, target, 'create')) and frappe.has_permission(
        target, 'create', doc=frappe.get_doc({'doctype': target, 'company': company}))


def _special_documents(company):
    """Existing HR issuers and their real template identities; no draft creation on read."""
    from asoud_erp.api.v1 import (
        employment_certificates as certificates,
    )
    from asoud_erp.api.v1 import (
        employment_contracts as contracts,
    )
    from asoud_erp.api.v1 import (
        hiring_orders as hiring,
    )
    from asoud_erp.api.v1 import (
        personnel_introduction_letters as letters,
    )
    from asoud_erp.api.v1 import (
        salary_change_orders as salary,
    )
    from asoud_erp.services.office_permission_scope import hr_subject_access

    return [
        (contracts._template_name(company), 'contract', 'صدور قرارداد کار', 'HR',
         has_roles(contracts.HR_OPERATIONAL_ROLES, company) and hr_subject_access(company, None, 'Contract', 'create')),
        (certificates._template_name(company), 'certificate', 'صدور گواهی اشتغال به کار', 'HR',
         has_roles(certificates.HR_OPERATIONAL_ROLES, company)),
        (letters._template_name(company), 'introduction', 'صدور معرفی‌نامه', 'HR',
         has_roles(letters.HR_OPERATIONAL_ROLES, company)),
        (hiring._template_form_name(company), 'hiring', 'صدور حکم استخدام', 'HR',
         has_roles(hiring.HR_OPERATIONAL_ROLES, company)),
        (salary._template_form_name(company), 'salary', 'صدور حکم تغییر حقوق و مزایا', 'HR',
         has_roles(salary.HR_ROLES, company)),
    ]


def _register_allowed(doc, schema, *, explain_unavailable=False, action='read'):
    from asoud_erp.services.action_permissions import form_allowed

    if not form_allowed(doc, action):
        return False
    if schema.get('kind') != doc.kind or not allowed(schema, doc.company):
        return False
    if doc.kind == 'Document':
        return _native_create(schema.get('target'), doc.company)
    if doc.kind == 'Request' and schema.get('workflow') and schema.get('workflow_mode') not in {'Conditional', 'RecordOnly'}:
        from asoud_erp.api.v1.workflow_request import _may_submit
        from asoud_erp.services.workflow_submission_source import fixed_start_error

        workflow = frappe.db.get_value('ASOUD Workflow Definition', schema['workflow'],
            ['name', 'company', 'target_doctype', 'status', 'readiness_status', 'allow_user_submission',
             'source_form', 'source_revision'], as_dict=True)
        if (not workflow or workflow.company != doc.company or workflow.target_doctype != 'ASOUD Workflow Request'
                or fixed_start_error(workflow, doc)
                or not (workflow.source_form or _may_submit(workflow.name, frappe.get_roles()))):
            return False
        if workflow.status != 'Active' or workflow.readiness_status != 'Ready':
            if explain_unavailable and schema.get('workflow_mode') == 'Fixed':
                fail('گردش‌کار انتخاب‌شده فعال و آماده نیست؛ ارسال فرم انجام نشد.')
            return False
    return True


def _builtin_key(company, name):
    from asoud_erp.services.hr_form_catalog import builtin_key as hr_key
    from asoud_erp.services.stage_form_catalog import builtin_key as stage_key
    return hr_key(company, name) or stage_key(company, name)


def row(doc, schema=False, ambiguous_hr=None):
    family = template_family(doc.company, doc.name, doc.module_key)
    active = None
    if doc.active_revision:
        if family == 'introduction':
            # Older introduction releases omitted the reverse form link.
            # Read that legacy pointer for management metadata only.
            active = frappe.get_doc('ASOUD Form Revision', doc.active_revision)
            if active.form and active.form != doc.name:
                fail('نسخه متعلق به این فرم نیست.')
        else:
            active = revision(doc)
    result = {key: doc.get(key) for key in ('name', 'title', 'company', 'kind', 'module_key', 'draft_version', 'active_revision', 'disabled', 'pending_review')}
    result['status'] = 'Inactive' if doc.disabled else 'Pending' if doc.pending_review else 'Published' if active else 'Draft'
    result['version'] = active.version if active else 0
    result['has_changes'] = bool(active and doc.draft_json != active.schema_json)
    key = _builtin_key(doc.company, doc.name)
    if key:
        result['builtin_key'] = key
    if family:
        result['template_family'] = family
        if ambiguous_hr is None:
            ambiguous_hr = _ambiguous_hr_templates(doc.company) if family in SPECIALTY_MODULES.values() else ()
        result['template_design_blocked'] = family in ambiguous_hr
    elif schema:
        result['schema'] = migrate_schema(json.loads(doc.draft_json)) if doc.draft_json else {}
        if doc.kind == 'Stage':
            result.update(usage=result['schema'].get('usage', ''), description=result['schema'].get('description', ''),
                          color=result['schema'].get('color', ''), icon=result['schema'].get('icon', ''))
    return result


@frappe.whitelist()
def list_forms(company, kind='Request', manage=0):
    require_company(company)
    manage = bool(int(manage))
    if manage:
        require_roles(DESIGNERS)
    ambiguous_hr = _ambiguous_hr_templates(company) if manage and kind == 'Document' else ()
    result = []
    defaults = []
    special_routes = _special_documents(company) if kind == 'Document' and not manage else []
    special = {item[0]: item[1:] for item in special_routes if item[0]}
    names = frappe.get_all('ASOUD Form', filters={'company': company, 'kind': kind}, pluck='name', order_by='modified desc', limit_page_length=500)
    if special:
        existing_special = frappe.get_all('ASOUD Form',
            filters={'company': company, 'kind': kind, 'name': ['in', list(special)]}, pluck='name')
        names = list(dict.fromkeys([*names, *existing_special]))
    if kind in {'Request', 'Stage'}:
        # Include all catalog identities even if outside the ordinary list limit:
        # disabled tombstones must not reappear as virtual defaults.
        from asoud_erp.services.hr_form_catalog import catalog as hr_catalog
        from asoud_erp.services.hr_form_catalog import catalog_rows as hr_rows
        from asoud_erp.services.hr_form_catalog import form_name as hr_name
        from asoud_erp.services.stage_form_catalog import catalog as stage_catalog
        from asoud_erp.services.stage_form_catalog import catalog_rows as stage_rows
        from asoud_erp.services.stage_form_catalog import form_name as stage_name
        catalog, form_name, catalog_rows = (stage_catalog, stage_name, stage_rows) if kind == 'Stage' else (hr_catalog, hr_name, hr_rows)
        identities = [form_name(company, key) for key in catalog()]
        existing = frappe.get_all('ASOUD Form', filters={'company': company, 'name': ['in', identities]}, pluck='name')
        defaults = catalog_rows(company, existing)
        if not manage:
            defaults = [item for item in defaults if allowed(item['schema'], company)]
        names = list(dict.fromkeys([*names, *existing]))
    for name in names:
        doc = load(name)
        key = _builtin_key(company, name)
        if key and doc.disabled:
            continue
        if manage:
            result.append(row(doc, schema=True, ambiguous_hr=ambiguous_hr))
        elif not doc.disabled and doc.active_revision:
            rev = revision(doc)
            schema = migrate_schema(json.loads(rev.schema_json))
            route = special.get(name)
            if route:
                target, title, module, granted = route
                if granted and allowed(schema, company):
                    data = {'name': name, 'title': title, 'company': company, 'kind': kind,
                            'module_key': module, 'specialized': target, 'version': rev.version,
                            'revision': rev.name}
                    result.append(data)
                    if target == 'contract':
                        result.extend({**data, 'title': label, 'contract_action': action} for action, label in (
                            ('renewal', 'تمدید قرارداد کار'), ('addendum', 'ثبت الحاقیه قرارداد')))
            elif _register_allowed(doc, schema):
                item = {'name': doc.name, 'title': schema['title'], 'company': company, 'kind': schema['kind'], 'module_key': schema.get('module'), 'category': schema.get('category', ''), 'status': 'Published', 'version': rev.version, **({'builtin_key': key} if key else {})}
                item.update(description=schema.get('description', ''), icon=schema.get('icon', ''))
                if schema['kind'] == 'Stage':
                    item.update(usage=schema.get('usage', ''), description=schema.get('description', ''),
                                color=schema.get('color', ''), icon=schema.get('icon', ''))
                result.append(item)
    if manage and kind in ('Request', 'Document'):
        from asoud_erp.api.v1.form_excel import available_for_catalog

        return success([*result, *defaults], meta={'bulk_excel_available': available_for_catalog(company)})
    if manage or kind == 'Stage':
        return success([*result, *defaults])
    can_register = bool(result or defaults)
    if kind == 'Document':
        can_register = can_register or any(_native_create(target, company) for target in NATIVE) or any(
            item[-1] for item in special_routes)
    return success([*result, *defaults], meta={'registration_allowed': can_register})


@frappe.whitelist(methods=['POST'])
def open_builtin(company, key, manage=0):
    require_company(company)
    if int(manage):
        require_roles(DESIGNERS)
    from asoud_erp.services import stage_form_catalog
    from asoud_erp.services.hr_form_catalog import catalog as hr_catalog
    from asoud_erp.services.hr_form_catalog import ensure_builtin as hr_ensure
    from asoud_erp.services.hr_form_catalog import form_name as hr_form_name
    if not int(manage) and key in hr_catalog() and not frappe.db.exists('ASOUD Form', hr_form_name(company, key)):
        if not allowed(hr_catalog()[key], company):
            frappe.throw('این فرم در دسترس نیست.', frappe.PermissionError)
    doc = stage_form_catalog.ensure_builtin(company, key) if key in stage_form_catalog.catalog() else hr_ensure(company, key)
    if doc.disabled:
        frappe.throw('این قالب از فهرست شرکت حذف شده است.', frappe.PermissionError)
    return get_form(doc.name, manage=manage)


@frappe.whitelist(methods=['POST'])
def remove_builtin(company, key):
    require_roles(('System Manager',))
    require_company(company)
    from asoud_erp.services.hr_form_catalog import ensure_builtin
    doc = ensure_builtin(company, key)
    if not doc.disabled:
        doc.disabled = 1
        doc.draft_version += 1
        store(doc)
        doc.add_comment('Info', 'حذف قالب پیش‌فرض از فهرست شرکت؛ سوابق حفظ شدند.')
    return success({'name': doc.name, 'removed': True})


@frappe.whitelist(methods=['POST'])
def copy_form(company, name, title=None):
    """Copy a published form (any kind) into a new company-owned form of the same kind; the source is never changed."""
    require_roles(DESIGNERS)
    require_company(company)
    source = load(name, edit=True, lock=True)
    if source.company != company:
        fail('فرم باید متعلق به همین دفتر باشد.')
    _generic_template(source.company, source.name, source.module_key)
    if not source.active_revision:
        fail('فرم هنوز منتشر نشده است.')
    rev = revision(source)
    schema = migrate_schema(json.loads(rev.schema_json))
    encoded = json.dumps(schema, ensure_ascii=False, sort_keys=True)
    new_name = frappe.generate_hash(length=32)
    doc = frappe.get_doc({'doctype': 'ASOUD Form', 'name': new_name, 'company': company,
                          'title': (title or f'{source.title} - نسخه اختصاصی')[:140], 'kind': source.kind,
                          'module_key': source.module_key, 'draft_json': encoded, 'draft_version': 1, 'explicit_access': 1})
    doc.flags.name_set = True
    store(doc)
    new_rev = store(frappe.get_doc({'doctype': 'ASOUD Form Revision', 'form': doc.name, 'version': 1,
        'schema_json': encoded, 'published_by': frappe.session.user,
        'published_on': now_datetime(), 'change_note': 'کپی از فرم'}))
    doc.active_revision = new_rev.name
    store(doc)
    return success(row(doc, schema=True))


@frappe.whitelist()
def get_form(name, manage=0, revision_name=None):
    doc = load(name, edit=bool(int(manage)))
    if int(manage) and template_family(doc.company, doc.name, doc.module_key):
        return success(row(doc))
    if int(manage) and not revision_name:
        return success(row(doc, schema=True))
    rev = revision(doc, revision_name)
    schema = migrate_schema(json.loads(rev.schema_json))
    if not int(manage):
        if doc.disabled or rev.name != doc.active_revision:
            frappe.throw('این فرم در دسترس نیست.', frappe.PermissionError)
        if doc.kind == 'Document':
            for name, target, _, _, granted in _special_documents(doc.company):
                if name == doc.name and granted and allowed(schema, doc.company):
                    return success({'name': doc.name, 'company': doc.company, 'kind': 'Document',
                                    'specialized': target, 'revision': rev.name})
        if not _register_allowed(doc, schema):
            frappe.throw('این فرم در دسترس نیست.', frappe.PermissionError)
    for field in fields(schema):
        if field.get('default_source'):
            field['default'] = default_value(field, doc.company)
    currency = ({'currency': frappe.db.get_value('Company', doc.company, 'default_currency') or ''}
                if any(item['type'] == 'Money' for field in fields(schema)
                       for item in [field, *field.get('columns', [])]) else {})
    return success({'name': doc.name, 'company': doc.company, 'schema': schema, 'revision': rev.name, 'version': rev.version,
        'active_revision': doc.active_revision, 'disabled': bool(doc.disabled),
        'explicit_access': bool(doc.get('explicit_access')),
        'can_submit': not doc.disabled and rev.name == doc.active_revision and _register_allowed(doc, schema, action='submit'),
        **currency,
        'submission_source_version': int(frappe.get_meta('ASOUD Workflow Definition').has_field('source_form'))})


@frappe.whitelist(methods=['POST'])
def save_form(company, schema, name=None, expected_version=0, client_id=None):
    require_roles(DESIGNERS)
    require_company(company)
    schema = parse(schema)
    _generic_template(company, name, schema.get('module'))
    schema_version = schema.get('schema_version', 1)
    # Existing v1 designs used choice labels in their payload.  Upgrade only v1
    # before validating so v2 still requires its stable client-side identifiers.
    if schema_version is None or (schema_version == 1 and not isinstance(schema_version, bool)):
        schema = migrate_schema(schema)
    schema = validate_schema(schema)
    schema['schema_version'] = 2
    # Stable client ID makes retrying a timed-out create idempotent.
    if not name:
        if not client_id or not 8 <= len(client_id) <= 100:
            fail('شناسه ذخیره معتبر نیست.')
        name = hashlib.sha256(f'{company}:{frappe.session.user}:{client_id}'.encode()).hexdigest()[:32]
    frappe.get_doc('User', frappe.session.user, for_update=True)
    encoded = json.dumps(schema, ensure_ascii=False, sort_keys=True)
    if frappe.db.exists('ASOUD Form', name):
        doc = load(name, edit=True, lock=True)
        if doc.company != company:
            fail('دفتر فرم قابل تغییر نیست.')
        _generic_template(doc.company, doc.name, doc.module_key)
        if doc.draft_json == encoded:
            return success(row(doc, True))
        if int(expected_version) != doc.draft_version:
            fail('فرم توسط فرد دیگری تغییر کرده است؛ نسخه جدید را دریافت کنید.')
        if doc.active_revision:
            previous = json.loads(revision(doc).schema_json)
            if previous['kind'] != schema['kind']:
                fail('نوع فرم منتشرشده قابل تغییر نیست؛ فرم مشابه جدید بسازید.')
            def types(items, prefix=''):
                result = {}
                for field in items:
                    path = prefix + field['key']
                    result[path] = field['type']
                    result.update(types(field.get('columns', []), path + '.'))
                return result
            old_types = types(fields(previous))
            if any(key in old_types and old_types[key] != kind for key, kind in types(fields(schema)).items()):
                fail('برای تغییر نوع فیلد منتشرشده، فیلد جدید با شناسه جدید ایجاد کنید.')
        doc.draft_version += 1
    else:
        from asoud_erp.services.action_permissions import FORM_ACTION

        if not FORM_ACTION.fullmatch(f'form.{name}.read'):
            fail('شناسه فرم جدید معتبر نیست؛ فرم را با شناسه ذخیره جدید ایجاد کنید.')
        doc = frappe.get_doc({'doctype': 'ASOUD Form', 'name': name, 'company': company, 'draft_version': 1, 'explicit_access': 1})
        doc.flags.name_set = True
    doc.update({'title': schema['title'], 'kind': schema['kind'], 'module_key': schema.get('module', 'General'), 'draft_json': encoded, 'pending_review': 0})
    store(doc)
    return success(row(doc, True))


def native_mapping(schema):
    target = schema.get('target')
    if target not in NATIVE:
        fail('نوع سند پشتیبانی نمی‌شود.')
    meta = frappe.get_meta(target)
    used = set()
    for field in fields(schema):
        key = field.get('native_key')
        if not key:
            continue
        if key not in NATIVE[target] or key in used:
            fail('نگاشت فیلد سند تکراری یا غیرمجاز است.')
        used.add(key)
        df = meta.get_field(key)
        if not df or df.read_only:
            fail('فیلد سیستمی قابل تغییر نیست.')
        if df.fieldtype == 'Link' and (field['type'] != 'Link' or field.get('source') != df.options):
            fail('نگاشت اطلاعات سیستم با منبع فیلد سند سازگار نیست.')
        if field['type'] == 'Table':
            if df.fieldtype != 'Table':
                fail('نگاشت جدول معتبر نیست.')
            child_used = set()
            for col in field['columns']:
                child = col.get('native_key')
                if not child:
                    continue
                if child not in CHILDREN.get(key, set()) or child in child_used:
                    fail('نگاشت ستون سند معتبر نیست.')
                child_df = frappe.get_meta(df.options).get_field(child)
                if not child_df or child_df.read_only:
                    fail('ستون سیستمی قابل تغییر نیست.')
                if child_df.fieldtype == 'Link' and (col['type'] != 'Link' or col.get('source') != child_df.options):
                    fail('منبع ستون با اطلاعات سند سازگار نیست.')
                child_used.add(child)
        elif df.fieldtype == 'Table':
            fail('فیلد مقصد به جدول نیاز دارد.')
    required = {'accounts', 'posting_date'} if target == 'Journal Entry' else {'items', 'material_request_type'}
    if not required.issubset(used):
        fail('نگاشت فیلدهای اصلی سند کامل نیست.')


def workflow_mapping(schema, company, form=None):
    from asoud_erp.services.workflow_submission_policy import request_mode

    mode = request_mode(schema)
    if mode in {'Conditional', 'RecordOnly'}:
        return
    if mode == 'Fixed':
        from asoud_erp.services.workflow_submission_source import fixed_definition, fixed_start_error

        workflow = fixed_definition(schema, company)
        error = fixed_start_error(workflow, form)
        if error:
            fail(error)
        if workflow.get('source_form'):
            return  # Submitted-entry runtime; it does not use legacy field mappings.
    if not schema.get('workflow'):
        return
    from asoud_erp.api.v1.workflow_request import _fields
    workflow = frappe.get_doc('ASOUD Workflow Definition', schema['workflow'])
    if workflow.company != company or workflow.target_doctype != 'ASOUD Workflow Request' or workflow.status != 'Active' or workflow.readiness_status != 'Ready':
        fail('گردش‌کار درخواست باید فعال، آماده و متعلق به همین دفتر باشد.')
    if schema.get('execution'):
        from asoud_erp.services.form_execution.schema import validate_parameter_fields

        for stage in frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': workflow.name},
                                    fields=['config_json'], limit_page_length=0):
            try:
                validate_parameter_fields(json.loads(stage.config_json or '{}').get('form_fields', []),
                                          schema['execution']['kind'])
            except ValueError as error:
                fail(str(error))
    targets = {f['key']: f for f in _fields(workflow)}
    used = set()
    for field in fields(schema):
        key = field.get('workflow_key')
        if not key:
            continue
        if key not in targets or key in used:
            fail('نگاشت فیلد درخواست نامعتبر یا تکراری است.')
        if field['type'] in {'File', 'Image', 'Signature'}:
            # A form file field maps to a request Attachment field; the file is
            # transferred to the request as an attachment at submission.
            if targets[key].get('type') != 'Attachment':
                fail('فیلد پیوست فرم فقط به فیلد پیوست درخواست نگاشت می‌شود.')
        elif any(c['type'] in {'File', 'Image', 'Signature'} for c in field.get('columns', [])):
            fail('نگاشت ستون پیوست به گردش‌کار فعلاً از مسیر استاندارد درخواست انجام می‌شود.')
        used.add(key)
        if field['type'] == 'Table':
            columns = {c['key'] for c in targets[key].get('columns', [])}
            if any(c.get('workflow_key') not in columns for c in field.get('columns', [])):
                fail('ستون‌های جدول به ستون‌های گردش‌کار نگاشت نشده‌اند.')
    required = {key for key, f in targets.items() if f.get('required') and not f.get('default_value') and not f.get('default_source') and f.get('type') != 'Auto'}
    if not required.issubset(used):
        fail('نگاشت فیلدهای الزامی گردش‌کار کامل نیست.')


@frappe.whitelist(methods=['POST'])
def transition(name, action, expected_version, note=''):
    frappe.db.savepoint('form_revision_transition')
    try:
        return _transition(name, action, expected_version, note)
    except Exception:
        frappe.db.rollback(save_point='form_revision_transition')
        raise


def _transition(name, action, expected_version, note=''):
    doc = load(name, edit=True, lock=True)
    _generic_template(doc.company, doc.name, doc.module_key)
    if int(expected_version) != doc.draft_version:
        fail('نسخه فرم تغییر کرده است؛ دوباره دریافت کنید.')
    if action == 'review':
        validate_schema(doc.draft_json)
        doc.pending_review = 1
    elif action == 'publish':
        require_roles(('System Manager',))
        schema = validate_schema(doc.draft_json)
        for department in schema.get('access', {}).get('departments', []):
            if frappe.db.get_value('Department', department, 'company') != doc.company:
                fail('واحد سازمانی متعلق به دفتر فرم نیست.')
        if schema['kind'] == 'Document':
            native_mapping(schema)
        if schema['kind'] == 'Request':
            workflow_mapping(schema, doc.company, doc)
        if doc.active_revision and revision(doc).schema_json == doc.draft_json:
            doc.disabled = 0
            doc.pending_review = 0
            if schema['kind'] == 'Request':
                from asoud_erp.services.workflow_submission_source import publish_revision

                store(doc)
                publish_revision(doc, revision(doc), doc.active_revision)
        else:
            previous_revision = doc.active_revision
            version = int(frappe.db.count('ASOUD Form Revision', {'form': doc.name})) + 1
            rev = store(frappe.get_doc({'doctype': 'ASOUD Form Revision', 'form': doc.name, 'version': version,
                'schema_json': doc.draft_json, 'published_by': frappe.session.user, 'published_on': now_datetime(), 'change_note': note[:500]}))
            doc.active_revision = rev.name
            doc.disabled = 0
            doc.pending_review = 0
            if schema['kind'] == 'Request':
                from asoud_erp.services.workflow_submission_source import publish_revision

                store(doc)
                publish_revision(doc, rev, previous_revision)
    elif action in {'disable', 'enable'}:
        require_roles(('System Manager',))
        if not doc.active_revision:
            fail('فرم هنوز منتشر نشده است.')
        doc.disabled = int(action == 'disable')
    else:
        fail('عملیات معتبر نیست.')
    doc.draft_version += 1
    store(doc)
    doc.add_comment('Info', f'{action}: {note[:500]}')
    return success(row(doc, True))


@frappe.whitelist()
def get_history(name):
    load(name, edit=True)
    return success(frappe.get_all('ASOUD Form Revision', filters={'form': name}, fields=['name', 'version', 'published_by', 'published_on', 'change_note'], order_by='version desc', limit_page_length=200))


@frappe.whitelist()
def get_validation(company, schema=None, values=None, form=None, revision_name=None,
                   subject=None, request_key=None, attendance_date=None):
    require_company(company)
    if revision_name is not None:
        return _validate_published_request(company, form, revision_name, subject, values, request_key, attendance_date)
    require_roles(DESIGNERS)
    form_doc = load(form, edit=True) if form else None
    if form_doc and form_doc.company != company:
        fail('فرم متعلق به همین دفتر نیست.')
    normalized = validate_schema(schema)
    if normalized['kind'] == 'Document':
        native_mapping(normalized)
    if normalized['kind'] == 'Request':
        workflow_mapping(normalized, company, form_doc)
    result = {'valid': True}
    if values is not None:
        result['values'] = validate_values(normalized, values, company)
    return success(result)


def _validate_published_request(company, form, revision_name, subject, values, request_key, attendance_date):
    from asoud_erp.services.form_execution import attendance_correction
    from asoud_erp.services.hr_form_catalog import form_name
    from asoud_erp.services.record_labels import clock

    doc = load(form)
    if doc.company != company or doc.kind != 'Request':
        frappe.throw('فرم درخواست در این دفتر قابل استفاده نیست.', frappe.PermissionError)
    rev = revision(doc, revision_name)
    schema = migrate_schema(json.loads(rev.schema_json))
    if not _register_allowed(doc, schema, explain_unavailable=True, action='submit'):
        frappe.throw('ثبت این فرم مجاز نیست.', frappe.PermissionError)
    traffic = doc.name == form_name(company, "traffic_correction")
    employee = current_employee(company)
    if attendance_date is not None:
        if not traffic or doc.disabled or rev.name != doc.active_revision:
            frappe.throw('دریافت اطلاعات تردد از این فرم مجاز نیست.', frappe.PermissionError)
        try:
            _, shift, window, events = attendance_correction.form_context(company, employee, attendance_date)
        except ValueError as error:
            fail(str(error))
        return success({'attendance': {'shift': shift or '', 'in_time': clock(events.get('IN')),
            'out_time': clock(events.get('OUT')), 'has_records': bool(events),
            'shift_window_available': bool(window)}})
    raw = parse(values)
    _, fingerprint, receipt = _submission_receipt(doc, rev.name, subject, raw, request_key)
    if receipt and receipt.fingerprint == fingerprint:
        return success({'confirmed': receipt.name})
    if doc.disabled or rev.name != doc.active_revision:
        fail('نسخه فرم تغییر کرده یا غیرفعال شده است؛ فرم جدید را دریافت کنید.')
    checked = _check_submission_values(doc, schema, raw)
    from asoud_erp.services.workflow_submission_source import route

    route(doc, rev, checked)
    applicant = frappe.db.get_value('Employee', employee,
        ['employee_name', 'department', 'designation'], as_dict=True) if employee else None
    if not applicant:
        applicant = {'employee_name': '' if schema.get('module') == 'HR'
                     else frappe.db.get_value('User', frappe.session.user, 'full_name')}
    elif applicant.department:
        applicant.department = frappe.db.get_value('Department', applicant.department, 'department_name') or applicant.department
    labels = {}
    attachments = {}

    def collect(definitions, values):
        for field in definitions:
            value = values.get(field['key'])
            if not value:
                continue
            kind = field['type']
            if kind in {'File', 'Image', 'Signature'}:
                for name in value if isinstance(value, list) else [value]:
                    attachments[name] = frappe.db.get_value('File', name, 'file_name') or 'پیوست خصوصی'
            elif kind == 'Table':
                for row_values in value:
                    collect(field['columns'], row_values)
            elif kind == 'Link':
                source = field['source']
                if labeler := LABELS.get(source):
                    label = labeler(frappe.get_doc(source, value).as_dict())
                else:
                    title = frappe.get_meta(source).title_field
                    label = frappe.db.get_value(source, value, title) if title else None
                if label:
                    labels.setdefault(source, {})[value] = label

    collect(fields(schema), checked)
    return success({'valid': True, 'values': checked, 'applicant': applicant,
                    'attachments': attachments, 'labels': labels})


@frappe.whitelist()
def get_options(company, form=None, kind=None):
    require_company(company)
    require_roles(DESIGNERS)
    form_doc = load(form, edit=True) if form else None
    if form_doc and form_doc.company != company:
        fail('فرم متعلق به همین دفتر نیست.')
    from asoud_erp.services.workflow_submission_source import fixed_start_error
    workflows = []
    definitions = frappe.get_all('ASOUD Workflow Definition', filters={'company': company,
        'target_doctype': 'ASOUD Workflow Request', 'status': 'Active', 'readiness_status': 'Ready'},
        fields=['*'], limit_page_length=200)
    stages = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': ['in',
        [row.name for row in definitions] or ['']]}, fields=['name', 'workflow_definition', 'stage_type', 'config_json'],
        limit_page_length=40201)
    if len(stages) > 40200:
        fail('تعداد مراحل فهرست گردش‌کار بیش از حد مجاز است.')
    starts = {row.workflow_definition: row for row in stages if row.stage_type == 'Start'}
    by_name = {row.name: row for row in stages}
    edges = frappe.get_all('ASOUD Workflow Transition', filters={'from_stage': ['in',
        [row.name for row in starts.values()] or ['']]}, fields=['from_stage', 'to_stage'], limit_page_length=40201)
    if len(edges) > 40200:
        fail('تعداد مسیرهای فهرست گردش‌کار بیش از حد مجاز است.')
    outgoing = {}
    for edge in edges:
        outgoing.setdefault(edge.from_stage, []).append(edge.to_stage)
    for workflow in definitions:
        start = starts.get(workflow.name)
        targets = outgoing.get(start.name, []) if start else []
        first = by_name.get(targets[0]) if len(targets) == 1 else None
        legacy_form = first if first and first.stage_type == 'User Task' else None
        if fixed_start_error(workflow, form_doc, start=start, legacy_form=legacy_form):
            continue
        workflows.append({'name': workflow.name, 'title': workflow.workflow_title,
            'fields': [] if workflow.get('source_form') else json.loads(legacy_form.config_json or '{}').get('form_fields', [])})
    may_read_departments = frappe.has_permission('Department', 'read')
    request_context = form_doc.kind == 'Request' if form_doc else kind == 'Request'
    if not may_read_departments and not request_context:
        # Preserve existing non-request callers' native permission behavior.
        frappe.get_list('Department', filters={'company': company}, limit_page_length=1)
    return success({'roles': frappe.get_all('Role', filters={'disabled': 0}, pluck='name', limit_page_length=500), 'workflows': workflows,
        'departments': frappe.get_list('Department', filters={'company': company}, pluck='name', limit_page_length=500) if may_read_departments else [],
        'department_notice': '' if may_read_departments else 'مجوز مشاهدهٔ واحدهای سازمانی را ندارید؛ فهرست گردش‌کارهای مجاز در دسترس است.',
        'can_publish': 'System Manager' in frappe.get_roles() or frappe.session.user == 'Administrator',
        'targets': list(NATIVE), 'sources': sorted(SOURCES)})


@frappe.whitelist()
def get_link_options(company, source, query='', form=None, filter_field=None, filter_value=None, exclude_self=0, task=None):
    require_company(company)
    if source not in SOURCES:
        fail('منبع اطلاعات مجاز نیست.')
    if not designer():
        doc = load(form)
        if task:
            from asoud_erp.services.workflow_user_action import link_schema

            schema = link_schema(task, form, company)
        else:
            schema = json.loads(revision(doc).schema_json)
            if not _register_allowed(doc, schema):
                frappe.throw('دسترسی به فرم مجاز نیست.', frappe.PermissionError)
        sources = {f.get('source') for f in fields(schema)} | {c.get('source') for f in fields(schema) for c in f.get('columns', [])}
        if doc.company != company or doc.disabled or not allowed(schema, company) or source not in sources:
            frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
        if int(exclude_self) and not any(
                f.get('source') == 'Employee' and f.get('exclude_self') is True
                for item in fields(schema) for f in [item, *item.get('columns', [])]):
            fail('این فیلد حذف خود را پشتیبانی نمی‌کند.')
    meta = frappe.get_meta(source)
    employee = current_employee(company)
    scoped = source in SCOPED_SOURCES
    if scoped:
        if source in {'Attendance', 'Asset'} and not employee:
            return success([], {'reason': 'no_employee'})
        filters = scope_filters(source, company, employee)
    else:
        filters = {'company': company} if meta.has_field('company') else {}
    if filter_field:
        if filter_field not in LINK_FILTERS.get(source, set()):
            fail('فیلتر منبع اطلاعات مجاز نیست.')
        if filter_value is None or filter_value == '':
            return success([])
        filters[filter_field] = filter_value
    if meta.has_field('disabled'):
        filters['disabled'] = 0
    if meta.has_field('is_group'):
        filters['is_group'] = 0
    if source == 'Employee' and int(exclude_self) and employee:
        filters['name'] = ['!=', employee]
    title = meta.title_field or 'name'
    attributes = list(FETCH_ATTRIBUTES.get(source, ()))
    database_attributes = [key for key in attributes if key not in {'employee_count', 'employee_number'}]
    query = query[:100]
    getter = frappe.get_all if scoped else frappe.get_list
    match = [[source, title, 'like', f'%{query}%'], [source, 'name', 'like', f'%{query}%']]
    if source == 'Employee' and query:
        from asoud_erp.services.person_identity import employees_matching_code

        if matches := employees_matching_code(company, query):
            match.append([source, 'name', 'in', matches])
    rows = getter(source, filters=filters, or_filters=match,
                  fields=['name', f'{title} as label', *database_attributes], limit_page_length=30)
    if not attributes:
        return success(rows)
    employee_counts = {}
    person_codes = {}
    if source == 'Employee' and rows:
        from asoud_erp.services.person_identity import employee_codes

        person_codes = employee_codes(company, [row['name'] for row in rows])
    if source == 'Training Event' and rows:
        counts = frappe.get_all(
            'Training Event Employee', filters={'parent': ['in', [row['name'] for row in rows]],
                                                'parenttype': 'Training Event'},
            fields=['parent', 'count(name) as count'], group_by='parent')
        employee_counts = {row.parent: row.count for row in counts}
    for row in rows:
        extra = {key: fetch_value(row.pop(key, None)) for key in database_attributes}
        if source == 'Employee':
            extra['employee_number'] = person_codes.get(row['name'])
            if extra['employee_number']:
                row['label'] = f"{row['label']} · {extra['employee_number']}"
        if source == 'Training Event' and 'employee_count' in attributes:
            extra['employee_count'] = employee_counts.get(row['name'], 0)
        row['label'] = LABELS[source](row | extra) if source in LABELS else row['label']
        row['extra'] = extra
    return success(rows)


def _may_read_schedule(company, form, field):
    """Colleague schedules: HR/System managers, or a form the caller fills with an exclude_self Employee link."""
    if frappe.session.user == 'Administrator' or {'System Manager', 'HR Manager'} & set(frappe.get_roles()):
        return True
    if not form:
        return False
    doc = load(form)
    if doc.company != company or doc.disabled or not doc.active_revision:
        return False
    schema = json.loads(revision(doc).schema_json)
    if not _register_allowed(doc, schema):
        return False
    return any(
        item.get('source') == 'Employee' and item.get('exclude_self') is True and (not field or item.get('key') == field)
        for top in fields(schema) for item in [top, *top.get('columns', [])] if item.get('type') == 'Link')


@frappe.whitelist()
def employee_schedule(company, from_date, to_date, employee=None, form=None, field=None):
    """Effective HRMS schedule for the caller, an in-scope colleague or any employee for HR managers."""
    from asoud_erp.services.employee_schedule import MAX_DAYS, native_schedule, parse_range

    require_company(company)
    own_employee = current_employee(company)
    target = employee or own_employee
    if not target:
        fail('پرونده پرسنلی شما ثبت نشده است.')
    if target != own_employee and not _may_read_schedule(company, form, field):
        frappe.throw('دسترسی به برنامه شیفت این همکار مجاز نیست.', frappe.PermissionError)
    employee_doc = frappe.db.get_value('Employee', target, ['name', 'company', 'status', 'default_shift', 'holiday_list', 'date_of_joining', 'relieving_date'],
                                       as_dict=True)
    if not employee_doc or employee_doc.company != company or employee_doc.status != 'Active':
        fail('پرسنل انتخاب‌شده در این دفتر فعال نیست.')
    try:
        start, end, days = parse_range(from_date, to_date)
    except ValueError as error:
        fail(str(error))
    data = native_schedule(company, employee_doc, start, end)
    for row in data:
        row.pop("holiday_list", None)
    return success(data, {'from_date': start.isoformat(), 'to_date': end.isoformat(), 'days': days, 'max_days': MAX_DAYS})


def _validate_shift_request(schema, values, company):
    """Recheck day-by-day shift proposals immediately before request creation."""
    from asoud_erp.services.employee_schedule import covers
    schedule_fields = [field for field in fields(schema) if field['type'] == 'Schedule']
    if not schedule_fields:
        return
    tables = []
    for field in fields(schema):
        if field['type'] != 'Table':
            continue
        date_column = next((column for column in field['columns'] if column['type'] == 'Date'), None)
        shift_column = next((column for column in field['columns']
                             if column['type'] == 'Link' and column.get('source') == 'Shift Type'), None)
        if date_column and shift_column:
            tables.append((field, date_column, shift_column))
    proposed = []
    for table, date_column, shift_column in tables:
        for row in values.get(table['key'], []):
            day_value, shift_value = row.get(date_column['key']), row.get(shift_column['key'])
            if day_value and shift_value:
                proposed.append((day_value, shift_value))
    if not proposed:
        return
    employee = current_employee(company)
    if not employee:
        fail('پرونده پرسنلی شما ثبت نشده است.')
    dates = [date.fromisoformat(value[0]) for value in proposed]
    rows = frappe.get_all(
        'Shift Assignment',
        filters={'employee': employee, 'docstatus': 1, 'status': 'Active', 'start_date': ['<=', max(dates)]},
        or_filters=[['end_date', '>=', min(dates)], ['end_date', 'is', 'not set']],
        fields=['shift_type', 'start_date', 'end_date'],
        limit_page_length=200,
    )
    default_shift = frappe.db.get_value('Employee', employee, 'default_shift')
    for day_text, requested_shift in proposed:
        day = date.fromisoformat(day_text)
        covering = [row for row in rows if covers(row, day)]
        if len(covering) > 1:
            fail('برای این روز بیش از یک تخصیص شیفت ثبت‌شده وجود دارد؛ ابتدا تداخل برنامه را برطرف کنید.')
        current = covering[0].shift_type if covering else default_shift
        if current and requested_shift == current:
            fail('شیفت پیشنهادی در این روز با شیفت فعلی یکسان است.')


def _upload_scope(doc):
    return "asoud_form_" + hashlib.sha256(json.dumps(
        [doc.company, doc.name, doc.active_revision, frappe.session.user]).encode()).hexdigest()


def _pending_form_uploads(doc):
    return frappe.db.sql("""SELECT name, file_name, file_size FROM `tabFile`
        WHERE owner=%s AND is_private=1 AND COALESCE(attached_to_name,'')=''
        AND COALESCE(asoud_attachment_deleted,0)=0
        AND JSON_VALID(asoud_attachment_policy)
        AND JSON_UNQUOTE(JSON_EXTRACT(asoud_attachment_policy, '$.form'))=%s
        AND JSON_UNQUOTE(JSON_EXTRACT(asoud_attachment_policy, '$.revision'))=%s
        AND JSON_EXTRACT(asoud_attachment_policy, '$.temporary')=true
        AND COALESCE(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(asoud_attachment_policy, '$.entry_name')), 'null'), '')=''
        AND JSON_UNQUOTE(JSON_EXTRACT(asoud_attachment_policy, '$.owner'))=owner
        AND JSON_UNQUOTE(JSON_EXTRACT(asoud_attachment_policy, '$.company'))=%s
        AND COALESCE(attached_to_doctype,'')=''""",
        (frappe.session.user, doc.name, revision(doc).name, doc.company), as_dict=True)


@frappe.whitelist(methods=['POST'])
def upload_file(form, filename, content):
    doc = load(form)
    if doc.disabled or not _register_allowed(doc, migrate_schema(json.loads(revision(doc).schema_json)), action='submit'):
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    if not isinstance(content, str) or not isinstance(filename, str) or len(content) > 14 * 1024 * 1024:
        fail('فایل بیش از حد بزرگ است یا معتبر نیست.')
    try:
        data = base64.b64decode(content, validate=True)
    except ValueError:
        fail('فایل معتبر نیست.')
    if not data:
        fail('فایل معتبر نیست.')
    if len(data) > 10 * 1024 * 1024:
        fail('فایل بیش از حد بزرگ است.')
    suffix = filename.rsplit('.', 1)[-1].lower()
    if suffix not in {'pdf', 'jpg', 'jpeg', 'png', 'xlsx', 'csv', 'docx'}:
        fail('نوع فایل مجاز نیست.')
    from asoud_erp.services.workflow_attachment_content import content_matches_extension, safe_filename

    try:
        filename = safe_filename(filename)
    except ValueError as error:
        fail(str(error))
    if not content_matches_extension(data, '.' + suffix):
        fail('محتوای فایل خراب است یا با نوع آن مطابقت ندارد.')
    # Serialize the per-form temporary budget after the submit authorization.
    scope = _upload_scope(doc)
    doc = load(form, lock=True)
    if _upload_scope(doc) != scope:
        fail('نسخه فرم تغییر کرده است.')
    if doc.disabled or not _register_allowed(doc, migrate_schema(json.loads(revision(doc).schema_json)), action='submit'):
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    pending = _pending_form_uploads(doc)
    from asoud_erp.services.attachment_retention import read_content

    for existing in pending:
        if existing.file_name == filename and int(existing.file_size or 0) == len(data):
            if read_content(frappe.get_doc('File', existing.name)) == data:
                return success({'name': existing.name, 'label': existing.file_name})
    if len(pending) >= 30 or sum(int(row.file_size or 0) for row in pending) + len(data) > 25 * 1024 * 1024:
        fail('تعداد یا مجموع حجم فایل‌های موقت این فرم بیش از حد مجاز است.')
    # Preserve the caller's bytes for the File controller; the native helper
    # would preselect an existing private locator by global content hash.
    file = frappe.get_doc(dict(doctype='File', file_name=filename, content=data,
                               is_private=1, attached_to_field=scope)).insert(ignore_permissions=True)
    from asoud_erp.services.attachment_retention import POLICY

    frappe.db.set_value('File', file.name, POLICY, json.dumps({
        'company': doc.company, 'form': doc.name, 'revision': revision(doc).name,
        'owner': frappe.session.user, 'temporary': True,
    }), update_modified=False)
    from asoud_erp.services import security_audit

    security_audit.record('file.upload', target_type='File', target=file.name, company=doc.company, strict=True)
    return success({'name': file.name, 'label': file.file_name})


@frappe.whitelist()
def list_temporary_attachments(form):
    doc = load(form)
    if doc.disabled or not _register_allowed(doc, migrate_schema(json.loads(revision(doc).schema_json)), action='submit'):
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    from asoud_erp.services import attachment_retention as retention

    items = []
    for row in _pending_form_uploads(doc):
        file = frappe.get_doc('File', row.name)
        origin = retention.policy(file)
        if (file.owner == frappe.session.user and file.is_private and not file.attached_to_doctype
                and not file.attached_to_name and file.attached_to_field == _upload_scope(doc)
                and retention.valid_temporary(file, doc.company, doc.name, revision(doc).name,
                                              frappe.session.user, _upload_scope(doc))
                and file.has_permission('read') and file.is_downloadable()):
            items.append({'name': row.name, 'label': row.file_name, 'size': row.file_size})
    return success(items)


def _temporary_attachment_for_edit(company, name, *, lock=True):
    from asoud_erp.services import attachment_retention as retention

    require_company(company)
    if not isinstance(name, str) or not name or not frappe.db.exists('File', name):
        frappe.throw(retention.DENIED, frappe.PermissionError)
    candidate = frappe.get_doc('File', name)
    initial = retention.policy(candidate)
    if (initial.get('owner') != frappe.session.user or candidate.owner != frappe.session.user
            or initial.get('company') != company or not initial.get('form')):
        frappe.throw(retention.DENIED, frappe.PermissionError)
    form = load(initial['form'], lock=lock)
    file = frappe.get_doc('File', name, for_update=True) if lock else candidate
    origin = retention.policy(file)
    if (form.company != company or form.disabled or origin.get('company') != company
            or origin.get('form') != form.name or origin.get('revision') != revision(form).name
            or origin.get('owner') != file.owner or file.owner != frappe.session.user
            or origin.get('temporary') is not True or origin.get('entry_name')
            or not file.is_private or file.attached_to_doctype or file.attached_to_name
            or file.attached_to_field != _upload_scope(form)
            or not _register_allowed(form, migrate_schema(json.loads(revision(form).schema_json)), action='submit')
            or retention.aliases_denied(file, include_deleted=False)
            or frappe.db.exists('File', {'file_url': file.file_url, 'name': ['!=', file.name]})
            or retention.has_references(file)):
        frappe.throw(retention.DENIED, frappe.PermissionError)
    return form, file, origin


@frappe.whitelist(methods=['POST'])
def remove_temporary_attachment(company, name):
    from asoud_erp.services import attachment_retention as retention, security_audit

    form, file, origin = _temporary_attachment_for_edit(company, name)
    if file.get(retention.DELETED):
        if origin.get('temporary_removed') is True:
            return success({'name': file.name})
        frappe.throw(retention.DENIED, frappe.PermissionError)
    origin.update(temporary_removed=True, deleted_on=str(frappe.utils.now_datetime()), deleted_by=frappe.session.user)
    frappe.db.set_value('File', file.name, {retention.DELETED: 1, retention.POLICY: json.dumps(origin)})
    security_audit.record('attachment.remove', target_type='File', target=file.name, company=company,
                          details={'record': form.name, 'temporary': True}, strict=True)
    return success({'name': file.name})


@frappe.whitelist(methods=['POST'])
def restore_temporary_attachment(company, name):
    return _restore_temporary_attachment(company, name)


def _restore_temporary_attachment(company, name, *, check_only=False):
    from pathlib import Path

    from asoud_erp.services import attachment_retention as retention, security_audit
    from asoud_erp.services.workflow_attachment_content import content_matches_extension, safe_filename

    form, file, origin = _temporary_attachment_for_edit(company, name, lock=not check_only)
    if not file.get(retention.DELETED) and not origin.get('expired') and not origin.get('temporary_removed'):
        return success({'name': file.name, 'label': file.file_name})
    if not file.get(retention.DELETED) or (origin.get('expired') is not True and origin.get('temporary_removed') is not True):
        frappe.throw(retention.DENIED, frappe.PermissionError)
    content = retention.read_content(file)
    try:
        safe_filename(file.file_name)
    except ValueError:
        fail('نام فایل معتبر نیست.')
    suffix = Path(file.file_name).suffix.lower()
    if suffix not in {'.pdf', '.jpg', '.jpeg', '.png', '.xlsx', '.csv', '.docx'} or not content_matches_extension(content, suffix):
        fail('محتوای فایل برای بازیابی معتبر نیست.')
    pending = _pending_form_uploads(form)
    if len(pending) >= 30 or sum(int(row.file_size or 0) for row in pending) + len(content) > 25 * 1024 * 1024:
        fail('تعداد یا مجموع حجم فایل‌های موقت بیش از حد مجاز است.')
    if check_only:
        return success({'name': file.name, 'label': file.file_name})
    origin.pop('expired', None)
    origin.pop('temporary_removed', None)
    origin['restored_on'] = str(frappe.utils.now_datetime())
    origin['restored_by'] = frappe.session.user
    frappe.db.set_value('File', file.name, {retention.DELETED: 0, retention.POLICY: json.dumps(origin)})
    security_audit.record('attachment.restore', target_type='File', target=file.name, company=company,
                          details={'record': form.name, 'temporary': True}, strict=True)
    return success({'name': file.name, 'label': file.file_name})


def _validate_execution_submit(schema, values, company):
    """Let the executor refuse a request before it is stored (optional validate_submit hook)."""
    from asoud_erp.services.form_execution import EXECUTORS
    from asoud_erp.services.form_execution.parameters import collect_parameters

    kind = (schema.get('execution') or {}).get('kind')
    hook = getattr(EXECUTORS.get(kind), 'validate_submit', None)
    if not hook:
        return
    params = collect_parameters(fields(schema), values, [])
    try:
        hook(params, {'company': company, 'employee': current_employee(company),
                      'user': frappe.session.user})
    except ValueError as error:
        fail(str(error))


def _check_submission_values(doc, schema, raw):
    checked = validate_values(schema, raw, doc.company, {
        "bytes": 0, "names": set(), "form": doc.name, "revision": revision(doc).name,
        "upload_scope": _upload_scope(doc),
    })
    _validate_shift_request(schema, checked, doc.company)
    _validate_execution_submit(schema, checked, doc.company)
    if doc.kind == 'Request':
        from asoud_erp.services.form_execution.attendance_correction import validate_form
        from asoud_erp.services.hr_form_catalog import form_name

        if doc.name == form_name(doc.company, 'traffic_correction'):
            try:
                validate_form(doc.company, current_employee(doc.company), doc.name, checked)
            except ValueError as error:
                fail(str(error))
    return checked


def _submission_receipt(doc, revision_name, subject, raw, request_key):
    if (not isinstance(request_key, str) or not isinstance(subject, str)
            or not 8 <= len(request_key) <= 100 or not 3 <= len(subject.strip()) <= 140):
        fail('عنوان یا شناسه ثبت معتبر نیست.')
    fingerprint = hashlib.sha256(json.dumps([doc.name, revision_name, subject, raw], sort_keys=True).encode()).hexdigest()
    key = hashlib.sha256(f'{frappe.session.user}:{doc.company}:{request_key}'.encode()).hexdigest()
    existing = frappe.db.get_value('ASOUD Form Entry', {'request_key': key},
        ['name', 'fingerprint', 'owner'], as_dict=True)
    if existing and (existing.owner != frappe.session.user or existing.fingerprint != fingerprint):
        fail('شناسه ثبت قبلاً با اطلاعات دیگری استفاده شده است.')
    return key, fingerprint, existing


@frappe.whitelist(methods=['POST'])
def submit_form(name, revision_name, subject, values, request_key):
    frappe.db.savepoint('submitted_form_primary_route')
    try:
        return _submit_form(name, revision_name, subject, values, request_key)
    except Exception:
        frappe.db.rollback(save_point='submitted_form_primary_route')
        raise


def _submit_form(name, revision_name, subject, values, request_key):
    doc = load(name, lock=True)
    if doc.kind == 'Stage':
        fail('فرم مرحله گردش کار به‌صورت درخواست مستقل ثبت نمی‌شود.')
    raw = parse(values)
    key, fingerprint, existing = _submission_receipt(doc, revision_name, subject, raw, request_key)
    if existing:
        if not _register_allowed(doc, migrate_schema(json.loads(revision(doc, revision_name).schema_json)), action='submit'):
            frappe.throw('ثبت این فرم مجاز نیست.', frappe.PermissionError)
        return success({'name': existing.name})
    rev = revision(doc, revision_name)
    # Open, incomplete forms are never silently migrated to the new version.
    if doc.disabled or rev.name != doc.active_revision:
        fail('نسخه فرم تغییر کرده یا غیرفعال شده است؛ فرم جدید را دریافت کنید.')
    schema = migrate_schema(json.loads(rev.schema_json))
    if not _register_allowed(doc, schema, explain_unavailable=True, action='submit'):
        frappe.throw('ثبت این فرم مجاز نیست.', frappe.PermissionError)
    checked = _check_submission_values(doc, schema, raw)
    from asoud_erp.services.workflow_submission_source import route, start

    source_workflow = route(doc, rev, checked) if schema['kind'] == 'Request' else None
    reference_type = reference_name = ''
    from asoud_erp.services.workflow_submission_policy import request_mode

    if not source_workflow and schema['kind'] == 'Request' and schema.get('workflow') and request_mode(schema) not in {'Conditional', 'RecordOnly'}:
        from asoud_erp.api.v1.workflow_request import create_request
        workflow_mapping(schema, doc.company, doc)
        payload = {}
        from asoud_erp.services import request_attachments as files

        attachments = []
        total_bytes = 0
        for field in fields(schema):
            target_key = field.get('workflow_key')
            if not target_key or field['key'] not in checked:
                continue
            value = checked[field['key']]
            if field['type'] in {'File', 'Image', 'Signature'}:
                # A form file field maps to a request Attachment field. The file the
                # user uploaded is re-sent through the request's standard attachment
                # path so the request owns a copy; the value references it by ref.
                names = [name for name in (value if isinstance(value, list) else [value]) if name]
                if len(names) > 1:
                    # A request Attachment field holds one file; never drop the rest silently.
                    fail('فیلد پیوست درخواست فقط یک فایل می‌پذیرد؛ برای این فیلد یک فایل بارگذاری کنید.')
                for name in names:
                    file = frappe.get_doc('File', name)
                    if not _owned_unbound_file(file):
                        frappe.throw('استفاده از این پیوست مجاز نیست.', frappe.PermissionError)
                    if len(attachments) >= files.MAX_FILES or int(file.file_size or 0) > files.MAX_FILE_BYTES:
                        fail('حجم یا تعداد پیوست‌ها بیش از حد مجاز است.')
                    from asoud_erp.services.attachment_retention import read_content

                    content = read_content(file, files.MAX_FILE_BYTES)
                    total_bytes += len(content)
                    if len(content) > files.MAX_FILE_BYTES or total_bytes > files.MAX_TOTAL_BYTES:
                        fail('حجم پیوست‌ها بیش از حد مجاز است.')
                    ref = frappe.generate_hash(length=16)
                    payload[target_key] = f'attachment:{ref}'
                    attachments.append({'filename': file.file_name,
                                        'content_base64': base64.b64encode(content).decode(),
                                        'ref': ref})
                continue
            if field['type'] == 'Table':
                value = [{c['workflow_key']: row.get(c['key']) for c in field['columns'] if c.get('workflow_key')} for row in (value or [])]
            payload[target_key] = value
        result = create_request(company=doc.company, workflow_definition=schema['workflow'], subject=subject, values=payload,
                                request_id=key, attachments=attachments)
        reference_type = 'ASOUD Workflow Request'
        reference_name = result['data']['name']
    if schema['kind'] == 'Document':
        native_mapping(schema)
        payload = {'doctype': schema['target'], 'company': doc.company}
        for field in fields(schema):
            native_key = field.get('native_key')
            if not native_key or field['key'] not in checked:
                continue
            value = checked[field['key']]
            if field['type'] == 'Table':
                value = [{c['native_key']: item.get(c['key']) for c in field['columns'] if c.get('native_key')} for item in (value or [])]
            payload[native_key] = value
        native = frappe.get_doc(payload).insert()  # Native permissions + controller. Never auto-submit.
        reference_type, reference_name = native.doctype, native.name
    entry = store(frappe.get_doc({'doctype': 'ASOUD Form Entry', 'form': doc.name, 'revision': rev.name, 'company': doc.company,
        'subject': subject.strip(), 'values_json': json.dumps(checked, ensure_ascii=False) if schema['kind'] == 'Request' else '{}',
        'reference_doctype': reference_type, 'reference_name': reference_name, 'request_key': key, 'fingerprint': fingerprint}))
    # Submitted files remain native File records. Mark them as referenced so the
    # temporary upload budget never grows with completed submissions.
    from asoud_erp.services.attachment_retention import POLICY, policy, valid_temporary

    for file_name in sorted(_entry_file_refs(schema, checked)):
        file = frappe.get_doc('File', file_name, for_update=True)
        origin = policy(file)
        if not valid_temporary(file, doc.company, doc.name, rev.name, frappe.session.user, _upload_scope(doc)):
            fail('فایل قبلاً مصرف شده یا منشأ آن معتبر نیست.')
        origin.setdefault('company', doc.company)
        origin.setdefault('form', doc.name)
        origin.setdefault('revision', rev.name)
        origin.setdefault('owner', frappe.session.user)
        origin['temporary'] = False
        origin['entry_name'] = entry.name
        frappe.db.set_value('File', file.name, POLICY, json.dumps(origin), update_modified=False)
        from asoud_erp.services import security_audit

        security_audit.record('attachment.bind', target_type='File', target=file.name, company=doc.company,
                              details={'record': entry.name}, strict=True)
    if schema['kind'] == 'Document':
        from asoud_erp.services.workflow_submission_source import values as source_values

        source_workflow = route(doc, rev, source_values(entry)[1])
    instance_name = start(entry, source_workflow) if source_workflow else (
        result['data'].get('workflow_instance') if reference_type == 'ASOUD Workflow Request' else None)
    if reference_type == 'ASOUD Workflow Request':
        from asoud_erp.api.v1.workflow_request import refresh_search_text

        refresh_search_text(reference_name)
    # Native issuance normally happens in the ASOUD Workflow Instance on_update
    # hook when the instance completes. A workflow with no approval stage completes
    # inside start(), before this entry's values were saved, so that hook could not
    # issue the document; issue it here, and only in that case (PA-027).
    # The request may have started its own instance (create_request), so read it there.
    request_instance = instance_name or (reference_type == 'ASOUD Workflow Request' and frappe.db.get_value(
        'ASOUD Workflow Request', reference_name, 'workflow_instance'))
    if (reference_type == 'ASOUD Workflow Request' and schema.get('execution') and request_instance
            and frappe.db.get_value('ASOUD Workflow Instance', request_instance, 'status') == 'Completed'):
        from asoud_erp.services.request_templates.lifecycle import dispatch_native_document

        dispatch_native_document(reference_name)
    return success({'name': entry.name, 'reference_name': reference_name, 'reference_doctype': reference_type,
        'workflow_instance': instance_name})


@frappe.whitelist()
def list_my_entries(company, kind=None, limit_start=0, limit_page_length=None):
    require_company(company)
    owner = frappe.session.user
    try:
        offset = int(limit_start)
        length = int(limit_page_length) if limit_page_length is not None else (200 if kind is None else 20)
        if offset < 0 or length < 1:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        fail('شمارهٔ صفحه یا تعداد ثبت‌ها نامعتبر است.')
    names = ['name', 'form', 'revision', 'subject', 'creation', 'reference_doctype', 'reference_name']
    if kind is None:
        # Older clients omit the kind. Keep their response shape; current
        # request and document screens always send a kind.
        filters = {'company': company, 'owner': owner}
        length = min(length, 200)
        rows = frappe.get_all('ASOUD Form Entry', filters=filters, fields=names,
            order_by='creation desc, name desc', limit_start=offset, limit_page_length=length)
        return success(rows, {'total': frappe.db.count('ASOUD Form Entry', filters),
                              'limit_start': offset, 'limit_page_length': length})
    if kind not in ('Request', 'Document'):
        fail('نوع ثبت باید درخواست یا سند باشد.')
    length = min(length, 100)
    # The immutable submitted revision decides the type, not the current
    # title or the kind of document produced by a workflow.
    ranked = """
        select e.name, e.form, e.revision, e.subject, e.creation, e.reference_doctype, e.reference_name,
               row_number() over (
                   partition by case when %(kind)s='Request' and e.reference_doctype='ASOUD Workflow Request'
                                          and coalesce(e.reference_name,'')<>''
                                     then concat('request:', e.reference_name) else concat('entry:', e.name) end
                   order by e.creation desc, e.name desc
               ) as rank_no
        from `tabASOUD Form Entry` e
        inner join `tabASOUD Form` f on f.name=e.form and f.company=e.company
        inner join `tabASOUD Form Revision` r on r.name=e.revision and r.form=e.form
        where e.company=%(company)s and e.owner=%(owner)s and json_value(r.schema_json, '$.kind')=%(kind)s
    """
    filters = {'company': company, 'owner': owner, 'kind': kind, 'start': offset, 'length': length}
    total = frappe.db.sql(f"select count(*) from ({ranked}) entries where rank_no=1", filters)[0][0]
    rows = frappe.db.sql(f"""
        select {', '.join(names)} from ({ranked}) entries where rank_no=1
        order by creation desc, name desc limit %(length)s offset %(start)s
    """, filters, as_dict=True)
    return success(rows, {'kind': kind, 'total': total, 'limit_start': offset, 'limit_page_length': length})


@frappe.whitelist()
def get_entry(name):
    from asoud_erp.services.workflow_submission_source import hr_entry_metadata, sanitized

    entry = frappe.get_doc('ASOUD Form Entry', name)
    require_company(entry.company)
    owner = entry.owner == frappe.session.user or frappe.session.user == 'Administrator'
    if not owner and 'System Manager' not in frappe.get_roles():
        frappe.throw('دسترسی مجاز نیست.', frappe.PermissionError)
    rev = frappe.get_doc('ASOUD Form Revision', entry.revision)
    schema = json.loads(rev.schema_json)
    values = json.loads(entry.values_json or '{}')
    schema = migrate_schema(schema, values=values)
    result = {'name': entry.name, 'subject': entry.subject, 'schema': schema, 'values': values, 'version': rev.version}
    native = None
    if entry.reference_name:
        if (owner and schema.get('kind') == 'Request' and entry.reference_doctype == 'ASOUD Workflow Request'
                and not frappe.db.exists(entry.reference_doctype, entry.reference_name)):
            result['workflow_tracking_unavailable'] = True
        else:
            native = frappe.get_doc(entry.reference_doctype, entry.reference_name)
    if native is not None:
        native.check_permission('read')
        result['reference_name'] = native.name
        if entry.reference_doctype in NATIVE:
            result['current_native_values'] = True
            native_values = {}
            for field in fields(result['schema']):
                target = field.get('native_key')
                if not target:
                    continue
                value = native.get(target)
                if field['type'] == 'Table':
                    value = [{c['key']: row.get(c['native_key']) for c in field['columns'] if c.get('native_key')} for row in (value or [])]
                native_values[field['key']] = value
            result['values'] = native_values
    if not owner:
        # A non-owner manager gets the masked view only, sanitized after the stored or
        # native values are resolved. The derived views that could re-fetch protected
        # source values stay on the owner (unmasked) path below.
        schema, values = sanitized(schema, result['values'])
        result['schema'], result['values'] = schema, values
    hr_metadata = hr_entry_metadata(entry, result['values'], include_applicant=owner)
    if not hr_metadata and result['schema'].get('kind') == 'Request':
        from asoud_erp.api.v1.workflow_runtime import _assert_instance_access

        instance = native.workflow_instance if native and entry.reference_doctype == 'ASOUD Workflow Request' else frappe.db.get_value('ASOUD Workflow Instance', {
            'reference_doctype': 'ASOUD Form Entry', 'reference_name': entry.name,
        }, 'name', order_by='creation desc, name desc')
        if instance:
            try:
                _assert_instance_access(frappe.get_doc('ASOUD Workflow Instance', instance))
            except (frappe.PermissionError, frappe.DoesNotExistError):
                result['workflow_tracking_unavailable'] = True
            else:
                result.pop('workflow_tracking_unavailable', None)
                result['workflow_instance'] = instance
    if hr_metadata:
        result.update(hr_metadata)
        if (hr_metadata['builtin_key'] in {'mission', 'overtime'} and entry.owner == frappe.session.user
                and native and entry.reference_doctype == 'ASOUD Workflow Request'):
            from asoud_erp.services.period_request_view import result_state

            result['period_result'] = result_state(native, hr_metadata['builtin_key'], result['values'])
        if (hr_metadata['builtin_key'] == 'equipment' and entry.owner == frappe.session.user
                and native and entry.reference_doctype == 'ASOUD Workflow Request'):
            from asoud_erp.services.equipment_request_view import movement

            result['equipment_movement'] = movement(native, result['values'])
        if (hr_metadata['builtin_key'] == 'training' and entry.owner == frappe.session.user
                and native and entry.reference_doctype == 'ASOUD Workflow Request'):
            from asoud_erp.services.training_request_view import enrollment

            result['training_outcome'] = enrollment(native, result['values'])
        if hr_metadata['builtin_key'] == 'shift_change':
            from asoud_erp.services.shift_request_view import comparison

            result['shift_comparison'] = comparison(
                entry.company, result['values'],
                owner_form=entry.form if entry.owner == frappe.session.user else None,
            )
            if (native and entry.reference_doctype == 'ASOUD Workflow Request'
                    and native.native_doctype == 'Shift Request' and native.native_name
                    and frappe.has_permission('Shift Request', 'read', native.native_name)):
                draft = frappe.db.get_value('Shift Request', {
                    'name': native.native_name, 'company': entry.company,
                }, 'docstatus')
                if draft == 0:
                    result['shift_draft_created'] = True
        if (hr_metadata['builtin_key'] == 'employment_certificate'
                and native and entry.reference_doctype == 'ASOUD Workflow Request'):
            from asoud_erp.api.v1.workflow_request import _certificate_summary

            certificate = _certificate_summary(native)
            if certificate is not None:
                result['certificate'] = certificate
        instance = (
            native.workflow_instance if native and entry.reference_doctype == 'ASOUD Workflow Request'
            else frappe.db.get_value('ASOUD Workflow Instance', {
                'reference_doctype': 'ASOUD Form Entry', 'reference_name': entry.name,
            }, 'name', order_by='creation desc, name desc')
        )
        if instance:
            from asoud_erp.api.v1.workflow_runtime import _assert_instance_access

            try:
                workflow_instance = frappe.get_doc('ASOUD Workflow Instance', instance)
                _assert_instance_access(workflow_instance)
            except (frappe.PermissionError, frappe.DoesNotExistError):
                result['workflow_tracking_unavailable'] = True
            else:
                result.pop('workflow_tracking_unavailable', None)
                result['workflow_instance'] = instance
                if hr_metadata['builtin_key'] == 'settlement' and entry.owner == frappe.session.user:
                    from asoud_erp.services.settlement_request_view import clearance, final_statement

                    result['settlement_units'] = clearance(workflow_instance, entry.company)
                    if entry.reference_doctype == 'ASOUD Workflow Request':
                        result['settlement_statement'] = final_statement(
                            workflow_instance, entry.company, result['values'].get('applicant_employee'),
                        )
                if hr_metadata['builtin_key'] == 'shift_change':
                    from asoud_erp.services.shift_request_view import pending_colleague

                    result['shift_colleague_pending'] = pending_colleague(
                        workflow_instance, entry.company, result['values'],
                    )
                if hr_metadata['builtin_key'] == 'salary_advance':
                    from asoud_erp.services.workflow_submission_source import salary_advance_stage_amount

                    amount = salary_advance_stage_amount(workflow_instance)
                    if amount is not None:
                        result['stage_approved_amount'] = amount
    if result['schema'].get('kind') == 'Request':
        request = native if entry.reference_doctype == 'ASOUD Workflow Request' and entry.reference_name else None
        _describe_request_entry(entry, result, request, owner)
    return success(result)


def _describe_request_entry(entry, result, request, owner):
    from asoud_erp.api.v1 import workflow_request as requests
    from asoud_erp.services.workflow_graph_snapshot import stage_for

    schema = result['schema']
    if owner:
        identity = requests._applicant_key(entry.owner, result['values'] if result.get('builtin_key') else {},
                                           request.requester_employee if request else None)
        result['applicant_name'] = requests._applicant_names(entry.company, {identity})[identity]
    instance = frappe.get_doc('ASOUD Workflow Instance', result['workflow_instance']) if result.get('workflow_instance') else None
    stage = stage_for(instance, instance.current_stage) if instance and instance.current_stage else None
    end = requests._end_outcomes([instance.name]).get(instance.name) if instance else None
    if request:
        result.update(requests._request_presentation(request, instance, end))
        if not instance and request.workflow_instance:
            result['tracking_state'] = 'unavailable'
    else:
        only_recorded = not instance and requests._recorded_only(
            schema.get('workflow_mode'), schema.get('workflow'), entry.reference_name,
            result.get('workflow_tracking_unavailable'))
        state = instance.status if instance else ''
        key = ''
        if instance and state == 'Running' and stage and stage.stage_type == 'User Task':
            decision = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': instance.name,
                'action': ['in', ['Approve', 'Reject', 'Return', 'Complete']]},
                'action', order_by='completed_on desc, name desc')
            if decision == 'Return' and frappe.db.exists('ASOUD Workflow Task', {
                    'workflow_instance': instance.name, 'workflow_stage': instance.current_stage,
                    'assigned_to': entry.owner, 'status': 'Open'}):
                key = 'returned'
        status, lane = requests._workspace_status(key, state, stopped=end == 'Stopped', recorded_only=only_recorded)
        result.update(display_number='', workspace_status=status, workspace_group=lane,
                      tracking_state='available' if instance else (
                          'recorded_only' if only_recorded else 'unavailable'))
    module = schema.get('module') or ''
    module = 'Sales' if module == 'Selling' else module
    result.update(creation=str(request.creation if request else entry.creation),
                  subject=request.subject if request else entry.subject,
                  module_label=requests._PERSONAL_MODULE_LABELS.get(module, module),
                  stage_title=stage.stage_title if stage else result.get('stage_title', ''),
                  end_outcome=end or '')
    if instance and instance.current_stage and owner:
        users = set()
        for task in frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': instance.name,
                'workflow_stage': instance.current_stage, 'status': 'Open'}, fields=['name', 'assigned_to']):
            if task.assigned_to and frappe.get_doc('ASOUD Workflow Task', task.name).has_permission('read'):
                users.add(task.assigned_to)
        if users:
            result['stage_assignees'] = sorted(set(frappe.get_all('User',
                filters={'name': ['in', sorted(users)]}, pluck='full_name')) - {None, ''})
    # Keep the legacy response key for task clients; details render display_number.
    result['request_attachments'], result['attachments_incomplete'] = (
        _entry_attachments(entry, schema, result['values'], request, instance) if owner else (None, False))


def _entry_file_refs(schema, values):
    names = set()
    def collect(definitions, row):
        for field in definitions:
            value = row.get(field['key'])
            if field['type'] == 'Table' and isinstance(value, list):
                for child in value:
                    if isinstance(child, dict):
                        collect(field['columns'], child)
            if field['type'] in {'File', 'Image', 'Signature'} and value:
                for name in value if isinstance(value, list) else [value]:
                    if isinstance(name, str):
                        names.add(name)

    collect(fields(schema), values)
    return names


def _owned_unbound_entry_file(file, entry):
    from asoud_erp.services.attachment_retention import policy

    origin = policy(file)
    return (not origin.get('invalid') and not origin.get('temporary')
            and (not origin.get('entry_name') or origin['entry_name'] == entry.name)
            and entry.owner == frappe.session.user and _owned_unbound_file(file))


def _owned_unbound_file(file):
    return (not file.attached_to_doctype and not file.attached_to_name
            and file.owner == frappe.session.user
            and file.is_private and str(file.file_url).startswith('/private/files/')
            and file.has_permission('read') and file.is_downloadable())


def _entry_attachments(entry, schema, values, request, instance, *, request_files=None):
    from asoud_erp.api.v1 import workflow_request as requests

    names = {}
    if entry:
        names = {name: {'form'} for name in sorted(_entry_file_refs(schema, values))}
        for name in frappe.get_all('File', filters={'attached_to_doctype': 'ASOUD Form Entry',
                'attached_to_name': entry.name, 'is_private': 1}, pluck='name'):
            names.setdefault(name, set()).add('form')
    if instance:
        tasks = frappe.get_all('ASOUD Workflow Task', filters={'workflow_instance': instance.name}, pluck='name')
        for name in frappe.get_all('File', filters={'attached_to_doctype': 'ASOUD Workflow Task',
                'attached_to_name': ['in', tasks], 'is_private': 1}, pluck='name') if tasks else ():
            names.setdefault(name, set()).add('workflow')
    if request:
        for file in request_files if request_files is not None else requests._detail(
                request, include_related_files=False)['attachments']:
            names.setdefault(file['name'], set()).add('request')
    result = {}
    incomplete = False
    for name, sources in names.items():
        try:
            file = frappe.get_doc('File', name)
        except frappe.DoesNotExistError:
            incomplete = True
            continue
        if not file.is_private or not file.has_permission('read'):
            continue
        if 'form' in sources and not (
            (not file.attached_to_doctype and not file.attached_to_name and file.owner == entry.owner)
            or (file.attached_to_doctype == 'ASOUD Form Entry' and file.attached_to_name == entry.name)
        ):
            sources.remove('form')
        if not sources:
            continue
        identity = (file.content_hash, file.file_name) if file.content_hash else (file.name,)
        row = result.setdefault(identity, {'filename': file.file_name, 'type': requests.files.content_type(file.file_name or ''),
                                           'sources': [], 'download_name': ''})
        row['sources'] = sorted(set(row['sources']) | sources)
        if ('request' in sources and file.attached_to_doctype == 'ASOUD Workflow Request'
                and file.attached_to_name == request.name and str(file.file_url).startswith('/private/files/')):
            row['download_name'] = file.name
            row.pop('download_entry', None)
        elif not row['download_name'] and requests._downloadable_entry_attachment(file):
            row['download_name'] = file.name
        elif not row['download_name'] and 'form' in sources and _owned_unbound_entry_file(file, entry):
            row.update(download_name=file.name, download_entry=entry.name)
    return list(result.values()), incomplete


@frappe.whitelist()
def execution_kinds():
    require_roles(DESIGNERS)
    from asoud_erp.services.form_execution import EXECUTORS

    return success([{'kind': kind, 'label': executor.LABEL, 'parameters': executor.PARAMETERS}
                    for kind, executor in sorted(EXECUTORS.items())])
