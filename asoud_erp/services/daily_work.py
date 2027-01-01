"""Office-scoped view of the existing personal work records."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe

from asoud_erp.services.request_access import require_company
from asoud_erp.services.request_status import group_keys


def _optional(subject, load, errors):
    try:
        return load()
    except Exception:
        errors.append(subject)
        frappe.logger("asoud.daily_work").warning("Could not read daily work section: %s", subject)
        return None


def _employee(company, user):
    from asoud_erp.services.form_execution.exit import live_employee_links

    rows = live_employee_links(user, company)
    return (rows[0], "linked") if len(rows) == 1 else (None, "ambiguous" if rows else "unlinked")


def _pending_requests(company, user, employee=None):
    from pypika.functions import Count

    request = frappe.qb.DocType("ASOUD Workflow Request")
    criterion = (request.company == company) & (request.owner == user) & request.status_key.isin(group_keys("pending"))
    if employee:
        criterion &= request.requester_employee == employee
    return (frappe.qb.from_(request).select(Count(request.name))
            .where(criterion).run()[0][0])


def _report(company, user, employee, today):
    from pypika import Order

    from asoud_erp.services.system_admin import is_system_admin

    if not employee and not is_system_admin(user):
        return "unavailable"
    report = frappe.qb.DocType("ASOUD Work Report")
    owner = report.reporter == user
    if employee:
        owner |= (report.reporter.isnull() | (report.reporter == "")) & (report.employee == employee.name)
    rows = (frappe.qb.from_(report).select(report.status)
            .where((report.company == company) & (report.report_date == today) & owner)
            .orderby(report.modified, report.name, order=Order.desc).limit(1).run())
    return rows[0][0] if rows else "none"


def _window(day, schedule):
    if not schedule.get("start_time") or not schedule.get("end_time"):
        return None
    start = datetime.combine(day, time.fromisoformat(schedule["start_time"]))
    end = datetime.combine(day, time.fromisoformat(schedule["end_time"]))
    return start, end + timedelta(days=1) if end < start else end


def _attendance(company, employee, current_time, site_zone):
    from frappe.utils import get_datetime

    from asoud_erp.api.v1.forms import employee_schedule

    if not employee:
        return {"status": "unavailable"}
    now = current_time.replace(tzinfo=None)
    today = now.date()
    yesterday = today - timedelta(days=1)
    previous, current = employee_schedule(company, yesterday.isoformat(), today.isoformat())["data"]
    previous_window = _window(yesterday, previous)
    if previous_window and previous_window[0] <= now <= previous_window[1]:
        day, schedule, window = yesterday, previous, previous_window
    else:
        day, schedule, window = today, current, _window(today, current)
    if frappe.db.exists("DocType", "Leave Application") and frappe.db.exists("Leave Application", {
        "employee": employee.name, "company": company, "docstatus": 1, "status": "Approved",
        "from_date": ["<=", day], "to_date": [">=", day], "half_day": 0,
    }):
        return {"status": "leave"}
    if _approved_travel(company, employee.name, day):
        return {"status": "mission"}
    if schedule["source"] == "holiday":
        return {"status": "holiday"}
    if not window:
        return {"status": "unknown"}
    # Prefer native shift attribution (including grace periods and night shifts).
    def as_site(value):
        return value.replace(tzinfo=current_time.tzinfo).astimezone(site_zone).replace(tzinfo=None)

    def as_office(value):
        return get_datetime(value).replace(tzinfo=site_zone).astimezone(current_time.tzinfo).isoformat()

    checkin_filters = {"employee": employee.name, "time": ["<=", as_site(now)]}
    filters = frappe.get_all("Employee Checkin",
        filters={**checkin_filters, "shift_start": as_site(window[0])},
        fields=["time", "log_type"], order_by="time desc, name desc", limit_page_length=100)
    if not filters and window[0] <= now:
        filters = frappe.get_all("Employee Checkin", filters={
            "employee": employee.name, "time": ["between", [as_site(window[0]), as_site(min(now, window[1]))]],
        }, fields=["time", "log_type"], order_by="time desc, name desc", limit_page_length=100)
    entry = next((row.time for row in filters if row.log_type == "IN"), None)
    exit_time = next((row.time for row in filters if row.log_type == "OUT"), None)
    if filters and filters[0].log_type in {"OUT", "IN"}:
        return {"status": "checked_out" if filters[0].log_type == "OUT" else "checked_in",
                "in": as_office(entry) if entry else None, "out": as_office(exit_time) if exit_time else None}
    if frappe.db.exists("Attendance", {"employee": employee.name, "company": company,
                                       "docstatus": 1, "attendance_date": day, "status": "Absent"}):
        return {"status": "absent"}
    return {"status": "no_checkin"}


def _approved_travel(company, employee, day):
    if not frappe.db.exists("DocType", "Travel Request"):
        return False
    field = frappe.get_meta("Travel Request").get_field("itinerary")
    if not field or not field.options:
        return False
    trip = frappe.qb.DocType("Travel Request")
    leg = frappe.qb.DocType(field.options)
    return bool(frappe.qb.from_(trip).join(leg).on(
        (leg.parent == trip.name) & (leg.parenttype == "Travel Request") & (leg.parentfield == "itinerary")
    ).select(trip.name).where(
        (trip.company == company) & (trip.employee == employee) & (trip.docstatus == 1)
        & (leg.departure_date <= day)
        & ((leg.arrival_date >= day) | (leg.arrival_date.isnull() & (leg.departure_date == day)))
    ).limit(1).run())


def workflow_notification_instance(row, user, company=None, *, for_creation=False):
    """Apply the same current office and document checks for reads and replay."""
    from asoud_erp.services.open_tasks import instance_office_clause
    from asoud_erp.services.request_access import workflow_read_allowed

    if row.for_user != user or row.document_type != "ASOUD Workflow Instance" or not row.document_name:
        return None
    params = {"instance": row.document_name}
    scope = instance_office_clause(user, params, company)
    if not frappe.db.sql_list(
        "SELECT name FROM `tabASOUD Workflow Instance` WHERE name=%(instance)s AND " + scope, params
    ):
        return None
    instance = frappe.get_doc("ASOUD Workflow Instance", row.document_name)
    decision = workflow_read_allowed(instance, user, "read", for_creation=for_creation)
    if decision is False or (decision is None and not frappe.has_permission(
            instance.doctype, "read", instance, user=user)):
        return None
    return instance


def _notification_instance_level(instance, user):
    from asoud_erp.services import request_access
    from asoud_erp.services.directive_access import can_read, directive_for
    from asoud_erp.services.request_access_policy import FULL, NONE

    directive = directive_for(instance)
    if directive:
        return FULL if can_read(directive, user) else NONE

    if instance.reference_doctype == "ASOUD Form Entry":
        from asoud_erp.services.workflow_submission_source import submission_level

        return submission_level(instance, user)
    if instance.reference_doctype == "ASOUD Workflow Request":
        return request_access.request_level(frappe.get_doc(instance.reference_doctype, instance.reference_name), user)
    if request_access.unlinked(instance):
        return request_access.instance_level(instance, user)
    return None


def notification_target(row, user, company=None, *, for_creation=False):
    """Resolve an existing native log through the source document's current ACL."""
    from asoud_erp.services.communication_access import office, participant
    from asoud_erp.services.request_access import company_access, request_level
    from asoud_erp.services.request_access_policy import FULL, NONE

    if (row.for_user != user or user == "Guest" or not row.document_type or not row.document_name
            or not frappe.db.get_value("User", user, "enabled")):
        return None
    selected = office(user)
    if for_creation:
        if not frappe.db.exists(row.document_type, row.document_name):
            return None
        source = frappe.get_doc(row.document_type, row.document_name)
        if source.doctype == "ASOUD Workflow Task":
            source = frappe.get_doc("ASOUD Workflow Instance", source.workflow_instance)
        if source.doctype == "ASOUD Workflow Instance":
            company = frappe.db.get_value("ASOUD Workflow Definition", source.workflow_definition, "company")
        elif source.doctype == "Event":
            company = frappe.db.get_value("ASOUD Calendar Scope", {
                "event": source.name, "user": user, "active": 1}, "company")
        elif source.doctype == "Note":
            from asoud_erp.services.announcement_access import FIELDS
            company = source.get(FIELDS["company"])
        else:
            company = source.get("company")
    else:
        company = company or selected
    if not for_creation and company and company != selected:
        return None
    if row.document_type == "Note":
        from asoud_erp.services.announcement_access import visible

        if not frappe.db.exists("Note", row.document_name):
            return None
        note = frappe.get_doc("Note", row.document_name)
        if not visible(note, user, company, for_creation=for_creation):
            return None
        return {"doctype": "Note", "name": note.name, "company": company or "", "full": True}
    if not company or not company_access(company, user):
        return None
    if row.document_type == "ASOUD Workflow Instance":
        instance = workflow_notification_instance(row, user, company, for_creation=for_creation)
        if not instance:
            return None
        from asoud_erp.services.directive_access import directive_for
        directive = directive_for(instance)
        return {"doctype": row.document_type, "name": instance.name, "company": company,
                "full": _notification_instance_level(instance, user) == FULL,
                **({"route_type": "ASOUD Internal Communication", "route_name": directive.name,
                    "kind": "Directive"} if directive else {})}
    try:
        target = frappe.get_doc(row.document_type, row.document_name)
    except frappe.DoesNotExistError:
        return None
    if target.doctype == "ASOUD Internal Communication":
        if target.company != company:
            return None
        if target.communication_type != "Directive":
            if not participant(target, user, for_creation=for_creation):
                return None
            return {"doctype": target.doctype, "name": target.name, "company": company, "full": False}
    elif target.doctype == "Event":
        if target.status == "Cancelled" or not frappe.db.exists("ASOUD Calendar Scope", {
                "event": target.name, "user": user, "company": company, "active": 1}):
            return None
    elif target.doctype == "ASOUD Workflow Task":
        proxy = frappe._dict(for_user=user, document_type="ASOUD Workflow Instance",
                             document_name=target.workflow_instance)
        instance = workflow_notification_instance(proxy, user, company, for_creation=for_creation)
        if not instance:
            return None
        from asoud_erp.services.request_access import workflow_read_allowed

        if workflow_read_allowed(target, user, "read", for_creation=for_creation) is not True:
            return None
        return {"doctype": target.doctype, "name": target.name, "company": company,
                "full": _notification_instance_level(instance, user) == FULL}
    elif target.get("company") != company:
        # Unscoped records need an explicit source adapter, not a guessed office.
        return None
    if target.doctype == "ASOUD Form Entry":
        instance_name = frappe.db.get_value("ASOUD Workflow Instance", {
            "reference_doctype": target.doctype, "reference_name": target.name}, "name", order_by="creation desc,name desc")
        if instance_name:
            proxy = frappe._dict(for_user=user, document_type="ASOUD Workflow Instance", document_name=instance_name)
            instance = workflow_notification_instance(proxy, user, company, for_creation=for_creation)
            if not instance:
                return None
            full = _notification_instance_level(instance, user) == FULL
            return {"doctype": target.doctype, "name": target.name, "company": company, "full": full,
                    **({} if full else {"route_type": "ASOUD Workflow Instance", "route_name": instance.name})}
    if target.doctype == "ASOUD Workflow Request":
        level = request_level(target, user)
        if level == NONE:
            return None
        return {"doctype": target.doctype, "name": target.name, "company": company, "full": level == FULL}
    if not frappe.has_permission(target.doctype, "read", target, user=user):
        return None
    resolved = {"doctype": target.doctype, "name": target.name, "company": company, "full": True}
    if target.doctype == "ASOUD Internal Communication":
        resolved["kind"] = target.communication_type
    elif target.doctype == "Event":
        resolved["calendar_id"] = frappe.db.get_value("ASOUD Calendar Scope", {
            "event": target.name, "user": user, "company": company, "active": 1}, "client_id")
        resolved["date"] = str(target.starts_on)
    return resolved



