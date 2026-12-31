import json

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import correspondence


def _start(value):
    try:
        result = int(value)
        if str(result) != str(value) or result < 0:
            raise ValueError
        return result
    except (ValueError, TypeError):
        frappe.throw('شماره صفحه معتبر نیست.')


@frappe.whitelist(methods=['GET', 'POST'])
def list_correspondence(company, box='inbox', search='', start=0):
    return success(correspondence.listing(company, box, search, _start(start)))


@frappe.whitelist(methods=['GET', 'POST'])
def get_correspondence(company, name):
    return success(correspondence.detail(company, name))


@frappe.whitelist(methods=['GET', 'POST'])
def list_recipients(company, search='', start=0):
    return success(correspondence.recipients(company, search, _start(start)))


@frappe.whitelist(methods=['POST'])
def save_correspondence(company, payload, request_key):
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, RecursionError):
            frappe.throw('اطلاعات مکاتبه معتبر نیست.')
    if not isinstance(payload, dict):
        frappe.throw('اطلاعات مکاتبه معتبر نیست.')
    return success(correspondence.save(company, payload, request_key))


@frappe.whitelist(methods=['POST'])
def mark_correspondence_read(company, name):
    return success(correspondence.mark_read(company, name))


@frappe.whitelist(methods=['POST'])
def archive_correspondence(company, name, revision):
    return success(correspondence.archive(company, name, revision))


@frappe.whitelist(methods=['POST'])
def reply_correspondence(company, name, text, request_key):
    from asoud_erp.services.correspondence_history import reply

    return success(reply(company, name, text, request_key))


@frappe.whitelist(methods=['GET', 'POST'])
def get_history(company, name, start=0):
    from asoud_erp.services.correspondence_history import history

    return success(history(company, name, _start(start)))


@frappe.whitelist(methods=['POST'])
def upload_attachment(company, name, filename, content_base64, request_key, revision=None):
    return success(correspondence.attachment_change(company, name, request_key, filename=filename, content_base64=content_base64, revision=revision))


@frappe.whitelist(methods=['POST'])
def remove_attachment(company, name, attachment, request_key, revision=None):
    if not isinstance(attachment, str) or not attachment:
        frappe.throw('شناسه پیوست معتبر نیست.')
    return success(correspondence.attachment_change(company, name, request_key, attachment=attachment, revision=revision))


@frappe.whitelist(methods=['GET', 'POST'])
def download_attachment(company, name, attachment):
    return success(correspondence.download_attachment(company, name, attachment))
