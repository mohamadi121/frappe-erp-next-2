"""One shared rule for the home counter, the cartable list and "needs my action".

The three surfaces must agree on which of the user's workflow tasks are open and
actionable in the selected office, so they all build their query from
:func:`where_clause` and apply :func:`actionable_rows`. A task is counted when it is
still assigned to the user, still Open, visible under the cartable's directive-access
rule, and (for an office scope) belongs to that office. On top of that, an action
stage whose authorised assignees no longer include the user (the user lost the
role/department/company access after being assigned) is not actionable (D-07); that
check lives in Python because ``users_for`` is a role/department/company resolver,
not a SQL predicate.
"""

import json

import frappe

TASK_TABLE = "`tabASOUD Workflow Task`"
INSTANCE_TABLE = "`tabASOUD Workflow Instance`"
DEFINITION_TABLE = "`tabASOUD Workflow Definition`"


def accessible_companies(user):
    from asoud_erp.services.request_access import company_access

    return [company for company in frappe.get_all("Company", pluck="name", limit_page_length=0)
            if company_access(company, user)]


def resolve_office(company=None, all_offices=False):
    """The office scope for the shared rule.

    ``all_offices`` covers every office the user may access. An explicit ``company``
    is one office and must be accessible (the existing permission error, never a
    silent ignore). Without either, ``None`` covers every office the user may access
    (backward compatible; the app passes the active office explicitly).
    """
    from asoud_erp.services.request_access import require_company

    if company:
        require_company(company)
    return None if all_offices else company


def instance_office_clause(user, params, company=None):
    """Apply the current effective office grant to an instance query."""
    if company:
        params["company"] = company
        scope = "company=%(company)s"
    else:
        params["permitted_companies"] = tuple(accessible_companies(user)) or ("",)
        scope = "company != '' AND company IN %(permitted_companies)s"
    parts = ["workflow_definition IN (SELECT name FROM " + DEFINITION_TABLE + " WHERE " + scope + ")"]
    # Legacy rows can outlive a correction to their document's office. Scope the
    # native workflow references as well as the design before paging or counting.
    for doctype in ("ASOUD Workflow Request", "ASOUD Form Entry", "ASOUD Internal Communication"):
        parts.append(f"(COALESCE(reference_doctype,'') != '{doctype}' OR "
                     f"reference_name IN (SELECT name FROM `tab{doctype}` WHERE {scope}))")
    return "(" + " AND ".join(parts) + ")"


def where_clause(user, company=None, status="Open"):
    """The shared WHERE clause (and named params) for the user's workflow tasks.

    ``company`` scopes to one office (the task's instance's workflow company);
    ``None`` covers every office the user may access. The office link is
    ``task -> instance -> workflow_definition -> company`` (the same link the
    existing company-scoped workflow queries use).
    """
    from asoud_erp.services.directive_access import instance_clause
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause

    parts = ["assigned_to=%(user)s", "status=%(status)s"]
    params = {"user": user, "status": status}
    # The cartable's existing directive-access rule: an instance is visible when it
    # is not a directive, or the user is in the directive's communication scope.
    parts.append(
        "(COALESCE(workflow_instance,'')='' OR workflow_instance IN "
        "(SELECT name FROM " + INSTANCE_TABLE + " WHERE " + instance_clause(user)
        + " AND (" + guarded_instance_clause() + ")))"
    )
    scope = instance_office_clause(user, params, company)
    if company:
        parts.append(
            "workflow_instance IN (SELECT name FROM " + INSTANCE_TABLE + " WHERE " + scope + ")"
        )
    else:
        parts.append("(COALESCE(workflow_instance,'')='' OR workflow_instance IN (SELECT name FROM "
                     + INSTANCE_TABLE + " WHERE " + scope + "))")
    return " AND ".join(parts), params


