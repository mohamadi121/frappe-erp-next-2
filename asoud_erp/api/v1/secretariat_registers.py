import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_numbering as numbering
from asoud_erp.services import secretariat_register_create as creation
from asoud_erp.services import secretariat_register_edit as editing
from asoud_erp.services import secretariat_registers as service


@frappe.whitelist(methods=["GET", "POST"])
def list_secretariat_registers(company: str | None = None, secretariat_id: str | None = None,
                               search: str = "", status: str = "all", register_type: str = "all", start: int = 0):
    return success(service.listing(company, secretariat_id, search, status, register_type, start))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat_register(company: str | None = None, secretariat_id: str | None = None,
                             register_id: str | None = None):
    return success(service.details(company, secretariat_id, register_id))


@frappe.whitelist(methods=["GET", "POST"])
def get_register_create_context(company: str, secretariat_id: str):
    return success(creation.context(company, secretariat_id))


@frappe.whitelist(methods=["GET", "POST"])
def suggest_secretariat_register_code(company: str, secretariat_id: str, register_type: str):
    return success(creation.suggestion(company, secretariat_id, register_type))


@frappe.whitelist(methods=["POST"])
def create_secretariat_register(company: str, secretariat_id: str, register_name: str, register_code: str,
                                register_type: str, request_key: str, active: bool | str | int = True, **extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست ایجاد دفتر ثبت مجاز نیست.")
    state = str(active).lower()
    if state not in {"true", "false", "0", "1"}:
        frappe.throw("وضعیت دفتر ثبت معتبر نیست.")
    return success(creation.create(company, secretariat_id, register_name, register_code, register_type,
                                   state in {"true", "1"}, request_key))


@frappe.whitelist(methods=["POST"])
def update_secretariat_register(company: str, secretariat_id: str, register_id: str, revision: str,
                                register_name: str, register_code: str, register_type: str,
                                active: bool | str | int, **extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست ویرایش دفتر ثبت مجاز نیست.")
    state = str(active).lower()
    if state not in {"true", "false", "0", "1"}:
        frappe.throw("وضعیت دفتر ثبت معتبر نیست.")
    return success(editing.update(company, secretariat_id, register_id, revision, register_name, register_code,
                                  register_type, state in {"true", "1"}))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat_register_history(company: str, secretariat_id: str, register_id: str, start: int = 0):
    return success(editing.history(company, secretariat_id, register_id, start))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat_numbering_settings(company: str, secretariat_id: str, register_id: str):
    return success(numbering.context(company, secretariat_id, register_id))


@frappe.whitelist(methods=["POST"])
def preview_secretariat_numbering(company: str, secretariat_id: str, register_id: str, year: int,
                                  shared_abbreviation: str, register_abbreviation: str, separator: str,
                                  digit_width: str | int, start_number: str | int):
    return success(numbering.preview(company, secretariat_id, register_id, year, shared_abbreviation,
                                     register_abbreviation, separator, digit_width, start_number))


@frappe.whitelist(methods=["POST"])
def save_secretariat_numbering_settings(company: str, secretariat_id: str, register_id: str, year: int,
                                        revision: str, shared_abbreviation: str, register_abbreviation: str,
                                        separator: str, digit_width: str | int, start_number: str | int, **extra):
    if extra.keys() - {"cmd"}:
        frappe.throw("یکی از فیلدهای درخواست تنظیمات شماره‌گذاری مجاز نیست.")
    return success(numbering.save(company, secretariat_id, register_id, year, revision, shared_abbreviation,
                                  register_abbreviation, separator, digit_width, start_number))


@frappe.whitelist(methods=["GET", "POST"])
def get_secretariat_numbering_history(company: str, secretariat_id: str, register_id: str, start: int = 0):
    return success(numbering.history(company, secretariat_id, register_id, start))
