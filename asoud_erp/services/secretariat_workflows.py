"""Office-scoped, non-executable workflow design metadata."""

import hashlib
import json
import re

import frappe
from frappe.utils import get_datetime, now_datetime

from asoud_erp.services import secretariat_recovery_policy, security_audit
from asoud_erp.services.office_permission_scope import has_action_permission, has_grant
from asoud_erp.services.secretariat_numbering import summary
from asoud_erp.services.secretariat_registers import _header, _parent, _register, _writable_parent
from asoud_erp.services.secretariat_routing import office_matches
from asoud_erp.services.secretariat_scope import current_office
from asoud_erp.services.secretariat_search import normalise
from asoud_erp.services.secretariat_workflow_guard import KEY, writing
from asoud_erp.services.secretariats import _can_edit
from asoud_erp.services.workflow_contract import activation_requirements, is_system_workflow

DEFINITION = 'ASOUD Workflow Definition'
STAGE = 'ASOUD Workflow Stage'
REGISTER = 'ASOUD Secretariat Register'
RECEIPT = 'ASOUD API Request'
METHOD = 'secretariat_workflows.save_link'
PAGE = 30
DIRECTIONS = ('Incoming', 'Outgoing')
MODULES = {'Finance': 'مالی', 'Purchase': 'خرید', 'Selling': 'فروش', 'Stock': 'انبار',
           'HR': 'منابع انسانی', 'Admin': 'اداری', 'IT': 'فناوری اطلاعات'}


def _fail(message, code='SECRETARIAT_WORKFLOW_INVALID'):
    frappe.throw(message, title=code)


def _config(row):
    try:
        result = json.loads(row.get('config_json') or '{}')
        return result if isinstance(result, dict) else {}
    except (TypeError, ValueError):
        return {}


def _link(row):
    value = _config(row).get(KEY)
    return value if isinstance(value, dict) else {}


def _workflow_allowed(doc, action):
    return (has_grant(frappe.session.user, doc.company, DEFINITION, action)
            and doc.has_permission(action))


def _workflow(parent, name, lock=False):
    if not frappe.db.exists(DEFINITION, {'name': name, 'company': parent.company}):
        _fail('گردش‌کار در دفتر جاری در دسترس نیست.')
    doc = frappe.get_doc(DEFINITION, name, for_update=lock)
    if doc.company != parent.company or not _workflow_allowed(doc, 'read'):
        frappe.throw('اجازه مشاهده این گردش‌کار را ندارید.', frappe.PermissionError)
    return doc


def _may_edit(parent, doc):
    return _can_edit(parent, "workflow.configure") and _workflow_allowed(doc, 'write')


def _can_nominate():
    return (frappe.session.user == 'Administrator'
            and not getattr(frappe.local, 'asoud_personnel_representation', None))


def _nomination_people(company, ids):
    if not ids or not frappe.has_permission('Employee', 'read'):
        return []
    rows = {row.name: row for row in frappe.get_list('Employee',
        filters={'company': company, 'name': ['in', ids]},
        fields=['name', 'employee_name', 'designation', 'department', 'employee_number'],
        limit_page_length=0)}
    accounts = secretariat_recovery_policy.linked_accounts(company, ids)
    return [dict(id=key, title=(rows[key].employee_name if key in rows else 'پرسنل در دسترس نیست'),
                 designation=rows[key].designation if key in rows else None,
                 unit=rows[key].department if key in rows else None,
                 code=rows[key].employee_number if key in rows else None,
                 valid=bool(key in accounts and key in rows),
                 has_permission=bool(key in rows and key in accounts
                     and has_action_permission(accounts[key], company, 'secretariat.task.reassign')))
            for key in ids]


