"""Gender rows are normally made by the setup wizard, which some sites never ran."""

import frappe


def ensure_genders():
    if frappe.db.count("Gender"):
        return
    for gender in ("Male", "Female", "Other"):
        frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
