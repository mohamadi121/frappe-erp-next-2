"""Stable identities already used by the five specialized HR template services."""

import hashlib

NAME_PREFIXES = {
    "contract": "asoud-contract-template",
    "certificate": "asoud-employment-certificate-template",
    "introduction": "asoud-personnel-introduction-template",
}
SPECIALTY_MODULES = {"hiring_order": "hiring", "salary_change_order": "salary"}


def design_permission(family):
    """Map only registered HR template families to their design action."""
    if family == "salary":
        return "salary.orders.design"
    if isinstance(family, str) and (family in NAME_PREFIXES or family == "hiring"):
        return f"hr.{family}.design"
    return None


def template_name(family, company):
    return hashlib.sha256(f"{NAME_PREFIXES[family]}:{company}".encode()).hexdigest()[:32]


def template_family(company, name, module_key=None):
    if company and name:
        for family in NAME_PREFIXES:
            if name == template_name(family, company):
                return family
    return SPECIALTY_MODULES.get(module_key) if isinstance(module_key, str) else None