def recovery_people(company, secretariat_id, definition, stage_name, search, start):
    from asoud_erp.services.secretariat_create import searchable_people

    parent = _parent(company, secretariat_id)
    doc = _workflow(parent, definition)
    if not office_matches(company, frappe.session.user):
        _fail('دفتر جاری تغییر کرده است؛ دفتر کار را دوباره انتخاب کنید.', 'SECRETARIAT_OFFICE_CHANGED')
    if not _can_nominate() or not _may_edit(parent, doc) or _design_reason(doc):
        frappe.throw('مجوز معرفی مسئول تعیین تکلیف در این دفتر ندارید.', frappe.PermissionError)
    stage = next((row for row in _stages(doc.name) if row.name == stage_name), None)
    if not stage or not _stage_row(stage, parent, {})['selectable']:
        _fail('این مرحله قابل تنظیم نیست.')
    result = searchable_people(company, search, start, require_account=True)
    details = {row['id']: row for row in _nomination_people(company, [r.id for r in result['items']])}
    for row in result['items']:
        row['has_permission'] = details.get(row.id, {}).get('has_permission', False)
    return result


def _design_reason(doc):
    # Normal activation permanently sets readiness to Ready, even after deactivation.
    # The engine has no independent revision attached to an Active definition.
    if (doc.status != 'Inactive' or doc.readiness_status != 'Pending' or doc.source_form
            or is_system_workflow(doc) or str(doc.name).startswith('ASOUD-DIRECTIVE-')
            or frappe.db.exists('ASOUD Workflow Instance', {'workflow_definition': doc.name})):
        return 'نسخهٔ مستقل و غیرعملیاتی برای ویرایش این فرآیند در دسترس نیست.'
    if frappe.db.sql('select r.name from `tabASOUD Form Revision` r join `tabASOUD Form` f on f.name=r.form '
                     "where f.company=%s and JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(r.schema_json),"
                     "r.schema_json,'{}'), '$.workflow'))=%s limit 1", (doc.company, doc.name)):
        return 'این فرآیند در یک نسخهٔ منتشرشدهٔ فرم استفاده شده است و قابل ویرایش نیست.'
    from asoud_erp.api.v1.workflow import _graph_rows

    stages, edges = _graph_rows(doc.name)
    if activation_requirements(stages, edges):
        return 'طراحی فرآیند هنوز کامل یا معتبر نیست.'
    return ''


def _eligible(stage):
    config = _config(stage)
    return (stage.stage_type == 'User Task' and stage.configuration_status == 'Complete'
            and config.get('action_contract_version') == 1 and config.get('task_purpose', 'Existing') == 'Existing')


def _stages(name):
    return frappe.get_list(STAGE, filters={'workflow_definition': name},
                           fields=['name', 'stage_title', 'stage_type', 'configuration_status', 'config_json', 'modified'],
                           order_by='sequence_no asc, name asc', limit_page_length=0)


def _workflow_row(doc, reason=''):
    return dict(id=doc.name, title=doc.workflow_title, module=MODULES.get(doc.module_key, doc.module_key),
                version=int(doc.version_no or 1), status=doc.status, readiness=doc.readiness_status,
                target=doc.target_doctype, reason=reason, selectable=not reason)


def _register_rows(parent):
    # Registers have no raw DocType role grants. The existing register service
    # exposes their metadata after the parent permission and current-office gate.
    return {r.name: dict(id=r.name, title=r.register_name, code=r.register_code,
                         direction=r.register_type, active=bool(r.is_active))
            for r in frappe.get_all(REGISTER, filters={'secretariat': parent.name},
                                    fields=['name', 'register_name', 'register_code', 'register_type', 'is_active'],
                                    order_by='register_name asc, name asc', limit_page_length=0)}


def _stage_row(row, parent, registers):
    link = _link(row)
    own = link if link.get('secretariat') == parent.name else None
    register_id = own.get('register') if own else None
    register_id = register_id if isinstance(register_id, str) else None
    return dict(id=row.name, title=row.stage_title, selectable=_eligible(row) and (not link or bool(own)),
                occupied=bool(link and not own), direction=own and own.get('direction'),
                policy=own and own.get('policy'), register_id=register_id,
                register=registers.get(register_id),
                state='Draft' if own else None)


def _matches(search, *fields):
    return any(search in normalise(str(field or '')) for field in fields)


