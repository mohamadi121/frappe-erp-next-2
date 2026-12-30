"""Personnel documents: metadata, version chain, financial filter and references.

A document is an ``ASOUD Personnel Record`` pointing at a private File. Replaced
Files stay, listed in ``versions_json``. Documents of other modules are listed as
read-only references and downloaded through the endpoint that owns them.
"""

import base64
import json
from datetime import date

import frappe
from frappe.utils import getdate, now

from asoud_erp.services.personnel_contract import validate_record
from asoud_erp.services.personnel_file import document_status

RECORD = "ASOUD Personnel Record"
FINANCIAL = "Financial"
DENIED = "برای مشاهدهٔ مدارک مالی مجوز ندارید."
EXPIRY_STATES = {"valid": "valid", "expiring": "near_expiry", "expired": "expired", "no_expiry": "none"}
PERSIAN_ERRORS = {
    "Record must be an object": "اطلاعات مدرک معتبر نیست.",
    "Invalid record kind": "نوع سابقه معتبر نیست.",
    "Title is required (maximum 140 characters)": "عنوان الزامی و حداکثر ۱۴۰ نویسه است.",
    "Notes exceed 5000 characters": "توضیحات بیش از ۵۰۰۰ نویسه است.",
    "Invalid document category": "دسته‌بندی مدرک معتبر نیست.",
    "Document number is too long": "شماره مدرک بیش از حد طولانی است.",
    "Expiry date must not be before the issue date": "تاریخ انقضا نباید پیش از تاریخ صدور باشد.",
    "File exceeds size limit": "حجم فایل بیشتر از ۵ مگابایت است.",
    "File must be between 1 byte and 5 MB": "فایل باید حداکثر ۵ مگابایت و غیرخالی باشد.",
    "Only JPEG, PNG and PDF documents are accepted": "فقط فایل JPEG، PNG و PDF پذیرفته می‌شود.",
}
FORM_SOURCES = {
    # reference_doctype: (source, label, module, endpoint, category)
    "ASOUD Hiring Order": ("hiring_order", "حکم استخدام", "hiring_orders", "print_hiring_order", "Employment"),
    "ASOUD Salary Change Order": ("salary_change_order", "حکم تغییر حقوق", "salary_change_orders",
                                  "print_salary_change_order", FINANCIAL),
    "ASOUD Employment Certificate": ("employment_certificate", "گواهی اشتغال به کار", "employment_certificates",
                                     "get_certificate", "Employment"),
    "ASOUD Personnel Introduction Letter": ("introduction_letter", "معرفی‌نامه", "personnel_introduction_letters",
                                            "get_letter", "Employment"),
}
SLIP_LIMIT = 36


def can_see_financial(company: str, user: str | None = None) -> bool:
    """The existing financial grant of the personnel file (``personnel._financial_manager``)."""
    from asoud_erp.api.v1.personnel import _financial_manager

    user = user or frappe.session.user
    if user == frappe.session.user:
        return bool(_financial_manager(company))
    from asoud_erp.services.office_permission_scope import has_grant, managed

    if not {"System Manager", "HR Manager"}.intersection(frappe.get_roles(user)):
        return False
    return user == "Administrator" or not managed(user) or all(
        has_grant(user, company, "ASOUD Party Profile", "read", level=level) for level in (0, 1))


def _content(file) -> bytes:
    content = file.get_content()
    return content.encode() if isinstance(content, str) else content


def versions_of(value) -> list[dict]:
    try:
        rows = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("file")] if isinstance(rows, list) else []


# ---------------------------------------------------------------- writing

