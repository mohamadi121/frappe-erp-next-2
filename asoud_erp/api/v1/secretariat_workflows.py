import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_workflows as service


@frappe.whitelist(methods=['GET', 'POST'])
def list_links(company: str, secretariat_id: str, search: str = '', direction: str = 'all', start: int = 0):
    return success(service.listing(company, secretariat_id, search, direction, start))


@frappe.whitelist(methods=['GET', 'POST'])
def list_workflows(company: str, secretariat_id: str, search: str = '', start: int = 0):
    return success(service.choices(company, secretariat_id, search, start))


@frappe.whitelist(methods=['GET', 'POST'])
def get_context(company: str, secretariat_id: str, definition: str):
    return success(service.context(company, secretariat_id, definition))


@frappe.whitelist(methods=['POST'])
def save_link(company: str, secretariat_id: str, definition: str, stage: str, revision: str,
              direction: str, policy: str, request_key: str, register_id: str | None = None,
              recovery_policy: str | dict | None = None, **extra):
    if extra.keys() - {'cmd'}:
        frappe.throw('یکی از فیلدهای درخواست مجاز نیست.')
    return success(service.save(company, secretariat_id, definition, stage, revision, direction, policy, register_id,
                                request_key, frappe.parse_json(recovery_policy)))


@frappe.whitelist(methods=['GET', 'POST'])
def list_recovery_people(company: str, secretariat_id: str, definition: str, stage: str,
                         search: str = '', start: int = 0):
    return success(service.recovery_people(company, secretariat_id, definition, stage, search, start))