def _page(search, start):
    if len(search) > 120 or not 0 <= start <= 1_000_000:
        _fail('عبارت جست‌وجو یا شمارهٔ صفحه معتبر نیست.')
    return normalise(search)


def _definitions(parent):
    for row in frappe.get_list(DEFINITION, filters={'company': parent.company},
                               fields=['name'], order_by='workflow_title asc, name asc', limit_page_length=0):
        doc = frappe.get_doc(DEFINITION, row.name)
        if doc.company == parent.company and _workflow_allowed(doc, 'read'):
            yield doc


def linked_workflow_count(parent):
    """Count distinct readable definitions linked through the existing design metadata."""
    if not frappe.has_permission(DEFINITION, "read") or not has_grant(
            frappe.session.user, parent.company, DEFINITION, "read"):
        return None
    return len({stage.workflow_definition for stage in _linked_stages(parent, list(_definitions(parent)))})


def _linked_stages(parent, definitions):
    # Keep invalid/disabled destinations visible for correction, just as listing
    # does. A configured link is not a claim that its runtime is executable.
    for offset in range(0, len(definitions), 200):
        names = [doc.name for doc in definitions[offset:offset + 200]]
        for stage in frappe.get_list(STAGE, filters={'workflow_definition': ['in', names]},
                fields=['name', 'workflow_definition', 'stage_title', 'stage_type',
                        'configuration_status', 'config_json', 'modified'],
                order_by='sequence_no asc,name asc', limit_page_length=0):
            link = _link(stage)
            if link.get('secretariat') == parent.name and link.get('direction') in DIRECTIONS:
                yield stage


def listing(company, secretariat_id, search, direction, start):
    query = _page(search, start)
    if direction not in ('all', *DIRECTIONS):
        _fail('جهت ثبت معتبر نیست.')
    parent = _parent(company, secretariat_id)
    counts = dict(all=0, Incoming=0, Outgoing=0)
    results = []
    registers = _register_rows(parent)
    definitions = list(_definitions(parent))
    stages = {}
    for stage in _linked_stages(parent, definitions):
        stages.setdefault(stage.workflow_definition, []).append(stage)
    for doc in definitions:
        workflow = _workflow_row(doc, '' if _may_edit(parent, doc) else 'مجوز ویرایش این فرآیند را ندارید.')
        for stage in stages.get(doc.name, []):
            item = _stage_row(stage, parent, registers)
            if item['direction'] not in DIRECTIONS:
                continue
            counts['all'] += 1
            counts[item['direction']] += 1
            if (direction in ('all', item['direction']) and _matches(query, workflow['title'], workflow['module'],
                    item['title'], (item['register'] or {}).get('title'))):
                results.append(dict(workflow=workflow, stage=item))
    can_manage = _can_edit(parent, "workflow.configure") and frappe.has_permission(DEFINITION, 'write') and has_grant(
        frappe.session.user, parent.company, DEFINITION, 'write')
    return dict(company=parent.company, secretariat=_header(parent), counts=counts, can_manage=bool(can_manage),
                items=results[start:start + PAGE], total=len(results),
                next_start=start + PAGE if len(results) > start + PAGE else None)


def choices(company, secretariat_id, search, start):
    query = _page(search, start)
    parent = _parent(company, secretariat_id)
    results = []
    for doc in _definitions(parent):
        row = _workflow_row(doc)
        if _matches(query, row['title'], row['module']):
            results.append(doc)
    items = []
    for doc in results[start:start + PAGE]:
        reason = _design_reason(doc) if _may_edit(parent, doc) else 'مجوز ویرایش این فرآیند را ندارید.'
        if not reason and not any(_stage_row(stage, parent, {})['selectable'] for stage in _stages(doc.name)):
            reason = 'مرحلهٔ انسانی سازگار برای این دبیرخانه وجود ندارد.'
        items.append(_workflow_row(doc, reason))
    return dict(company=parent.company, items=items, next_start=start + PAGE if len(results) > start + PAGE else None)