def validate_payload(payload, record_name: str | None = None) -> dict:
    """``validate_record`` plus the document fields. An update may omit ``file``."""
    try:
        raw = json.loads(payload) if isinstance(payload, str) else payload
        if not isinstance(raw, dict) or raw.get("kind") != "document":
            return validate_record(raw)
        data = dict(raw)
        if data.get("issue_date"):
            date.fromisoformat(data["issue_date"])
            data.setdefault("date", data["issue_date"])
        kept = {}
        if record_name and not data.get("file"):
            record = frappe.db.get_value(RECORD, record_name, ["native_name", "kind"], as_dict=True)
            if record and record.kind == "document" and record.native_name:
                data["file"] = base64.b64encode(_content(frappe.get_doc("File", record.native_name))).decode()
        if data.get("document_category") == "Training":
            # The shared record contract predates this category.
            data["document_category"], kept["document_category"] = "Other", "Training"
        clean = validate_record(data)
        issued = data.get("issue_date")
        if issued and data.get("expiry_date") and date.fromisoformat(data["expiry_date"]) < date.fromisoformat(issued):
            frappe.throw(PERSIAN_ERRORS["Expiry date must not be before the issue date"])
    except (ValueError, TypeError) as exc:
        frappe.throw(PERSIAN_ERRORS.get(str(exc), "تاریخ یا فایل مدرک معتبر نیست."))
    if "document_type" in raw:
        kept["document_type"] = str(raw["document_type"] or "").strip()
        if len(kept["document_type"]) > 140:
            frappe.throw("نوع مدرک بیش از حد طولانی است.")
    if "issue_date" in raw:
        kept["issue_date"] = raw["issue_date"] or ""
    return {**clean, **kept}


def apply_fields(doc, data: dict) -> None:
    """The fields ``personnel_native.link_record`` does not set; absent keys stay as stored."""
    if data.get("kind") != "document":
        return
    if data.get("document_category") == FINANCIAL and not can_see_financial(doc.company):
        frappe.throw(DENIED, frappe.PermissionError)
    if "document_category" in data:
        doc.document_category = data["document_category"] or None
    for field in ("document_type", "issue_date"):
        if field in data:
            doc.set(field, data[field] or None)


def save_update(doc, person, data: dict, expected_revision: str) -> None:
    """Replaces ``update_native`` for documents: a new File only when the bytes change."""
    from asoud_erp.services import personnel_native as native_service

    if doc.kind != "document":
        native_service.update_native(doc, person, data, expected_revision)
        return
    require_document_read(doc, person)
    docs = native_service.native_documents(doc, person, lock=True)
    if native_service.revision(doc, docs) != expected_revision:
        frappe.throw("سابقه تغییر کرده است؛ پیش از ذخیره دوباره بارگذاری کنید.", frappe.TimestampMismatchError)
    native = docs[0]
    if base64.b64decode(data["file"]) != _content(native):
        native, _secondary = native_service.create_native(person, data)
    native_service.link_record(doc, native, doc.native_secondary, data)
    apply_fields(doc, data)
    doc.save(ignore_permissions=True)


def track_version(doc) -> None:
    """Controller hook: whichever path repoints a document keeps the old File in the chain."""
    before = doc.get_doc_before_save()
    if (not before or doc.kind != "document" or before.native_doctype != "File"
            or not before.native_name or before.native_name == doc.native_name):
        return
    rows = versions_of(before.versions_json)
    rows.append({"file": before.native_name, "replaced_on": now(), "replaced_by": frappe.session.user})
    doc.versions_json = json.dumps(rows, ensure_ascii=False)


