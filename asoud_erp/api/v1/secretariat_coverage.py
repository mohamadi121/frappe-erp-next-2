import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_coverage as service


@frappe.whitelist(methods=["GET", "POST"])
def get_coverage(company: str | None = None, secretariat_id: str | None = None):
    return success(service.get(company, secretariat_id))


@frappe.whitelist(methods=["POST"])
def update_coverage(company: str, secretariat_id: str, revision: str, coverage: str,
                    departments: list[str] | str, **extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست تغییر پوشش مجاز نیست.")
    if isinstance(departments, str):
        try:
            departments = json.loads(departments)
        except ValueError:
            frappe.throw("فهرست واحدهای سازمانی معتبر نیست.")
    return success(service.update(company, secretariat_id, revision, coverage, departments))


@frappe.whitelist(methods=["GET", "POST"])
def get_coverage_history(company: str | None = None, secretariat_id: str | None = None):
    return success(service.history(company, secretariat_id))
