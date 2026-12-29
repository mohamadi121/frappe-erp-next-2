import frappe

from asoud_erp.services.office_permission_scope import has_grant
from asoud_erp.services.secretariat_create import clean_title, searchable_people, valid_contact
from asoud_erp.services.secretariat_scope import DOCTYPE, branch_has_company, current_office, secretariat_edit
from asoud_erp.services.secretariat_search import normalise, sql_normalise

PAGE_SIZE = 30


def list_secretariats(company=None, status="all", search="", start=0):
    company = current_office(company)
    user = frappe.session.user
    if status not in {"all", "active", "inactive"} or len(search) > 120 or not 0 <= start <= 1_000_000:
        frappe.throw("فیلتر فهرست دبیرخانه‌ها معتبر نیست.")
    can_create = frappe.has_permission(DOCTYPE, "create") and has_grant(user, company, DOCTYPE, "create")
    counts = frappe.db.sql("""select count(*) as `all`, coalesce(sum(active=1),0) as active,
        coalesce(sum(active=0),0) as inactive from `tabASOUD Secretariat` where company = %s""",
        (company,), as_dict=True)[0]
    where = ["s.company = %(company)s"]
    values = {"company": company, "start": start, "limit": PAGE_SIZE}
    if status != "all":
        where.append("s.active = %(active)s")
        values["active"] = int(status == "active")
    use_branch = branch_has_company()
    needle = normalise(search)
    if needle:
        values["needle"] = needle
        fields = ("s.title", "s.code", "coalesce(e.employee_name,'')",
                  "case when s.coverage='Company' then 'پوشش کل دفتر کار' else 'پوشش انتخابی' end")
        matches = [f"locate(%(needle)s, {sql_normalise(field)}) > 0" for field in fields]
        unit_fields = [("department", "Department", "department_name")]
        if use_branch:
            unit_fields.append(("branch", "Branch", "branch"))
        for link, doctype, label in unit_fields:
            matches.append(f"""exists (select 1 from `tabASOUD Secretariat Coverage` c
                join `tab{doctype}` u on u.name=c.{link} and u.company=s.company
                where s.coverage='Selected' and c.parent=s.name
                and c.parenttype='ASOUD Secretariat' and c.parentfield='coverage_items'
                and locate(%(needle)s, {sql_normalise('u.' + label)}) > 0)""")
        where.append("(" + " or ".join(matches) + ")")
    base = """ from `tabASOUD Secretariat` s left join `tabEmployee` e
        on e.name=s.primary_contact and e.company=s.company where """ + " and ".join(where)
    total = frappe.db.sql("select count(*)" + base, values)[0][0]
    items = frappe.db.sql("""select s.name as id, s.title, s.code, s.company,
        s.active, s.coverage, e.employee_name as primary_contact""" + base +
        " order by s.title, s.name limit %(limit)s offset %(start)s", values, as_dict=True)
    _add_unit_labels(items, use_branch)
    _add_member_counts(items)
    return dict(company=company, can_create=bool(can_create),
                counts={key: int(counts[key]) for key in ("all", "active", "inactive")}, total=total,
                next_start=start + PAGE_SIZE if start + PAGE_SIZE < total else None, items=items)


def get_secretariat(company, secretariat_id):
    company = current_office(company)
    doc = _document(company, secretariat_id)
    from asoud_erp.services.secretariat_workflows import linked_workflow_count

    data = _details(doc)
    unit_filters = {"company": company, "disabled": 0}
    if doc.coverage == "Selected":
        ids = sorted({item.department for item in doc.coverage_items if item.department})
        unit_filters["name"] = ["in", ids or [""]]
    data.update(
        active_unit_count=frappe.db.count("Department", unit_filters),
        active_register_count=frappe.db.count(
            "ASOUD Secretariat Register", {"secretariat": doc.name, "is_active": 1}),
        linked_workflow_count=linked_workflow_count(doc),
        modified=str(doc.modified) if doc.modified else None,
        modified_by_label=(frappe.db.get_value("User", doc.modified_by, "full_name")
                           if doc.modified_by else None),
    )
    return data


def _document(company, secretariat_id, *, lock=False):
    name = frappe.db.get_value(DOCTYPE, {"name": secretariat_id, "company": company}, "name") if secretariat_id else None
    if not name:
        frappe.throw("دبیرخانه در دفتر جاری یافت نشد.", title="SECRETARIAT_NOT_FOUND")
    doc = frappe.get_doc(DOCTYPE, name, for_update=lock)
    if doc.company != company:
        frappe.throw("دبیرخانه در دفتر جاری یافت نشد.", title="SECRETARIAT_NOT_FOUND")
    if not doc.has_permission("read"):
        frappe.throw("اجازه مشاهده این دبیرخانه را ندارید.", frappe.PermissionError)
    return doc


