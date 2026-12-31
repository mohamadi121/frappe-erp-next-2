"""Protect historical user-designed roots; never touch execution snapshots."""
import json

import frappe

from asoud_erp.services.workflow_contract import is_system_workflow

DT = "ASOUD Workflow Definition"


def execute():
    # A legacy inactive definition may have been published without an execution.
    # Definition tracks changes; both directions of an Active status change are evidence.
    after = ""
    marked = 0
    while True:
        rows = frappe.get_all(DT, filters={"name": [">", after]},
            fields=["name", "workflow_code", "status", "version_root", "published_version",
                    "is_system_template", "template_key"], order_by="name asc", limit_page_length=200)
        if not rows:
            break
        after = rows[-1].name
        pending = {row.name: row for row in rows if not row.version_root and not row.published_version
                   and not is_system_workflow(row) and not row.name.startswith("ASOUD-DIRECTIVE-")}
        if not pending:
            continue
        names = tuple(pending)
        proven = {name for name, row in pending.items() if row.status == "Active"}
        proven.update(frappe.db.sql_list(
            "select distinct workflow_definition from `tabASOUD Workflow Instance` "
            "where workflow_definition in %s", (names,)))
        for version in frappe.get_all("Version", filters={"ref_doctype": DT, "docname": ["in", names]},
                fields=["docname", "data"], limit_page_length=0):
            try:
                changes = json.loads(version.data or "{}").get("changed", [])
                if any(isinstance(change, list) and len(change) == 3 and change[0] == "status"
                       and "Active" in change[1:] for change in changes):
                    proven.add(version.docname)
            except (TypeError, ValueError, AttributeError):
                continue
        for name in sorted(proven):
            # Migration is idempotent and keeps authored design/modified history.
            frappe.db.set_value(DT, name, "published_version", 1, update_modified=False)
            marked += 1
    duplicates = frappe.db.sql("""
        select coalesce(nullif(version_root,''),name) as family, published_version, count(*) as n
        from `tabASOUD Workflow Definition` where published_version>0
        group by family,published_version having count(*)>1
    """, as_dict=True)
    # Do not silently renumber historical publications already referenced by users.
    if duplicates:
        frappe.log_error(title="Workflow publication numbers require review",
                         message=json.dumps(duplicates, default=str, ensure_ascii=False))
    print(f"Workflow publication backfill: {marked} protected roots; {len(duplicates)} duplicate historical numbers for review.")