def notification_role_users(roles, company):
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.office_permission_scope import managed, native_roles

    if not company or not roles:
        return []
    result, start = set(), 0
    while True:
        holders = frappe.get_all("Has Role", filters={"role": ["in", roles], "parenttype": "User"},
                                 pluck="parent", order_by="parent asc,name asc", limit_start=start, limit_page_length=200)
        if not holders:
            break
        enabled = frappe.get_all("User", filters={"name": ["in", list(set(holders))], "enabled": 1},
                                 pluck="name", limit_page_length=200)
        result.update(user for user in enabled if user != "Guest" and user not in result
                      and company_access(company, user)
                      and (not managed(user) or set(roles).intersection(native_roles(user, company))))
        if len(holders) < 200:
            break
        start += 200
    return sorted(result)


def insert_notification(values, *, explicit_channels=False):
    """Use native storage and commit hooks after checking the actual recipient."""
    doc = frappe.get_doc(values)
    message_count = len(frappe.local.message_log)
    try:
        from asoud_erp.services.directive_access import notification_creation_target

        target = notification_creation_target(doc, doc.for_user) or notification_target(doc, doc.for_user, for_creation=True)
    except (frappe.DoesNotExistError, frappe.PermissionError):
        del frappe.local.message_log[message_count:]
        return None
    if not target:
        return None
    if not target["full"]:
        doc.subject = doc.title = "رویداد جدید"
        doc.email_content = doc.description = None
    doc._asoud_explicit_channels = explicit_channels
    return doc.insert(ignore_permissions=True)



