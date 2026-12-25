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

    from asoud_erp.services.secretariat_scope import branch_has_company

    if not allowed:
        return {}
    tree = {r.name: (r.parent_company, r.is_group) for r in frappe.get_all(
        "Company", filters={"name": ["in", allowed]}, fields=["name", "parent_company", "is_group"])}
    ready = branch_has_company()
    links = []
    if ready and frappe.has_permission("Branch", "read"):
        filters = {"company": ["in", allowed]}
        if frappe.get_meta("Branch").has_field("disabled"):
            filters["disabled"] = 0
        links = frappe.get_list("Branch", filters=filters, fields=["company", "name"],
                                order_by="name asc", as_list=True, limit_page_length=0)
    return office_metadata(allowed, tree, links, ready and "System Manager" in frappe.get_roles()
                           and frappe.has_permission("Branch", "create"))


def create_native_branch(company, branch):
    import frappe

    from asoud_erp.services.secretariat_scope import branch_has_company

    if not branch_has_company():
        frappe.throw("ارتباط شعبه با شرکت پیکربندی نشده است.")
    if not isinstance(branch, str) or not 1 <= len(branch.strip()) <= 140:
        frappe.throw("نام شعبه معتبر نیست.")
    group = frappe.db.get_value("Company", company, "is_group", for_update=True)
    if group is None or group:
        frappe.throw("گروه شرکت‌ها نمی‌تواند کارفرمای شعبه باشد.")
    try:
        doc = frappe.get_doc({"doctype": "Branch", "branch": branch.strip(), "company": company}).insert()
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
