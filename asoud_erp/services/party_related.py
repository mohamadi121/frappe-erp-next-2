"""Native related master records; Party is an authorization boundary, not a ledger."""

import hashlib
import json
from uuid import UUID

import frappe

from asoud_erp.services import business_permissions as business
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.party_directory import PARTY, page_bounds
from asoud_erp.services.request_access import require_company

SECTIONS = {
    "contacts": ("Contact", ("first_name", "last_name", "designation", "department", "is_primary_contact")),
    "addresses": ("Address", ("address_title", "address_type", "address_line1", "address_line2",
        "city", "state", "country", "pincode", "email_id", "phone", "is_primary_address",
        "is_shipping_address", "disabled")),
    "banks": ("Bank Account", ("account_name", "bank", "iban", "bank_account_no", "is_default", "disabled", "party_type")),
}


def party(company, name, action="read", lock=False):
    business.require(company, 'party.read' if action == 'read' else 'party.manage',
                     business.ACCOUNTS + ('HR Manager',))
    require_company(company)
    doc = frappe.get_doc(PARTY, name)
    if not company or doc.company != company:
        frappe.throw("پرونده در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    doc.check_permission(action)
    return frappe.get_doc(PARTY, name, for_update=True) if lock else doc


def _section(section):
    if section not in SECTIONS:
        frappe.throw("بخش پرونده معتبر نیست.")
    return SECTIONS[section]


def guard_primary(doc, method=None):
    """Authorize native controllers' implicit updates of other primary rows."""
    from frappe.utils import cint

    if doc.doctype == "Bank Account":
        if not cint(doc.is_default) or cint(doc.disabled):
            return
        filters = {field: doc.get(field) for field in
                   ("company", "party_type", "party", "is_company_account")}
        filters.update({"is_default": 1, "disabled": 0, "name": ["!=", doc.name or ""]})
        targets = frappe.get_all(doc.doctype, filters=filters, pluck="name", limit_page_length=0)
    else:
        primary = ("is_primary_contact",) if doc.doctype == "Contact" else ("is_primary_address", "is_shipping_address")
        selected = [field for field in primary if cint(doc.get(field))]
        if not selected:
            return
        links = sorted({(row.link_doctype, row.link_name) for row in doc.get("links") or []})
        # Restrict this extension to Party-related records; unrelated native
        # sales/CRM flows retain their own lifecycle.
        if not any(dt == PARTY for dt, _ in links):
            return
        for dt, name in links:
            frappe.get_doc(dt, name).check_permission("write")
        for dt, name in links:
            frappe.db.get_value(dt, name, "name", for_update=True)
        candidates = set()
        for dt, name in links:
            candidates.update(frappe.get_all("Dynamic Link", filters={"parenttype": doc.doctype,
                "link_doctype": dt, "link_name": name}, pluck="parent", limit_page_length=0))
        targets = frappe.get_all(doc.doctype,
            filters={"name": ["in", sorted(candidates - {doc.name}) or [""]]},
            or_filters=[[field, "=", 1] for field in selected], pluck="name", limit_page_length=0)
    for name in sorted(targets):
        frappe.get_doc(doc.doctype, name).check_permission("write")


def native_permission(doc, user, action="read"):
    """Protect raw Contact/Address APIs and shares through every Party link."""
    from asoud_erp.services.request_access import company_access

    documents = [doc]
    reads = {"read", "select", "print", "export", "report"}
    if action not in reads and not doc.is_new():
        documents.append(doc.get_doc_before_save() or frappe.get_doc(doc.doctype, doc.name))
    for source in documents:
        for link in source.get("links") or []:
            if link.link_doctype != PARTY:
                continue
            profile = frappe.get_doc(PARTY, link.link_name)
            if (not profile.company or not company_access(profile.company, user)
                    or not frappe.has_permission(PARTY, "read" if action in reads else "write", doc=profile, user=user)):
                frappe.throw("اطلاعات مرتبط با این شخص در دسترس نیست.", frappe.PermissionError)


def native_query(doctype, user):
    from asoud_erp.services.request_access import _deny_shared_protected_list

    names = frappe.get_list(PARTY, pluck="name", limit_page_length=0, user=user) if frappe.has_permission(
        PARTY, "read", user=user) else []
    authorized = ",".join(frappe.db.escape(name) for name in names)
    denied = (f"EXISTS (SELECT 1 FROM `tabDynamic Link` party_link WHERE party_link.parenttype = {frappe.db.escape(doctype)} "
              f"AND party_link.parent = `tab{doctype}`.name AND party_link.link_doctype = 'ASOUD Party Profile' "
              + (f"AND party_link.link_name NOT IN ({authorized})" if names else "") + ")")
    _deny_shared_protected_list(doctype, user, denied)
    return f"NOT ({denied})"


def _grant(company, doctype, action, doc=None):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    return bool(frappe.has_permission(doctype, action, doc=doc)
        and (not managed(user) or has_grant(user, company, doctype, action)))


def _bank_party(profile):
    from asoud_erp.api.v1.party import _may_read_bank_details

    if profile.employee or not _may_read_bank_details(profile.company):
        frappe.throw("اطلاعات بانکی از این پرونده قابل دسترسی نیست.", frappe.PermissionError)
    links = [(dt, profile.get(field)) for dt, field in (("Customer", "customer"), ("Supplier", "supplier"))]
    return [(dt, name) for dt, name in links if name and frappe.has_permission(dt, "read", doc=name)]


def _filters(profile, section):
    doctype, _ = _section(section)
    if section == "banks":
        links = _bank_party(profile)
        names = []
        for dt, name in links:
            names.extend(frappe.get_list(doctype, filters={"company": profile.company,
                "party_type": dt, "party": name}, pluck="name", limit_page_length=0))
    else:
        names = frappe.get_all("Dynamic Link", filters={"parenttype": doctype,
            "link_doctype": PARTY, "link_name": profile.name}, pluck="parent", limit_page_length=0)
    return {"name": ["in", names or [""]]}


def list_related(company, name, section, start=0, page_length=30):
    profile = party(company, name)
    start, page_length = page_bounds(start, page_length)
    if section == "categories":
        items, options = [], {}
        for dt, field in (("Customer", "customer"), ("Supplier", "supplier")):
            target = profile.get(field)
            if not target or not _grant(company, dt, "read", target):
                continue
            native = frappe.get_doc(dt, target)
            items.append({"name": target, "party_type": dt, "group": native.get(field + "_group"),
                "modified": str(native.modified), "can_write": _grant(company, dt, "write", native)})
            group_type = dt + " Group"
            options[dt] = frappe.get_list(group_type, filters={"is_group": 0},
                pluck="name", order_by="name asc", limit_page_length=0) if frappe.has_permission(group_type, "read") else []
        return {"items": items[start:start + page_length], "next_start": None, "options": options,
            "allowed_actions": {"read": True, "create": False,
                "write": frappe.has_permission(PARTY, "write", doc=profile) and any(row["can_write"] for row in items)}}
    if section == "history":
        # Never return before/after values from Version (including legacy bank
        # values). Only safe field labels accompany the authorized history.
        items = frappe.get_all("Version", filters={"ref_doctype": PARTY, "docname": name},
            fields=["name", "owner", "creation", "data"], order_by="creation desc, name desc",
            limit_start=start, limit_page_length=page_length + 1)
        version_count = frappe.db.count("Version", {"ref_doctype": PARTY, "docname": name})
        if start <= version_count and len(items) <= page_length:
            items.append(frappe._dict(name=profile.name, owner=profile.owner, creation=profile.creation,
                data='{"changed": [["__created"]]}'))
        actors = dict(frappe.get_all("User", filters={"name": ["in", list({item.owner for item in items}) or [""]]},
            fields=["name", "full_name"], as_list=True, limit_page_length=0))
        labels = {"__created": "ایجاد پرونده", "disabled": "وضعیت پرونده", "display_name": "نام", "roles_text": "ارتباط‌ها",
                  "customer": "ارتباط مشتری", "supplier": "ارتباط تأمین‌کننده", "employee": "ارتباط پرسنلی",
                  "national_id": "شناسه هویتی", "foreign_identifier": "شناسه خارجی",
                  "address_line": "نشانی", "mobile": "شماره تماس", "email": "ایمیل"}
        for item in items:
            try:
                changes = json.loads(item.pop("data") or "{}").get("changed", [])
            except (ValueError, AttributeError):
                changes = []
            item["change_labels"] = sorted({labels.get(change[0], "مشخصات پرونده")
                for change in changes if isinstance(change, list) and change and isinstance(change[0], str)})
            item["actor_name"] = actors.get(item.pop("owner")) or "کاربر ثبت‌کننده"
        return {"items": items[:page_length], "next_start": start + page_length if len(items) > page_length else None,
                "allowed_actions": {"read": True, "create": False, "write": False}}
    doctype, fields = _section(section)
    if not _grant(company, doctype, "read"):
        frappe.throw("مجوز مشاهده این بخش پرونده را ندارید.", frappe.PermissionError)
    filters = _filters(profile, section)
    extra = ("email_id", "phone", "mobile_no") if section == "contacts" else ()
    items = frappe.get_list(doctype, filters=filters, fields=["name", "modified", *fields, *extra],
        order_by="modified desc, name asc", limit_start=start, limit_page_length=page_length + 1)
    options, warnings = {}, []
    sources = {"country": "Country"} if section == "addresses" else {"bank": "Bank"} if section == "banks" else {}
    for key, source in sources.items():
        try:
            options[key] = frappe.get_list(source, pluck="name", order_by="name asc", limit_page_length=0)
        except frappe.PermissionError:
            options[key] = []
            warnings.append("مجوز دریافت یکی از فهرست‌های انتخابی وجود ندارد.")
    if section == "addresses":
        options["address_type"] = (frappe.get_meta("Address").get_field("address_type").options or "").splitlines()
    if section == "banks":
        options["party_type"] = [dt for dt, _ in _bank_party(profile)]
    return {"items": items[:page_length], "next_start": start + page_length if len(items) > page_length else None,
            "options": options, "warnings": warnings,
            "allowed_actions": {"read": True, "create": _grant(company, doctype, "create")
                and frappe.has_permission(PARTY, "write", doc=profile),
                "write": _grant(company, doctype, "write") and frappe.has_permission(PARTY, "write", doc=profile)}}


def save_related(company, name, section, values, record=None, revision=None, request_id=None):
    profile = party(company, name, "write", lock=True)
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            frappe.throw("اطلاعات فرم معتبر نیست.")
    if section == "categories":
        if not isinstance(values, dict) or set(values) != {"party_type", "group"}:
            frappe.throw("نوع ارتباط و گروه معتبر را انتخاب کنید.")
        dt = values["party_type"]
        field = {"Customer": "customer", "Supplier": "supplier"}.get(dt)
        if not field or not record or record != profile.get(field):
            frappe.throw("ارتباط انتخاب‌شده متعلق به این پرونده نیست.", frappe.PermissionError)
        doc = frappe.get_doc(dt, record)
        if not _grant(company, dt, "write", doc):
            frappe.throw("مجوز تغییر گروه طرف‌حساب را ندارید.", frappe.PermissionError)
        for linked in frappe.get_all(PARTY, filters={field: record}, pluck="name", limit_page_length=0):
            source = frappe.get_doc(PARTY, linked)
            require_company(source.company)
            source.check_permission("write")
        group = frappe.get_doc(dt + " Group", values["group"])
        group.check_permission("read")
        if group.is_group:
            frappe.throw("گروه قابل انتخاب بدون زیرگروه را انتخاب کنید.")
        doc = frappe.get_doc(dt, record, for_update=True)
        if not revision or str(doc.modified) != str(revision):
            frappe.throw("رکورد تغییر کرده است؛ آن را دوباره باز کنید.", frappe.TimestampMismatchError)
        doc.set(field + "_group", group.name)
        doc.save()
        return {"name": doc.name, "modified": str(doc.modified)}
    doctype, fields = _section(section)
    extras = {"email_id", "phone", "mobile_no"} if section == "contacts" else set()
    if not isinstance(values, dict) or set(values) - set(fields) - extras:
        frappe.throw("فیلد ارسال‌شده برای این بخش مجاز نیست.")
    if any(not isinstance(value, (str, int, float, type(None))) for value in values.values()):
        frappe.throw("مقدار فیلدهای فرم معتبر نیست.")
    receipt_key = digest = None
    if request_id is not None:
        if record or section not in {"contacts", "addresses"}:
            frappe.throw("شناسه ثبت فقط برای مخاطب یا نشانی جدید پذیرفته می‌شود.")
        try:
            request_id = str(UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            frappe.throw("شناسه درخواست ثبت معتبر نیست.")
        if not _grant(company, doctype, "create"):
            frappe.throw("مجوز ایجاد این رکورد را ندارید.", frappe.PermissionError)
        receipt_key = "party-related-" + hashlib.sha256(json.dumps(
            [frappe.session.user, company, name, section, request_id]).encode()).hexdigest()
        digest = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        saved = frappe.db.get_value("ASOUD API Request", receipt_key,
            ["payload_hash", "status", "response_json"], as_dict=True, for_update=True)
        if saved:
            if saved.payload_hash != digest or saved.status != "Completed":
                frappe.throw("این شناسه درخواست قبلاً با اطلاعات دیگری ثبت شده است.")
            target = json.loads(saved.response_json)["name"]
            if target not in _filters(profile, section)["name"][1]:
                frappe.throw("رکورد ثبت‌شده دیگر متعلق به این پرونده نیست.", frappe.PermissionError)
            current = frappe.get_doc(doctype, target)
            if not _grant(company, doctype, "read", current):
                frappe.throw("مجوز مشاهده نتیجه ثبت را ندارید.", frappe.PermissionError)
            return {"name": current.name, "modified": str(current.modified)}
    if record:
        allowed = _filters(profile, section)["name"][1]
        if record not in allowed:
            frappe.throw("رکورد متعلق به این پرونده نیست.", frappe.PermissionError)
        doc = frappe.get_doc(doctype, record)
        if not _grant(company, doctype, "write", doc):
            frappe.throw("مجوز ویرایش این رکورد را ندارید.", frappe.PermissionError)
        doc = frappe.get_doc(doctype, record, for_update=True)
        if not revision or str(doc.modified) != str(revision):
            frappe.throw("رکورد تغییر کرده است؛ آن را دوباره باز کنید.", frappe.TimestampMismatchError)
        # A shared native Contact/Address must not mutate another office's
        # information through one authorized link.
        for link in doc.get("links") or []:
            linked = frappe.get_doc(link.link_doctype, link.link_name)
            linked.check_permission("write")
            if linked.get("company") and linked.company != company:
                frappe.throw("رکورد مشترک بین دفترها از این فرم قابل ویرایش نیست.", frappe.PermissionError)
    else:
        if not _grant(company, doctype, "create"):
            frappe.throw("مجوز ایجاد این رکورد را ندارید.", frappe.PermissionError)
        doc = frappe.new_doc(doctype)
        if section != "banks":
            doc.append("links", {"link_doctype": PARTY, "link_name": profile.name})
    if section == "contacts":
        values = dict(values)
        if "email_id" in values:
            value = values.pop("email_id")
            remaining = [{"email_id": row.email_id, "is_primary": 0} for row in doc.get("email_ids") or []
                         if not row.is_primary and row.email_id != value]
            doc.set("email_ids", [*remaining, *([{"email_id": value, "is_primary": 1}] if value else [])])
        if "phone" in values or "mobile_no" in values:
            phone = values.pop("phone", doc.get("phone"))
            mobile = values.pop("mobile_no", doc.get("mobile_no"))
            numbers = [{"phone": row.phone, "is_primary_phone": 0, "is_primary_mobile_no": 0}
                       for row in doc.get("phone_nos") or []
                       if not row.is_primary_phone and not row.is_primary_mobile_no
                       and row.phone not in (phone, mobile)]
            for value, key in ((phone, "is_primary_phone"), (mobile, "is_primary_mobile_no")):
                if value:
                    numbers.append({"phone": value, key: 1})
            doc.set("phone_nos", numbers)
    if section == "banks":
        from asoud_erp.api.v1.party import _may_read_bank_details
        from asoud_erp.services import bank_validation
        from asoud_erp.services.bank_reference import banks

        if not _may_read_bank_details(company) or not _grant(company, doctype, "write" if record else "create", doc):
            frappe.throw("مجوز تغییر اطلاعات بانکی را ندارید.", frappe.PermissionError)
        links = _bank_party(profile)
        if not links:
            frappe.throw("ابتدا ارتباط معتبر مشتری یا تأمین‌کننده را تکمیل کنید.")
        target_type = values.pop("party_type", None) or (doc.party_type if record else None)
        targets = {dt: name for dt, name in links}
        if target_type not in targets or (record and target_type != doc.party_type):
            frappe.throw("ارتباط بانکی مشتری یا تأمین‌کننده را صریحاً انتخاب کنید؛ تغییر ارتباط حساب موجود مجاز نیست.")
        frappe.db.get_value(target_type, targets[target_type], "name", for_update=True)
        if not record:
            doc.company, doc.is_company_account = company, 0
            doc.party_type, doc.party = target_type, targets[target_type]
        bank = banks().get(values.get("bank") or doc.bank)
        for field, rule in (("iban", "iban"), ("bank_account_no", "account_number")):
            if field in values:
                value = bank_validation.NORMALIZERS[rule](values[field])
                if value and (error := bank_validation.error_for(rule, value, bank)):
                    frappe.throw(error)
                values[field] = value
                if value and frappe.db.exists(doctype, {"company": company, "party_type": doc.party_type,
                    "party": doc.party, field: value, "name": ["!=", record or ""]}):
                    frappe.throw("این حساب بانکی قبلاً برای همین طرف‌حساب ثبت شده است.")
        doc.flags.ignore_version = True
    doc.update(values)
    doc.save() if record else doc.insert()
    from asoud_erp.services.security_audit import record as audit

    audit("party.bank_change" if section == "banks" else "party.related_change", strict=True,
        company=company, target_type=doctype, target=doc.name,
        details={"profile": profile.name, "changed_fields": sorted(values), "created": not bool(record)})
    if receipt_key:
        # Technical receipt only: business inserts above use native permissions.
        frappe.get_doc({"doctype": "ASOUD API Request", "request_key": receipt_key,
            "method": "asoud_erp.api.v1.party.save_party_related", "payload_hash": digest,
            "status": "Completed", "response_json": json.dumps({"name": doc.name})}).insert(ignore_permissions=True)
    return {"name": doc.name, "modified": str(doc.modified)}


def set_status(company, name, disabled, reason, revision):
    require_roles(("System Manager", "Accounts Manager"))
    profile = party(company, name, "write")
    from asoud_erp.services.personnel_employee import employee_for, profile_revision

    # Match the general form's Employee -> Party lock order.
    if profile.employee:
        employee_for(profile, lock=True).check_permission("write")
    profile = frappe.get_doc(PARTY, name, for_update=True)

    if disabled not in (0, 1, False, True, "0", "1"):
        frappe.throw("وضعیت پرونده معتبر نیست.")
    disabled = int(disabled)
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        frappe.throw("دلیل تغییر وضعیت را بین ۳ تا ۵۰۰ نویسه وارد کنید.")
    if not revision or revision != profile_revision(profile, lock=True):
        frappe.throw("اطلاعات پرونده تغییر کرده است؛ دوباره بازخوانی کنید.", frappe.TimestampMismatchError)
    if disabled and profile.employee and frappe.db.get_value("Employee", profile.employee, "status") == "Active":
        frappe.throw("پرسنل فعال فقط از فرایند پایان همکاری تعیین تکلیف می‌شوند.")
    if disabled:
        if frappe.db.exists("ASOUD Workflow Instance", {"reference_doctype": PARTY,
                "reference_name": name, "status": ["in", ["Running", "Failed"]]}):
            frappe.throw("این شخص گردش کار باز یا نیازمند رسیدگی دارد؛ ابتدا آن را تعیین تکلیف کنید.")
        for doctype, field, target in (("Sales Invoice", "customer", profile.customer),
                                      ("Purchase Invoice", "supplier", profile.supplier)):
            if target and frappe.db.exists(doctype, {"company": company, field: target,
                    "docstatus": 1, "outstanding_amount": ["!=", 0]}):
                frappe.throw("طرف‌حساب دارای سند مالی تسویه‌نشده است؛ ابتدا وابستگی را تعیین تکلیف کنید.")
        for doctype, field, target in (("Sales Order", "customer", profile.customer),
                                      ("Purchase Order", "supplier", profile.supplier)):
            if target and frappe.db.exists(doctype, {"company": company, field: target,
                    "docstatus": 1, "status": ["not in", ["Closed", "Completed", "Cancelled"]]}):
                frappe.throw("طرف‌حساب دارای سفارش باز است؛ ابتدا وابستگی را تعیین تکلیف کنید.")
    if int(profile.disabled or 0) != disabled:
        profile.flags.asoud_party_status = True
        profile.disabled = disabled
        profile.save()
        profile.add_comment("Comment", text=("غیرفعال‌سازی: " if disabled else "فعال‌سازی: ")
            + frappe.utils.escape_html(reason.strip()))
    return {"name": name, "disabled": bool(disabled), "profile_revision": profile_revision(profile)}