def _user_in_stage_assignees(instance_name, stage_name, user):
    """Whether ``user`` is still an authorised assignee of the stage (D-07).

    Only action stages (``assignment_rule``) are checked; directive and legacy
    stages have no ``assignment_rule`` and keep the current rules. A resolver
    failure means the stage has no valid assignees, so the task is not actionable;
    it must not break the counter.
    """
    from asoud_erp.services.workflow_graph_snapshot import require_stage
    from asoud_erp.services.workflow_user_action import users_for

    try:
        instance = frappe.get_doc("ASOUD Workflow Instance", instance_name) if instance_name else None
        stage = require_stage(instance, stage_name) if instance else frappe.get_doc("ASOUD Workflow Stage", stage_name)
        config = json.loads(stage.config_json or "{}")
        if "assignment_rule" not in config:
            return True
        return user in users_for(stage, instance)
    except Exception as error:  # one bad stage must not stop the counter
        frappe.log_error(
            title="Open task actionability check",
            message=str(error),
            reference_doctype="ASOUD Workflow Stage",
            reference_name=stage_name,
        )
        return False


def _held_by_transfer(task_name, user):
    """Whether ``user`` holds the task through a reassignment or escalation (A-1).

    The same rule the action guard uses, so a reassigned task the new holder may act on
    is also in their cartable and counter.
    """
    from asoud_erp.services.workflow_graph_snapshot import require_stage
    from asoud_erp.services.workflow_user_action import holds_by_transfer

    try:
        task = frappe.get_doc("ASOUD Workflow Task", task_name)
        instance = frappe.get_doc("ASOUD Workflow Instance", task.workflow_instance)
        stage = require_stage(instance, task.workflow_stage)
        return holds_by_transfer(task, stage, instance, json.loads(stage.config_json or "{}"), user)
    except Exception as error:  # one bad task must not stop the counter
        frappe.log_error(
            title="Open task transfer check",
            message=str(error),
            reference_doctype="ASOUD Workflow Task",
            reference_name=task_name,
        )
        return False


def visible_rows(rows, user):
    """Recheck authoritative record access before counting or slicing candidates."""
    from asoud_erp.services.request_access import company_access, instance_company, workflow_read_allowed

    checked = {}
    result = []
    for row in rows:
        name = row.get("workflow_instance")
        if not name:
            # Native permission remains authoritative for orphan/standalone tasks.
            if frappe.has_permission("ASOUD Workflow Task", "read", row.name, user=user):
                result.append(row)
            continue
        if name not in checked:
            instance = frappe.get_doc("ASOUD Workflow Instance", name)
            allowed = company_access(instance_company(instance), user)
            if allowed:
                decision = workflow_read_allowed(instance, user)
                allowed = decision if decision is not None else frappe.has_permission(
                    "ASOUD Workflow Instance", "read", instance, user=user)
            checked[name] = bool(allowed)
        if checked[name]:
            result.append(row)
    return result


def actionable_rows(rows, user):
    """Filter task rows (each with ``name``/``workflow_instance``/``workflow_stage``) to
    the ones ``user`` can still act on. The stage check is batched so each stage is
    resolved once, not once per task; only tasks outside the stage rule get the
    per-task transfer check."""
    checked = {}
    result = []
    instances = {}
    for row in visible_rows(rows, user):
        if row.workflow_instance:
            if row.workflow_instance not in instances:
                instances[row.workflow_instance] = frappe.get_doc("ASOUD Workflow Instance", row.workflow_instance)
            instance = instances[row.workflow_instance]
            if instance.status != "Running":
                # Native receipt and HR review follow-ups are deliberately created
                # after approval completes. They keep their dedicated action guards.
                from asoud_erp.services.hr_review_task import hr_review_of
                from asoud_erp.services.request_followup import followup_of

                task = frappe.get_doc("ASOUD Workflow Task", row.name) if instance.status == "Completed" else None
                if (task and task.status == "Open" and task.assigned_to == user
                        and (followup_of(task.draft_json) or hr_review_of(task.draft_json))):
                    result.append(row)
                continue
            if instance.get("reference_doctype") == "ASOUD Internal Communication":
                from asoud_erp.services.directive_access import (
                    action_task_allowed,
                    directive_for,
                    has_execution_grant,
                )
                from asoud_erp.services.directive_action_grants import task_kinds

                directive = directive_for(instance)
                if directive:
                    task = frappe.get_doc('ASOUD Workflow Task', row.name)
                    if (has_execution_grant(user, directive.company) and task.directive_kind in task_kinds(user, directive.company) and action_task_allowed(
                            directive.status, directive.sender, directive.recipients, task, user)):
                        result.append(row)
                    continue
                from asoud_erp.services.secretariat_letter_access import eligible_task_users, workflow_source
                from asoud_erp.services.workflow_graph_snapshot import require_stage

                try:
                    source, _ = workflow_source(instance)
                    if source and (instance.current_stage != row.workflow_stage
                            or not eligible_task_users(instance, require_stage(instance, row.workflow_stage), [user])):
                        continue
                except (frappe.DoesNotExistError, frappe.ValidationError, frappe.PermissionError):
                    continue
            if instance.current_stage != row.workflow_stage:
                continue
        # A task with no stage (e.g. an instance-less task) has no stage to resolve,
        # so the current rules apply and it is kept.
        if not row.workflow_stage:
            result.append(row)
            continue
        key = (row.workflow_instance, row.workflow_stage)
        if key not in checked:
            checked[key] = _user_in_stage_assignees(key[0], key[1], user)
        if checked[key] or (row.get("name") and _held_by_transfer(row.name, user)):
            result.append(row)
    return result


