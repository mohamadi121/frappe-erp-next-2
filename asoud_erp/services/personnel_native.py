"""Translate the mobile contract to native HRMS/Frappe documents.

ASOUD Personnel Record is a compatibility reference and presentation metadata.
Times, scores and file contents are read from the native document on every read.
Legacy JSON is retained for explicit migration, never silently reinterpreted.
Callers must authorize the party before using this internal service.
"""
import base64
import hashlib
import html
import json
from pathlib import PurePosixPath

import frappe
from frappe.utils import get_datetime, strip_html

from asoud_erp.services.personnel_contract import PARTY_PORTRAIT_FIELD
from asoud_erp.services.personnel_employee import EMPLOYEE_FIELD_LABELS, EMPLOYEE_FIELDS, employee_for
from asoud_erp.services.personnel_file import ATTENDANCE_LABELS, LOG_TYPE_LABELS

NATIVE_TYPES = {"attendance": "Employee Checkin", "evaluation": "Appraisal",
                "photo": "File", "document": "File", "history": "Comment"}

EXTERNAL_TYPES = {"Employee Checkin": "attendance", "Attendance": "attendance",
                  "Appraisal": "evaluation", "File": "document", "Comment": "history", "Version": "history"}


def record_access(person, native_type=None, action='read', *, linked=True):
    from asoud_erp.services.office_permission_scope import hr_subject_access

    resource = 'ASOUD Personnel Record'
    if (linked or native_type in {None, 'File', 'Comment', 'Version'}) and not hr_subject_access(
        person.company, person.employee, resource, action
    ):
        return False
    if native_type in {'Attendance', 'Employee Checkin', 'Appraisal'}:
        return hr_subject_access(person.company, person.employee, native_type, action)
    return True


def require_record_access(person, native_type=None, action='read', *, linked=True):
    if not record_access(person, native_type, action, linked=linked):
        frappe.throw('برای این عملیات روی سابقهٔ پرسنلی در این دفتر مجوز ندارید.', frappe.PermissionError)


def external_id(doctype, name):
    return f"native:{doctype}:{name}"


def external_owner(identifier):
    _, doctype, name = identifier.split(":", 2)
    if doctype not in EXTERNAL_TYPES:
        frappe.throw("این نوع سابقهٔ پرسنلی پشتیبانی نمی‌شود.")
    native = frappe.get_doc(doctype, name)
    if doctype == "File":
        employee = native.attached_to_name if native.attached_to_doctype == "Employee" else None
    elif doctype == "Comment":
        employee = native.reference_name if native.reference_doctype == "Employee" else None
    elif doctype == "Version":
        employee = native.docname if native.ref_doctype == "Employee" else None
    else:
        employee = native.employee
    if not employee:
        frappe.throw("این سابقه به پرسنلی متصل نیست.", frappe.PermissionError)
    return native, employee


def _personnel_content(native):
    from asoud_erp.services import security_audit
    from asoud_erp.services.attachment_retention import read_content

    limit = 5 * 1024 * 1024
    if int(native.file_size or 0) > limit:
        frappe.throw("حجم پیوست بیشتر از حد دریافت در برنامه است.")
    content = read_content(native, limit)
    if not content or len(content) > limit:
        frappe.throw("حجم پیوست معتبر نیست.")
    security_audit.record("file.download", target_type="File", target=native.name)
    return content


def read_external(native, include_file=True):
    kind = EXTERNAL_TYPES[native.doctype]
    data = {"kind": kind, "title": native.name, "date": str(native.creation)[:10], "notes": "",
            "_id": external_id(native.doctype, native.name), "_revision": str(native.modified),
            "_can_edit": False, "_native_doctype": native.doctype, "_native_name": native.name}
    if native.doctype == "Employee Checkin":
        timestamp = get_datetime(native.time)
        data.update(date=timestamp.date().isoformat(), log_type=native.log_type,
                    title=f"{LOG_TYPE_LABELS.get(native.log_type, 'تردد')} {timestamp:%H:%M}")
    elif native.doctype == "Attendance":
        label = ATTENDANCE_LABELS.get(native.status, native.status)
        data.update(date=str(native.attendance_date), title=label, status=native.status, status_label=label,
                    late_entry=bool(native.late_entry), early_exit=bool(native.early_exit),
                    in_time=str(native.in_time) if native.in_time else None,
                    out_time=str(native.out_time) if native.out_time else None)
    elif native.doctype == "Appraisal":
        data.update(title=native.appraisal_cycle, date=str(native.start_date),
                    score=appraisal_score(native), appraisal_cycle=native.appraisal_cycle)
    elif native.doctype == "Comment":
        data.update(title="یادداشت پرسنلی", notes=strip_html(native.content or ""))
    elif native.doctype == "Version":
        changes = json.loads(native.data or "{}").get("changed", [])
        fields = {field for field, *_ in changes if field in EMPLOYEE_FIELDS.values()}
        # Only field labels are shown; values (bank, payroll) never leave the Version JSON.
        labels = sorted({EMPLOYEE_FIELD_LABELS.get(field, field) for field in fields})
        data.update(title="تغییر اطلاعات پرسنلی", notes="، ".join(labels))
    else:
        data.update(title=native.file_name, filename=native.file_name,
                    kind="photo" if native.attached_to_field == "image" else "document")
        if include_file:
            if not native.is_private or not str(native.file_url).startswith("/private/files/"):
                frappe.throw("پیوست پرسنلی باید فایل خصوصی باشد.")
            content = _personnel_content(native)
            data["file"] = base64.b64encode(content).decode()
    return data


