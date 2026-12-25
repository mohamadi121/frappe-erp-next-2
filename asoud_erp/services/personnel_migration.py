"""Explicit, resumable migration. Never run automatically in after_migrate.

bench --site SITE execute asoud_erp.services.personnel_migration.migrate_legacy_records
    --kwargs '{"company":"...","dry_run":true}'

Pass evaluation_cycles={legacy_record_name: existing_cycle_name} for appraisals.
No source rows are deleted and no Employee is created or matched by display name.
"""
import json
from collections import Counter

import frappe

from asoud_erp.services.person_identity import IDENTITY, PARTY, _structure, organization_for
from asoud_erp.services.person_identity_audit import profile_link_status
from asoud_erp.services.personnel_contract import validate_record
from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK, employee_for
from asoud_erp.services.personnel_native import (
    create_native,
    evaluation_context,
    fingerprint,
    link_record,
    native_documents,
    require_hrms,
)


def backfill_employee_profile_links(company, dry_run=True, include_ids=False):
    """Populate the optional native pointer from unambiguous verified legacy links."""
    if not frappe.conf.allow_tests or frappe.session.user != "Administrator":
        frappe.throw("بازبینی پیوند پرسنلی فقط در نسخهٔ آزمایشی مجاز است.", frappe.PermissionError)
    if not isinstance(dry_run, bool) or not isinstance(include_ids, bool):
        raise ValueError("dry_run and include_ids must be JSON booleans")
    if not company or not frappe.db.exists("Company", company):
        raise ValueError("A valid company is required")
    if not frappe.get_meta("Employee").has_field(EMPLOYEE_PROFILE_LINK):
        raise ValueError("Run the schema migration on the authorized test site before checking links")

    organization = organization_for(company, *_structure())
    profile_fields = ["name", "company", "party_type", "employee", "person_identity", "identity_review_required"]
    profiles = frappe.get_all(PARTY, filters={"company": company, "party_type": "Individual",
                             "employee": ["is", "set"]}, fields=profile_fields, order_by="name asc")
    employee_fields = ["name", "company", EMPLOYEE_PROFILE_LINK]
    identity_fields = ["name", "organization", "verification_status"]

    def keyed(doctype, names, fields):
        if not names:
            return {}
        rows = frappe.get_all(doctype, filters={"name": ["in", names]}, fields=fields)
        return {row.name: row for row in rows}

    employee_ids = sorted({row.employee for row in profiles})
    employees = keyed("Employee", employee_ids, employee_fields)
    identities = keyed(IDENTITY, sorted({row.person_identity for row in profiles if row.person_identity}), identity_fields)
    claims = Counter()
    if employee_ids:
        claims.update(frappe.get_all(PARTY, filters={"employee": ["in", employee_ids]}, pluck="employee"))

    counts = Counter()
    records = []
    for profile in profiles:
        status = profile_link_status(profile, employees.get(profile.employee), identities.get(profile.person_identity),
                                     claims[profile.employee], organization, EMPLOYEE_PROFILE_LINK)
        if status == "ready" and not dry_run:
            # Match the existing profile-to-Employee lock order and recheck current rows.
            current = frappe.db.get_value(PARTY, profile.name, profile_fields, as_dict=True, for_update=True)
            if not current or current != profile:
                status = "source_changed"
            else:
                employee = frappe.db.get_value("Employee", profile.employee, employee_fields,
                                               as_dict=True, for_update=True)
                identity = frappe.db.get_value(IDENTITY, profile.person_identity, identity_fields,
                                               as_dict=True, for_update=True)
                owners = frappe.db.get_values(PARTY, {"employee": profile.employee}, "name", for_update=True)
                status = profile_link_status(current, employee, identity, len(owners), organization, EMPLOYEE_PROFILE_LINK)
                if status == "ready":
                    frappe.db.set_value("Employee", employee.name, EMPLOYEE_PROFILE_LINK, profile.name)
                    status = "linked"
        counts[status] += 1
        if include_ids:
            records.append({"profile_id": profile.name, "employee_id": profile.employee, "status": status})
    return {"dry_run": dry_run, "total": len(profiles), "counts": dict(counts),
            **({"records": records} if include_ids else {})}


