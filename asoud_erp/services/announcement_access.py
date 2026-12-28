"""Audience and lifecycle metadata on native Frappe Note."""

import json

import frappe

PREFIX = "custom_asoud_announcement"
FIELDS = {key: PREFIX + "_" + key for key in ("scope", "company", "department", "roles", "users", "start", "status", "important")}


def ensure_fields():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    definitions = [(PREFIX, "ASOUD Announcement", "Check", {}),
        (FIELDS["scope"], "Announcement Scope", "Select", {"options": "\nCompany\nGlobal"}),
        (FIELDS["company"], "Announcement Company", "Link", {"options": "Company"}),
        (FIELDS["department"], "Announcement Department", "Link", {"options": "Department"}),
        (FIELDS["roles"], "Audience Roles (JSON)", "Small Text", {}),
        (FIELDS["users"], "Audience Users (JSON)", "Small Text", {}),
        (FIELDS["start"], "Publish From", "Datetime", {}),
        (FIELDS["status"], "Publication Status", "Select", {"options": "\nDraft\nPublished\nCancelled"}),
        (FIELDS["important"], "Important Announcement", "Check", {})]
    fields, after = [], "content"
    for name, label, kind, options in definitions:
        fields.append(dict(fieldname=name, label=label, fieldtype=kind, insert_after=after,
                           module="ASOUD ERP", no_copy=1, **options))
        after = name
    create_custom_fields({"Note": fields}, update=True)
    frappe.db.add_index("Note", [PREFIX, FIELDS["status"], FIELDS["start"]], "asoud_note_publication")


def _members(value):
    try:
        rows = json.loads(value) if isinstance(value, str) and value else value or []
    except (ValueError, TypeError):
        rows = None
    if (not isinstance(rows, list) or len(rows) > 200
            or any(not isinstance(row, str) or not row.strip() or len(row) > 140 for row in rows)):
        frappe.throw("فهرست مخاطبان اطلاعیه معتبر نیست.")
    return sorted(set(rows))


def can_manage(doc, action, user=None):
    from asoud_erp.services.communication_access import office
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.system_admin import is_system_admin

    user = user or frappe.session.user
    if is_system_admin(user):
        return True
    company = doc.get(FIELDS["company"])
    return bool(doc.get(FIELDS["scope"]) == "Company" and company and office(user) == company
                and has_grant(user, company, "Note", action))


def validate(doc, method=None):
    from frappe.utils import get_datetime, getdate

    from asoud_erp.services.system_admin import is_system_admin

    previous = doc.get_doc_before_save()
    if previous and previous.public and not previous.get(PREFIX) and not is_system_admin():
        frappe.throw("ویرایش اطلاعیه سراسری فقط برای مدیر کل مجاز است.", frappe.PermissionError)
    if previous and previous.get(PREFIX) and not doc.get(PREFIX):
        frappe.throw("نوع اطلاعیه منتشرشده قابل حذف نیست.", frappe.PermissionError)
    if not doc.get(PREFIX):
        if doc.public and not is_system_admin():
            frappe.throw("انتشار اطلاعیه سراسری فقط برای مدیر کل مجاز است.", frappe.PermissionError)
        return
    action = "create" if doc.is_new() else "write"
    if not can_manage(doc, action) or (previous and previous.get(PREFIX) and not can_manage(previous, "write")):
        frappe.throw("مجوز مدیریت اطلاعیه در این دفتر وجود ندارد.", frappe.PermissionError)
    scope, company, state = (doc.get(FIELDS[key]) for key in ("scope", "company", "status"))
    if scope not in {"Company", "Global"} or state not in {"Draft", "Published", "Cancelled"}:
        frappe.throw("محدوده یا وضعیت انتشار اطلاعیه معتبر نیست.")
    if scope == "Company" and (not company or not frappe.db.exists("Company", company)):
        frappe.throw("دفتر اطلاعیه معتبر نیست.")
    if scope == "Global" and (company or doc.get(FIELDS["department"])):
        frappe.throw("اطلاعیه سراسری نباید به دفتر یا واحد خاص متصل باشد.")
    if state == "Published" and not can_manage(doc, "share"):
        frappe.throw("مجوز انتشار اطلاعیه وجود ندارد.", frappe.PermissionError)
    department = doc.get(FIELDS["department"])
    if department and not frappe.db.exists("Department", {"name": department, "company": company}):
        frappe.throw("واحد مخاطب متعلق به دفتر اطلاعیه نیست.")
    for kind, doctype in (("roles", "Role"), ("users", "User")):
        rows = _members(doc.get(FIELDS[kind]))
        if rows:
            filters = {"name": ["in", rows], "disabled" if kind == "roles" else "enabled": 0 if kind == "roles" else 1}
            valid = set(frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=201))
            if set(rows) != valid or "Guest" in rows:
                frappe.throw("یکی از مخاطبان یا نقش‌های اطلاعیه معتبر و فعال نیست.")
        doc.set(FIELDS[kind], json.dumps(rows, ensure_ascii=False))
    start = doc.get(FIELDS["start"])
    if start and doc.expire_notification_on and get_datetime(start).date() > getdate(doc.expire_notification_on):
        frappe.throw("پایان نمایش اطلاعیه نباید قبل از شروع باشد.")
    # Native login popups are global and bypass audience projections.
    doc.public = doc.notify_on_login = doc.notify_on_every_login = 0


