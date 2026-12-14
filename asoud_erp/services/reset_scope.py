"""One authorisation rule for deletes that a verified reset may perform.

The office reset (``services.setup_reset``) and the demo seed
(``demo.seed.run(reset=True)``) delete records whose ordinary delete is
refused. This module is the single rule that decides, per document, whether
the active reset scope covers it; every other delete stays refused.
"""

import frappe


def delete_allowed(doctype, name, company):
    """True when the active reset scope authorises deleting ``name`` of ``doctype``."""
    scope = getattr(frappe.flags, "asoud_setup_reset_scope", None)
    if isinstance(scope, dict):
        targets = scope.get("targets") or {}
        return (name in targets.get(doctype, ())
                and company in (scope.get("companies") or ()))
    from asoud_erp.demo import markers as m

    return bool(getattr(frappe.flags, "asoud_demo_reset", False)) and company == m.COMPANY