def backfill_versions() -> None:
    """Rebuild chains of documents replaced before the chain existed, from their Version rows.

    Only fills an empty ``versions_json``; no File or record is changed otherwise.
    """
    records = {row.name: row for row in frappe.get_all(
        RECORD, filters={"kind": "document", "native_doctype": "File"},
        fields=["name", "versions_json", "native_name", "party"], limit_page_length=0)
        if not row.versions_json}
    if not records:
        return
    chains = {}
    for version in frappe.get_all("Version", filters={"ref_doctype": RECORD, "docname": ["in", list(records)]},
                                  fields=["docname", "data", "creation", "owner"], order_by="creation asc",
                                  limit_page_length=0):
        for change in json.loads(version.data or "{}").get("changed") or []:
            if change[0] == "native_name" and change[1] and change[1] != records[version.docname].native_name:
                chains.setdefault(version.docname, []).append(
                    {"file": change[1], "replaced_on": str(version.creation), "replaced_by": version.owner})
    for name, rows in chains.items():
        party = frappe.db.get_value("ASOUD Party Profile", records[name].party, "employee")
        rows = [row for row in rows if frappe.db.exists("File", {
            "name": row["file"], "attached_to_doctype": "Employee", "attached_to_name": party})]
        if rows:
            frappe.db.set_value(RECORD, name, "versions_json", json.dumps(rows, ensure_ascii=False),
                                update_modified=False)


# ---------------------------------------------------------------- reading and access

def require_document_read(doc, person) -> None:
    if doc.kind == "document" and doc.get("document_category") == FINANCIAL and not can_see_financial(person.company):
        frappe.throw(DENIED, frappe.PermissionError)
    if doc.kind == 'document' and doc.get('document_category') == FINANCIAL:
        from asoud_erp.services.security_audit import admin_read

        admin_read(RECORD, doc.name, company=person.company, category='personnel_financial')



def _financial_records(employee: str) -> list:
    profiles = frappe.get_all("ASOUD Party Profile", filters={"employee": employee}, pluck="name")
    if not profiles:
        return []
    return frappe.get_all(RECORD, filters={"party": ["in", profiles], "kind": "document",
                                           "document_category": FINANCIAL},
                          fields=["name", "company", "native_name", "versions_json"], limit_page_length=0)


def _record_files(record) -> set:
    return {record.native_name, *(row["file"] for row in versions_of(record.versions_json))} - {None, ""}


def file_denied(file_doc, user: str | None = None) -> bool:
    """A File (any version, any alias of its bytes) of a financial document the user may not see."""
    user = user or frappe.session.user
    if user == "Administrator":
        return False
    attached = {(file_doc.attached_to_doctype, file_doc.attached_to_name, file_doc.name)}
    if file_doc.is_private and file_doc.file_url:
        attached.update((row.attached_to_doctype, row.attached_to_name, row.name) for row in frappe.get_all(
            "File", filters={"file_url": file_doc.file_url, "is_private": 1, "attached_to_doctype": "Employee"},
            fields=["name", "attached_to_doctype", "attached_to_name"], limit_page_length=0))
    for doctype, employee, name in attached:
        if doctype != "Employee" or not employee:
            continue
        for record in _financial_records(employee):
            if name not in _record_files(record):
                continue
            if not can_see_financial(record.company, user):
                return True
            from asoud_erp.services.security_audit import admin_read

            admin_read('File', file_doc.name, company=record.company, user=user, category='personnel_financial')
    return False


def require_file_read(file_doc, person) -> None:
    """For ``native:File:`` downloads of a personnel file."""
    if file_doc.doctype != "File" or can_see_financial(person.company):
        return
    hidden = set()
    for record in _financial_records(person.employee):
        hidden |= _record_files(record)
    if file_doc.name in hidden or (hidden and file_doc.file_url in frappe.get_all(
            "File", filters={"name": ["in", sorted(hidden)]}, pluck="file_url")):
        frappe.throw(DENIED, frappe.PermissionError)


def visible_records(person, records: list) -> list:
    """Filter ``personnel_detail`` records: hidden financial documents and old versions."""
    if getattr(person, "native_subject", None):
        return records
    rows = frappe.get_all(RECORD, filters={"party": person.name, "company": person.company, "kind": "document"},
                          fields=["name", "document_category", "native_name", "versions_json"], limit_page_length=0)
    see = can_see_financial(person.company)
    hidden = set()
    for row in rows:
        old = {entry["file"] for entry in versions_of(row.versions_json)}
        hidden.update(f"native:File:{name}" for name in old)
        if not see and row.document_category == FINANCIAL:
            hidden.update({row.name, f"native:File:{row.native_name}"})
    return [row for row in records if row["name"] not in hidden]


