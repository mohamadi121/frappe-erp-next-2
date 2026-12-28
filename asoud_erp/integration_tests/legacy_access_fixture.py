"""Historical data fixtures only; public legacy writes are deliberately retired.

These seed native documents so workflow/onboarding security continues to be tested
against pre-existing definitions, without reopening the retired management API.
"""
import frappe

from asoud_erp.api.v1.role_management import _row
from asoud_erp.services import role_assignment_service
from asoud_erp.services.delegation import DELEGATE_ROLE
from asoud_erp.services.erp_documents import require_roles


def create_category(payload):
    data = frappe.parse_json(payload) if isinstance(payload, str) else payload
    doc = frappe.get_doc({'doctype': 'ASOUD Role Category', 'category_code': data['code'],
        'title': data['title'], 'style': data.get('style', 'system')}).insert(ignore_permissions=True)
    return {'data': {'code': doc.name}}


def save_role(payload):
    data = frappe.parse_json(payload) if isinstance(payload, str) else payload
    profile = frappe.get_doc({'doctype': 'Role Profile', 'role_profile': 'ASOUD:' + data['code'],
        'roles': [{'role': role} for role in data.get('base_roles', [])]}).insert(ignore_permissions=True)
    doc = frappe.get_doc({'doctype': 'ASOUD Role Definition', 'role_code': data['code'],
        'title': data['title'], 'category': data['category'], 'role_profile': profile.name,
        'enabled': data.get('enabled', 1), 'scope': data.get('scope', 'global'),
        'description': data.get('description', ''), 'parent_role': data.get('parent'),
        'is_system': int('System Manager' in data.get('base_roles', []))}).insert(ignore_permissions=True)
    return {'data': _row(doc)}


def assign_role(user, role, company=None):
    require_roles(('System Manager', DELEGATE_ROLE))
    return {'data': role_assignment_service.assign(user, role, company)}


def unassign_role(user, role, company=None):
    require_roles(('System Manager', DELEGATE_ROLE))
    return {'data': role_assignment_service.unassign(user, role, company)}


def save_legacy_form(*args, **kwargs):
    """Seed a historical generic form for pre-explicit-access runtime scenarios.

    These tests exercise the supported legacy schema ACL, workflow execution
    and record-scoped denials. Only fresh fixture drafts are marked historical;
    the production save/publish API never permits changing access mode.
    New-form grants are exercised separately in test_office_permission_profiles.
    """
    from asoud_erp.api.v1 import forms

    if not kwargs.get('client_id') or kwargs.get('name') or len(args) > 2:
        raise AssertionError('The historical fixture must create a new form')
    result = forms.save_form(*args, **kwargs)
    doc = result['data']
    if doc['draft_version'] != 1 or doc.get('active_revision'):
        raise AssertionError('The historical fixture may only mark a fresh draft')
    frappe.db.set_value('ASOUD Form', doc['name'], 'explicit_access', 0)
    return result
