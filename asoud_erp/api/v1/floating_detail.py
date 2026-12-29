import frappe
from frappe import _

from asoud_erp.api.v1.responses import success
from asoud_erp.services.detail_code_service import next_detail_code
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.request_access import company_access, require_company


def _accessible_companies() -> list[str]:
    """The companies the session user may see, from the tenant boundary helper."""
    return [name for name in frappe.get_all("Company", pluck="name") if company_access(name)]


def _may_manage_catalogue() -> bool:
    """Only these roles see catalogue rows that are not tied to a tenant record."""
    return bool({"System Manager", "Accounts Manager"}.intersection(frappe.get_roles()))


def _linked_company(linked_doctype: str | None, linked_document: str | None) -> str | None:
    """Resolve a catalogue row's tenant without raising, for read filtering.

    Returns the linked record's company, or ``None`` when the row is not tied to
    a tenanted record (no link, a doctype without a company field, or a dangling
    link). Mirrors :func:`_require_linked_company` for the write path.
    """
    if not linked_doctype or not linked_document:
        return None
    if not frappe.db.exists("DocType", linked_doctype):
        return None
    if not frappe.db.exists(linked_doctype, linked_document):
        return None
    if not frappe.get_meta(linked_doctype).has_field("company"):
        return None
    return frappe.db.get_value(linked_doctype, linked_document, "company") or None


def _require_linked_company(linked_doctype: str | None, linked_document: str | None) -> None:
    """A floating detail is a site-wide catalogue row, but what it is linked to is not.

    ``ASOUD Floating Detail`` has no company column, so a Company User Permission
    never applies to it; the linked record is the tenant boundary.
    """
    if not linked_doctype or not linked_document:
        return
    if not frappe.db.exists("DocType", linked_doctype):
        frappe.throw(_("Linked DocType does not exist"))
    if not frappe.db.exists(linked_doctype, linked_document):
        frappe.throw(_("Linked document does not exist"))
    frappe.get_doc(linked_doctype, linked_document).check_permission("write")
    if not frappe.get_meta(linked_doctype).has_field("company"):
        return
    company = frappe.db.get_value(linked_doctype, linked_document, "company")
    if company:
        require_company(company)


@frappe.whitelist()
def preview_next_detail_code(detail_group: str) -> dict:
    """Return the next server-generated detail code without creating a row."""
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    if not frappe.db.exists("ASOUD Detail Group", detail_group):
        frappe.throw(_("Detail group does not exist"))
    settings = frappe.get_single("ASOUD Settings")
    return success(
        {
            "detail_group": detail_group,
            "detail_code": next_detail_code(
                detail_group, int(settings.detail_code_digits or 5)
            ),
        }
    )


@frappe.whitelist()
def list_floating_details(detail_group: str | None = None, search: str | None = None,
                          start=0, page_length=100, unlinked_only=0) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    filters: dict = {"disabled": 0}
    if unlinked_only not in (0, 1, "0", "1"):
        frappe.throw("فیلتر اتصال کد معتبر نیست.")
    if int(unlinked_only):
        filters.update(linked_doctype=["is", "not set"], linked_document=["is", "not set"])
    if detail_group:
        filters["detail_group"] = detail_group
    or_filters = None
    if search:
        or_filters = {"title": ["like", f"%{search}%"], "detail_code": ["like", f"%{search}%"]}
    from asoud_erp.services.party_directory import page_bounds

    start, page_length = page_bounds(start, page_length)
    allowed_companies = set(_accessible_companies())
    can_see_unlinked = _may_manage_catalogue()
    rows, skipped, offset = [], 0, 0
    # Qualify each bounded native page before applying the public offset. This
    # keeps memory bounded without losing visible rows behind hidden candidates.
    while len(rows) < page_length:
        batch = frappe.get_list(
            "ASOUD Floating Detail", filters=filters, or_filters=or_filters,
            fields=["name", "detail_code", "title", "detail_type", "detail_group", "linked_doctype", "linked_document"],
            order_by="detail_code asc, name asc", limit_start=offset, limit_page_length=100,
        )
        if not batch:
            break
        linked = {}
        for row in batch:
            if row.linked_doctype and row.linked_document:
                linked.setdefault(row.linked_doctype, set()).add(row.linked_document)
        authorized = {}
        for doctype, names in linked.items():
            if not frappe.db.exists("DocType", doctype) or not frappe.has_permission(doctype, "read"):
                continue
            criteria = {"name": ["in", list(names)]}
            if frappe.get_meta(doctype).has_field("company"):
                criteria["company"] = ["in", list(allowed_companies)]
            elif not can_see_unlinked:
                continue
            authorized[doctype] = set(frappe.get_list(doctype, filters=criteria, pluck="name", limit_page_length=0))
        for row in batch:
            if not (row.linked_document in authorized.get(row.linked_doctype, set())
                    or (not row.linked_doctype and not row.linked_document and can_see_unlinked)):
                continue
            if skipped < start:
                skipped += 1
            else:
                rows.append(row)
                if len(rows) == page_length:
                    break
        offset += len(batch)
        if len(batch) < 100:
            break
    groups = list({row.detail_group for row in rows if row.detail_group})
    titles = dict(frappe.get_all("ASOUD Detail Group", filters={"name": ["in", groups]},
        fields=["name", "group_name"], as_list=True, limit_page_length=0)) if groups else {}
    for row in rows:
        row["group_title"] = titles.get(row.detail_group)
    return success(rows)


