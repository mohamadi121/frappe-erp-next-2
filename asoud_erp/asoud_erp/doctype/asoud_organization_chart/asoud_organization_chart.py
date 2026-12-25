import json

import frappe
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime

from asoud_erp.services.organization_assignments import reconcile
from asoud_erp.services.organization_contract import validate_rows
from asoud_erp.services.organization_designations import options as designation_options
from asoud_erp.services.organization_employees import normalize_assignments
from asoud_erp.services.organization_reporting import apply_reporting
from asoud_erp.services.organization_units import validate_position_units
from asoud_erp.services.request_access import require_company


class ASOUDOrganizationChart(Document):
    def validate(self):
        require_company(self.company)
        frappe.get_doc("Company", self.company).check_permission("read")
        previous = self.get_doc_before_save()
        if previous and previous.company != self.company:
            frappe.throw("An organization chart cannot be moved to another company")
        frappe.db.sql("select name from tabCompany where name=%s for update", self.company)
        frappe.db.sql("select name from tabEmployee where company=%s order by name for update", self.company)
        rows = validate_rows(json.loads(self.structure_json or "[]"))
        rows = normalize_assignments(rows, self.company)
        validate_position_units(rows, self.company)
        old_rows = json.loads(previous.structure_json or "[]") if previous else []
        designations = {row["code"]: row.get("designation_id") for row in old_rows}
        changed = {row["designation_id"] for row in rows
                   if row.get("designation_id") and row["designation_id"] != designations.get(row["code"])}
        if changed and changed - {row.name for row in designation_options(self.company)}:
            frappe.throw("عنوان شغلی را از فهرست فارسی همین دفتر انتخاب کنید.")
        for row in rows:
            if "designation_id" not in row and designations.get(row["code"]):
                row["designation_id"] = designations[row["code"]]
            if row.get("designation_id") and not frappe.db.exists("Designation", row["designation_id"]):
                frappe.throw("عنوان شغلی از اطلاعات پایه انتخاب نشده است.")
        try:
            # Only the scoped server reset endpoint establishes this context;
            # client-supplied document flags do not bypass ordinary deletion.
            resetting = previous and not rows and getattr(frappe.flags, 'asoud_reset_chart', None) == self.name
            if not resetting:
                employment = {}
                if any(row.get("assignment_changes") for row in rows):
                    employees = frappe.get_all("Employee", filters={"company": self.company},
                                               fields=["name", "date_of_joining", "relieving_date"])
                    employment = {f"employee:{row.name}": (row.date_of_joining, row.relieving_date) for row in employees}
                rows = reconcile(rows, old_rows, str(now_datetime()), frappe.session.user, employment)
                apply_reporting(self.company, rows, old_rows, getdate(), frappe.session.user)
        except ValueError as error:
            frappe.throw(str(error))
        self.revision = ((previous.revision or 0) if previous else 0) + int(rows != old_rows)
        self.structure_json = json.dumps(rows, ensure_ascii=False)

    def before_save(self):
        self.flags.organization_warnings = []