def appraisal_score(native):
    """Percent, or ``None`` for a draft nobody has scored; a submitted zero is a real score."""
    if native.docstatus != 1 and not native.total_score:
        return None
    return float(native.total_score or 0) * 20


def external_records(person, linked):
    if not person.get("employee"):
        return []
    employee = employee_for(person)
    rows = []
    for doctype in EXTERNAL_TYPES:
        if not frappe.db.exists("DocType", doctype) or not record_access(person, doctype, linked=False):
            continue
        if doctype == "File":
            filters = {"attached_to_doctype": "Employee", "attached_to_name": employee.name, "is_private": 1}
        elif doctype == "Comment":
            filters = {"reference_doctype": "Employee", "reference_name": employee.name, "comment_type": "Comment"}
        elif doctype == "Version":
            filters = {"ref_doctype": "Employee", "docname": employee.name}
        else:
            filters = {"employee": employee.name}
            if doctype in {"Attendance", "Appraisal"}:
                filters.update(company=person.company, docstatus=["!=", 2])
        for name in frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=0):
            if (doctype, name) in linked:
                continue
            data = read_external(frappe.get_doc(doctype, name), include_file=False)
            rows.append({"name": data["_id"], "kind": data["kind"],
                         "title": data["title"], "record_date": data["date"],
                         **{key: data[key] for key in ("status", "status_label", "late_entry", "early_exit")
                            if key in data}})
    return rows


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def require_hrms():
    if "hrms" not in frappe.get_installed_apps():
        frappe.throw("ماژول منابع انسانی راه‌اندازی نشده است.")


def evaluation_context(person, cycle_name):
    require_hrms()
    if not cycle_name:
        frappe.throw("دوره ارزیابی تعریف‌شده برای این پرسنل را انتخاب کنید.")
    cycle = frappe.get_doc("Appraisal Cycle", cycle_name)
    if cycle.company != person.company or cycle.status == "Completed":
        frappe.throw("دوره ارزیابی انتخاب‌شده برای این دفتر در دسترس نیست.")
    if cycle.kra_evaluation_method != "Manual Rating":
        frappe.throw("ارزیابی دوره‌های هدف‌محور باید در ماژول منابع انسانی ثبت شود.")
    assignments = [row for row in cycle.appraisees if row.employee == person.employee]
    if len(assignments) != 1 or not assignments[0].appraisal_template:
        frappe.throw("برای این پرسنل در دوره انتخاب‌شده قالب ارزیابی تعیین کنید.")
    template = frappe.get_doc("Appraisal Template", assignments[0].appraisal_template)
    if (len(template.goals) != 1 or float(template.goals[0].per_weightage) != 100
            or template.rating_criteria):
        frappe.throw("این قالب چند معیار دارد؛ ارزیابی را در ماژول منابع انسانی تکمیل کنید.")
    return cycle, template


def options(person):
    employee_for(person)
    require_hrms()
    cycles = []
    for name in frappe.get_all("Appraisal Cycle", filters={"company": person.company,
            "status": ["!=", "Completed"], "kra_evaluation_method": "Manual Rating"}, pluck="name"):
        cycle = frappe.get_doc("Appraisal Cycle", name)
        rows = [r for r in cycle.appraisees if r.employee == person.employee and r.appraisal_template]
        if len(rows) != 1:
            continue
        template = frappe.get_doc("Appraisal Template", rows[0].appraisal_template)
        if len(template.goals) == 1 and float(template.goals[0].per_weightage) == 100 and not template.rating_criteria:
            cycles.append({"name": name, "template": template.name,
                           "start_date": str(cycle.start_date), "end_date": str(cycle.end_date)})
    return {"appraisal_cycles": cycles}