@frappe.whitelist(methods=["POST"])
def create_floating_detail(
    title: str,
    detail_type: str,
    detail_group: str,
    linked_doctype: str | None = None,
    linked_document: str | None = None,
    detail_code: str | None = None,
) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    if not title or len(title.strip()) < 3:
        frappe.throw(_("Title must contain at least 3 characters"))
    if not frappe.db.exists("ASOUD Detail Group", detail_group):
        frappe.throw(_("Detail group does not exist"))
    _require_linked_company(linked_doctype, linked_document)

    settings = frappe.get_single("ASOUD Settings")
    code = detail_code
    if linked_doctype == "ASOUD Party Profile" and linked_document and frappe.db.get_value(
        linked_doctype, linked_document, "party_type"
    ) == "Individual":
        from asoud_erp.services import person_identity
        from asoud_erp.services.digits import to_ascii_digits
        from asoud_erp.services.person_policy import load, shared_code_unavailable

        profile = frappe.get_doc(linked_doctype, linked_document, for_update=True)
        if profile.identity_review_required or person_identity._accounting_details(profile.company, [profile.name], current=True):
            frappe.throw("ابتدا وضعیت هویت و کد تفصیلی موجود شخص را بررسی کنید.")
        policy = load(profile.company, lock=True)
        if policy["allocation"] == "manual" and not policy["can_assign_manual"]:
            frappe.throw("مجوز تخصیص دستی کد شخص را ندارید.", frappe.PermissionError)
        if detail_code is not None and policy["allocation"] != "manual":
            frappe.throw("سیاست این دفتر تخصیص خودکار کد است.")
        manual = to_ascii_digits(detail_code.strip()).upper() if isinstance(detail_code, str) else None
        code = next_detail_code(detail_group, int(settings.detail_code_digits or 5), policy=policy, manual=manual,
            unavailable=lambda candidate: shared_code_unavailable(profile, candidate))
    elif settings.auto_generate_detail_code or not code:
        code = next_detail_code(detail_group, int(settings.detail_code_digits or 5))

    doc = frappe.get_doc(
        {
            "doctype": "ASOUD Floating Detail",
            "detail_code": code,
            "title": title.strip(),
            "detail_type": detail_type,
            "detail_group": detail_group,
            "linked_doctype": linked_doctype,
            "linked_document": linked_document,
        }
    )
    doc.insert()
    result = doc.as_dict()
    result["group_title"] = frappe.db.get_value(
        "ASOUD Detail Group", doc.detail_group, "group_name"
    )
    return success(result)


@frappe.whitelist(methods=["POST"])
def link_floating_detail(name: str, party_profile: str) -> dict:
    require_roles(("System Manager", "Accounts Manager", "Accounts User"))
    if not frappe.db.exists("ASOUD Party Profile", party_profile):
        frappe.throw(_("Party profile does not exist"))
    _require_linked_company("ASOUD Party Profile", party_profile)
    doc = frappe.get_doc("ASOUD Floating Detail", name)
    doc.check_permission("write")
    frappe.db.get_value("ASOUD Party Profile", party_profile, "name", for_update=True)
    doc = frappe.get_doc("ASOUD Floating Detail", name, for_update=True)
    if doc.disabled:
        frappe.throw(_("Disabled floating detail cannot be linked"))
    if doc.linked_document and (
        doc.linked_doctype != "ASOUD Party Profile"
        or doc.linked_document != party_profile
    ):
        frappe.throw(_("Floating detail is already linked to another document"))
    doc.linked_doctype = "ASOUD Party Profile"
    doc.linked_document = party_profile
    doc.save()
    return success({"name": doc.name, "linked_document": party_profile})


@frappe.whitelist(methods=["POST"])
def disable_floating_detail(name: str) -> dict:
    require_roles(("System Manager", "Accounts Manager"))
    doc = frappe.get_doc("ASOUD Floating Detail", name)
    _require_linked_company(doc.linked_doctype, doc.linked_document)
    doc.disabled = 1
    doc.save()
    return success({"name": doc.name, "disabled": True})

