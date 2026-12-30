"""Bound the directive cartable projection at the database, before loading documents."""

import json

import frappe
from frappe.utils import now_datetime

from asoud_erp.services.directive_access import COMMUNICATION, communication_query, has_execution_grant
from asoud_erp.services.directive_action_grants import task_kinds

RECIPIENT = "`tabASOUD Communication Recipient`"
TASK = "`tabASOUD Workflow Task`"
COMM = "`tabASOUD Internal Communication`"


def _member(where, *, parent="d.name"):
    return (f"EXISTS (SELECT 1 FROM {RECIPIENT} r WHERE r.parent={parent} "
            f"AND r.parenttype='{COMMUNICATION}' AND ({where}))")


def _task(where):
    # Keep these lifecycle predicates in sync with directive_access.action_task_allowed.
    active = "r.recipient_type='To' AND COALESCE(r.directive_state,'')!='Transferred'"
    report = _member(active + " AND r.user=t.assigned_to AND r.directive_state IN ('Pending','In Progress','Returned')")
    review = _member(active + " AND r.directive_state='Awaiting Review'")
    close = _member(active) + " AND NOT " + _member(active + " AND COALESCE(r.directive_state,'')!='Approved'")
    return (f"EXISTS (SELECT 1 FROM {TASK} t WHERE t.workflow_instance=d.workflow_instance "
            f"AND t.status='Open' AND ({where}) AND ((t.directive_kind='Report' AND {report}) "
            f"OR (t.assigned_to=d.sender AND ((t.directive_kind='Review' AND {review}) "
            f"OR (t.directive_kind='Close' AND {close})))))")