def create_native(person, data):
    kind = data["kind"]
    employee = None if kind == "photo" and not person.employee else employee_for(person, lock=True)
    secondary = None
    if kind == "attendance":
        require_hrms()
        docs = []
        for field, log_type in (("start", "IN"), ("end", "OUT")):
            docs.append(frappe.get_doc({"doctype": "Employee Checkin", "employee": employee.name,
                "time": f"{data['date']} {data[field]}", "log_type": log_type}).insert(ignore_permissions=True))
        native, secondary = docs[0], docs[1].name
    elif kind == "evaluation":
        cycle, template = evaluation_context(person, data.get("appraisal_cycle"))
        if frappe.db.exists("Appraisal", {"employee": employee.name, "appraisal_cycle": cycle.name,
                                          "docstatus": ["!=", 2]}):
            frappe.throw("برای این پرسنل در این دوره ارزیابی ثبت شده است.")
        native = frappe.get_doc({"doctype": "Appraisal", "employee": employee.name,
            "company": employee.company, "appraisal_cycle": cycle.name,
            "appraisal_template": template.name, "start_date": cycle.start_date,
            "end_date": cycle.end_date, "rate_goals_manually": 1})
        native.set_kras_and_rating_criteria()
        native.goals[0].score = data["score"] / 20
        native.insert(ignore_permissions=True)
    elif kind in {"photo", "document"}:
        raw = base64.b64decode(data["file"], validate=True)
        suffix = ".pdf" if raw.startswith(b"%PDF-") else ".png" if raw.startswith(b"\x89PNG") else ".jpg"
        filename = PurePosixPath(str(data.get("filename") or "attachment").replace("\\", "/")).name
        # Force the validated content type, including for misleading supplied extensions.
        filename = PurePosixPath(filename).stem + suffix
        from asoud_erp.services.workflow_attachment_content import content_matches_extension, valid_filename

        if not valid_filename(filename) or not content_matches_extension(raw, suffix):
            frappe.throw("نام یا محتوای فایل معتبر نیست.")
        native = frappe.get_doc({"doctype": "File", "file_name": filename,
            "content": raw, "is_private": 1,
            "attached_to_doctype": "Employee" if employee else "ASOUD Party Profile",
            "attached_to_name": employee.name if employee else person.name,
            "attached_to_field": ("image" if employee else PARTY_PORTRAIT_FIELD)
            if kind == "photo" else None}).insert(ignore_permissions=True)
        if kind == "photo" and employee:
            employee.image = native.file_url
            employee.save(ignore_permissions=True)
    else:
        native = frappe.get_doc({"doctype": "Comment", "comment_type": "Comment",
            "reference_doctype": "Employee", "reference_name": employee.name,
            "content": html.escape(data.get("notes") or data["title"]).replace("\n", "<br>")
        }).insert(ignore_permissions=True)
    return native, secondary


def link_record(doc, native, secondary, data):
    doc.native_doctype = native.doctype
    doc.native_name = native.name
    doc.native_secondary = secondary
    doc.title = data["title"]
    doc.record_date = data["date"]
    # Display-only annotations have no equivalent on a Checkin or File.
    doc.notes = data.get("notes", "") if data["kind"] != "history" else ""
    if data["kind"] == "document":
        doc.document_category = data.get("document_category") or None
        doc.document_number = str(data.get("document_number") or "").strip() or None
        doc.expiry_date = data.get("expiry_date") or None


def native_documents(doc, person, lock=False):
    if doc.native_doctype != NATIVE_TYPES.get(doc.kind):
        frappe.throw("ارجاع این سابقه معتبر نیست.")
    native = frappe.get_doc(doc.native_doctype, doc.native_name, for_update=lock)
    if doc.kind == "photo" and native.attached_to_doctype == "ASOUD Party Profile":
        if (native.attached_to_name != person.name
                or native.attached_to_field != PARTY_PORTRAIT_FIELD or not native.is_private):
            frappe.throw("این تصویر به پروندهٔ پرسنلی انتخاب‌شده تعلق ندارد.", frappe.PermissionError)
        return [native]
    employee = employee_for(person)
    docs = [native]
    if doc.kind == "attendance":
        if not doc.native_secondary:
            frappe.throw("ثبت خروج این حضور یافت نشد.")
        docs.append(frappe.get_doc("Employee Checkin", doc.native_secondary, for_update=lock))
    for item in docs:
        if item.doctype == "File":
            valid = item.attached_to_doctype == "Employee" and item.attached_to_name == employee.name
        elif item.doctype == "Comment":
            valid = item.reference_doctype == "Employee" and item.reference_name == employee.name
        else:
            valid = item.employee == employee.name
            if item.doctype == "Appraisal":
                valid = valid and item.company == employee.company
        if not valid:
            frappe.throw("این سابقه متعلق به این پرسنل نیست.", frappe.PermissionError)
    return docs


