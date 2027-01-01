"""Secretariat-member source for the existing resolver. Phase 6.2 stays inert."""

import json
from dataclasses import dataclass

import frappe

from asoud_erp.services import workflow_graph_snapshot
from asoud_erp.services.secretariat_routing import frozen_route, office_matches
from asoud_erp.services.secretariat_workflow_guard import KEY
from asoud_erp.services.workflow_task_assignment import check_assignee_cap

DENIED = 'صلاحیت یا دسترسی شما برای این اقدام دبیرخانه احراز نشد.'
EMPTY = 'برای این مرحلهٔ دبیرخانه مجری واجد شرایط پیدا نشد.'
INSTANCE = 'ASOUD Workflow Instance'
STAGE = 'ASOUD Workflow Stage'


@dataclass(frozen=True)
class Scope:
    company: str
    secretariat: str
    direction: str
    register: str | None
    stage: object
    config: dict


def deny():
    frappe.throw(DENIED, frappe.PermissionError)


def _config(raw):
    try:
        return json.loads(raw or '{}')
    except (TypeError, ValueError):
        return None


def _marked(raw):
    # A damaged configuration still signals a guarded stage; it cannot authorise it.
    parsed = _config(raw)
    return KEY in parsed if isinstance(parsed, dict) else isinstance(raw, str) and f'"{KEY}"' in raw


def _snapshot_marked(instance):
    snapshot = workflow_graph_snapshot.load(instance)
    if snapshot:
        return any(_marked(row.get('config_json')) for row in snapshot['stages'] if isinstance(row, dict))
    return KEY in (instance.get('graph_snapshot_json') or '')


def _valid_snapshot(snapshot, definition):
    if not snapshot:
        return False
    names = set()
    for row in snapshot['stages']:
        if (not isinstance(row, dict) or not isinstance(row.get('name'), str)
                or not row['name'] or row['name'] in names or row.get('workflow_definition') != definition
                or not isinstance(_config(row.get('config_json')), dict)):
            return False
        names.add(row['name'])
    return all(isinstance(edge, dict) and isinstance(edge.get('from_stage'), str)
               and isinstance(edge.get('to_stage'), str) and edge['from_stage'] in names and edge['to_stage'] in names
               for edge in snapshot['transitions'])


def scope_for(instance, stage_name, *, stage=None, lock=False, read=None):
    if lock:
        read = None
    snapshot = read.snapshot(instance) if read else workflow_graph_snapshot.load(instance)
    rows = [row for row in (snapshot or {}).get('stages', [])
            if isinstance(row, dict) and row.get('name') == stage_name]
    raw = rows[0].get('config_json') if rows else None
    live = (stage.get('config_json') if stage is not None and not _marked(raw)
            else None)
    # For a legacy/missing/corrupt snapshot the live stage is a deny marker only.
    if not _marked(raw) and not _marked(live) and stage_name:
        live = frappe.db.get_value(STAGE, stage_name, 'config_json')
    if not (_marked(raw) or _marked(live) or any(_marked(row.get('config_json')) for row in rows)):
        return None
    config = _config(raw)
    if (not _valid_snapshot(snapshot, instance.workflow_definition)
            or len(rows) != 1 or not isinstance(config, dict) or config.get('action_contract_version') != 1
            or config.get('task_purpose', 'Existing') != 'Existing'
            or rows[0].get('stage_type') != 'User Task'
            or rows[0].get('workflow_definition') != instance.workflow_definition):
        deny()
    link = config.get(KEY)
    if (not isinstance(link, dict) or link.get('schema_version') != 1 or link.get('assignee_source') != 'SecretariatMembers'
            or link.get('direction') not in ('Incoming', 'Outgoing') or link.get('policy') not in ('Fixed', 'DuringAction')
            or not isinstance(link.get('secretariat'), str) or not link['secretariat']
            or (link['policy'] == 'Fixed' and (not isinstance(link.get('register'), str) or not link['register']))
            or (link['policy'] == 'DuringAction' and link.get('register') is not None)):
        deny()
    company, route = read.route(instance, link) if read else frozen_route(instance, link, lock=lock)
    if route.code != 'EXPLICIT_VALID':
        deny()
    return Scope(company, route.destination, link['direction'], link.get('register'), frappe._dict(rows[0]), config)


def _members(scope, *, user=None, lock=False):
    # This join also proves same-office access via the active Employee branch of company_access.
    # It is intentionally independent of member title, coverage and the user's selected office.
    return frappe.db.sql(
        "select u.name from `tabASOUD Secretariat Member` m "
        "join `tabEmployee` e on e.name=m.employee "
        "join `tabUser` u on u.name=e.user_id where m.secretariat=%s and m.status='Active' "
        "and e.company=%s and e.status='Active' and u.enabled=1 and u.user_type='System User' "
        "and u.name not in ('Administrator','Guest')"
        + (" and u.name=%s" if user else "") + " order by u.name"
        + (" for update" if lock else ""),
        (scope.secretariat, scope.company, user) if user else (scope.secretariat, scope.company),
        pluck=True,
    )


def _reference(scope, instance, *, lock=False):
    # These ASOUD sources may grant access via task ownership. They cannot prove
    # independent read permission for eligibility until a dedicated policy exists.
    doctype, name = instance.reference_doctype, instance.reference_name
    if (not doctype or not name or doctype.startswith('ASOUD ')
            or not frappe.db.exists(doctype, name)):
        return None
    source = frappe.get_doc(doctype, name, for_update=lock)
    return source if source.get('company') == scope.company else None