def _audience(user, roles, departments=()):
    esc = frappe.db.escape
    table = "`tabNote`"
    roles_field, users_field, department = (f"{table}.{FIELDS[key]}" for key in ("roles", "users", "department"))
    valid = [f"(COALESCE({field},'')='' OR JSON_VALID({field}))" for field in (roles_field, users_field)]
    checks = [f"(COALESCE({roles_field},'') IN ('','[]') AND COALESCE({users_field},'') IN ('','[]') AND COALESCE({department},'')='')"]
    for field, values in ((users_field, [user]), (roles_field, roles)):
        for value in values:
            checks.append(f"JSON_CONTAINS(IF(JSON_VALID({field}),{field},'[]'),{esc(json.dumps(value))})")
    if departments:
        checks.append(f"{department} IN (" + ",".join(esc(value) for value in departments) + ")")
    return "(" + " AND ".join(valid) + " AND (" + " OR ".join(checks) + "))"


def query(user=None, company=None):
    from frappe.utils import now_datetime, nowdate

    from asoud_erp.services.communication_access import active_user, office
    from asoud_erp.services.office_permission_scope import has_grant, managed, native_roles
    from asoud_erp.services.request_access import company_access

    user = user or frappe.session.user
    if not active_user(user):
        return "1=0"
    table = "`tabNote`"
    today, now = frappe.db.escape(nowdate()), frappe.db.escape(str(now_datetime()))
    expiry = f"(COALESCE({table}.expire_notification_on,'')='' OR {table}.expire_notification_on>={today})"
    if not frappe.db.has_column("Note", PREFIX):
        return f"({table}.public=1 AND {expiry})"
    selected = office(user)
    company = company or selected
    global_audience = _audience(user, frappe.get_roles(user))
    scopes = [f"({table}.{FIELDS['scope']}='Global' AND {global_audience})"]
    if company and company == selected and company_access(company, user) and has_grant(user, company, "Note", "read"):
        departments = frappe.get_all("Employee", filters={"user_id": user, "company": company, "status": "Active"},
                                     pluck="department", limit_page_length=201)
        roles = native_roles(user, company) if managed(user) else frappe.get_roles(user)
        audience = _audience(user, roles, [value for value in departments if value])
        scopes.append(f"({table}.{FIELDS['scope']}='Company' AND {table}.{FIELDS['company']}={frappe.db.escape(company)} AND {audience})")
    return (f"({expiry} AND ((COALESCE({table}.{PREFIX},0)=0 AND {table}.public=1) OR "
            f"({table}.{PREFIX}=1 AND {table}.{FIELDS['status']}='Published' AND "
            f"({table}.{FIELDS['start']} IS NULL OR {table}.{FIELDS['start']}<={now}) AND (" + " OR ".join(scopes) + "))))")


def visible(doc, user=None, company=None):
    return bool(frappe.db.sql("SELECT name FROM `tabNote` WHERE name=%s AND " + query(user, company), doc.name))


def permission(doc, user=None, permission_type=None, ptype=None):
    if not doc.get(PREFIX):
        return None
    action = ptype or permission_type or "read"
    allowed = (visible(doc, user) or can_manage(doc, "write", user)) if action in {"read", "select", "print", "email", "export", "report"} else can_manage(doc, action, user)
    if not allowed:
        frappe.throw("دسترسی به اطلاعیه در این دفتر مجاز نیست.", frappe.PermissionError)
    return None


def raw_query(user=None):
    from asoud_erp.services.communication_access import office
    from asoud_erp.services.office_permission_scope import has_grant
    from asoud_erp.services.request_access import _deny_shared_protected_list
    from asoud_erp.services.system_admin import is_system_admin

    user = user or frappe.session.user
    if not frappe.db.has_column("Note", PREFIX) or is_system_admin(user):
        return ""
    visible_clause = query(user)
    company = office(user)
    if company and has_grant(user, company, "Note", "write"):
        visible_clause = ("(" + visible_clause + f" OR (`tabNote`.{FIELDS['scope']}='Company' AND "
                          f"`tabNote`.{FIELDS['company']}={frappe.db.escape(company)}))")
    clause = f"(COALESCE(`tabNote`.{PREFIX},0)=0 OR " + visible_clause + ")"
    _deny_shared_protected_list("Note", user, "NOT " + clause)
    return clause


