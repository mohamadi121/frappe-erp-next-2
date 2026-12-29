import json

import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import getdate, nowdate

from asoud_erp.services.request_templates.base import number_pattern, number_prefix


class ASOUDWorkflowRequest(Document):
    def before_save(self):
        previous = self.get_doc_before_save()
        if not previous or not previous.attachments_json:
            return
        from asoud_erp.api.v1.workflow_request import _fields_by_name, confidential_fields
        from asoud_erp.services.attachment_retention import capture

        capture(previous, confidential_fields(previous.name, _fields_by_name(previous.workflow_definition)),
                json.loads(previous.values_json or '{}'), json.loads(previous.attachments_json or '[]'))

    def autoname(self) -> None:
        """`PR-<jalali year>-<4 digits>` for system templates, `REQ-#####` for custom types.

        The sequence lives in the standard `tabSeries` table. `REQ-` is the key the old
        `format:REQ-{#####}` naming used, so custom request numbers continue without a gap.
        """
        key = self.template_key or (
            frappe.db.get_value("ASOUD Workflow Definition", self.workflow_definition, "template_key")
            if self.workflow_definition else None)
        self.name = make_autoname(number_pattern(number_prefix(key), getdate(nowdate())))