def context(company, secretariat_id, definition):
    parent = _parent(company, secretariat_id)
    doc = _workflow(parent, definition)
    reason = _design_reason(doc) if _may_edit(parent, doc) else 'مجوز ویرایش این فرآیند را ندارید.'
    registers = _register_rows(parent)
    for row in registers.values():
        row['numbering_ready'] = bool(summary(parent.company, row['id']))
    stages = []
    can_nominate = bool(not reason and _can_nominate() and office_matches(company, frappe.session.user))
    for row in _stages(doc.name):
        item = dict(_stage_row(row, parent, registers), revision=_revision(doc, row))
        if item['selectable'] and _can_nominate():
            raw = _link(row).get(secretariat_recovery_policy.POLICY)
            if raw is not None:
                try:
                    nomination = secretariat_recovery_policy.parse(raw)
                except ValueError:
                    item['recovery_policy_invalid'] = True
                else:
                    item['recovery_policy'] = nomination
                    item['recovery_people'] = _nomination_people(company, nomination['manager_employees'])
        if item['occupied']:
            other = _link(row).get('secretariat')
            if isinstance(other, str) and frappe.db.exists(parent.doctype, {'name': other, 'company': parent.company}):
                destination = frappe.get_doc(parent.doctype, other)
                if destination.company == parent.company and destination.has_permission('read'):
                    item['destination_title'] = destination.title
        stages.append(item)
    return dict(company=parent.company, secretariat=_header(parent), workflow=_workflow_row(doc, reason),
                stages=stages, registers=list(registers.values()), can_nominate_recovery=can_nominate)


def _digest(*inputs):
    return hashlib.sha256(json.dumps(inputs, separators=(',', ':')).encode()).hexdigest()


def _revision(doc, stage):
    return _digest(doc.name, int(doc.version_no or 1), str(doc.modified), stage.name, str(stage.modified))


def _claim(key, fingerprint, actor, *, method=METHOD):
    now = now_datetime()
    frappe.db.sql('''insert into `tabASOUD API Request`
        (name, request_key, method, payload_hash, status, owner, modified_by, creation, modified, docstatus, idx)
        values (%s,%s,%s,%s,'Processing',%s,%s,%s,%s,0,0) on duplicate key update name=name''',
        (key, key, method, fingerprint, actor, actor, now, now))
    return frappe.db.get_value(RECEIPT, key, ['method', 'payload_hash', 'status', 'response_json'],
                               as_dict=True, for_update=True)


def _verify_version(stage, before, after):
    versions = frappe.get_all('Version', filters={'ref_doctype': STAGE, 'docname': stage.name},
                              fields=['owner', 'creation', 'data'], order_by='creation desc, name desc', limit=1)
    for item in versions:
        if (item.owner == frappe.session.user and item.creation >= get_datetime(stage.modified)
                and ['config_json', before, after] in json.loads(item.data).get('changed', [])):
            return
    _fail('تاریخچهٔ معتبر ارتباط ثبت نشد؛ تغییری ذخیره نشد.', 'SECRETARIAT_WORKFLOW_HISTORY_FAILED')