def _files(names) -> dict:
    if not names:
        return {}
    return {row.name: row for row in frappe.get_all(
        "File", filters={"name": ["in", sorted(names)]},
        fields=["name", "file_name", "file_url", "owner", "creation"], limit_page_length=0)}


def _full_names(users) -> dict:
    users = sorted({user for user in users if user})
    if not users:
        return {}
    return {row.name: row.full_name or row.name for row in frappe.get_all(
        "User", filters={"name": ["in", users]}, fields=["name", "full_name"], limit_page_length=0)}


def _version_rows(record, files, names) -> list:
    return [{
        "id": f"native:File:{entry['file']}",
        "filename": files[entry["file"]].file_name,
        "uploaded_by": names.get(files[entry["file"]].owner, ""),
        "uploaded_on": str(files[entry["file"]].creation),
        "replaced_on": entry.get("replaced_on") or "",
        "replaced_by": names.get(entry.get("replaced_by"), ""),
    } for entry in reversed(versions_of(record.versions_json)) if entry["file"] in files]


def _row(identifier, title, today, *, category="", document_type="", number="", issued="", expiry="",
         filename="", notes="", uploaded_by="", uploaded_on="", created="", versions=(), source="personnel",
         source_label="مدرک پرسنلی", read_only=False, download=None) -> dict:
    status = document_status(expiry, today)
    return {"id": identifier, "title": title, "category": category, "document_type": document_type,
            "document_number": number, "issue_date": str(issued or "")[:10], "expiry_date": str(expiry or ""),
            "status": status, "expiry_state": EXPIRY_STATES[status], "filename": filename, "notes": notes,
            "uploaded_by": uploaded_by, "uploaded_on": str(uploaded_on or ""), "created": str(created or ""),
            "access_level": "financial" if category == FINANCIAL else "normal", "versions": list(versions),
            "source": source, "source_label": source_label, "read_only": read_only, "download": download}


def _call(method: str, **args) -> dict:
    return {"method": method, "args": args}


def _own_download(name: str) -> dict:
    return _call("asoud_erp.api.v1.personnel.get_record", name=name)


def record_details(doc, data: dict) -> dict:
    """Extra keys for ``get_record``."""
    if doc.kind != "document":
        return data
    versions = versions_of(doc.versions_json)
    files = _files({doc.native_name, *(row["file"] for row in versions)} - {None})
    names = _full_names([*(row.owner for row in files.values()), *(row.get("replaced_by") for row in versions)])
    current = files.get(doc.native_name)
    return {**data, "document_type": doc.get("document_type") or "",
            "issue_date": str(doc.get("issue_date") or doc.record_date or ""),
            "expiry_state": EXPIRY_STATES[document_status(doc.get("expiry_date"), getdate())],
            "access_level": "financial" if doc.get("document_category") == FINANCIAL else "normal",
            "uploaded_by": names.get(current.owner, "") if current else "",
            "uploaded_on": str(current.creation) if current else "",
            "created": str(doc.creation), "versions": _version_rows(doc, files, names)}