def count(user, company=None):
    """How many of ``user``'s open tasks are actionable in ``company`` (or every
    permitted office when ``company`` is None). Computed on read, never cached."""
    where, params = where_clause(user, company=company, status="Open")
    rows = frappe.db.sql(
        "SELECT name, workflow_instance, workflow_stage FROM " + TASK_TABLE +
        " WHERE " + where,
        params,
        as_dict=True,
    )
    return len(actionable_rows(rows, user))


def cartable_counts(user, company=None):
    """Distinct workflow-card totals, independent of the loaded page.

    Directive cards are counted by their existing dedicated list, never twice.
    Reuse the exact task visibility and assignee rules used by the inbox.
    """
    from frappe.utils import get_datetime, now_datetime

    from asoud_erp.services.directive_access import instance_clause
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause

    where, params = where_clause(user, company=company)
    ordinary_instance = ("(COALESCE(reference_doctype,'') != 'ASOUD Internal Communication' OR "
        "reference_name IN (SELECT name FROM `tabASOUD Internal Communication` WHERE communication_type!='Directive'))")
    ordinary = ("(COALESCE(workflow_instance,'')='' OR workflow_instance IN "
                "(SELECT name FROM " + INSTANCE_TABLE + " WHERE " + ordinary_instance + "))")
    rows = frappe.db.sql("SELECT name, workflow_instance, workflow_stage, due_on FROM "
        + TASK_TABLE + " WHERE " + where + " AND " + ordinary, params, as_dict=True)
    actionable = actionable_rows(rows, user)
    def key(row):
        return row.workflow_instance or 'task:' + row.name
    actions = {key(row) for row in actionable}
    related_tasks = where.replace("status=%(status)s",
        "status IN ('Completed','Rejected','Cancelled')")
    params['action_instances'] = tuple({row.workflow_instance for row in actionable if row.workflow_instance}) or ('',)
    own = "started_by=%(user)s AND " + instance_clause(user) + " AND (" + guarded_instance_clause() + ")"
    own += " AND " + instance_office_clause(user, params, company)
    running = set(frappe.db.sql_list("SELECT name FROM " + INSTANCE_TABLE
        + " WHERE status='Running' AND " + ordinary_instance
        + " AND (name IN (SELECT workflow_instance FROM " + TASK_TABLE + " WHERE "
        + related_tasks + ") OR name IN %(action_instances)s OR (" + own + "))", params))
    running = {row.name for row in visible_rows(
        [frappe._dict(name=name, workflow_instance=name) for name in running], user)}
    current = now_datetime()
    overdue = {key(row) for row in actionable if row.due_on and get_datetime(row.due_on) < current}
    return {'open': len(running | actions),
            'action': len(actions), 'overdue': len(overdue)}