def revision(doc, docs):
    return fingerprint([str(doc.modified), *[[d.doctype, d.name, str(d.modified)] for d in docs]])


def editable(doc, docs):
    if doc.kind == "attendance":
        start, end = (get_datetime(d.time) for d in docs)
        return (not any(d.attendance for d in docs) and start.date() == end.date()
                and start < end and docs[0].log_type == "IN" and docs[1].log_type == "OUT")
    if doc.kind == "evaluation":
        native = docs[0]
        return (native.docstatus == 0 and native.rate_goals_manually and len(native.goals) == 1
                and float(native.goals[0].per_weightage) == 100 and not native.self_ratings
                and frappe.db.get_value("Appraisal Cycle", native.appraisal_cycle, "status") != "Completed")
    return doc.kind in {"document", "photo", "history"}


def read_record(doc, person, manager=False, include_file=True):
    if not doc.get("native_name"):
        data = json.loads(doc.payload)
        data.pop("_update", None)
        data.pop("_record_update", None)
        return {**data, "_id": doc.name, "_revision": str(doc.modified),
                "_can_edit": False, "_legacy": True}
    docs = native_documents(doc, person)
    native = docs[0]
    data = {"kind": doc.kind, "title": doc.title, "date": str(doc.record_date), "notes": doc.notes or "",
            "_id": doc.name, "_revision": revision(doc, docs), "_can_edit": bool(manager and editable(doc, docs)),
            "_native_doctype": native.doctype, "_native_name": native.name}
    if doc.kind == "attendance":
        start, end = (get_datetime(d.time) for d in docs)
        data.update(date=start.date().isoformat(), start=start.strftime("%H:%M"), end=end.strftime("%H:%M"))
        # The mobile form only represents same-day IN/OUT pairs.
        if start.date() != end.date() or start >= end or native.log_type != "IN" or docs[1].log_type != "OUT":
            data["_can_edit"] = False
    elif doc.kind == "evaluation":
        data.update(score=appraisal_score(native), appraisal_cycle=native.appraisal_cycle,
                    appraisal_template=native.appraisal_template)
    elif doc.kind in {"photo", "document"}:
        data["filename"] = native.file_name
        if doc.kind == "document":
            data.update(document_category=doc.get("document_category") or "",
                        document_number=doc.get("document_number") or "",
                        expiry_date=str(doc.get("expiry_date") or ""))
        if include_file:
            if not native.is_private or not str(native.file_url).startswith("/private/files/"):
                frappe.throw("پیوست پرسنلی باید فایل خصوصی باشد.")
            content = _personnel_content(native)
            data["file"] = base64.b64encode(content).decode()
    else:
        data["notes"] = strip_html(native.content or "")
    return data


def update_native(doc, person, data, expected_revision):
    docs = native_documents(doc, person, lock=True)
    if revision(doc, docs) != expected_revision:
        frappe.throw("سابقه تغییر کرده است؛ پیش از ذخیره دوباره بارگذاری کنید.", frappe.TimestampMismatchError)
    if not editable(doc, docs):
        frappe.throw("این سابقه از این فرم قابل ویرایش نیست.")
    native = docs[0]
    if doc.kind == "attendance":
        for item, key in zip(docs, ("start", "end")):
            item.time = f"{data['date']} {data[key]}"
            item.save(ignore_permissions=True)
    elif doc.kind == "evaluation":
        if data.get("appraisal_cycle") != native.appraisal_cycle:
            frappe.throw("دوره ارزیابی قابل تغییر نیست.")
        evaluation_context(person, native.appraisal_cycle)
        native.goals[0].score = data["score"] / 20
        native.save(ignore_permissions=True)
    elif doc.kind in {"photo", "document"}:
        # Keep the previous File for audit/recovery; never overwrite shared bytes.
        native, _ = create_native(person, data)
    else:
        native.content = html.escape(data.get("notes") or data["title"]).replace("\n", "<br>")
        native.save(ignore_permissions=True)
    link_record(doc, native, doc.native_secondary, data)
    doc.save(ignore_permissions=True)
