"""Settings only: explicit Department IDs, recorded by native parent Version."""
import hashlib
import json

import frappe

from asoud_erp.services.secretariat_create import coverage_options, validate_departments
from asoud_erp.services.secretariat_scope import (
    DOCTYPE,
    branch_has_company,
    current_office,
    secretariat_coverage_edit,
)
from asoud_erp.services.secretariats import _can_edit, _document, _edit_doc

TABLE = "coverage_items"
HISTORY_LIMIT = 200


def _state(doc):
    return doc.coverage, {r.name: (r.department or "", r.branch or "") for r in doc.get(TABLE)}


def _version(doc):
    return hashlib.sha256(json.dumps([str(doc.modified), _state(doc)], sort_keys=True).encode()).hexdigest()


def _units(company, rows):
    departments = {d for d, _ in rows.values() if d}
    found = {d.name: d for d in frappe.get_list(
        "Department", filters={"company": company, "name": ["in", list(departments)]},
        fields=["name", "department_name", "disabled"], limit_page_length=0,
    )} if departments and frappe.has_permission("Department", "read") else {}
    can_label_branch = branch_has_company() and frappe.has_permission("Branch", "read")
    result = []
    for department, branch in rows.values():
        if branch:
            label = (frappe.get_list("Branch", filters={"name": branch, "company": company},
                                     pluck="branch", limit_page_length=1) if can_label_branch else [])
            result.append(dict(id=None, title=label[0] if label else "شعبهٔ ثبت‌شده", issue="branch"))
        elif unit := found.get(department):
            result.append(dict(id=department, title=unit.department_name, issue="disabled" if unit.disabled else None))
        else:
            result.append(dict(id=None, title="واحد ثبت‌شده در دسترس نیست", issue="unavailable"))
    return result


def _read(company, secretariat_id):
    return _document(current_office(company), secretariat_id)


def _data(doc, *, include_options=True):
    company = doc.company
    has_branch = any(row.branch for row in doc.get(TABLE))
    allowed = _can_edit(doc, "coverage.manage")
    return dict(
        id=doc.name, company=company, company_name=frappe.db.get_value("Company", company, "company_name") or company,
        title=doc.title, code=doc.code, active=bool(doc.active), coverage=doc.coverage,
        units=_units(company, _state(doc)[1]), revision=_version(doc),
        can_edit=allowed and not has_branch, has_branch=has_branch,
        options=(coverage_options(company)
                 if include_options and allowed and not has_branch and frappe.has_permission("Department", "read") else []),
    )


def get(company, secretariat_id):
    return _data(_read(company, secretariat_id))


def _versions(doc, limit):
    return frappe.get_all("Version", filters={"ref_doctype": DOCTYPE, "docname": doc.name},
                          fields=["name", "data", "owner", "creation"],
                          order_by="creation desc, name desc", limit_page_length=limit)


def _reverse(after, diff):
    """Inverse of v15 Version's child delta. Refuse an incomplete chain."""
    mode, current = after
    rows = current.copy()
    touched = False
    for field, old, new in diff.get("changed", []):
        if field == "coverage":
            if new != mode or old not in {"Selected", "Company"}:
                raise ValueError("mode")
            mode, touched = old, True
    for field, index, name, changes in diff.get("row_changed", []):
        if field != TABLE:
            continue
        row = list(rows[name])
        for key, old, new in changes:
            if key in ("department", "branch"):
                pos = ("department", "branch").index(key)
                if row[pos] != (new or ""):
                    raise ValueError("row")
                row[pos] = old or ""
                touched = True
        rows[name] = tuple(row)
    for field, row in diff.get("added", []):
        if field == TABLE:
            if rows.pop(row["name"]) != (row.get("department") or "", row.get("branch") or ""):
                raise ValueError("addition")
            touched = True
    for field, row in diff.get("removed", []):
        if field == TABLE:
            if row["name"] in rows:
                raise ValueError("removal")
            rows[row["name"]] = (row.get("department") or "", row.get("branch") or "")
            touched = True
    return (mode, rows), touched


def update(company, secretariat_id, revision, coverage, departments):
    _edit_doc(company, secretariat_id, capability="coverage.manage")
    frappe.db.savepoint("asoud_secretariat_coverage")
    try:
        doc = _edit_doc(company, secretariat_id, capability="coverage.manage", lock=True)
        # Read the parent and its rows under the same Frappe document lock.
        before = _state(doc)
        if _version(doc) != revision:
            frappe.throw("حوزه فعالیت یا مشخصات این دبیرخانه تغییر کرده است. اطلاعات جدید را دریافت و انتخاب‌ها را بازبینی کنید.",
                         title="SECRETARIAT_COVERAGE_CONFLICT")
        if any(branch for _, branch in before[1].values()):
            frappe.throw("این دبیرخانه پوشش شعبهٔ ثبت‌شده دارد. برای حفظ سوابق، تغییر پوشش در این فرم مجاز نیست.")
        if coverage == "Selected" and not frappe.has_permission("Department", "read"):
            frappe.throw("برای انتخاب پوشش، به مجوز مشاهده واحدهای سازمانی این دفتر نیاز دارید.", frappe.PermissionError)
        validate_departments(doc.company, coverage, departments)
        if before[0] == coverage and sorted(d for d, _ in before[1].values()) == sorted(departments):
            return _data(doc, include_options=False)
        previous = _versions(doc, 1)
        by_unit = {r.department: r for r in doc.get(TABLE)}
        doc.coverage = coverage
        doc.set(TABLE, [])
        for department in departments:
            doc.append(TABLE, by_unit.get(department) or {"department": department})
        current_office(doc.company, "write", capability="coverage.manage")
        with secretariat_coverage_edit():
            doc.save(ignore_version=False)
        actual = _versions(doc, 1)
        try:
            verified = (actual and (not previous or previous[0].name != actual[0].name)
                        and _reverse(_state(doc), json.loads(actual[0].data)) == (before, True))
        except (KeyError, TypeError, ValueError):
            verified = False
        if not verified:
            frappe.throw("تاریخچه معتبر تغییر پوشش ثبت نشد؛ تغییری ذخیره نشد.")
        return _data(doc, include_options=False)
    except Exception:
        frappe.db.rollback(save_point="asoud_secretariat_coverage")
        raise


def history(company, secretariat_id):
    doc = _read(company, secretariat_id)
    after = _state(doc)
    versions = _versions(doc, HISTORY_LIMIT + 1)
    partial = len(versions) > HISTORY_LIMIT
    events = []
    for version in versions[:HISTORY_LIMIT]:
        try:
            before, touched = _reverse(after, json.loads(version.data))
        except (KeyError, ValueError, TypeError):
            partial = True
            break
        if touched:
            events.append(dict(at=str(version.creation),
                               actor=frappe.db.get_value("User", version.owner, "full_name") or "کاربر ثبت‌شده",
                               before=dict(coverage=before[0], units=_units(doc.company, before[1])),
                               after=dict(coverage=after[0], units=_units(doc.company, after[1]))))
        after = before
    return dict(company=doc.company, id=doc.name, title=doc.title, code=doc.code,
                events=events, partial=partial)
