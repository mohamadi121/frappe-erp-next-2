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


def resolve_office(company=None, all_offices=False):
    """The office scope for the shared rule.

    ``all_offices`` covers every office the user may access. An explicit ``company``
    is one office and must be accessible (the existing permission error, never a
    silent ignore). Without either, ``None`` covers every office the user may access
    (backward compatible; the app passes the active office explicitly).
    """
    from asoud_erp.services.request_access import require_company

    if all_offices:
        return None
    if company:
        require_company(company)
        return company
    return None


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
    if company:
        parts.append(
            "workflow_instance IN (SELECT name FROM " + INSTANCE_TABLE +
            " WHERE workflow_definition IN "
            "(SELECT name FROM " + DEFINITION_TABLE + " WHERE company=%(company)s))"
        )
        params["company"] = company
    return " AND ".join(parts), params


def _user_in_stage_assignees(instance_name, stage_name, user):
    """Whether ``user`` is still an authorised assignee of the stage (D-07).

    Only action stages (``assignment_rule``) are checked; directive and legacy
    stages have no ``assignment_rule`` and keep the current rules. A resolver
    failure means the stage has no valid assignees, so the task is not actionable;
    it must not break the counter.
    """
    from asoud_erp.services.workflow_user_action import users_for

    try:
        stage = frappe.get_doc("ASOUD Workflow Stage", stage_name)
        config = json.loads(stage.config_json or "{}")
        if "assignment_rule" not in config:
            return True
        instance = frappe.get_doc("ASOUD Workflow Instance", instance_name)
        return user in users_for(stage, instance)
    except Exception as error:  # one bad stage must not stop the counter
        frappe.log_error(
            title="Open task actionability check",
            message=str(error),
            reference_doctype="ASOUD Workflow Stage",
            reference_name=stage_name,
        )
        return False


def actionable_rows(rows, user):
    """Filter task rows (each with ``workflow_instance``/``workflow_stage``) to the
    ones ``user`` can still act on. The stage check is batched so each stage is
    resolved once, not once per task."""
    checked = {}
    result = []
    for row in rows:
        # A task with no stage (e.g. an instance-less task) has no stage to resolve,
        # so the current rules apply and it is kept.
        if not row.workflow_stage:
            result.append(row)
            continue
        key = (row.workflow_instance, row.workflow_stage)
        if key not in checked:
            checked[key] = _user_in_stage_assignees(key[0], key[1], user)
        if checked[key]:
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