def list_documents(person, employee, today) -> list[dict]:
    """The documents tab. The caller has authorised the person and the record read."""
    see = can_see_financial(person.company)
    records = [] if getattr(person, "native_subject", None) else frappe.get_all(
        RECORD, filters={"party": person.name, "company": person.company, "kind": "document"},
        fields=["name", "title", "record_date", "issue_date", "document_type", "document_category",
                "document_number", "expiry_date", "notes", "native_doctype", "native_name", "versions_json",
                "creation"],
        order_by="record_date desc, creation desc", limit_page_length=0)
    linked = set()
    for record in records:
        if record.native_doctype == "File":
            linked |= _record_files(record)
    files = _files(linked)
    names = _full_names([*(row.owner for row in files.values()),
                         *(entry.get("replaced_by") for r in records for entry in versions_of(r.versions_json))])
    rows, hidden_urls = [], set()
    for record in records:
        if record.document_category == FINANCIAL and not see:
            hidden_urls.update(files[name].file_url for name in _record_files(record) if name in files)
            continue
        current = files.get(record.native_name) if record.native_doctype == "File" else None
        rows.append(_row(
            record.name, record.title, today, category=record.document_category or "",
            document_type=record.document_type or "", number=record.document_number or "",
            issued=record.issue_date or record.record_date, expiry=record.expiry_date,
            filename=current.file_name if current else "", notes=record.notes or "",
            uploaded_by=names.get(current.owner, "") if current else "",
            uploaded_on=current.creation if current else "", created=record.creation,
            versions=_version_rows(record, files, names), download=_own_download(record.name)))
    if not employee:
        return rows
    attached = [file for file in frappe.get_all(
        "File", filters={"attached_to_doctype": "Employee", "attached_to_name": employee.name, "is_private": 1},
        fields=["name", "file_name", "file_url", "attached_to_field", "owner", "creation"],
        order_by="creation desc", limit_page_length=0)
        if file.name not in linked and file.attached_to_field != "image" and file.file_url != employee.image
        and file.file_url not in hidden_urls]
    owners = _full_names([file.owner for file in attached])
    for file in attached:
        identifier = f"native:File:{file.name}"
        rows.append(_row(identifier, file.file_name, today, issued=file.creation, filename=file.file_name,
                         uploaded_by=owners.get(file.owner, ""), uploaded_on=file.creation, created=file.creation,
                         source="attachment", source_label="پیوست پرسنل", read_only=True,
                         download=_own_download(identifier)))
    return rows + references(employee, today, see)


# ---------------------------------------------------------------- read-only references

def references(employee, today, see_financial: bool) -> list[dict]:
    rows = [*_contract_references(employee, today), *_form_references(employee, today, see_financial),
            *_workflow_certificates(employee, today), *_order_references(employee, today, see_financial)]
    if see_financial:
        rows += _payslip_references(employee, today)
    return sorted(rows, key=lambda row: row["issue_date"], reverse=True)


def _reference(source, name, title, today, *, label, **values) -> dict:
    return _row(f"ref:{source}:{name}", title, today, source=source, source_label=label, read_only=True, **values)


def _contract_references(employee, today):
    from asoud_erp.api.v1 import personnel, personnel_file

    if not personnel.can_read_personnel_contract(employee.company, employee.user_id):
        return
    for item in personnel_file._contracts(employee, today):
        if item["docstatus"] != 1:
            continue
        offices = personnel_file._contract_offices(item["name"])
        if offices and offices != {employee.company}:
            continue
        file = item["file"]
        yield _reference(
            "contract", item["name"], "قرارداد کار", today, label="قرارداد", category="Employment",
            number=item["number"] or "", issued=item["start_date"] or item["creation"],
            expiry=item["end_date"] or "", filename=file["filename"] if file else "", created=item["creation"],
            download=_call("asoud_erp.api.v1.personnel_file.get_contract_file",
                           contract=item["name"]) if file else None)