def save(company, secretariat_id, definition, stage_id, revision, direction, policy, register_id, request_key,
         recovery_policy=None):
    if (direction not in DIRECTIONS or policy not in ('Fixed', 'DuringAction')
            or bool(register_id) != (policy == 'Fixed') or not re.fullmatch(r'[0-9A-Za-z_-]{16,100}', request_key)):
        _fail('جهت ثبت، روش انتخاب دفتر یا شناسهٔ ذخیره معتبر نیست.')
    point = 'secretariat_workflow_link'
    frappe.db.savepoint(point)
    try:
        parent = _writable_parent(company, secretariat_id, capability="workflow.configure", lock=True)
        doc = _workflow(parent, definition, lock=True)
        if not _may_edit(parent, doc):
            frappe.throw('مجوز مدیریت دبیرخانه و ویرایش فرآیند لازم است.', frappe.PermissionError)
        if not frappe.db.exists(STAGE, {'name': stage_id, 'workflow_definition': doc.name}):
            _fail('این مرحله متعلق به نسخهٔ انتخاب‌شده نیست.')
        stage = frappe.get_doc(STAGE, stage_id, for_update=True)
        if stage.workflow_definition != doc.name or not stage.has_permission('write') or not _eligible(stage):
            _fail('این مرحله قابل تنظیم نیست.')
        current_office(parent.company, "write", capability="workflow.configure")
        old = _link(stage)
        if KEY in _config(stage) and old.get('secretariat') != parent.name:
            _fail('این مرحله قبلاً به مقصد دیگری متصل شده است.', 'SECRETARIAT_WORKFLOW_OCCUPIED')
        key = 'secretariat-wf-' + _digest(frappe.session.user, request_key)
        fingerprint = _digest(company, secretariat_id, definition, stage_id, revision, direction, policy, register_id)
        policy_key = secretariat_recovery_policy.POLICY
        if recovery_policy is not None:
            if not office_matches(company, frappe.session.user, lock=True):
                _fail('دفتر جاری تغییر کرده است؛ دفتر کار را دوباره انتخاب کنید.', 'SECRETARIAT_OFFICE_CHANGED')
            if not _can_nominate():
                frappe.throw('مجوز مستقل معرفی مسئول و دفتر جاری معتبر لازم است.', frappe.PermissionError)
            recovery_policy = secretariat_recovery_policy.validate_design(recovery_policy, company)
            fingerprint = _digest(fingerprint, recovery_policy)
        receipt = _claim(key, fingerprint, frappe.session.user)
        if receipt.method != METHOD or receipt.payload_hash != fingerprint:
            _fail('شناسهٔ ذخیره قبلاً با اطلاعات دیگری استفاده شده است.', 'SECRETARIAT_WORKFLOW_REQUEST_REUSED')
        if receipt.status == 'Completed':
            return dict(company=company, stage=stage.name)
        if revision != _revision(doc, stage):
            _fail('نسخهٔ تنظیمات تغییر کرده است؛ آخرین نسخه را بررسی کنید.', 'SECRETARIAT_WORKFLOW_CONFLICT')
        reason = _design_reason(doc)
        if reason:
            _fail(reason)
        if register_id:
            register = _register(parent, register_id, lock=True)
            if not register.is_active or register.register_type != direction:
                _fail('دفتر ثبت فعال و متناسب با جهت انتخاب کنید.')
        value = dict(schema_version=1, secretariat=parent.name, direction=direction, policy=policy,
                     register=register_id or None, assignee_source='SecretariatMembers')
        if policy_key in old:
            value[policy_key] = old[policy_key]  # Old clients do not replace nominations.
        if recovery_policy is not None:
            value[policy_key] = recovery_policy
        if old != value:
            config = _config(stage)
            before = stage.config_json
            config[KEY] = value
            stage.config_json = json.dumps(config, ensure_ascii=False)
            with writing(stage):
                stage.save(ignore_version=False)
            _verify_version(stage, before, stage.config_json)
            doc.version_no = int(doc.version_no or 1) + 1
            doc.save()
            if old.get(policy_key) != value.get(policy_key):
                prior = old.get(policy_key)
                prior = prior if isinstance(prior, dict) else {}
                prior_ids = prior.get('manager_employees')
                before_ids = {x for x in prior_ids if isinstance(x, str)} if isinstance(prior_ids, list) else set()
                after_ids = set(recovery_policy['manager_employees'])
                security_audit.record('workflow.recovery_policy_change', strict=True, company=company,
                    target_type=STAGE, target=stage.name, details=dict(
                        workflow=doc.name, previous_enabled=prior.get('enabled') is True,
                        enabled=recovery_policy['enabled'], added=sorted(after_ids - before_ids),
                        removed=sorted(before_ids - after_ids), revision=_revision(doc, stage)))
        frappe.db.set_value(RECEIPT, key, 'status', 'Completed')
        return dict(company=company, stage=stage.name)
    except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
        raise
    except Exception:
        frappe.db.rollback(save_point=point)
        raise
