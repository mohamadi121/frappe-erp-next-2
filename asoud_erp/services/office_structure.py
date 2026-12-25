"""Only decorate already authorized office cards. Branch is never a tenant."""


def coding_policy():
    return {
        "scope": "site", "source": "floating_detail", "start": "group_code",
        "width": "group_code", "prefix": "", "suffix": "", "personnel_default": "shared",
        "allow_override": True, "can_change_code": False, "allocation": "automatic",
        "customer": "initial_group", "supplier": "initial_group",
    }


def office_metadata(allowed, tree, links, can_create):
    result = {}
    allowed = set(allowed)
    for company in allowed:
        parent, group = tree.get(company, (None, False))
        result[company] = {
            "parent_company": parent if parent in allowed else None,
            "is_group": bool(group),
            "branches": [],
            "can_create_branch": bool(can_create and company in tree and not group),
            "coding_policy": coding_policy(),
        }
    for company, branch in links:
        if company in result and not result[company]["is_group"]:
            result[company]["branches"].append(branch)
    return result


def metadata_for(allowed):
    import frappe

    from asoud_erp.services.insurance_metadata import WORKPLACE_FIELDS
    from asoud_erp.services.secretariat_scope import branch_has_company

    if not allowed:
        return {}
    tree = {r.name: (r.parent_company, r.is_group) for r in frappe.get_all(
        "Company", filters={"name": ["in", allowed]}, fields=["name", "parent_company", "is_group"])}
    ready = branch_has_company()
    branches = []
    branch_fields = [key for key in WORKPLACE_FIELDS.values() if frappe.get_meta("Branch").has_field(key)]
    if ready and frappe.has_permission("Branch", "read"):
        filters = {"company": ["in", allowed]}
        if frappe.get_meta("Branch").has_field("disabled"):
            filters["disabled"] = 0
        branches = frappe.get_list("Branch", filters=filters,
                                   fields=["company", "name", "branch", *branch_fields],
                                   order_by="name asc", limit_page_length=0)
    manager = "System Manager" in frappe.get_roles()
    result = office_metadata(allowed, tree, [(row.company, row.name) for row in branches],
                             ready and manager and frappe.has_permission("Branch", "create"))
    company_fields = [key for key in WORKPLACE_FIELDS.values() if frappe.get_meta("Company").has_field(key)]
    for row in frappe.get_all("Company", filters={"name": ["in", allowed]}, fields=["name", *company_fields],
                              limit_page_length=0):
        office = result[row.name]
        parent, group = tree[row.name]
        office["structure"] = "group" if group else "member" if parent else "independent"
        writable = frappe.has_permission("Company", "write", doc=row.name)
        office["can_edit_structure"] = manager and writable and (not parent or parent in allowed)
        office["can_edit_workshop"] = manager and writable
        office["branch_settings"] = []
        office.update({key: row.get(field) for key, field in WORKPLACE_FIELDS.items()})
    for row in branches:
        office = result[row.company]
        if row.name in office["branches"]:
            office.setdefault("branch_settings", []).append({
                "id": row.name, "label": row.branch,
                "can_edit": manager and frappe.has_permission("Branch", "write", doc=row.name),
                **{key: row.get(field) for key, field in WORKPLACE_FIELDS.items()},
            })
    return result


def apply_workplace_codes(doc, values):
    import frappe

    from asoud_erp.services.personnel_insurance import parse_workplace_changes

    changes = {key: value for key, value in values.items() if value is not None}
    if not changes:
        return
    try:
        fields = parse_workplace_changes(changes)
    except ValueError as exc:
        frappe.throw(str(exc))
    if not all(doc.meta.has_field(field) for field in fields):
        frappe.throw("تنظیمات بیمهٔ محل کار در دسترس نیست.")
    doc.update(fields)


def create_native_branch(company, branch, *, name=None, workplace=None):
    import frappe

    from asoud_erp.services.secretariat_scope import branch_has_company

    if not branch_has_company():
        frappe.throw("ارتباط شعبه با شرکت پیکربندی نشده است.")
    if not isinstance(branch, str) or not 1 <= len(branch.strip()) <= 140:
        frappe.throw("نام شعبه معتبر نیست.")
    group = frappe.db.get_value("Company", company, "is_group", for_update=True)
    if group is None or group:
        frappe.throw("گروه شرکت‌ها نمی‌تواند کارفرمای شعبه باشد.")
    if name:
        doc = frappe.get_doc("Branch", name, for_update=True)
        if doc.company != company:
            frappe.throw("شعبه متعلق به دفتر انتخاب‌شده نیست.", frappe.PermissionError)
        doc.check_permission("write")
        doc.branch = branch.strip()
    else:
        doc = frappe.get_doc({"doctype": "Branch", "branch": branch.strip(), "company": company})
    apply_workplace_codes(doc, workplace or {})
    try:
        doc.save() if name else doc.insert()
    except frappe.DuplicateEntryError:
        frappe.throw("این نام شعبه قابل استفاده نیست.")
    return {"company": company, "branch": doc.name}


def ensure_branch_company():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    if not frappe.get_meta("Branch").has_field("company"):
        create_custom_fields({"Branch": [{
            "fieldname": "company", "fieldtype": "Link", "options": "Company",
            "label": "شرکت", "insert_after": "branch", "module": "ASOUD ERP", "search_index": 1,
        }]})


def validate_branch(doc, method=None):
    """Keep legacy unassigned rows untouched and prevent silent reparenting."""
    import frappe

    from asoud_erp.services.request_access import require_company
    from asoud_erp.services.secretariat_scope import branch_has_company

    if not branch_has_company():
        return
    before = doc.get_doc_before_save()
    company = doc.get("company")
    if before and before.get("company") == company:
        return
    if before:
        frappe.throw("تغییر شرکت شعبه نیازمند بررسی و انتقال تأییدشده است.")
    if not company:
        return  # Native legacy clients may still create unscoped branches.
    require_company(company)
    if frappe.db.get_value("Company", company, "is_group") != 0:
        frappe.throw("گروه شرکت‌ها نمی‌تواند کارفرمای شعبه باشد.")


def validate_employee_branch(doc, method=None):
    import frappe

    from asoud_erp.services.secretariat_scope import branch_has_company

    before = doc.get_doc_before_save()
    if not doc.get("branch") or not branch_has_company():
        return
    if before and (before.branch, before.company) == (doc.branch, doc.company):
        return
    if frappe.db.get_value("Branch", doc.branch, "company") != doc.company:
        frappe.throw("شعبه باید به شرکت محل استخدام تعلق داشته باشد.")