def _workflow_notification_batch(groups, user, company, *, native_checks=None):
    """Batch source data and PA-055, keeping native reference and guarded-stage gates."""
    from asoud_erp.services import directive_access, request_access, secretariat_letter_access, workflow_graph_snapshot
    from asoud_erp.services.open_tasks import instance_office_clause
    from asoud_erp.services.request_access_policy import FULL, MASKED, NONE
    from asoud_erp.services.workflow_secretariat_members import KEY, _snapshot_marked, read_denied

    task_type, run_type = "ASOUD Workflow Task", "ASOUD Workflow Instance"
    request_type, form_type = "ASOUD Workflow Request", "ASOUD Form Entry"
    types = (task_type, run_type, request_type, form_type)
    if not any(groups.get(kind) for kind in types):
        return {}
    if user == (getattr(frappe, "conf", None) or {}).get("asoud_workflow_service_user"):
        return {}
    if not company or not request_access.company_access(company, user):
        return {(kind, name): None for kind in types for name in groups.get(kind, ())}

    def records(kind, names, fields):
        return {row.name: row for row in frappe.get_all(kind, filters={"name": ["in", list(names)]},
                         fields=fields, limit_page_length=0)} if names else {}

    task_names, run_names, request_names, form_names = (set(groups.get(kind, ())) for kind in types)
    tasks = records(task_type, task_names, ["name", "workflow_instance", "workflow_stage", "assigned_to", "action"])
    run_ids = run_names | {row.workflow_instance for row in tasks.values() if row.workflow_instance}
    latest = {}
    if form_names:
        # Only the one newest run per form is needed (same order as single-target resolution).
        latest = {row.name: row.run for row in frappe.db.sql(
            "SELECT e.name, (SELECT i.name FROM `tabASOUD Workflow Instance` i "
            "WHERE i.reference_doctype='ASOUD Form Entry' AND i.reference_name=e.name "
            "ORDER BY i.creation DESC,i.name DESC LIMIT 1) AS run FROM `tabASOUD Form Entry` e "
            "WHERE e.name IN %s AND e.company=%s", (tuple(form_names), company), as_dict=True)}
        run_ids.update(run for run in latest.values() if run)

    scoped, ordinary, guarded_docs, stage_checks = {}, {}, {}, {}
    if run_ids:
        params = {"names": tuple(run_ids)}
        scope = instance_office_clause(user, params, company)
        snapshot = ",graph_snapshot_json" if workflow_graph_snapshot.ready() else ""
        scoped = {row.name: row for row in frappe.db.sql(
            "SELECT name,workflow_definition,started_by,reference_doctype,reference_name" + snapshot
            + " FROM `tabASOUD Workflow Instance` WHERE name IN %(names)s AND " + scope,
            params, as_dict=True)}
        definitions = tuple({row.workflow_definition for row in scoped.values() if row.workflow_definition})
        guarded = set(frappe.db.sql(
            "SELECT DISTINCT workflow_definition FROM `tabASOUD Workflow Stage` "
            "WHERE workflow_definition IN %s AND LOCATE(CONCAT(CHAR(34),%s,CHAR(34)),config_json)>0",
            (definitions, KEY), pluck=True)) if definitions else set()
        for name, row in scoped.items():
            if row.workflow_definition in guarded or _snapshot_marked(row):
                # The exceptional live stage gate still runs, once for each guarded run.
                message_count = len(frappe.local.message_log)
                try:
                    doc = frappe.get_doc(run_type, name)
                    if read_denied(doc, user, "read", marked=True, stage_checks=stage_checks):
                        guarded_docs[name] = None
                        continue
                    guarded_docs[name] = doc
                except (frappe.DoesNotExistError, frappe.PermissionError):
                    guarded_docs[name] = None
                    continue
                finally:
                    del frappe.local.message_log[message_count:]
            ordinary[name] = row

    communication = "ASOUD Internal Communication"
    communication_names = {row.reference_name for row in ordinary.values()
                           if row.reference_doctype == communication and row.reference_name}
    fields = ["name", "company", "communication_type", "sender", "status",
              "directive_discarded", "confidential"]
    if communication_names and secretariat_letter_access.ready():
        fields.append("letter_direction")
    sources = records(communication, communication_names, fields)
    directives = {name: doc for name, doc in sources.items() if doc.communication_type == "Directive"}
    directive_allowed, directive_oversight = directive_access.notification_readable(directives, company, user)
    formal = {name for name, doc in sources.items() if name not in directives
              and secretariat_letter_access.formal(doc)}
    formal_allowed = secretariat_letter_access.notification_readable_names(formal, company, user)
    formal_runs = {name for name, row in ordinary.items() if row.reference_doctype == communication
                   and row.reference_name in formal_allowed}

    # Native permission hooks can be record-specific; never approximate them with a role or
    # list-query grant. Reuse an identical reference check only within this notification read.
    if native_checks is None:
        native_checks = {}

    def native_allowed(doctype, name):
        if not name:
            return False
        key = (doctype, name)
        if key not in native_checks:
            message_count = len(frappe.local.message_log)
            try:
                native_checks[key] = bool(frappe.has_permission(doctype, "read", name, user=user))
            except (frappe.DoesNotExistError, frappe.PermissionError):
                native_checks[key] = False
            finally:
                del frappe.local.message_log[message_count:]
        return native_checks[key]

    # Exclude denied native runs before PA-055. Form entries retain their native check
    # after PA-055, matching instance_permission's order.
    policy_runs = {name: row for name, row in ordinary.items()
                   if name in formal_runs or row.reference_doctype in (None, "", request_type, form_type)
                   or (request_access.unlinked(row) and native_allowed(row.reference_doctype, row.reference_name))}

    requests = records(request_type, request_names | {row.reference_name for row in policy_runs.values()
        if row.reference_doctype == request_type}, ["name", "company", "owner", "workflow_definition", "workflow_instance"])
    entries = records(form_type, {row.reference_name for row in policy_runs.values()
        if row.reference_doctype == form_type}, ["name", "company", "owner", "reference_doctype", "reference_name"])
    request_levels, run_levels = request_access.notification_levels(
        requests, policy_runs, entries, user, company, formal_runs=formal_runs)
    # Formal letters pass the workflow-level ACL but their notification text remains masked.
    # A directive uses its own participant rule, not PA-055.
    for name, row in ordinary.items():
        if row.reference_doctype == form_type and run_levels.get(name, NONE) != NONE:
            entry = entries[row.reference_name]
            if entry.reference_doctype and entry.reference_name and not native_allowed(
                    entry.reference_doctype, entry.reference_name):
                run_levels[name] = NONE
        elif row.reference_doctype == communication:
            if row.reference_name in directives:
                run_levels[name] = FULL if row.reference_name in directive_allowed else NONE
            elif row.reference_name in formal:
                run_levels[name] = MASKED if run_levels.get(name, NONE) != NONE else NONE
            else:
                # Legacy ordinary communication runs delegate instance reads to native
                # permission, while task reads require an explicit True. Check the source
                # once, and the actual native run ACL once, only for an instance notification.
                level = NONE
                if name in run_names and native_allowed(communication, row.reference_name):
                    message_count = len(frappe.local.message_log)
                    try:
                        doc = guarded_docs.get(name) or frappe.get_doc(run_type, name)
                        if frappe.has_permission(run_type, "read", doc, user=user):
                            level = MASKED
                    except (frappe.DoesNotExistError, frappe.PermissionError):
                        pass
                    finally:
                        del frappe.local.message_log[message_count:]
                run_levels[name] = level
        else:
            run_levels.setdefault(name, NONE)
    for name, doc in guarded_docs.items():
        if doc is None:
            run_levels[name] = NONE
    result = {}

    def target(kind, name, level, **extra):
        return None if level == NONE else {"doctype": kind, "name": name, "company": company,
                                          "full": level == FULL, **extra}

    for name in request_names:
        result[(request_type, name)] = target(request_type, name, request_levels.get(name, NONE))
    for name in run_names:
        if name not in scoped or name in run_levels:
            row = scoped.get(name)
            route = ({"route_type": communication, "route_name": row.reference_name, "kind": "Directive"}
                     if row and row.reference_doctype == communication and row.reference_name in directives else {})
            result[(run_type, name)] = target(run_type, name, run_levels.get(name, NONE), **route)
    for name in task_names:
        run = tasks[name].workflow_instance if name in tasks else None
        if run not in scoped or run in run_levels:
            level = run_levels.get(run, NONE)
            if level != NONE:
                row, task = scoped[run], tasks[name]
                if run in guarded_docs:
                    message_count = len(frappe.local.message_log)
                    try:
                        task.doctype = task_type
                        if read_denied(task, user, "read", instance=guarded_docs[run],
                                       marked=True, stage_checks=stage_checks):
                            level = NONE
                    except (frappe.DoesNotExistError, frappe.PermissionError):
                        level = NONE
                    finally:
                        del frappe.local.message_log[message_count:]
                if row.reference_doctype == communication:
                    if row.reference_name in directives:
                        directive = directives[row.reference_name]
                        if not directive_oversight and user not in (directive.sender, task.assigned_to):
                            level = NONE
                    elif row.reference_name not in formal:
                        level = NONE  # Native delegation is only allowed for a run notification.
            result[(task_type, name)] = target(task_type, name, level)
    for name in form_names:
        if name not in latest:
            result[(form_type, name)] = None
        elif latest[name] and (latest[name] not in scoped or latest[name] in run_levels):
            run = latest[name]
            level = run_levels.get(run, NONE)
            result[(form_type, name)] = target(form_type, name, level, **(
                {} if level == FULL else {"route_type": run_type, "route_name": run}))
    return result


