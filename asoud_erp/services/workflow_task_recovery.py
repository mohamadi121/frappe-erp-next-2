"""Restricted task projection and guarded managerial recovery."""

import json
import re
import unicodedata
from contextlib import contextmanager

import frappe

from asoud_erp.services import secretariat_recovery_policy as policy
from asoud_erp.services import security_audit, workflow_graph_snapshot
from asoud_erp.services import workflow_secretariat_members as resolver
from asoud_erp.services.action_permissions import atomic
from asoud_erp.services.office_permission_scope import has_action_permission
from asoud_erp.services.secretariat_routing import _office_exists, office_matches
from asoud_erp.services.secretariat_workflow_guard import RECOVERY_ACTION, writing_recovery_activity
from asoud_erp.services.secretariat_workflows import _claim, _digest
from asoud_erp.services.workflow_user_action import change_assignee, filter_form_users

TASK = 'ASOUD Workflow Task'
INSTANCE = 'ASOUD Workflow Instance'
ACTIVITY = 'ASOUD Workflow Activity'
METHOD = 'workflow.recover_secretariat_task'
ACTION = RECOVERY_ACTION
DENIED = 'اختیار تعیین تکلیف این وظیفه احراز نشد.'


def _enabled():
    # Explicitly closed. Positive tests patch this private constant decision
    # inside the isolated interpreter, never by HTTP, configuration or flags.
    return False


def _deny():
    frappe.throw(DENIED, frappe.PermissionError)


@contextmanager
def _mute_denial():
    muted = frappe.flags.mute_messages
    try:
        frappe.flags.mute_messages = True
        yield
    finally:
        frappe.flags.mute_messages = muted


def _assert_office(company, *, lock=False):
    actor = frappe.session.user
    if (getattr(frappe.local, 'asoud_personnel_representation', None)
            or not isinstance(company, str) or not _office_exists(company)
            or not office_matches(company, actor, lock=lock)
            or not has_action_permission(actor, company, 'secretariat.task.reassign', lock=lock)):
        _deny()


def _checked(task_name, *, company=None, lock=False):
    if not _enabled() or getattr(frappe.local, 'asoud_personnel_representation', None):
        _deny()
    original = frappe.get_doc(TASK, task_name)
    instance = frappe.get_doc(INSTANCE, original.workflow_instance, for_update=lock)
    task = frappe.get_doc(TASK, task_name, for_update=lock)
    if task.workflow_instance != instance.name:
        _deny()
    return _authorize(task, instance, company=company, lock=lock)


def _authorize(task, instance, *, company=None, lock=False, read=None):
    if lock:
        read = None
    if task.workflow_instance != instance.name:
        _deny()
    scope = resolver.scope_for(instance, task.workflow_stage, lock=lock, read=read)
    if not scope:
        _deny()
    actor = frappe.session.user
    if task.assigned_to == actor:
        _deny()
    if lock:
        frappe.db.get_value('ASOUD Company Setup', scope.company, 'name', for_update=True)
    snap = read.snapshot(instance) if read else workflow_graph_snapshot.load(instance)
    if company is not None and company != scope.company:
        _deny()
    if read:
        # The same actor and office were checked at the boundary of this list,
        # and will be checked again before the result is returned.
        if (actor, scope.company) != (read.actor, read.company):
            _deny()
        nominated = read.nominated(snap, scope.stage)
    else:
        _assert_office(scope.company, lock=lock)
        nominated = policy.nominated(snap, scope.stage, scope.company, actor, lock=lock)
    if not nominated:
        _deny()
    source = read.source(scope, instance) if read else resolver._reference(scope, instance, lock=lock)
    # The ordinary Task ACL stays unchanged. Only this projection can be
    # reached through historical nomination + an independent source ACL.
    if not source or not frappe.has_permission(source.doctype, 'read', doc=source, user=actor):
        _deny()
    # A damaged or unavailable action form is a process blocker, not evidence
    # that the current assignee or a replacement has lost eligibility.
    mode = scope.config.get('result_mode')
    if mode not in ('Simple', 'Form'):
        _deny()
    if mode == 'Form':
        try:
            filter_form_users(scope.config, scope.company, [actor])
        except (frappe.ValidationError, frappe.DoesNotExistError, KeyError, TypeError, ValueError):
            _deny()
    return task, instance, scope, source


