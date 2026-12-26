"""Bank reference list and one person's bank details (personnel file)."""

import frappe

from asoud_erp.api.v1 import personnel as personnel_api
from asoud_erp.api.v1.responses import success
from asoud_erp.services import personnel_bank as service
from asoud_erp.services.bank_reference import banks
from asoud_erp.services.erp_documents import require_roles

READ_ROLES = ("System Manager", "HR Manager", "HR User", "Accounts Manager", "Accounts User", "Employee")
#: Card security data is never accepted; a client that sends it is told so.
FORBIDDEN = ("cvv", "cvv2", "pin", "pin2", "otp", "password", "card_expiry", "dynamic_password")


@frappe.whitelist()
def list_banks(search: str | None = None, include_inactive: int = 1) -> dict:
    require_roles(READ_ROLES)
    term = str(search or "").strip().casefold()
    rows = [row for row in banks().values()
            if (frappe.utils.cint(include_inactive) or row["active"])
            and (not term or term in " ".join([row["label"], row["name_en"], *row["former_names"]]).casefold())]
    return success(rows, meta={"officially_confirmed": False})


@frappe.whitelist()
def get_bank_details(name: str) -> dict:
    return success(service.get_details(personnel_api._person(name)))


@frappe.whitelist(methods=["POST"])
def get_full_bank_details(name: str) -> dict:
    return success(service.reveal(personnel_api._person(name)))


@frappe.whitelist(methods=["POST"])
def save_bank_details(name: str, bank_name: str | None = None, account_holder: str | None = None,
                      iban: str | None = None, account_number: str | None = None, card_number: str | None = None,
                      revision: str | None = None, **extra) -> dict:
    # Frappe v15 adds the selected RPC command to the keyword arguments.
    if extra.get("cmd") == f"{__name__}.save_bank_details":
        extra.pop("cmd")
    if any(str(key).strip().lower() in FORBIDDEN for key in extra):
        frappe.throw("CVV2، رمز کارت، رمز پویا و تاریخ انقضای کارت دریافت و ذخیره نمی‌شوند.")
    if extra:
        frappe.throw("فقط فیلدهای اطلاعات بانکی قابل ذخیره هستند.")
    personnel_api._person(name, write=True)
    person = personnel_api._lock_person(name)
    values = dict(zip(service.FIELDS, (bank_name, account_holder, iban, account_number, card_number)))
    changes = {field: value for field, value in values.items() if value is not None}
    return success(service.save(person, changes, revision))