def _notification_batch(rows, user, company, *, native_checks=None):
    """Batch the existing SQL audience rules; workflow adapters retain their central policy."""
    from asoud_erp.services import announcement_access, communication_access

    result, groups = {}, {}
    for row in rows:
        if row.document_type in {"Note", "Event", "ASOUD Internal Communication", "ASOUD Workflow Task",
                "ASOUD Workflow Instance", "ASOUD Workflow Request", "ASOUD Form Entry"}:
            groups.setdefault(row.document_type, set()).add(row.document_name)
    if not groups:
        return result
    selected = communication_access.office(user)
    if not communication_access.active_user(user) or (company and selected != company):
        return {(row.document_type, row.document_name): None for row in rows}
    company = company or selected
    result.update(_workflow_notification_batch(groups, user, company, native_checks=native_checks))
    names = tuple(groups.get("Note", ()))
    if names:
        result.update({("Note", name): None for name in names})
        allowed = frappe.db.sql("SELECT name FROM `tabNote` WHERE name IN %s AND "
            + announcement_access.query(user, company), (names,), pluck=True)
        result.update({("Note", name): {"doctype": "Note", "name": name, "company": company or "", "full": True}
                       for name in allowed})
    names = tuple(groups.get("ASOUD Internal Communication", ()))
    if names:
        from asoud_erp.services.request_access import company_access

        # The outer office and enabled-user gates are already checked for this batch.
        # Direct directive documents still require their exact native document ACL.
        result.update({("ASOUD Internal Communication", name): None for name in names})
        records = frappe.get_all("ASOUD Internal Communication", filters={"name": ["in", names],
            "company": company}, fields=["name", "communication_type"], limit_page_length=0
        ) if company and company_access(company, user) else []
        ordinary = [row.name for row in records if row.communication_type != "Directive"]
        for row in records:
            if row.communication_type != "Directive":
                continue
            message_count = len(frappe.local.message_log)
            try:
                doc = frappe.get_doc("ASOUD Internal Communication", row.name)
                if frappe.has_permission(doc.doctype, "read", doc, user=user):
                    result[(doc.doctype, doc.name)] = {"doctype": doc.doctype, "name": doc.name,
                        "company": company, "full": True, "kind": "Directive"}
            except (frappe.DoesNotExistError, frappe.PermissionError):
                pass
            finally:
                del frappe.local.message_log[message_count:]
        if ordinary:
            from asoud_erp.services.secretariat_letter_access import notification_readable_names

            clause = communication_access.query(user)
            allowed = set(frappe.db.sql("SELECT name FROM `tabASOUD Internal Communication` WHERE name IN %s AND ("
                + clause + ")", (tuple(ordinary),), pluck=True))
            allowed.update(notification_readable_names(ordinary, company, user))
            result.update({("ASOUD Internal Communication", name): {
                "doctype": "ASOUD Internal Communication", "name": name, "company": company, "full": False}
                for name in allowed})
    names = tuple(groups.get("Event", ()))
    if names:
        result.update({("Event", name): None for name in names})
        if company:
            from asoud_erp.services.request_access import company_access

            if company_access(company, user):
                scopes = frappe.db.sql("SELECT event,MIN(client_id) AS client_id FROM `tabASOUD Calendar Scope` "
                    "WHERE event IN %s AND user=%s AND company=%s AND active=1 GROUP BY event LIMIT 200",
                    (names, user, company), as_dict=True)
                clients = {scope.event: scope.client_id for scope in scopes}
                if clients:
                    try:
                        events = frappe.get_list("Event", filters={"name": ["in", list(clients)], "status": ["!=", "Cancelled"]},
                            fields=["name", "starts_on"], user=user, limit_page_length=200)
                    except frappe.PermissionError:
                        events = []
                    result.update({("Event", event.name): {"doctype": "Event", "name": event.name,
                        "company": company, "full": True, "calendar_id": clients[event.name], "date": str(event.starts_on)}
                        for event in events})
    return result


