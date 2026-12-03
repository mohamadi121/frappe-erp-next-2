import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_create, secretariats


@frappe.whitelist(methods=["GET", "POST"])
def list_secretariats(company: str | None = None, status: str = "all", search: str = "", start: int = 0):
    return success(secretariats.list_secretariats(company, status, search, start))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat(company: str | None = None, secretariat_id: str | None = None):
    return success(secretariats.get_secretariat(company, secretariat_id))


@frappe.whitelist(methods=["GET", "POST"])
def get_create_options(company: str):
    return success(secretariat_create.create_options(company))


@frappe.whitelist(methods=["GET", "POST"])
def list_create_people(company: str, search: str = "", start: int = 0):
    return success(secretariat_create.list_people(company, search, start))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat_edit(company: str, secretariat_id: str):
    return success(secretariats.get_secretariat_edit(company, secretariat_id))


@frappe.whitelist(methods=["GET", "POST"])
def list_edit_people(company: str, secretariat_id: str, search: str = "", start: int = 0):
    return success(secretariats.list_edit_people(company, secretariat_id, search, start))


def _active_value(active):
    state = str(active).lower()
    if state not in {"true", "false", "0", "1"}:
        frappe.throw("وضعیت دبیرخانه معتبر نیست.")
    return state in {"true", "1"}


@frappe.whitelist(methods=["POST"])
def update_secretariat(company: str, secretariat_id: str, modified: str, title: str,
                       active: bool | str | int, primary_contact: str | None = None, **extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای ویرایش دبیرخانه مجاز نیست.")
    return success(secretariats.update_secretariat(
        company, secretariat_id, modified, title, primary_contact, _active_value(active)))


@frappe.whitelist(methods=["POST"])
def create_secretariat(company: str, title: str, coverage: str, departments: list[str] | str,
                       active: bool | str | int, request_key: str, primary_contact: str | None = None, **extra):
    # Frappe v15 supplies cmd as dispatch metadata, not a document field.
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست ایجاد دبیرخانه مجاز نیست.")
    if isinstance(departments, str):
        try:
            departments = json.loads(departments)
        except ValueError:
            frappe.throw("فهرست واحدهای سازمانی معتبر نیست.")
    if not isinstance(departments, list) or any(not isinstance(unit, str) for unit in departments):
        frappe.throw("فهرست واحدهای سازمانی معتبر نیست.")
    return success(secretariat_create.create(company, title, coverage, departments, primary_contact,
                                             _active_value(active), request_key))