def _eligible(user, scope, source, *, lock=False, read=None):
    has_membership_grant = (
        read.membership_grant(scope, user) if read and not lock else
        resolver._members(scope, user=user, lock=lock)
        and resolver.assigned_operation_permission(scope, user, 'Resolve', lock=lock)
    )
    return bool(has_membership_grant
                and frappe.has_permission(source.doctype, 'read', doc=source, user=user)
                and filter_form_users(scope.config, scope.company, [user]))


def _recoverable(task, instance, scope, source, *, lock=False):
    if (task.status != 'Open' or task.action != 'Claimed' or instance.status != 'Running'
            or instance.current_stage != task.workflow_stage
            or not task.assigned_to
            or not frappe.db.exists(ACTIVITY, {'workflow_task': task.name, 'workflow_instance': instance.name,
                'workflow_stage': task.workflow_stage, 'action': 'Claim', 'actor': task.assigned_to})
            or frappe.db.exists(ACTIVITY, {'workflow_task': task.name, 'action': ACTION})):
        return False
    # Do not recover an ambiguous shared obligation or manufacture a Claim.
    filters = {'workflow_instance': instance.name, 'workflow_stage': task.workflow_stage, 'status': 'Open'}
    if frappe.db.count(TASK, filters) != 1:
        return False
    return not _eligible(task.assigned_to, scope, source, lock=lock)


def _revision(task, instance):
    return _digest(task.name, str(task.modified), task.assigned_to, task.status,
                   instance.name, str(instance.modified), instance.current_stage, instance.graph_snapshot_json)


def preview(task_name):
    task, instance, scope, source = _checked(task_name)
    if not _recoverable(task, instance, scope, source):
        return {'repairable': False, 'candidates': []}
    users = [user for user in dict.fromkeys(resolver._members(scope))
             if user not in {frappe.session.user, task.assigned_to} and _eligible(user, scope, source)]
    return {'repairable': True, 'candidates': users[:200], 'revision': _revision(task, instance)}


def _projection(task, scope, titles=None, people=None):
    # Never serialize a Task, source, snapshot, title, or history here.
    return {
        'task': task.name,
        'action_label': {'Incoming': 'ثبت نامه وارده', 'Outgoing': 'ثبت نامه صادره'}[scope.direction],
        'secretariat': (titles[scope.secretariat] if titles is not None and scope.secretariat in titles else
                        frappe.db.get_value('ASOUD Secretariat', scope.secretariat, 'title')),
        'company': scope.company,
        'assignee': (people[task.assigned_to] if people is not None and task.assigned_to in people else
                     frappe.db.get_value('User', task.assigned_to, 'full_name')) or task.assigned_to,
        'assigned_on': task.assigned_on,
        'due_on': task.get('due_on'),
        'recovery_status': 'Needs Reassignment',
    }


def _normalized(value):
    return unicodedata.normalize('NFKC', str(value)).translate(
        str.maketrans('يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', 'یک01234567890123456789')
    ).casefold().strip()


class _ListingReads:
    """One synchronous list call, never installed in frappe.local or passed to writes."""

    def __init__(self, company, actor):
        self.company, self.actor = company, actor
        self.routes, self.accounts, self.sources, self.grants = {}, {}, {}, {}
        self.snapshots = {}

    def snapshot(self, instance):
        if instance.name not in self.snapshots:
            self.snapshots[instance.name] = workflow_graph_snapshot.load(instance)
        return self.snapshots[instance.name]

    def route(self, instance, link):
        key = (instance.workflow_definition, instance.reference_doctype, instance.reference_name,
               link['secretariat'], link['direction'], link['policy'], link.get('register'))
        if key not in self.routes:
            self.routes[key] = resolver.frozen_route(instance, link)
        return self.routes[key]

    def nominated(self, snapshot, stage):
        employee = policy.nominated_employee(snapshot, stage, self.company, self.actor)
        if not employee:
            return False
        if employee not in self.accounts:
            self.accounts[employee] = policy.linked_accounts(self.company, [employee]).get(employee)
        return self.accounts[employee] == self.actor

    def source(self, scope, instance):
        key = (scope.company, instance.reference_doctype, instance.reference_name)
        if key not in self.sources:
            self.sources[key] = resolver._reference(scope, instance)
        return self.sources[key]

    def membership_grant(self, scope, user):
        key = (scope.company, scope.secretariat, scope.direction, user)
        if key not in self.grants:
            self.grants[key] = bool(resolver._members(scope, user=user)
                                    and resolver.assigned_operation_permission(scope, user, 'Resolve'))
        return self.grants[key]


