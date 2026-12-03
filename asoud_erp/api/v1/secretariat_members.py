import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_members as service


def _only(extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست عضویت مجاز نیست.")


@frappe.whitelist(methods=["GET", "POST"])
def list_members(company: str, secretariat_id: str, status: str = "all", search: str = "", start: int = 0):
    return success(service.listing(company, secretariat_id, status, search, start))


@frappe.whitelist(methods=["GET", "POST"])
def list_candidates(company: str, secretariat_id: str, search: str = "", start: int = 0):
    return success(service.candidates(company, secretariat_id, search, start))


@frappe.whitelist(methods=["POST"])
def add_members(company: str, secretariat_id: str, employees: list[str] | str, **extra):
    _only(extra)
    if isinstance(employees, str):
        try:
            employees = json.loads(employees)
        except ValueError:
            frappe.throw("فهرست پرسنل معتبر نیست.")
    return success(service.add(company, secretariat_id, employees))


@frappe.whitelist(methods=["POST"])
def end_membership(company: str, secretariat_id: str, member_id: str, modified: str, **extra):
    _only(extra)
    return success(service.change(company, secretariat_id, member_id, modified, "Ended"))


@frappe.whitelist(methods=["POST"])
def reactivate_membership(company: str, secretariat_id: str, member_id: str, modified: str, **extra):
    _only(extra)
    return success(service.change(company, secretariat_id, member_id, modified, "Active"))


@frappe.whitelist(methods=["GET", "POST"])
def get_member(company: str, secretariat_id: str, member_id: str):
    return success(service.details(company, secretariat_id, member_id))


@frappe.whitelist(methods=["GET", "POST"])
def get_history(company: str, secretariat_id: str, member_id: str, start: int = 0):
    return success(service.history(company, secretariat_id, member_id, start))
