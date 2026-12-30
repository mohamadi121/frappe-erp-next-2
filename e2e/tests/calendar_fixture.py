"""Temporary explicit grants for the existing calendar HTTP regression case."""
import importlib
import json
import os
import sys

bench = os.environ.get("E2E_BENCH_PATH", os.path.expanduser("~/frappe-dev/bench"))
for app in ("frappe", "erpnext", "hrms"):
    sys.path.insert(0, os.path.join(bench, "apps", app))
frappe = importlib.import_module("frappe")
assignment_json = importlib.import_module("asoud_erp.services.action_permissions").assignment_json
account_role = importlib.import_module("asoud_erp.services.office_permission_profiles").account_role

os.chdir(os.path.join(bench, "sites"))
frappe.init(site=os.environ.get("E2E_SITE", "asoud.test"))
frappe.connect()
frappe.set_user("Administrator")

def insert(doctype, **values):
    doc = frappe.get_doc(dict(doctype=doctype, **values))
    doc.set_user_and_timestamp()
    doc.set_docstatus()
    if not doc.name:
        doc.name = frappe.generate_hash()
    doc.db_insert()
    return doc.name

try:
    if sys.argv[1] == "setup":
        company = sys.argv[2]
        state = []
        for user in ("asoud.employee@example.com", "asoud.approver@example.com"):
            employee = frappe.db.get_value("Employee", {"user_id": user, "company": company, "status": "Active"}, "name")
            if not employee:
                raise ValueError("Calendar fixture requires its existing active Employee")
            role = account_role(user, company)
            row = dict(user=user, created=[])
            if not frappe.db.exists("Role", role):
                row["created"].append(["Role", insert("Role", name=role, role_name=role, disabled=0)])
            if not frappe.db.exists("Has Role", {"parent": user, "role": role}):
                row["created"].append(["Has Role", insert("Has Role", parent=user, parenttype="User", parentfield="roles", role=role)])
            if not frappe.db.exists("Custom DocPerm", {"parent": "Event", "role": role}):
                row["created"].append(["Custom DocPerm", insert("Custom DocPerm", parent="Event", parenttype="DocType", parentfield="permissions", role=role, permlevel=0, read=1, write=1, create=1)])
            old = frappe.db.get_value("ASOUD Access Assignment", {"user": user, "company": company}, ["name", "employee", "native_role", "action_permissions_json"], as_dict=True)
            row["old"] = dict(old) if old else None
            actions = ["calendar.personal.read", "calendar.meeting.read", "calendar.meeting.create", "calendar.meeting.cancel"]
            values = dict(employee=employee, native_role=role, action_permissions_json=assignment_json(actions))
            if old:
                frappe.db.set_value("ASOUD Access Assignment", old.name, values)
            else:
                row["created"].append(["ASOUD Access Assignment", insert("ASOUD Access Assignment", user=user, company=company, **values)])
            frappe.clear_cache(user=user)
            state.append(row)
        frappe.clear_cache(doctype="Event")
        frappe.db.commit()
        print("@@CALENDAR@@" + json.dumps(state))
    elif sys.argv[1] == "cleanup":
        for row in json.loads(sys.argv[2]):
            if row["user"] not in ("asoud.employee@example.com", "asoud.approver@example.com"):
                raise ValueError("Unexpected fixture user")
            if row["old"]:
                old = dict(row["old"])
                name = old.pop("name")
                frappe.db.set_value("ASOUD Access Assignment", name, old)
            for doctype, name in reversed(row["created"]):
                if doctype not in ("Role", "Has Role", "Custom DocPerm", "ASOUD Access Assignment"):
                    raise ValueError("Unexpected fixture document")
                frappe.db.delete(doctype, {"name": name})
            frappe.clear_cache(user=row["user"])
        frappe.clear_cache(doctype="Event")
        frappe.db.commit()
finally:
    frappe.destroy()