def _can_edit(doc):
    return bool(has_grant(frappe.session.user, doc.company, DOCTYPE, "write") and doc.has_permission("write"))


def _details(doc):
    company = doc.company
    contact = frappe.db.get_value("Employee", {"name": doc.primary_contact, "company": company},
                                  "employee_name") if doc.primary_contact else None
    detail = frappe._dict(id=doc.name, title=doc.title, code=doc.code, company=company, active=doc.active,
                          coverage=doc.coverage, primary_contact=contact,
                          company_name=frappe.db.get_value("Company", company, "company_name") or company,
                          can_edit=_can_edit(doc),
                          numbering_abbreviation=doc.get("numbering_abbreviation") or None)
    _add_unit_labels([detail], branch_has_company(), separate_branches=True)
    _add_member_counts([detail])
    return detail


def _add_member_counts(items):
    if not items:
        return
    counts = dict(frappe.db.sql("""
        select secretariat, count(*) from `tabASOUD Secretariat Member`
        where secretariat in %s and status='Active' group by secretariat
    """, (tuple(item.id for item in items),)))
    for item in items:
        item["member_count"] = int(counts.get(item.id, 0))


def _edit_doc(company, secretariat_id, *, lock=False):
    company = current_office(company)
    current_office(company, "write")
    doc = _document(company, secretariat_id, lock=lock)
    if not _can_edit(doc):
        frappe.throw("اجازه ویرایش این دبیرخانه را ندارید.", frappe.PermissionError)
    return doc


def _edit_details(doc):
    data = _details(doc)
    data.modified = str(doc.modified)
    data.contact = ({"id": doc.primary_contact, "title": data.primary_contact or "مسئول قبلی",
                     "eligible": valid_contact(doc.company, doc.primary_contact)} if doc.primary_contact else None)
    return data


def get_secretariat_edit(company, secretariat_id):
    return _edit_details(_edit_doc(company, secretariat_id))


def list_edit_people(company, secretariat_id, search, start):
    doc = _edit_doc(company, secretariat_id)
    return searchable_people(doc.company, search, start)


def update_secretariat(company, secretariat_id, modified, title, primary_contact, active):
    _edit_doc(company, secretariat_id)  # Check document permission before locking.
    frappe.db.savepoint("asoud_edit_secretariat")
    try:
        doc = _edit_doc(company, secretariat_id, lock=True)
        current_office(doc.company, "write")
        if str(doc.modified) != modified:
            frappe.throw("اطلاعات این دبیرخانه توسط کاربر دیگری تغییر کرده است. لطفاً اطلاعات جدید را دریافت و تغییرات خود را بررسی کنید.",
                         title="SECRETARIAT_EDIT_CONFLICT")
        title = clean_title(title)
        if doc.active and not active:
            from asoud_erp.services.secretariat_dependencies import require_unused

            require_unused(doc.name)
        if primary_contact and primary_contact != doc.primary_contact and not valid_contact(doc.company, primary_contact):
            frappe.throw("مسئول اصلی باید از پرسنل فعال همین دفتر باشد.")
        if (title, primary_contact or "", active) != (doc.title, doc.primary_contact or "", bool(doc.active)):
            doc.title, doc.primary_contact, doc.active = title, primary_contact or None, int(active)
            with secretariat_edit():
                doc.save(ignore_version=False)
        return _edit_details(doc)
    except Exception:
        frappe.db.rollback(save_point="asoud_edit_secretariat")
        raise


def _add_unit_labels(items, use_branch, *, separate_branches=False):
    if not items:
        return
    by_id = {item.id: item for item in items}
    for item in items:
        item["active"] = bool(item.active)
        item["units"] = []
        if separate_branches:
            item["branches"] = []
    branch_label = "b.branch" if use_branch else "null"
    branch_join = "left join `tabBranch` b on b.name=c.branch and b.company=s.company" if use_branch else ""
    rows = frappe.db.sql(f"""select c.parent, d.department_name as unit_label, {branch_label} as branch_label
        from `tabASOUD Secretariat Coverage` c join `tabASOUD Secretariat` s on s.name=c.parent
        left join `tabDepartment` d on d.name=c.department and d.company=s.company
        {branch_join} where c.parent in %s and c.parenttype='ASOUD Secretariat' and c.parentfield='coverage_items'
        and s.coverage='Selected' order by c.idx, c.name""", (tuple(by_id),), as_dict=True)
    for row in rows:
        if row.unit_label:
            by_id[row.parent]["units"].append(row.unit_label)
        elif row.branch_label:
            by_id[row.parent]["branches" if separate_branches else "units"].append(row.branch_label)
