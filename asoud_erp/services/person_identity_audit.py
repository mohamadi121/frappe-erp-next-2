"""Dry-run mapping inventory; never allocate, assign or merge records."""

from collections import Counter, defaultdict

from asoud_erp.services.person_identity import IDENTITY, PARTY, _structure, organization_for


def profile_link_status(profile, employee, identity, claims, organization, link_field):
    """Classify one existing, explicit link without using an identity signal."""
    if not employee:
        return "missing_employee"
    if employee.company != profile.company:
        return "employee_company_conflict"
    if claims != 1:
        return "multiple_employee_claims"
    if profile.identity_review_required or not identity or identity.verification_status != "Verified":
        return "identity_review_required"
    if not organization or identity.organization != organization:
        return "identity_scope_conflict"
    native = employee.get(link_field)
    if native:
        return "already_linked" if native == profile.name else "native_link_conflict"
    return "ready"


def mapping_report():
    """Bench-only inventory of opaque record IDs on an authorized test copy."""
    import frappe

    if not frappe.conf.allow_tests or frappe.session.user != "Administrator":
        frappe.throw("گزارش نگاشت فقط در نسخهٔ آزمایشی مجاز است.", frappe.PermissionError)
    structure = _structure()
    rows = frappe.get_all(PARTY, filters={"party_type": "Individual"}, fields=[
        "name", "company", "display_name", "national_id", "person_identity",
        "employee", "customer", "supplier", "identity_review_required", "roles_text",
    ])
    identities = dict(frappe.db.get_values(IDENTITY, {}, ["name", "organization"]))
    signals = defaultdict(set)
    native_links = defaultdict(set)
    employment = dict(frappe.db.get_values("Employee", {}, ["name", "company"]))
    detail_counts = Counter(
        row.linked_document for row in frappe.get_all(
            "ASOUD Floating Detail", filters={"linked_doctype": PARTY}, fields=["linked_document"],
        )
    )
    identity_detail_counts = Counter()
    for row in rows:
        if row.person_identity:
            identity_detail_counts[row.person_identity] += detail_counts[row.name]
    stats = Counter()
    by_reason = defaultdict(list)

    def record(reason, party_name):
        stats[reason] += 1
        by_reason[reason].append(party_name)

    for row in rows:
        scope = organization_for(row.company, *structure)
        if not scope:
            record("unresolved_office", row.name)
        if not row.person_identity:
            record("no_identity", row.name)
        elif not scope or identities.get(row.person_identity) != scope:
            record("identity_scope_conflict", row.name)
        if row.identity_review_required:
            record("manual_review", row.name)
        if row.employee and employment.get(row.employee) != row.company:
            record("employee_scope_conflict", row.name)
        if detail_counts[row.name] > 1:
            record("multiple_independent_details", row.name)
        if row.person_identity and identity_detail_counts[row.person_identity] > detail_counts[row.name]:
            if identity_detail_counts[row.person_identity] > 1:
                record("multiple_details_across_offices", row.name)
        if not (identity_detail_counts[row.person_identity] if row.person_identity else detail_counts[row.name]):
            record("no_linked_detail", row.name)
        for field in ("employee", "customer", "supplier"):
            if row.get(field):
                native_links[(field, row[field])].add(row.name)
            elif f'"{field.title()}"' in (row.roles_text or ""):
                record(f"no_{field}_link", row.name)
        if scope:
            for field in ("national_id", "display_name"):
                signal = " ".join(str(row.get(field) or "").split()).casefold()
                if signal:
                    signals[(scope, field, signal)].add(row.name)
    return {
        "total": len(rows),
        "counts": dict(stats),
        "by_reason": dict(by_reason),
        "possible_duplicate_groups": sorted({tuple(sorted(value)) for value in signals.values() if len(value) > 1}),
        "shared_native_reference_groups": sorted({tuple(sorted(value)) for value in native_links.values()
                                                 if len(value) > 1}),
    }
