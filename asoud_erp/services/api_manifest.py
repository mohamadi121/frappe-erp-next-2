"""Machine-readable manifest of the ``asoud_erp.api.v1`` contract.

Pure (no ``frappe`` import, no importing the API modules): the manifest is derived
from the source AST of ``api/v1`` plus the classification registry. That keeps the
three producers — the ``api_contract.manifest`` endpoint, ``scripts/gen_api_manifest.py``
and the stale-manifest guard test — on one code path, and lets the guard test run in
the lightweight CI without a bench.

Type hints are captured as their source text (``str``, ``int``, ``str | None``), not
resolved to runtime types, so no module is imported and the output is stable.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from asoud_erp.api.v1 import registry

#: The pilot tool set (plan A-WP2 §2.4): low-risk reads plus the one self-service write.
PILOT_METHODS: frozenset[str] = frozenset(
    {
        "asoud_erp.api.v1.auth.current_user",
        "asoud_erp.api.v1.session.login_state",
        "asoud_erp.api.v1.dashboard.get_home_summary",
        "asoud_erp.api.v1.selling.selling_options",
        "asoud_erp.api.v1.selling.list_sales_invoices",
        "asoud_erp.api.v1.selling.get_sales_invoice",
        "asoud_erp.api.v1.stock.list_items",
        "asoud_erp.api.v1.stock.stock_balance",
        "asoud_erp.api.v1.leave_request.get_leave_balance",
        "asoud_erp.api.v1.leave_request.preview_leave_request",
        "asoud_erp.api.v1.workflow_runtime.list_my_workflow_tasks",
        "asoud_erp.api.v1.workflow_runtime.get_workflow_task",
        "asoud_erp.api.v1.workflow_request.list_my_requests",
        "asoud_erp.api.v1.workflow_request.get_request",
        "asoud_erp.api.v1.forms.get_form",
        "asoud_erp.api.v1.support.create_issue",
    }
)

#: Protocol methods that are not tools: the offline-outbox entry point.
_PROTOCOL_METHODS: frozenset[str] = frozenset({"asoud_erp.api.v1.sync.execute_mutation"})

_GENERATED_BY = "scripts/gen_api_manifest.py"

# These paths describe the contents of the existing success envelope's data
# property. The same reference keys are returned by the directory and file.
PERSONNEL_REFERENCE = {
    "person_id": "string | null",
    "shared_person_code": "string | null",
    "employee_id": "string | null",
    "personnel_number": "string | null",
    "effective_personnel_number": "string | null",
    "identity_link_conflict": "boolean",
    "company_id": "string",
    "branch_id": "string | null",
    "profile_id": "string | null",
    "user_id": "string | null",
    "revision": "string",
    "record_state": "employee | legacy_incomplete",
}

_RESPONSE_FIELDS = {
    'asoud_erp.api.v1.auth.current_user': {
        'data': {'is_system_admin': 'boolean; explicit site designation or technical Administrator',
                 'permissions': 'string[]; includes access.scope_checked and authorized site.admin/access.manage/office.create'},
    },
    'asoud_erp.api.v1.hr.get_navigation_access': {
        'data': {'company': 'string', 'allowed': 'boolean; same office-scoped entry policy as hr.get_dashboard'},
    },
    'asoud_erp.api.v1.forms.get_form': {
        'data': {'explicit_access': 'boolean in published schema response',
                 'can_submit': 'boolean in published schema response; additional runtime checks still apply'},
    },
    "asoud_erp.api.v1.employment_contracts.get_contract_template": {
        "data": {"template_id": "string", "version": "integer", "can_edit_template": "boolean",
                 "is_published": "boolean in issuance mode", "published_revision": "string, when available"},
    },
    "asoud_erp.api.v1.employment_contracts.save_contract_draft": {
        "data": {"contract_id": "string on successful save", "template_version": "integer on successful save",
                 "requires_overlap_confirmation": "boolean when no write was performed",
                 "overlap_token": "string when confirmation is required", "overlapping_contracts": "array"},
    },
    "asoud_erp.api.v1.personnel_file.save_contract": {
        "data": "Contract array on successful save, or overlap confirmation object when no write was performed",
    },
    "asoud_erp.api.v1.organization.save_designation": {"data": {"name": "string", "designation_name": "string"}},
    "asoud_erp.api.v1.personnel_file.get_personnel_catalog": {
        "data": {"next_start": "integer | null", "can_create": "boolean", "state": "string", "presets": "array"},
        "rows[]": {"id": "string", "label": "string", "native_level": "string | null", "rank": "integer | null"},
    },
    "asoud_erp.api.v1.personnel_file.save_personnel_catalog": {
        "data": {"id": "string", "label": "string", "native_level": "string | null", "rank": "integer | null"},
    },
    "asoud_erp.api.v1.personnel_file.create_manual_checkins": {"data": {"saved": "boolean", "replayed": "boolean"}},
    "asoud_erp.api.v1.payroll.payroll_options": {
        "data": {"salary_structure_state": "ready | not_configured | not_permitted",
                 "can_manage_structures": "boolean", "assignment_draft": "object (when resumable)",
                 "can_create_salary_preset": "boolean", "salary_presets": "array"},
        "salary_structures[]": {"name": "string", "payroll_frequency": "string", "currency": "string"},
    },
    "asoud_erp.api.v1.payroll.create_salary_setup_draft": {
        "data": {"name": "string", "company": "string", "docstatus": "0", "is_active": "No"},
    },
    "asoud_erp.api.v1.employment_contracts.list_contracts": {
        "data[]": {"employee": "string", "external_record": "boolean", "signed_on": "string",
                   "signature_method": "physical | null"},
    },
    "asoud_erp.api.v1.party.get_form_options": {
        "data": {"personnel_registration": "boolean", "personnel_registration_version": "integer"},
    },
    "asoud_erp.api.v1.personnel_bank.get_bank_details": {
        "data": {"verification_state": "not_recorded | incomplete | needs_review | valid_format",
                 "revision": "string (when permitted)", "masked": "boolean"},
        "payment_account": {"salary_mode": "string | null", "state": "string"},
        "validation_issues[]": {"field": "string", "code": "string", "message": "string"},
    },
    "asoud_erp.api.v1.payroll.get_employee_compensation_records": {
        "data": {"company_id": "string", "employee_id": "string", "currency": "string | null",
                 "can_edit": "boolean", "next_start": "integer | null"},
        "structure_components[]": {"salary_component": "string", "amount": "decimal string | null",
                                   "variable": "boolean", "currency": "string"},
        "records[]": {"name": "string", "amount": "decimal string", "docstatus": "integer",
                      "revision": "string", "reference": "object | null", "history": "array"},
        "records[].history[]": {"by": "string", "at": "datetime string"},
        "records[].change_history[]": {"by": "string", "at": "datetime string", "reason": "string", "changes": "array"},
    },
    "asoud_erp.api.v1.payroll.save_employee_compensation_record": {
        "data": {"company_id": "string", "employee_id": "string", "name": "string",
                 "amount": "decimal string", "docstatus": "0", "revision": "string"},
    },
    "asoud_erp.api.v1.hr_onboarding.search_verified_personnel": {
        "data[]": {
            "profile_id": "string", "display_name": "string", "employee_id": "string | null",
            "first_name": "string | null", "last_name": "string | null", "gender": "string | null",
            "birth_date": "string | null",
        },
    },
    "asoud_erp.api.v1.hr_onboarding.register_personnel": {
        "data": {"personnel_number": "string | null", "effective_personnel_number": "string | null",
                 "employment_type": "string | null"},
    },
    "asoud_erp.api.v1.personnel.list_personnel": {
        "rows[]": {"id": "string", "employee_code": "string", **PERSONNEL_REFERENCE},
        "data": {"next_cursor": "string | null"},
    },
    "asoud_erp.api.v1.personnel.get_personnel": {
        "data": {**PERSONNEL_REFERENCE, "editable_fields": "string[] (native routes)"},
        "profile": PERSONNEL_REFERENCE,
    },
    "asoud_erp.api.v1.personnel.update_personnel": {
        "data": {**PERSONNEL_REFERENCE, "editable_fields": "string[] (native routes)"},
        "profile": PERSONNEL_REFERENCE,
    },
    "asoud_erp.api.v1.personnel_file.get_personnel_file": {
        "data": PERSONNEL_REFERENCE, "organization": {"employee_number": "string | null"},
        "employment": {"planned_end_date": "string", "employment_type_changes": "array"},
    },
    "asoud_erp.api.v1.personnel_file.get_my_personnel_file": {"data": PERSONNEL_REFERENCE},
}
_INSURANCE_RESPONSE_FIELDS = {
    "data": {"employee_id": "string", "company_id": "string", "provider_id": "string | null",
             "provider_label": "string | null", "insurance_number": "string | null",
             "revision": "string", "can_edit": "boolean"},
    "providers[]": {"id": "string", "label": "string"},
}
_RESPONSE_FIELDS["asoud_erp.api.v1.personnel_file.get_insurance"] = _INSURANCE_RESPONSE_FIELDS
_RESPONSE_FIELDS["asoud_erp.api.v1.personnel_file.save_insurance"] = _INSURANCE_RESPONSE_FIELDS


def _http_methods(decorator: ast.Call) -> list[str]:
    for keyword in decorator.keywords:
        if keyword.arg == "methods" and isinstance(keyword.value, (ast.List, ast.Tuple)):
            values = [elt.value for elt in keyword.value.elts if isinstance(elt, ast.Constant)]
            if values:
                return values
    # No ``methods=`` means Frappe accepts both GET and POST.
    return ["GET", "POST"]


def _allow_guest(decorator: ast.Call) -> bool:
    for keyword in decorator.keywords:
        if keyword.arg == "allow_guest":
            if keyword.value is None:
                return True
            if isinstance(keyword.value, ast.Constant):
                return bool(keyword.value.value)
    return False


def _first_docstring_line(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
        text = node.body[0].value.value
        if isinstance(text, str):
            for line in text.strip().splitlines():
                line = line.strip()
                if line:
                    return line
    return None


def _parameter(name: str, annotation: ast.expr | None, default: ast.expr | None) -> dict:
    param = {
        "name": name,
        "type": ast.unparse(annotation) if annotation is not None else None,
        "required": default is None,
        "default": None,
    }
    if default is not None:
        try:
            param["default"] = ast.literal_eval(default)
        except (ValueError, SyntaxError):
            param["default"] = None
    return param


def _parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, dict]:
    args = node.args
    defaults = args.defaults
    # ``defaults`` is right-aligned against the positional arguments.
    positional = [a.arg for a in args.args]
    default_by_name = dict(zip(positional[len(positional) - len(defaults):], defaults))
    params: dict[str, dict] = {}
    for arg in args.args:
        params[arg.arg] = _parameter(arg.arg, arg.annotation, default_by_name.get(arg.arg))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        params[arg.arg] = _parameter(arg.arg, arg.annotation, default)
    return params


def collect_specs(api_dir: Path) -> list[dict]:
    """One spec per ``@frappe.whitelist``-decorated function under ``api_dir``."""
    specs: list[dict] = []
    for path in sorted(api_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", None) == "whitelist"):
                    continue
                specs.append(
                    {
                        "name": f"asoud_erp.api.v1.{path.stem}.{node.name}",
                        "http": _http_methods(decorator),
                        "allow_guest": _allow_guest(decorator),
                        "description": _first_docstring_line(node),
                        "parameters": _parameters(node),
                    }
                )
    return specs


def build_manifest(specs: list[dict]) -> dict:
    """Classify the specs and return the manifest, excluding guest and protocol methods."""
    methods: dict[str, dict] = {}
    for spec in specs:
        name = spec["name"]
        if spec["allow_guest"] or name in _PROTOCOL_METHODS:
            continue
        methods[name] = {
            "name": name,
            "kind": registry.classify(name),
            "effectful": registry.is_impactful(name),
            "pilot": name in PILOT_METHODS,
            "http": spec["http"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        }
        if name in _RESPONSE_FIELDS:
            methods[name]["response_fields"] = _RESPONSE_FIELDS[name]
    return {
        "api_version": "v1",
        "generated_by": _GENERATED_BY,
        "method_count": len(methods),
        "methods": {name: methods[name] for name in sorted(methods)},
    }


def build_from_dir(api_dir: Path) -> dict:
    return build_manifest(collect_specs(api_dir))


def manifest_to_json(manifest: dict) -> str:
    """Canonical serialization: sorted keys, Persian kept readable, one trailing newline."""
    return json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