def _operation_allowed(scope, user, action):
    # Phase 6.5.1 establishes assigned permission but deliberately does not
    # open any operation. Legacy test fixtures can exercise the other checks.
    if not assigned_operation_permission(scope, user, action, lock=action != 'Resolve'):
        return False
    return False


def assigned_operation_permission(scope, user, action, *, lock=False):
    from asoud_erp.services.office_permission_scope import has_action_permission

    if action not in {'Resolve', 'Claim', 'Complete'} or scope.direction not in {'Incoming', 'Outgoing'}:
        return False
    return has_action_permission(user, scope.company,
        f'secretariat.registration.{scope.direction.lower()}', lock=lock)


def eligible_users(scope, instance):
    from asoud_erp.services.workflow_user_action import filter_form_users

    source = _reference(scope, instance)
    candidates = list(dict.fromkeys(_members(scope)))
    result = [user for user in candidates if source and _operation_allowed(scope, user, 'Resolve')
              and frappe.has_permission(source.doctype, 'read', doc=source, user=user)]
    result = filter_form_users(scope.config, scope.company, result)
    try:
        check_assignee_cap(result, getattr(frappe, 'conf', None) or {})
    except ValueError as error:
        frappe.throw(str(error))
    if not result:
        frappe.throw(EMPTY)
    return result


def check_actor(instance, stage_name, action, *, user=None, lock=False):
    """Recheck live eligibility after the engine has locked Instance then Task."""
    from asoud_erp.services.workflow_user_action import filter_form_users

    scope = scope_for(instance, stage_name, lock=lock)
    if scope is None:
        return None
    user = user or frappe.session.user
    source = _reference(scope, instance)
    # select_office persists this contract via set_user_default. A locking read
    # serializes actions with office switches even if the request had cached it.
    if (not office_matches(scope.company, user, lock=lock)
            or not _members(scope, user=user, lock=lock)
            or not source or not _operation_allowed(scope, user, action)
            or not frappe.has_permission(source.doctype, 'read', doc=source, user=user)
            or not filter_form_users(scope.config, scope.company, [user])):
        deny()
    return scope


def guarded_instance_clause():
    """Conservatively hide non-operational instances before pagination/counts."""
    instance = '`tabASOUD Workflow Instance`'
    stage = '`tabASOUD Workflow Stage`'
    # LOCATE avoids SQL wildcard escaping in both parameterised and native queries.
    tests = [f"NOT EXISTS (SELECT 1 FROM {stage} WHERE {stage}.workflow_definition={instance}.workflow_definition"
             f" AND LOCATE(CONCAT(CHAR(34),'{KEY}',CHAR(34)), {stage}.config_json)>0)"]
    if workflow_graph_snapshot.ready():
        tests.append(f"LOCATE(CONCAT(CHAR(92,34),'{KEY}',CHAR(92,34)), "
                     f"COALESCE({instance}.graph_snapshot_json,''))=0")
    return ' AND '.join(tests)


def marked_instance(instance):
    if _snapshot_marked(instance):
        return True
    if not instance.workflow_definition:
        return False
    rows = frappe.db.sql(
        "select 1 from `tabASOUD Workflow Stage` where workflow_definition=%s "
        f"and locate(concat(char(34),'{KEY}',char(34)),config_json)>0 limit 1", instance.workflow_definition,
    )
    return bool(rows)


def read_denied(doc, user, permission_type, *, instance=None, marked=None, stage_checks=None):
    # Instance creation is rejected by the existing validate/start guard.
    # Preserve that guard's API error contract rather than preempting it.
    if doc.doctype == INSTANCE and (permission_type == 'create' or not doc.get('name') or doc.get('__islocal')):
        return False
    if instance is None:
        instance = doc if doc.doctype == INSTANCE else frappe.get_doc(INSTANCE, doc.workflow_instance)
    if not (marked_instance(instance) if marked is None else marked):
        return False
    if permission_type not in (None, 'read', 'select'):
        return True
    stage_name = doc.get('workflow_stage') or instance.current_stage
    if doc.doctype == 'ASOUD Workflow Task' and doc.assigned_to != user:
        return True
    if doc.doctype == 'ASOUD Workflow Task' and doc.action == 'Claimed Elsewhere':
        return True
    if doc.doctype == 'ASOUD Workflow Activity' and doc.get('actor') != user:
        return True
    key = (instance.name, stage_name, user)
    if stage_checks is not None and key in stage_checks:
        return stage_checks[key]
    try:
        denied = check_actor(instance, stage_name, 'Read', user=user) is None
    except frappe.PermissionError:
        denied = True
    if stage_checks is not None:
        stage_checks[key] = denied
    return denied


def block_direct_task(doc):
    if doc.flags.ignore_permissions:
        return
    if doc.workflow_instance and marked_instance(frappe.get_doc(INSTANCE, doc.workflow_instance)):
        deny()
    previous = doc.get_doc_before_save()
    if (previous and previous.workflow_instance and previous.workflow_instance != doc.workflow_instance
            and marked_instance(frappe.get_doc(INSTANCE, previous.workflow_instance))):
        deny()