def notifications(company, user, *, limit=3, unread_only=False, before=None, offset=0, until=None):
    from frappe.utils import get_datetime, strip_html
    from asoud_erp.services.communication_access import office
    from asoud_erp.services.request_access import company_access

    if company and (office(user) != company or not company_access(company, user)):
        frappe.throw("دفتر فعال یا دسترسی تغییر کرده است؛ اعلان‌های دفتر جاری را دوباره باز کنید.", frappe.PermissionError)

    params = {"user": user, "batch": 200}
    items, unread, skipped = [], 0, 0
    cursor = ""
    limit = max(0, min(1000, int(limit)))
    offset = max(0, int(offset))
    # Old read rows preceding a page cursor cannot affect its items or unread count.
    if limit == 0 or unread_only:
        cursor = " AND n.`read`=0"
    elif before:
        params.update(page_creation=before[0], page_name=before[1])
        cursor = " AND (n.`read`=0 OR n.creation < %(page_creation)s OR (n.creation = %(page_creation)s AND n.name < %(page_name)s))"
    scope_filter = cursor
    access, native_checks = {}, {}
    while True:
        content = "n.subject, n.email_content" if len(items) < limit else "NULL AS subject, NULL AS email_content"
        rows = frappe.db.sql(
            "SELECT n.name, " + content + """, n.document_type, n.document_name,
                      n.for_user, n.`read`, n.creation
               FROM `tabNotification Log` n WHERE n.for_user=%(user)s """ + cursor
            + " ORDER BY n.creation DESC, n.name DESC LIMIT %(batch)s",
            params, as_dict=True,
        )
        if len(access) > 1000:
            access.clear()  # Request-local bounded reuse, never a persistent ACL cache.
        if len(native_checks) > 1000:
            native_checks.clear()
        access.update(_notification_batch(
            [row for row in rows if (row.document_type, row.document_name) not in access], user, company,
            native_checks=native_checks))
        for row in rows:
            key = (row.document_type, row.document_name)
            if key not in access:
                message_count = len(frappe.local.message_log)
                try:
                    access[key] = notification_target(row, user, company)
                except (frappe.DoesNotExistError, frappe.PermissionError):
                    del frappe.local.message_log[message_count:]
                    access[key] = None
            target = access[key]
            if not target:
                continue
            unread += not row.read
            after_cursor = before is None or (str(row.creation), row.name) < before
            if after_cursor and (until is None or get_datetime(row.creation) <= until) and (not unread_only or not row.read):
                if skipped < offset:
                    skipped += 1
                    continue
                if len(items) < limit:
                    full = target["full"]
                    items.append({
                        "id": row.name, "instance": row.document_name, "read": bool(row.read),
                        "creation": str(row.creation), "title": row.subject if full else "رویداد جدید",
                        "message": strip_html(row.email_content or "")[:240] if full else "",
                        "document_type": target["doctype"], "target": target,
                    })
        if len(rows) < params["batch"]:
            break
        params.update(creation=rows[-1].creation, name=rows[-1].name)
        cursor = scope_filter + " AND (n.creation < %(creation)s OR (n.creation = %(creation)s AND n.name < %(name)s))"
        if len(items) >= limit:
            cursor += " AND n.`read`=0"
    return {"items": items, "unread": unread}