def migrate_legacy_records(company, dry_run=True, evaluation_cycles=None):
    frappe.only_for("System Manager")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a JSON boolean")
    if not company or not frappe.db.exists("Company", company):
        raise ValueError("A valid company is required")
    evaluation_cycles = evaluation_cycles or {}
    if not isinstance(evaluation_cycles, dict):
        raise ValueError("evaluation_cycles must map record names to existing cycles")
    require_hrms()
    report = []
    names = frappe.get_all("ASOUD Personnel Record", filters={"company": company},
                           pluck="name", order_by="creation asc", limit_page_length=0)
    for name in names:
        reason = "legacy_record_unavailable"
        try:
            # Same lock order as API writes; avoids migrating during an edit.
            party = frappe.db.get_value("ASOUD Personnel Record", name, "party")
            if not dry_run:
                frappe.db.sql("select name from `tabASOUD Party Profile` where name=%s for update", (party,))
                frappe.db.sql("select name from `tabASOUD Personnel Record` where name=%s for update", (name,))
            doc = frappe.get_doc("ASOUD Personnel Record", name)
            if doc.company != company or doc.party != party:
                raise ValueError("The source changed during migration")
            if doc.native_name:
                reason = "invalid_native_reference"
                person = frappe.get_doc("ASOUD Party Profile", party)
                if person.company != company:
                    raise ValueError("Profile company mismatch")
                native_documents(doc, person, lock=not dry_run)
                report.append({"name": name, "status": "already_linked"})
                continue
            reason = "invalid_legacy_payload"
            raw = json.loads(doc.payload)
            if raw.get("_update") or raw.get("_record_update"):
                report.append({"name": name, "status": "audit_preserved"})
                continue
            reason = "invalid_employee_reference"
            person = frappe.get_doc("ASOUD Party Profile", party)
            if person.company != company:
                raise ValueError("Profile company mismatch")
            employee_for(person)
            reason = "invalid_legacy_payload"
            data = validate_record(raw)
            if data["kind"] == "evaluation":
                reason = "appraisal_conflict_or_missing_cycle"
                data["appraisal_cycle"] = evaluation_cycles.get(name)
                cycle, _ = evaluation_context(person, data["appraisal_cycle"])
                if frappe.db.exists("Appraisal", {"employee": person.employee,
                        "appraisal_cycle": cycle.name, "docstatus": ["!=", 2]}):
                    raise ValueError("An appraisal already exists; reconcile manually")
            if data["kind"] == "attendance":
                reason = "checkin_conflict"
                for field in ("start", "end"):
                    if frappe.db.exists("Employee Checkin", {"employee": person.employee,
                            "time": f"{data['date']} {data[field]}"}):
                        raise ValueError("A checkin already exists; reconcile manually")
            if dry_run:
                report.append({"name": name, "status": "ready_for_validation"})
                continue
            reason = "native_record_rejected"
            native, secondary = create_native(person, data)
            link_record(doc, native, secondary, data)
            # Preserve the original request identity AND the original archive.
            doc.request_fingerprint = fingerprint(validate_record(raw))
            doc.save(ignore_permissions=True)
            frappe.db.commit()
            report.append({"name": name, "status": "migrated", "doctype": native.doctype,
                           "native_name": native.name})
        except Exception:
            if not dry_run:
                # Full rollback invokes File cleanup hooks, unlike a SQL savepoint.
                frappe.db.rollback()
            report.append({"name": name, "status": "needs_review", "reason": reason})
    if not dry_run:
        frappe.db.commit()
    return {"dry_run": dry_run, "records": report}