def _list_batches(company):
    # Internal keyset, no client Cursor. The indexed instance Claim lookup
    # eliminates impossible candidates without relying on JSON text as ACL.
    after = ''
    while True:
        records = frappe.db.sql(
            "select t.name, t.workflow_instance, t.workflow_stage, t.assigned_to, "
            "t.assigned_on, t.due_on, t.status, t.action, i.name as instance_name, "
            "i.current_stage, i.status as instance_status, "
            "i.workflow_definition, i.reference_doctype, i.reference_name, i.graph_snapshot_json "
            "from `tabASOUD Workflow Task` t "
            "join `tabASOUD Workflow Instance` i on i.name = t.workflow_instance "
            "join `tabASOUD Workflow Definition` d on d.name = i.workflow_definition "
            "where d.company=%s and t.name>%s and t.status='Open' and t.action='Claimed' "
            "and i.status='Running' and i.current_stage=t.workflow_stage "
            "and locate(%s, i.graph_snapshot_json)>0 "
            "and exists (select 1 from `tabASOUD Workflow Activity` c "
            "where c.workflow_instance=i.name and c.workflow_task=t.name "
            "and c.workflow_stage=t.workflow_stage and c.action='Claim' and c.actor=t.assigned_to) "
            "order by t.name limit 100", (company, after, '"recovery_authority"'), as_dict=True,
        )
        if not records:
            return
        after = records[-1].name
        names = tuple(row.name for row in records)
        # Recovery evidence intentionally matches by Task, even if a historic
        # Activity has an inconsistent Instance. SQL comparison is preserved.
        unique = set(frappe.db.sql(
            "select t.name from `tabASOUD Workflow Task` t "
            "join `tabASOUD Workflow Task` other on other.workflow_instance=t.workflow_instance "
            "and other.workflow_stage=t.workflow_stage and other.status='Open' "
            "where t.name in %s and not exists (select 1 from `tabASOUD Workflow Activity` a "
            "where a.workflow_task=t.name and a.action=%s) group by t.name having count(*)=1",
            (names, ACTION), pluck=True,
        ))
        yield (row for row in records if row.name in unique)


def _names(doctype, field, keys):
    if not keys:
        return {}
    return {row.name: row.get(field) for row in frappe.get_all(
        doctype, filters={'name': ['in', list(keys)]}, fields=['name', field], limit_page_length=0)}


def list_recovery(company, *, query='', start=0):
    if not _enabled():
        return {'available': False}
    _assert_office(company)
    query = _normalized(query or '')[:140]
    try:
        start = max(0, int(start))
    except (TypeError, ValueError):
        frappe.throw('شماره صفحه معتبر نیست.')
    rows, total, matching = [], 0, 0
    # Frappe's MariaDB service uses consistent non-locking reads here. Avoid
    # reusing live facts if a site changes its session isolation.
    memoize = frappe.db.sql('select @@tx_isolation')[0][0] == 'REPEATABLE-READ'
    for batch in _list_batches(company):
        # Bounded memo lifetime and size even for large offices. Authorization
        # for the native source remains a live, per-record Frappe ACL call.
        read = _ListingReads(company, frappe.session.user) if memoize else None
        authorized = []
        for task in batch:
            instance = frappe._dict(
                name=task.instance_name, status=task.instance_status, current_stage=task.current_stage,
                workflow_definition=task.workflow_definition, reference_doctype=task.reference_doctype,
                reference_name=task.reference_name, graph_snapshot_json=task.graph_snapshot_json,
            )
            # Python's exact status and ID comparisons remain authoritative.
            if (task.status != 'Open' or task.action != 'Claimed' or instance.status != 'Running'
                    or instance.current_stage != task.workflow_stage or not task.assigned_to):
                continue
            # Expected ACL denials are not exported as Frappe response messages.
            try:
                with _mute_denial():
                    task, instance, scope, source = _authorize(task, instance, company=company, read=read)
                    if _eligible(task.assigned_to, scope, source, read=read):
                        continue
            except (frappe.PermissionError, frappe.DoesNotExistError):
                continue
            authorized.append((task, scope))
        if not authorized:
            continue
        titles = _names('ASOUD Secretariat', 'title', {scope.secretariat for _, scope in authorized})
        people = _names('User', 'full_name', {task.assigned_to for task, _ in authorized})
        for task, scope in authorized:
            total += 1
            row = _projection(task, scope, titles, people)
            if query and not any(query in _normalized(row[k]) for k in ('task', 'action_label', 'assignee')):
                continue
            if matching >= start and len(rows) < 25:
                rows.append(row)
            matching += 1
    _assert_office(company)
    return {'available': True, 'count': total, 'items': rows,
            'next_start': start + 25 if matching > start + 25 else None}


