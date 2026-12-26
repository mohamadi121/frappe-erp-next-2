"""Accounts and rows for personnel-file.spec.ts that no endpoint creates. Synthetic data only.

``setup <company> <second_company> <suffix>`` prints them as JSON; ``cleanup <user>...`` disables the logins.
"""

import base64
import json
import os
import sys
from io import BytesIO

PASSWORD = "E2e-Pw-Personnel-File-1"


def setup(company: str, other: str, suffix: str) -> dict:
    from frappe.utils.password import update_password
    from pypdf import PdfWriter

    from asoud_erp.services import office_permission_profiles as access

    for office in (company, other):
        if not frappe.db.exists("ASOUD Company Setup", office):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": office, "office_type": "Legal"}).insert()
    if not frappe.db.exists("ASOUD Detail Group", {"party_role": "Employee", "disabled": 0}):
        frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": "87654321",
                        "group_name": "E2E- تفصیلی پرسنل", "party_role": "Employee"}).insert()
    manager = frappe.get_doc({"doctype": "Employee", "first_name": f"E2E- NoGrant {suffix}", "company": company,
                              "gender": "Male", "date_of_birth": "1985-01-01",
                              "date_of_joining": "2018-01-01"}).insert()
    operator = access.create_account(company, manager.name, f"e2e.nogrant.{suffix}@example.com")
    frappe.get_doc("User", operator["user"]).add_roles("HR Manager")
    access.save_account_access(company, manager.name, {
        "ASOUD Party Profile": ["read", "write"],
        "ASOUD Personnel Record": ["read", "write", "create"]}, operator["token"])
    frappe.db.set_value("User", operator["user"], "enabled", 1)
    update_password(operator["user"], PASSWORD)
    # Office-scoped accounting and HR, without an Employee of their own.
    # HR User supplies the native Additional Salary read permission exercised by the dossier.
    office = frappe.get_doc({"doctype": "User", "email": f"e2e.office.{suffix}@example.com",
                             "first_name": "E2E- Office", "send_welcome_email": 0,
                             "roles": [{"role": "Accounts Manager"}, {"role": "HR Manager"},
                                       {"role": "HR User"}]}).insert().name
    update_password(office, PASSWORD)
    frappe.permissions.add_user_permission("Company", company, office, ignore_permissions=True)
    foreign = frappe.get_doc({"doctype": "ASOUD Party Profile", "company": other, "party_type": "Individual",
                              "display_name": f"E2E- دفتر دیگر {suffix}", "roles_text": '["Employee"]'})
    foreign.insert()
    writer, buffer = PdfWriter(), BytesIO()
    writer.add_blank_page(width=100, height=72)
    writer.write(buffer)
    return {"user": operator["user"], "office": office, "password": PASSWORD, "foreign": foreign.name,
            "nativeEmployee": manager.name,
            "pdf": base64.b64encode(buffer.getvalue()).decode()}


if __name__ == "__main__":
    bench = os.environ.get("E2E_BENCH_PATH", os.path.expanduser("~/frappe-dev/bench"))
    for app in ("frappe", "erpnext", "hrms"):
        sys.path.insert(0, os.path.join(bench, "apps", app))
    import frappe

    os.chdir(os.path.join(bench, "sites"))
    frappe.init(site=os.environ.get("E2E_SITE", "asoud.test"))
    frappe.connect()
    frappe.set_user("Administrator")
    try:
        if sys.argv[1] == "setup":
            print("@@PERSONNEL_JSON@@" + json.dumps(setup(*sys.argv[2:5])))
        elif sys.argv[1] == "cleanup" and all(user.startswith(("e2e.nogrant.", "e2e.office."))
                                              for user in sys.argv[2:]):
            for user in sys.argv[2:]:
                frappe.db.set_value("User", user, "enabled", 0)
        else:
            raise ValueError(sys.argv[1])
        frappe.db.commit()
    finally:
        frappe.destroy()