def listing(limit=50, start=0, company=None):
    from frappe.utils import strip_html

    limit, start = max(1, min(50, int(limit))), max(0, int(start))
    scoped = frappe.db.has_column("Note", PREFIX)
    extra = ",".join(FIELDS.values()) if scoped else "name AS legacy_name"
    rows = frappe.db.sql("SELECT name,title,content,modified,expire_notification_on," + extra +
        " FROM `tabNote` WHERE " + query(company=company) + " ORDER BY modified DESC,name DESC LIMIT %s OFFSET %s",
        (limit, start), as_dict=True)
    names = [row.name for row in rows]
    read = set(frappe.get_all("Note Seen By", filters={"parent": ["in", names], "parenttype": "Note", "user": frappe.session.user},
                              pluck="parent", group_by="parent", limit_page_length=51)) if names else set()
    if names:
        read.update(frappe.get_all("Notification Log", filters={"document_type": "Note", "document_name": ["in", names],
            "for_user": frappe.session.user, "read": 1}, pluck="document_name", group_by="document_name", limit_page_length=51))
    return [{"name": row.name, "title": row.title, "summary": strip_html(row.content or "")[:280],
             "date": str(row.modified), "expires_on": str(row.expire_notification_on or ""),
             "company": row.get(FIELDS["company"]) or "", "scope": row.get(FIELDS["scope"]) or "Global",
             "important": bool(row.get(FIELDS["important"])), "read": row.name in read} for row in rows]


def apply(doc, payload):
    import html

    from frappe.utils import get_datetime, getdate

    from asoud_erp.services.communication_access import office

    allowed = {"title", "content", "expire_on", "company", "scope", "department", "roles", "users", "starts_on", "status", "important"}
    if not frappe.db.has_column("Note", PREFIX):
        frappe.throw("تنظیمات اطلاعیه‌ها هنوز به‌روزرسانی نشده است.")
    if not isinstance(payload, dict) or set(payload) - allowed:
        frappe.throw("اطلاعات اطلاعیه معتبر نیست.")
    creating = doc.is_new()
    if "title" in payload:
        title = payload['title']
        if not isinstance(title, str) or not 3 <= len(title.strip()) <= 140:
            frappe.throw("عنوان اطلاعیه باید بین ۳ تا ۱۴۰ نویسه باشد.")
        doc.title = title.strip()
    if "content" in payload:
        content = payload['content']
        if not isinstance(content, str) or len(content) > 20000:
            frappe.throw("متن اطلاعیه معتبر نیست یا بیش از حد طولانی است.")
        doc.content = html.escape(content.strip()).replace("\n", "<br>")
    doc.set(PREFIX, 1)
    defaults = {"scope": "Company", "company": office(frappe.session.user), "status": "Published", "important": 0}
    for key in ("scope", "company", "department", "status", "important"):
        if key in payload or creating:
            value = payload.get(key, defaults.get(key))
            if key == "important":
                if str(value).lower() not in {"0", "1", "true", "false"}:
                    frappe.throw("درجه اهمیت اطلاعیه معتبر نیست.")
                value = int(str(value).lower() in {"1", "true"})
            doc.set(FIELDS[key], value)
    if doc.get(FIELDS["scope"]) == "Global":
        doc.set(FIELDS["company"], None)
    for key in ("roles", "users"):
        if key in payload or creating:
            doc.set(FIELDS[key], json.dumps(_members(payload.get(key)), ensure_ascii=False))
    try:
        if "starts_on" in payload:
            doc.set(FIELDS["start"], get_datetime(payload['starts_on']) if payload['starts_on'] else None)
        if "expire_on" in payload:
            doc.expire_notification_on = getdate(payload['expire_on']) if payload['expire_on'] else None
    except (ValueError, TypeError, OverflowError):
        frappe.throw("تاریخ شروع یا پایان اطلاعیه معتبر نیست.")
    return doc


def detail(name):
    from frappe.utils import strip_html

    if not isinstance(name, str) or not frappe.db.exists("Note", name):
        frappe.throw("اطلاعیه در دسترس نیست.", frappe.PermissionError)
    doc = frappe.get_doc("Note", name)
    if not visible(doc):
        frappe.throw("اطلاعیه در دسترس نیست.", frappe.PermissionError)
    return {"name": doc.name, "title": doc.title, "content": strip_html(doc.content or ""),
            "revision": str(doc.modified), "important": bool(doc.get(FIELDS["important"]))}


def mark_read(name):
    if not isinstance(name, str) or not frappe.db.exists("Note", name):
        frappe.throw("اطلاعیه در دسترس نیست.", frappe.PermissionError)
    doc = frappe.get_doc("Note", name, for_update=True)
    if not visible(doc):
        frappe.throw("اطلاعیه در دسترس نیست.", frappe.PermissionError)
    user = frappe.session.user
    if not any(row.user == user for row in doc.seen_by):
        row = doc.append("seen_by", {"user": user})
        row.db_insert()
    return {"name": name, "read": True}
