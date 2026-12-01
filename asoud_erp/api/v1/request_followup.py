"""Receipt confirmation of issued equipment (N6) and HR review outcomes (B-05).

Contract: docs/api/form-execution.md.
"""

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import request_followup_runtime as runtime
from asoud_erp.services.erp_documents import require_roles


@frappe.whitelist(methods=["POST"])
def confirm_receipt(task: str) -> dict:
    """The requester confirms receiving the equipment; the Asset Movement is submitted."""
    return success(runtime.confirm(task))


@frappe.whitelist(methods=["POST"])
def reject_receipt(task: str, reason: str | None = None) -> dict:
    """The requester reports not receiving the equipment, with a reason; the movement stays a draft."""
    return success(runtime.reject(task, reason))


@frappe.whitelist(methods=["POST"])
def record_hr_review(task: str, outcome: str, reason: str | None = None) -> dict:
    """An HR officer records the outcome of a Needs Review request (B-05).

    ``outcome`` is ``"completed"`` or ``"rejected"``; ``reason`` is the result text (required).
    The task closes and the request stays ``Needs Review`` (the approval is not an operational
    result). Roles: HR Manager of the request's company.
    """
    require_roles(("HR Manager",))
    return success(runtime.record_hr_review(task, outcome, reason))
