"""Effective reporting policy stored on the existing chart assignment history."""

import json
from datetime import date


def employee_id(value):
    return value.removeprefix("employee:") if isinstance(value, str) else ""


def suggested_manager(row, positions, active):
    parent = positions.get(row.get("parent"))
    if not parent:
        return None
    owners = parent.get("occupants", [parent["employee"]] if parent.get("employee") else [])
    people = [employee_id(value) for value in owners if employee_id(value) in active]
    return people[0] if len(people) == 1 else None


def validate_reports(edges, changed):
    for employee in changed:
        node, seen = employee, set()
        while node and node in edges:
            if node in seen:
                raise ValueError("در روابط مدیر مستقیم حلقه وجود دارد یا شخص مدیر خودش است.")
            seen.add(node)
            node = edges[node]


def reporting_save_order(edges, changed):
    """Apply new parents first so a valid final graph is valid at each native save."""
    seen = set()
    order = []

    for employee in sorted(changed):
        path = []
        node = employee
        while node and node in edges and node not in seen:
            seen.add(node)
            path.append(node)
            node = edges[node]
        order.extend(node for node in reversed(path) if node in changed)
    return order


def _entries(rows):
    return {employee_id(item["employee"]): (row, item) for row in rows
            for item in row.get("assignment_history", []) if not item.get("ended_at")}


def _update_running_workflows(frappe, company, people, changes):
    from asoud_erp.api.v1.workflow_runtime import _notify_user, _record_activity
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.request_link_values import workflow_company
    from asoud_erp.services.secretariat_workflow_guard import KEY as secretariat_key
    from asoud_erp.services.workflow_graph_snapshot import STAGE, load, ready
    from asoud_erp.services.workflow_secretariat_members import marked_instance
    from asoud_erp.services.workflow_user_action import (
        change_assignee,
        filter_form_users,
        filter_reference_users,
    )

    affected = {}
    for employee, target in changes.items():
        source = people[employee]
        if source.user_id:
            affected.setdefault(source.user_id, []).append((people.get(source.reports_to), people.get(target)))
    if not affected:
        # Form Employee rules can still name an employee without a User account.
        affected = {None: []}
    fields = ["name", "workflow_definition", "started_by"]
    if ready():
        fields.append("graph_snapshot_json")
    live_stages = {}
    transfers = []
    blocked = "مسئول مجاز یا منشأ ارجاع گردش کار روشن نیست؛ ابتدا وظیفهٔ باز را از مسیر مدیریتی موجود تعیین تکلیف کنید."
    for instance in frappe.get_all("ASOUD Workflow Instance", filters={"status": "Running"}, fields=fields, order_by="name asc"):
        definition = instance.workflow_definition
        definition_company = frappe.db.get_value("ASOUD Workflow Definition", definition, "company")
        snapshot = load(instance)
        if snapshot:
            stages = snapshot["stages"]
        else:
            if definition not in live_stages:
                live_stages[definition] = frappe.get_all(STAGE, filters={"workflow_definition": definition},
                                                          fields=["stage_type", "config_json"])
            stages = live_stages[definition]
        for stage in stages:
            try:
                config = json.loads(stage.get("config_json") or "{}")
            except (TypeError, ValueError):
                continue  # The workflow resolver cannot use an invalid config either.
            if not isinstance(config, dict):
                continue
            canonical = stage.get("stage_type") == "User Task" and config.get("action_contract_version") == 1
            if canonical:
                rule = config.get("assignment_rule") or {}
                depends = (isinstance(rule, dict) and rule.get("basis") == "Manager"
                           and definition_company == company and (rule.get("subject") == "Form Employee"
                                                                  or instance.started_by in affected))
            else:
                depends = (config.get("assignment_type") == "Direct Manager" and instance.started_by in affected
                           and workflow_company(instance.name) in (None, company))
            if not depends:
                continue
            if (not snapshot or not stage.get("name") or workflow_company(instance.name) != company
                    or (canonical and (rule.get("subject") == "Form Employee" or rule.get("delivery") != "Direct"))
                    or secretariat_key in config or marked_instance(instance)):
                raise ValueError(blocked)
            match = affected.get(instance.started_by, [])
            if len(match) != 1 or sum(row.user_id == instance.started_by and row.status == "Active" for row in people.values()) != 1:
                raise ValueError(blocked)
            old, new = match[0]
            previous = old.user_id if old else None
            replacement = new.user_id if new and new.status == "Active" else None
            if (not replacement or replacement in {"Guest", "Administrator", instance.started_by}
                    or not frappe.db.exists("User", {"name": replacement, "enabled": 1, "user_type": "System User"})
                    or not company_access(company, replacement)):
                raise ValueError(blocked)
            locked = frappe.get_doc("ASOUD Workflow Instance", instance.name, for_update=True)
            if locked.status != "Running":
                break
            try:
                eligible = filter_reference_users(locked, config, [replacement])
                if canonical:
                    eligible = filter_form_users(config, company, eligible)
            except frappe.ValidationError:
                raise ValueError(blocked) from None
            if not eligible:
                raise ValueError(blocked)
            tasks = frappe.db.sql("""
                select name from `tabASOUD Workflow Task`
                where workflow_instance=%s and workflow_stage=%s and status='Open'
                order by name for update
            """, (locked.name, stage["name"]), pluck=True)
            if not tasks or previous == replacement:
                continue
            if not previous or len(tasks) != 1:
                raise ValueError(blocked)
            task = frappe.get_doc("ASOUD Workflow Task", tasks[0], for_update=True)
            if (task.assigned_to != previous or task.directive_kind or task.action or task.escalated_on
                    or (task.draft_json or "{}").strip() not in {"{}", ""}
                    or frappe.db.exists("ASOUD Workflow Activity", {"workflow_task": task.name, "action": ["!=", "Assigned"]})):
                raise ValueError(blocked)
            transfers.append((task, previous, replacement, locked))
    for task, previous, replacement, instance in transfers:
        change_assignee(task, replacement)
        _record_activity(task, "Assigned", "مسئول اقدام پس از تغییر مدیر مستقیم به‌روز شد.",
            reference_doctype="User", reference_name=replacement,
            change_json=json.dumps({"before": {"assigned_to": previous}, "after": {"assigned_to": replacement},
                                    "source": "direct_manager"}, ensure_ascii=False))
        _notify_user(replacement, "اقدام به مدیر مستقیم جدید واگذار شد.", instance, task=task)