def page(companies, *, start, size, cursor=None, query="", view=None, filters=None,
         sort_order="newest", box=None, directive_state=None):
    from asoud_erp.api.v1.workflow_runtime import (
        _cartable_filters,
        _cartable_view,
        _normalized_search_sql,
        _workflow_query,
    )

    actor = frappe.session.user
    params = {"actor": actor, "companies": tuple(companies) or ("",),
              "current": now_datetime(), "size": size, "start": start}
    _cartable_filters(filters, params)
    filters = json.loads(filters) if isinstance(filters, str) else filters or {}
    view = _cartable_view(view)
    if directive_state not in (None, '', 'Draft', 'Pending', 'In Progress', 'Awaiting Review',
                               'Returned', 'Approved', 'Closed', 'Archived', 'Cancelled'):
        frappe.throw('وضعیت دستور معتبر نیست.')
    if box not in (None, "incoming", "sent", "inprogress", "archive"):
        frappe.throw("بخش کارتابل معتبر نیست.")
    if sort_order not in ('newest', 'oldest', 'due', 'priority'):
        frappe.throw("ترتیب کارتابل معتبر نیست.")

    from asoud_erp.services.directive_access import oversight
    params['oversight'] = int(bool(companies) and all(oversight(company, actor) for company in companies))
    member = _member("r.user=%(actor)s", parent=COMM + ".name")
    # Broad communication ACL includes non-directives; retain explicit membership.
    eligible = (f"SELECT name, company, sender, subject, status, priority, creation, due_date, workflow_instance "
                f"FROM {COMM} WHERE company IN %(companies)s AND communication_type='Directive' "
                f"AND COALESCE(directive_discarded,0)=0 AND ({communication_query(actor, enforce_share=False)}) "
                f"AND (%(oversight)s=1 OR sender=%(actor)s OR (status!='Draft' AND {member}))")
    execution = {c: task_kinds(actor, c) for c in companies if has_execution_grant(actor, c)}
    params['execution'] = tuple(execution) or ('',)
    for kind in ('Report', 'Review', 'Close'):
        params['grant_' + kind] = tuple(c for c, kinds in execution.items() if kind in kinds) or ('',)
    own_task = _task("t.assigned_to=%(actor)s AND (" + " OR ".join(
        f"(t.directive_kind='{kind}' AND d.company IN %(grant_{kind})s)" for kind in ('Report', 'Review', 'Close')) + ")")
    late_task = _task("(d.sender=%(actor)s OR t.assigned_to=%(actor)s) AND t.due_on<%(current)s")
    referred = _member("r.user=%(actor)s AND r.directive_state='Transferred'")
    cte = (f"WITH eligible AS ({eligible}), projected AS (SELECT d.*, "
           f"(d.status='Sent' AND d.company IN %(execution)s AND {own_task}) AS action_flag, "
           f"(d.status='Sent' AND {late_task}) AS overdue_flag, "
           f"{referred} AS referred, "
           f"CASE d.priority WHEN 'Low' THEN 1 WHEN 'High' THEN 3 WHEN 'Urgent' THEN 4 ELSE 2 END AS priority_rank "
           f"FROM eligible d)")
    # Counts describe the whole authorized cartable, not the current view/filter.
    counts = frappe.db.sql(cte + """
        SELECT COALESCE(SUM(status='Sent'),0) AS open_count,
               COALESCE(SUM(action_flag),0) AS action_count,
               COALESCE(SUM(overdue_flag),0) AS overdue_count
        FROM projected""", params, as_dict=True)[0]
    conditions = []
    views = {"active": "d.status='Sent'", "archive": "d.status IN ('Archived','Cancelled')",
             "mine": "d.action_flag=1", "others": "d.status='Sent' AND d.action_flag=0",
             "overdue": "d.overdue_flag=1", "referrals": "d.referred=1",
             "done": f"EXISTS (SELECT 1 FROM {TASK} t WHERE t.workflow_instance=d.workflow_instance "
                     "AND t.assigned_to=%(actor)s AND t.status='Completed')",
             "drafts": "d.status='Draft' AND d.sender=%(actor)s"}
    if view in views:
        conditions.append(views[view])
    if box and view not in ("others", "referrals"):
        conditions.append({
            "incoming": "d.status NOT IN ('Draft','Archived','Cancelled') AND " + _member("r.user=%(actor)s"),
            "sent": "(d.sender=%(actor)s OR d.referred=1) AND d.status NOT IN ('Archived','Cancelled')",
            "inprogress": "d.status='Sent'", "archive": "d.status IN ('Archived','Cancelled')",
        }[box])
    params["query"] = _workflow_query(query)
    if params["query"]:
        # Search only visible labels, never any other recipient or document body.
        sender_name = "(SELECT COALESCE(u.full_name,'') FROM `tabUser` u WHERE u.name=d.sender)"
        visible_names = (f"(SELECT GROUP_CONCAT(COALESCE(u.full_name,'') ORDER BY r.idx SEPARATOR ' ') "
                         f"FROM {RECIPIENT} r LEFT JOIN `tabUser` u ON u.name=r.user "
                         f"WHERE r.parent=d.name AND r.parenttype='{COMMUNICATION}' "
                         f"AND (%(oversight)s=1 OR d.sender=%(actor)s OR r.user=%(actor)s))")
        search = _normalized_search_sql(f"CONCAT_WS(' ',d.name,d.subject,{sender_name},{visible_names})")
        conditions.append(f"LOCATE(%(query)s,{search})>0")
    if directive_state:
        params["directive_state"] = directive_state
        if directive_state in ('Draft', 'Closed', 'Archived', 'Cancelled'):
            conditions.append("d.status=%(directive_state)s")
        else:
            conditions.append("d.status='Sent' AND " + _member(
                "r.recipient_type='To' AND r.directive_state=%(directive_state)s AND (%(oversight)s=1 OR d.sender=%(actor)s OR r.user=%(actor)s)"))
    if filters.get("priority"):
        conditions.append("d.priority_rank=%(priority_filter)s")
    if filters.get("status"):
        conditions.append("(CASE WHEN d.status='Sent' THEN 'Running' WHEN d.status IN ('Closed','Archived') "
                          "THEN 'Completed' WHEN d.status='Cancelled' THEN 'Cancelled' ELSE 'Draft' END)=%(instance_status)s")
    for key, column in (("date_from", "creation"), ("date_to", "creation"),
                        ("due_from", "due_date"), ("due_to", "due_date")):
        if key in params:
            conditions.append(f"DATE(d.{column}) {'>=' if key.endswith('from') else '<='} %({key})s")
    if filters.get("module") and filters["module"] != "HR":
        conditions.append("1=0")
    filtered = "FROM projected d WHERE " + " AND ".join(f"({condition})" for condition in conditions or ["1=1"])
    order = {"newest": "creation DESC, name DESC", "oldest": "creation ASC, name ASC",
             "due": "due_date IS NULL, due_date ASC, creation DESC, name DESC",
             "priority": "priority_rank DESC, due_date IS NULL, due_date ASC, creation DESC, name DESC"}[sort_order]
    total = int(frappe.db.sql(cte + " SELECT COUNT(*) " + filtered, params)[0][0])
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor.startswith("after:") or len(cursor) > 146:
            frappe.throw("نشانگر صفحه معتبر نیست.")
        params['anchor'] = cursor[6:]
        anchor = frappe.db.sql(cte + f" SELECT row_no FROM (SELECT name, ROW_NUMBER() OVER (ORDER BY {order}) "
            f"AS row_no {filtered}) ranked WHERE name=%(anchor)s", params)
        if not anchor:
            frappe.throw("مرجع صفحه تغییر کرده یا دسترسی آن لغو شده است؛ فهرست را تازه کنید.")
        start = params['start'] = int(anchor[0][0])
    rows = frappe.db.sql(cte + f" SELECT name, company {filtered} ORDER BY {order} LIMIT %(size)s OFFSET %(start)s",
                         params, as_dict=True)
    return rows, {key: int(counts[key + '_count']) for key in ('open', 'action', 'overdue')}, total, start