def detail(company, task_name):
    if not _enabled():
        _deny()
    _assert_office(company)
    try:
        with _mute_denial():
            task, instance, scope, source = _checked(task_name, company=company)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        _deny()
    if not _recoverable(task, instance, scope, source):
        _deny()
    candidates = [
        {'user': user, 'name': frappe.db.get_value('User', user, 'full_name') or user}
        for user in dict.fromkeys(resolver._members(scope))
        if user not in {frappe.session.user, task.assigned_to} and _eligible(user, scope, source)
    ]
    _assert_office(company)
    return {**_projection(task, scope), 'candidates': candidates, 'revision': _revision(task, instance)}


def recover(task_name, assignee, reason, revision, request_key, *, company=None):
    from asoud_erp.api.v1.workflow_runtime import _record_activity

    if not _enabled():
        _deny()
    if (not all(isinstance(x, str) for x in (task_name, assignee, reason, revision, request_key))
            or not task_name or not assignee or len(task_name) > 140 or len(assignee) > 140
            or not reason.strip() or len(reason.strip()) > 1000
            or not re.fullmatch(r'[0-9a-f]{64}', revision)
            or not re.fullmatch(r'[0-9A-Za-z_-]{16,100}', request_key)):
        frappe.throw('مسئول، علت و نسخه معتبر درخواست تعیین تکلیف را بررسی کنید.')
    reason = reason.strip()
    with atomic('asoud_task_recovery'):
        try:
            with _mute_denial():
                task, instance, scope, source = _checked(task_name, company=company, lock=True)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            _deny()
        actor = frappe.session.user
        key = 'secretariat-recovery-' + _digest(actor, request_key)
        fingerprint = _digest(METHOD, actor, scope.company, task.name, instance.name,
                              task.workflow_stage, revision, assignee, reason)
        receipt = _claim(key, fingerprint, actor, method=METHOD)
        if receipt.method != METHOD or receipt.payload_hash != fingerprint:
            frappe.throw('شناسه درخواست قبلاً با محتوای دیگری استفاده شده است.', frappe.TimestampMismatchError)
        if receipt.status == 'Completed':
            result = json.loads(receipt.response_json)
            if result.get('revision') != _revision(task, instance):
                frappe.throw('وظیفه پس از این درخواست تغییر کرده است.', frappe.TimestampMismatchError)
            return result
        if revision != _revision(task, instance):
            frappe.throw('نسخه وظیفه تغییر کرده است.', frappe.TimestampMismatchError)
        if not _recoverable(task, instance, scope, source, lock=True):
            frappe.throw('این وظیفه به تعیین تکلیف نیاز ندارد یا قابل انتقال نیست.')
        if assignee in {actor, task.assigned_to} or not _eligible(assignee, scope, source, lock=True):
            _deny()
        prior = task.assigned_to
        change_assignee(task, assignee)
        details = dict(previous_assignee=prior, new_assignee=assignee, request_ref=key)
        with writing_recovery_activity(task.name):
            _record_activity(task, ACTION, reason, reference_doctype='User', reference_name=assignee,
                             change_json=json.dumps(details))
        security_audit.record('workflow.secretariat_task_recovery', strict=True, company=scope.company,
            target_type=TASK, target=task.name, details={**details, 'instance': instance.name,
                                                       'stage': task.workflow_stage})
        result = {'task': task.name, 'revision': _revision(task, instance), 'reassigned': True}
        frappe.db.set_value('ASOUD API Request', key,
            {'status': 'Completed', 'response_json': json.dumps(result)})
        return result