def apply_reporting(company, rows, previous, today, actor):
    import frappe

    before = _entries(previous)
    preceding_positions = {employee_id(value): row for row in previous
                           for value in row.get("occupants", [row["employee"]] if row.get("employee") else [])}
    positions = {row["code"]: row for row in rows}
    entries = _entries(rows)
    commands = {}
    for row in rows:
        for request in row.pop("reporting_changes", []):
            employee = employee_id(request.get("employee"))
            if employee not in entries or entries[employee][0] is not row or employee in commands:
                raise ValueError("پرسنل انتخاب‌شده انتساب معتبر و یکتا ندارد.")
            target_code = request.get("target_position")
            if target_code and (not isinstance(target_code, str) or target_code not in positions):
                raise ValueError("جایگاه مقصد معتبر نیست.")
            commands[employee] = request
    if not entries and not before:
        return
    people = {row.name: row for row in frappe.db.sql(
        """select name, user_id, reports_to, status, date_of_joining, relieving_date, designation, department
           from tabEmployee where company=%s order by name for update""", (company,), as_dict=True,
    )}
    active = {name for name, row in people.items() if row.status == "Active"}
    edges = {name: row.reports_to or None for name, row in people.items()}
    changes = {}
    for employee, (row, item) in entries.items():
        if employee not in active:
            continue
        old_row, old_item = before.get(employee, ({}, {}))
        old_row = preceding_positions.get(employee, old_row)
        old_policy = old_item.get("reporting_policy")
        policy = item.get("reporting_policy") or old_policy
        request = commands.get(employee)
        if not policy and employee not in preceding_positions:
            # A pre-existing native manager has unknown provenance. Preserve
            # it unless the HR operator explicitly selects automatic mode.
            if edges[employee]:
                policy = {"mode": "legacy", "manager": edges[employee]}
            else:
                policy = {"mode": "automatic", "manager": None}
        if request:
            mode = request.get("mode")
            manager = employee_id(request.get("manager")) or None
            reason = str(request.get("reason") or "").strip()
            try:
                effective = date.fromisoformat(request.get("effective_date") or "")
            except (TypeError, ValueError):
                raise ValueError("تاریخ مؤثر تغییر مدیر معتبر نیست.") from None
            employee_row = people[employee]
            if ((employee_row.date_of_joining and effective < employee_row.date_of_joining)
                    or (employee_row.relieving_date and effective > employee_row.relieving_date)):
                raise ValueError("تاریخ مؤثر باید در دوره همکاری پرسنل باشد.")
            if not isinstance(mode, str) or mode not in {"manual", "automatic", "keep"} or len(reason) > 1000:
                raise ValueError("روش تعیین مدیر یا طول دلیل معتبر نیست.")
            if mode == "manual" and (not reason or manager not in active or manager == employee):
                raise ValueError("برای انتخاب دستی، مدیر فعال همین دفتر و دلیل تغییر را مشخص کنید.")
            if mode == "manual":
                frappe.get_doc("Employee", manager).check_permission("read")
            if mode == "manual" and effective > today:
                validate_reports(edges | {employee: manager}, [employee])
            if effective > today:
                if employee not in preceding_positions:
                    raise ValueError("انتساب جدید با تاریخ آینده از این فرم قابل اعمال نیست.")
                planned = {"mode": mode, "manager": manager, "effective_date": str(effective),
                           "reason": reason, "actor": actor, "status": "planned",
                           "before_manager": edges[employee], "before_position": old_row.get("code"),
                           "position": request.get("target_position") or row["code"]}
                pending = item.setdefault("reporting_history", [])
                if planned not in pending:
                    pending.append(planned)
                request = None
            elif mode != "keep":
                policy = {"mode": mode, "manager": manager if mode == "manual" else None}
            else:
                # Preserve valid manual selection on transfers unless HR explicitly changes it.
                policy = policy or {"mode": "legacy" if edges[employee] else "automatic",
                                    "manager": edges[employee]}
        if not policy:
            continue
        item["reporting_policy"] = policy
        mode = policy["mode"]
        if mode == "legacy":
            if request:
                item.setdefault("reporting_history", []).append({
                    "mode": mode, "manager": edges[employee], "before_manager": edges[employee],
                    "before_position": old_row.get("code"), "position": row["code"],
                    "effective_date": request["effective_date"], "status": "applied",
                    "reason": str(request.get("reason") or "").strip(), "actor": actor,
                })
            continue
        target = (suggested_manager(row, positions, active) if mode == "automatic"
                  else policy["manager"] if policy["manager"] in active else None)
        if request or target != edges[employee] or old_row.get("code") != row["code"]:
            item.setdefault("reporting_history", []).append({
                "mode": mode, "before_manager": edges[employee], "manager": target,
                "before_position": old_row.get("code"), "position": row["code"],
                "effective_date": request["effective_date"] if request else str(today),
                "reason": str(request.get("reason") or "").strip() if request else "هماهنگی با انتساب سازمانی",
                "actor": actor, "status": "applied",
            })
        if target != edges[employee]:
            changes[employee] = target
    for employee, (old_row, old_item) in before.items():
        if (employee not in entries and edges.get(employee)
                and old_item.get("reporting_policy", {}).get("mode") == "automatic"):
            changes[employee] = None
            for item in reversed(positions.get(old_row["code"], {}).get("assignment_history", [])):
                if (employee_id(item["employee"]) == employee and item.get("ended_at")
                        and item.get("started_at") == old_item.get("started_at")):
                    item.setdefault("reporting_history", []).append({
                        "mode": "automatic", "before_manager": edges[employee], "manager": None,
                        "before_position": old_row["code"], "position": None, "status": "applied",
                        "effective_date": str(today), "actor": actor, "reason": "پایان انتساب سازمانی",
                    })
                    break
    final_edges = edges | changes
    validate_reports(final_edges, changes)
    updates = {employee: {"reports_to": manager} for employee, manager in changes.items()}
    for employee, (row, item) in entries.items():
        old_row = preceding_positions.get(employee, {})
        values = {native: row[field] for native, field in
                  (("designation", "designation_id"), ("department", "department_id"))
                  if row.get(field) and (row["code"] != old_row.get("code") or row[field] != old_row.get(field))}
        if values and employee in active:
            old_values = people[employee]
            changed = {key: value for key, value in values.items() if old_values.get(key) != value}
            if changed:
                updates.setdefault(employee, {}).update(changed)
                command = commands.get(employee) or {}
                if command.get("effective_date", "") > str(today):
                    command = {}
                item.setdefault("organization_history", []).append({
                    "before": {key: old_values.get(key) for key in changed}, "after": changed,
                    "before_position": old_row.get("code"), "position": row["code"],
                    "effective_date": command.get("effective_date") or str(today), "actor": actor,
                    "reason": str(command.get("reason") or "").strip() or "هماهنگی با انتساب سازمانی",
                })
    for employee in reporting_save_order(final_edges, updates):
        doc = frappe.get_doc("Employee", employee)
        if doc.company != company:
            frappe.throw("پرسنل به دفتر انتخاب‌شده تعلق ندارد.", frappe.PermissionError)
        doc.update(updates[employee])
        doc.save()
    if changes:
        _update_running_workflows(frappe, company, people, changes)