def overview(company):
    from frappe.utils import get_system_timezone

    from asoud_erp.api.v1.personnel import native_photo, photo_record
    from asoud_erp.services.onboarding import own_admin_person
    from asoud_erp.services.system_admin import is_system_admin

    require_company(company)
    if not frappe.db.exists("Company", company):
        frappe.throw("دفتر کاری معتبر نیست.", frappe.PermissionError)
    user = frappe.session.user
    site_zone = ZoneInfo(get_system_timezone())
    company_zone = (frappe.db.get_value("Company", company, "time_zone")
                    if frappe.get_meta("Company").has_field("time_zone") else None)
    errors = []
    try:
        office_zone = ZoneInfo(company_zone) if company_zone else site_zone
    except ZoneInfoNotFoundError:
        office_zone = site_zone
        errors.append("timezone")
    now = datetime.now(office_zone)
    employee, link = _employee(company, user)
    admin = own_admin_person(user)
    legacy_route_safe = bool(employee and frappe.db.count(
        "Employee", {"user_id": user, "status": "Active"}
    ) == 1)
    admin_route_safe = bool(admin and not frappe.db.exists(
        "Employee", {"user_id": user, "status": "Active"}
    ))
    profile = (frappe.db.get_value("ASOUD Party Profile", {"employee": employee.name, "company": company}, "name")
               if employee else admin.name if admin else None)
    alerts = _optional("notifications", lambda: notifications(company, user), errors)
    count = _optional("requests", lambda: _pending_requests(company, user), errors)
    photo = _optional("photo", lambda: (
        photo_record(profile, employee.name if employee else None) if profile else native_photo(employee.name)
    ), errors) if profile or employee else None
    return {
        "company": company, "name": employee.employee_name if employee else admin.display_name if admin else
        frappe.db.get_value("User", user, "full_name") or "",
        "employee": employee.name if employee else "", "employment_link": link,
        "daily_links": {"profile": (bool(profile) and legacy_route_safe) or admin_route_safe,
                        "attendance": legacy_route_safe,
                        "report": legacy_route_safe or (admin_route_safe and is_system_admin(user)
                            and frappe.defaults.get_user_default("company", user=user) == company)},
        "profile_id": profile, "photo_record": photo, "admin_identity": bool(admin),
        "designation": employee.designation if employee else "مدیر کل سیستم" if admin else "",
        "date": now.date().isoformat(), "timezone": office_zone.key, "updated_at": now.isoformat(),
        "attendance_today": _optional("attendance", lambda: _attendance(company, employee, now, site_zone), errors),
        "work_report_today": _optional("report", lambda: _report(company, user, employee, now.date()), errors),
        "pending_requests": count, "notifications": alerts, "section_errors": errors,
    }