def _form_references(employee, today, see_financial):
    """Issued orders, certificates and letters, for the roles their own endpoint accepts."""
    from asoud_erp.api.v1 import salary_change_orders
    from asoud_erp.services.erp_documents import has_roles

    hr = ("System Manager", "HR Manager", "HR User")
    allowed = []
    for doctype, source in FORM_SOURCES.items():
        roles = salary_change_orders.VIEW_ROLES if source[0] == "salary_change_order" else hr
        if (source[4] != FINANCIAL or see_financial) and has_roles(roles, employee.company):
            allowed.append(doctype)
    if not allowed:
        return
    for entry in frappe.get_all(
            "ASOUD Form Entry", filters={"company": employee.company, "reference_doctype": ["in", allowed],
                                         "values_json": ["like", f"%{employee.name}%"]},
            fields=["name", "reference_doctype", "reference_name", "values_json", "creation"],
            order_by="creation desc", limit_page_length=0):
        try:
            data = json.loads(entry.values_json or "{}")
        except ValueError:
            continue
        if data.get("employee") != employee.name or str(data.get("status", "")).lower() != "final":
            continue
        source, title, module, endpoint, category = FORM_SOURCES[entry.reference_doctype]
        # Orders are addressed by the entry, certificates and letters by their own id.
        name = entry.name if source.endswith("order") else data.get("name") or entry.name
        number = str(data.get("number") or "")
        yield _reference(
            source, name, title, today, label=title, category=category, number="" if number == "—" else number,
            issued=data.get("issue_date") if str(data.get("issue_date") or "")[:2] == "20" else entry.creation,
            created=entry.creation, download=_call(f"asoud_erp.api.v1.{module}.{endpoint}", name=name))


def _workflow_certificates(employee, today):
    from asoud_erp.api.v1.workflow_request import REQUEST_DOCTYPE, _certificate_file
    from asoud_erp.services.form_execution.certificate_issue import number_of
    from asoud_erp.services.request_access import certificate_permission

    for row in frappe.get_all(
            REQUEST_DOCTYPE, filters={"company": employee.company, "requester_employee": employee.name,
                                      "native_doctype": "File", "native_status": "Created"},
            fields=["name", "owner", "company", "creation", "native_name"], limit_page_length=0):
        if not certificate_permission(row):
            continue
        file = _certificate_file(row.name)
        if not file or file.name != row.native_name:
            continue
        yield _reference(
            "certificate", row.name, "گواهی اشتغال به کار", today, label="خروجی گردش کار", category="Employment",
            number=number_of(file.file_name or ""), issued=file.creation, filename=file.file_name or "",
            created=row.creation, download=_call("asoud_erp.api.v1.workflow_request.get_certificate", name=row.name))


def _order_references(employee, today, see_financial):
    """Native HRMS orders have no file of their own; ``download`` is null."""
    sources = [("Employee Promotion", "promotion", "حکم ارتقا", "promotion_date", "Employment"),
               ("Employee Transfer", "transfer", "حکم انتقال", "transfer_date", "Employment")]
    if see_financial:
        sources.append(("Salary Structure Assignment", "salary_assignment", "حکم حقوقی", "from_date", FINANCIAL))
    for doctype, source, title, day, category in sources:
        if not frappe.db.exists("DocType", doctype) or not frappe.has_permission(doctype, "read"):
            continue
        for row in frappe.get_list(doctype, filters={"employee": employee.name, "docstatus": 1},
                                   fields=["name", day, "creation"], limit_page_length=0):
            yield _reference(source, row.name, title, today, label="احکام", category=category,
                             issued=row.get(day), created=row.creation)


def _payslip_references(employee, today):
    from asoud_erp.services.office_permission_scope import has_grant, managed

    user = frappe.session.user
    own = employee.user_id == user
    if not own and managed(user) and not has_grant(user, employee.company, "Salary Slip", "read"):
        return
    if not own and not frappe.has_permission("Salary Slip", "read"):
        return
    for slip in frappe.get_all("Salary Slip", filters={"employee": employee.name, "company": employee.company,
                                                       "docstatus": 1},
                               fields=["name", "start_date", "end_date", "creation"], order_by="start_date desc",
                               limit_page_length=SLIP_LIMIT):
        download = (_call("asoud_erp.api.v1.hr_self_service.get_my_salary_slip", name=slip.name) if own else
                    _call("frappe.utils.print_format.download_pdf", doctype="Salary Slip", name=slip.name))
        yield _reference("salary_slip", slip.name, "فیش حقوقی", today, label="حقوق و دستمزد",
                         category=FINANCIAL, issued=slip.end_date, created=slip.creation, download=download)
