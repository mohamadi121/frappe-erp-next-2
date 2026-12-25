"""HR onboarding endpoints: register personnel with an account, first HR lead, temporary password."""

import frappe

from asoud_erp.api.v1.responses import success
from asoud_erp.services import hr_onboarding as service


@frappe.whitelist(methods=["POST"])
def register_personnel(company: str, first_name: str | None = None, last_name: str | None = None, mobile: str | None = None,
                       email: str | None = None,
                       national_id: str | None = None, gender: str | None = None,
                       birth_date: str | None = None, date_of_joining: str | None = None,
                       job_title: str | None = None, department: str | None = None,
                       roles: str | list | None = None, activation: str = "invite",
                       detail_groups: str | list | None = None, request_id: str | None = None,
                       identity_request_id: str | None = None, account_mode: str | None = None,
                       profile_id: str | None = None, new_employment: bool = False, branch: str | None = None,
                       employment_type: str | None = None, personnel_number: str | None = None,
                       manual_person_code: str | None = None) -> dict:
    """Register an employment; older clients can still request the bundled account flow."""
    return success(service.register(
        company, first_name, last_name, mobile, email, national_id=national_id, gender=gender,
        birth_date=birth_date, date_of_joining=date_of_joining, job_title=job_title, department=department,
        roles=_list(roles), activation=activation, detail_groups=_list(detail_groups), request_id=request_id,
        identity_request_id=identity_request_id, account_mode=account_mode, profile_id=profile_id,
        new_employment=new_employment, branch=branch, employment_type=employment_type,
        personnel_number=personnel_number, manual_person_code=manual_person_code))


@frappe.whitelist(methods=["GET", "POST"])
def search_verified_personnel(company: str, search: str) -> dict:
    """Verified company-local profiles for a caller who can register personnel."""
    return success(service.search_verified_personnel(company, search))


@frappe.whitelist(methods=["POST"])
def manage_personnel_account(company: str, employee_id: str, account_mode: str, email: str | None = None,
                             user_id: str | None = None, activation: str = "invite") -> dict:
    return success(service.manage_personnel_account(company, employee_id, account_mode, email, user_id, activation))


@frappe.whitelist(methods=["POST"])
def bootstrap_hr_lead(company: str, first_name: str, last_name: str, mobile: str, email: str,
                      national_id: str | None = None, activation: str = "invite",
                      gender: str | None = None, birth_date: str | None = None,
                      date_of_joining: str | None = None, request_id: str | None = None,
                      identity_request_id: str | None = None) -> dict:
    """System administrator only: introduce the first HR lead without any prior HR account.
    The person gets the ``HR Manager`` role and the same secure activation as any personnel."""
    return success(service.register(
        company, first_name, last_name, mobile, email, national_id=national_id, activation=activation,
        gender=gender, birth_date=birth_date, date_of_joining=date_of_joining,
        hr_lead=True, request_id=request_id, identity_request_id=identity_request_id))


@frappe.whitelist(methods=["POST"])
def issue_temporary_password(party_profile: str) -> dict:
    """New temporary password (shown once) that must be changed at the next sign-in."""
    return success(service.issue_temporary_password(party_profile))


def _list(value):
    if value in (None, ""):
        return []
    value = frappe.parse_json(value) if isinstance(value, str) else value
    return [str(v) for v in value] if isinstance(value, list) else []
