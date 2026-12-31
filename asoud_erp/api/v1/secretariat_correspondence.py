import json

import frappe

from asoud_erp.api.v1.correspondence import _start
from asoud_erp.api.v1.responses import success
from asoud_erp.services import secretariat_letter_reads as reads
from asoud_erp.services import secretariat_letter_workflow as workflow
from asoud_erp.services import secretariat_letters as letters


def _object(value):
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError, RecursionError):
        frappe.throw('اطلاعات نامه معتبر نیست.')
    if not isinstance(value, dict):
        frappe.throw('اطلاعات نامه معتبر نیست.')
    return value


@frappe.whitelist(methods=['GET', 'POST'])
def list_letters(company, filters=None, start=0):
    return success(reads.listing(company, _object(filters or {}), _start(start)))


@frappe.whitelist(methods=['GET', 'POST'])
def get_letter(company, name):
    return success(letters.detail(company, name))


@frappe.whitelist(methods=['GET', 'POST'])
def get_options(company, kind, direction='Incoming', secretariat=None, search='', start=0, party_type='Contact', name=None):
    return success(reads.options(company, kind, direction, secretariat, search, _start(start), party_type, name))


@frappe.whitelist(methods=['POST'])
def save_letter(company, payload, request_key):
    return success(letters.save(company, _object(payload), request_key))


@frappe.whitelist(methods=['POST'])
def submit_letter(company, name, revision, workflow_name, request_key, reason=''):
    return success(workflow.submit(company, name, revision, workflow_name, request_key, reason))


@frappe.whitelist(methods=['POST'])
def register_letter(company, name, revision, request_key):
    return success(letters.register(company, name, revision, request_key))


@frappe.whitelist(methods=['POST'])
def record_delivery(company, name, revision, kind, method, occurred_at, request_key, note='', proof_file=None):
    return success(letters.delivery(company, name, revision, kind, method, occurred_at, note, proof_file, request_key))


@frappe.whitelist(methods=['POST'])
def void_letter(company, name, revision, reason, request_key):
    return success(letters.change_state(company, name, revision, 'registration.void', request_key, reason))


@frappe.whitelist(methods=['POST'])
def archive_letter(company, name, revision, request_key):
    return success(letters.change_state(company, name, revision, 'correspondence.archive', request_key))


@frappe.whitelist(methods=['GET', 'POST'])
def get_history(company, name, start=0):
    from asoud_erp.services.correspondence_history import history

    return success(history(company, name, _start(start)))


@frappe.whitelist(methods=['GET', 'POST'])
def get_metrics(company, secretariat=None):
    return success(reads.metrics(company, secretariat))


@frappe.whitelist(methods=['GET', 'POST'])
def get_report(company, filters=None, start=0):
    return success(reads.listing(company, _object(filters or {}), _start(start), report=True))


@frappe.whitelist(methods=['POST'])
def upload_attachment(company, name, filename, content_base64, request_key, purpose='attachment', revision=None):
    from asoud_erp.services.secretariat_letter_files import upload

    return success(upload(company, name, filename, content_base64, request_key, purpose, revision))


@frappe.whitelist(methods=['GET', 'POST'])
def download_attachment(company, name, attachment):
    from asoud_erp.services.secretariat_letter_files import download

    return success(download(company, name, attachment))


@frappe.whitelist(methods=['GET', 'POST'])
def get_print_html(company, name):
    from asoud_erp.services.secretariat_letter_access import require
    from asoud_erp.services.secretariat_letter_output import print_html

    require(company, 'correspondence.print')
    return success(dict(company=company, html=print_html(letters.detail(company, name))))


@frappe.whitelist(methods=['GET', 'POST'])
def get_export_page(company, filters=None, start=0):
    from asoud_erp.services.secretariat_letter_access import require
    from asoud_erp.services.secretariat_letter_output import export_csv

    require(company, 'correspondence.export')
    page = reads.listing(company, _object(filters or {}), _start(start), report=True)
    return success(dict(company=company, csv=export_csv(page['items']),
        next_start=page['next_start'], total=page['total']))


@frappe.whitelist(methods=['POST'])
def discard_letter(company, name, revision, request_key):
    return success(letters.discard(company, name, revision, request_key))


@frappe.whitelist(methods=['POST'])
def remove_attachment(company, name, attachment, revision, request_key):
    from asoud_erp.services.secretariat_letter_files import remove

    return success(remove(company, name, attachment, revision, request_key))

 
@frappe.whitelist(methods=['POST'])
def stop_blocked_workflow(company, name, revision, reason, request_key):
    return success(workflow.stop_blocked(company, name, revision, reason, request_key))