def mark_notifications_read(company, cutoff=None, cursor=None):
    from frappe.utils import get_datetime, now_datetime

    from asoud_erp.services.communication_access import office

    user = frappe.session.user
    company = company or office(user)
    require_company(company)
    now = now_datetime()
    try:
        boundary = get_datetime(cutoff) if cutoff else now
        if boundary > now:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        frappe.throw("زمان مرجع اعلان معتبر نیست.")
    frappe.db.sql("SELECT name FROM `tabUser` WHERE name=%s FOR UPDATE", user)
    before = None
    if cursor:
        if not isinstance(cursor, str) or not frappe.db.exists("Notification Log", cursor):
            frappe.throw("نشانگر اعلان معتبر نیست.", frappe.PermissionError)
        anchor = frappe.get_doc("Notification Log", cursor)
        if not notification_target(anchor, user, company):
            frappe.throw("اعلان در دسترس نیست.", frappe.PermissionError)
        before = (str(anchor.creation), anchor.name)
    rows = notifications(company, user, limit=200, unread_only=True, before=before, until=boundary)["items"]
    names = [row["id"] for row in rows]
    if names:
        from asoud_erp.services.announcement_access import mark_read
        for name in sorted({row["target"]["name"] for row in rows if row["document_type"] == "Note"}):
            mark_read(name, notifications=False)
        frappe.db.sql("UPDATE `tabNotification Log` SET `read`=1 WHERE for_user=%s AND name IN %s",
                      (user, tuple(names)))
    return {"marked": len(names), "cutoff": str(boundary),
            "next_cursor": names[-1] if len(names) == 200 else None}
