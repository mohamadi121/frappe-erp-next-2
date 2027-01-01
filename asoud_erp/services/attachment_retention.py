"""Attachment retention on native File records; no separate blob store or ACL."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import frappe

REQUEST = "ASOUD Workflow Request"
POLICY = "asoud_attachment_policy"
DELETED = "asoud_attachment_deleted"
DENIED = "دسترسی به این پیوست مجاز نیست."
_binding = ContextVar("attachment_binding", default=None)


@contextmanager
def authorized_binding(file):
    """Only a domain service which already authorized both records may bind."""
    token = _binding.set(file)
    try:
        yield
    finally:
        _binding.reset(token)


def ensure_fields():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields({"File": [
        {"fieldname": POLICY, "label": "Attachment origin policy", "fieldtype": "Long Text",
         "hidden": 1, "read_only": 1, "no_copy": 1},
        {"fieldname": DELETED, "label": "Attachment removed", "fieldtype": "Check",
         "default": "0", "hidden": 1, "read_only": 1, "no_copy": 1},
    ]}, update=True)


def policy(file):
    try:
        value = json.loads(file.get(POLICY) or "{}")
        return value if isinstance(value, dict) else {"invalid": True}
    except (ValueError, TypeError):
        return {"invalid": True}


def valid_temporary(file, company, form, revision, owner, scope):
    origin = policy(file)
    return (not origin.get("invalid") and not file.get(DELETED)
            and origin.get("temporary") is True and not origin.get("entry_name")
            and origin.get("company") == company and origin.get("form") == form
            and origin.get("revision") == revision and origin.get("owner") == owner
            and file.owner == owner and bool(file.is_private)
            and not file.attached_to_doctype and not file.attached_to_name
            and file.attached_to_field == scope
            and str(file.file_url or "").startswith("/private/files/"))


def read_content(file, maximum=10 * 1024 * 1024):
    url = file.file_url or ""
    if not url.startswith("/private/files/"):
        frappe.throw("مسیر فایل خصوصی معتبر نیست.")
    root = Path(frappe.get_site_path("private", "files")).resolve()
    path = Path(file.get_full_path()).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        frappe.throw("محتوای فایل در محل مجاز پیدا نشد.")
    if path.stat().st_size > maximum:
        frappe.throw("حجم فایل بیش از حد مجاز است.")
    with path.open("rb") as source:
        content = source.read(maximum + 1)
    if not content or len(content) > maximum:
        frappe.throw("محتوای فایل خالی یا بیش از حد مجاز است.")
    return content


def capture(request, fields, values, entries):
    """Monotonic confidentiality, captured before references can be removed."""
    from asoud_erp.services.request_serializer import hidden_file_urls

    hidden = hidden_file_urls(values, fields, False)
    files = {row.name: row for row in frappe.get_all(
        "File", filters={"name": ["in", [entry["name"] for entry in entries]]},
        fields=["name", "file_url", "attached_to_doctype", "attached_to_name", "attached_to_field", POLICY],
        limit_page_length=0)} if entries else {}
    for entry in entries:
        file = files.get(entry["name"])
        if file is None:
            # Missing blobs/rows may be unlinked by the authorized request editor.
            continue
        if file.attached_to_doctype != REQUEST or file.attached_to_name != request.name:
            frappe.throw(DENIED, frappe.PermissionError)
        original = policy(file)
        if original.get("invalid"):
            frappe.throw(DENIED, frappe.PermissionError)
        original.setdefault("company", request.company)
        original.setdefault("parent", request.name)
        original.setdefault("scope", entry.get("scope") or "general")
        original.setdefault("field", file.attached_to_field)
        original["sensitive"] = bool(original.get("sensitive") or file.file_url in hidden)
        original.setdefault("entry", entry)
        frappe.db.set_value("File", file.name, POLICY, json.dumps(original, ensure_ascii=False), update_modified=False)


def denied(file, user=None, *, include_deleted=True):
    from asoud_erp.services import request_access, request_access_policy

    original = policy(file)
    if original.get("invalid") or file.attached_to_field == "asoud_request_detached" or (include_deleted and file.get(DELETED)):
        return True
    if original.get("company") and not request_access.company_access(original["company"], user):
        return True
    if original.get("form") and not file.attached_to_doctype and not file.attached_to_name:
        # Native REST/Desk and download must enforce the same live form/entry
        # permission as the domain API; File owner alone is not authorization.
        if (user or frappe.session.user) != frappe.session.user:
            return True  # Never evaluate session-based form grants as another user.
        from asoud_erp.api.v1.forms import _entry_file_refs, _register_allowed, _upload_scope, revision
        from asoud_erp.services.form_schema import migrate_schema

        try:
            if original.get("temporary") is True:
                form = frappe.get_doc("ASOUD Form", original["form"])
                rev = revision(form)
                candidate = file
                if not include_deleted and file.get(DELETED):
                    candidate = frappe._dict(file.as_dict() if hasattr(file, "as_dict") else file)
                    candidate[DELETED] = 0
                return (form.disabled or not valid_temporary(candidate, form.company, form.name,
                    rev.name, frappe.session.user, _upload_scope(form))
                    or not _register_allowed(form, migrate_schema(json.loads(rev.schema_json)), action="submit"))
            if not original.get("entry_name") or file.owner != frappe.session.user:
                return True
            entry = frappe.get_doc("ASOUD Form Entry", original["entry_name"])
            if (entry.owner != file.owner or entry.company != original.get("company")
                    or entry.revision != original.get("revision")
                    or not request_access.form_entry_file_permission(entry.name, user, "read")):
                return True
            rev = frappe.get_doc("ASOUD Form Revision", entry.revision)
            if rev.form != original["form"]:
                return True
            if entry.reference_name and (entry.reference_doctype != REQUEST
                    or request_access.request_level(frappe.get_doc(REQUEST, entry.reference_name), user=user)
                    != request_access_policy.FULL):
                return True
            from asoud_erp.services.workflow_submission_source import values

            schema, submitted = values(entry)
            return file.name not in _entry_file_refs(schema, submitted)
        except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError, ValueError, TypeError):
            return True
    if str(file.attached_to_field or "").startswith("asoud_form_") and not file.attached_to_doctype:
        return True  # Legacy staged locator without verifiable origin.
    if file.attached_to_doctype != REQUEST:
        return False
    if not file.attached_to_name or not frappe.db.exists(REQUEST, file.attached_to_name):
        return True
    request = frappe.get_doc(REQUEST, file.attached_to_name)
    if original.get("parent") and (original["parent"] != request.name or original.get("company") != request.company):
        return True
    level = request_access.request_level(request, user=user)
    if level == request_access_policy.FULL:
        return False
    if level == request_access_policy.NONE or original.get("sensitive"):
        return True
    from asoud_erp.api.v1.workflow_request import _fields_by_name, confidential_fields, effective_values
    from asoud_erp.services.request_serializer import hidden_file_urls

    fields = confidential_fields(request.name, _fields_by_name(request.workflow_definition))
    return file.file_url in hidden_file_urls(effective_values(request.name), fields, False)


def aliases_denied(file, user=None, *, api=False, include_deleted=True):
    """A permissive File row cannot unlock another row's protected bytes."""
    from asoud_erp.services.native_bank_reports import bank_report_file_denied
    from asoud_erp.services.request_access import file_permission, guarded_file_denied, hr_file_denied

    form = getattr(frappe.local, "form_dict", None) or {}
    request = getattr(frappe.local, "request", None)
    bound_correspondence = (file.attached_to_doctype == "ASOUD Internal Communication"
        and request is not None and request.path == file.file_url and form.get("fid") == file.name
        and file_permission(file, user, "read") is True)
    rows = [file]
    if file.is_private and file.file_url:
        rows += frappe.get_all(
            "File", filters={"name": ["!=", file.name]},
            or_filters=[["file_url", "=", file.file_url], ["thumbnail_url", "=", file.file_url]],
            fields=["name", "file_url", "is_private", "owner", "attached_to_doctype", "attached_to_name",
                    "attached_to_field", POLICY, DELETED], limit_page_length=0)
    from asoud_erp.services import certificate_access
    from asoud_erp.services.request_access import certificate_permission

    for row in rows:
        # A removed sibling still owns its confidentiality and parent policy,
        # but removing its reference must not tombstone an authorized live alias.
        # Never clear the selected row's deletion state for an ordinary read.
        if row.get(DELETED) and (row.name != file.name or not include_deleted):
            row = frappe._dict(row.as_dict() if hasattr(row, "as_dict") else row)
            row[DELETED] = 0
        row.doctype = "File"
        same_request_api = (api and row.attached_to_doctype == file.attached_to_doctype == REQUEST
                            and row.attached_to_name == file.attached_to_name)
        if same_request_api and row.attached_to_field == certificate_access.FIELD:
            same_request_api = certificate_permission(frappe.get_doc(REQUEST, row.attached_to_name), user)
        if (denied(row, user) or guarded_file_denied(row, user) or hr_file_denied(row, user)
                or bank_report_file_denied(row, user)
                or (not (bound_correspondence and row.name != file.name
                         and row.attached_to_doctype == "ASOUD Internal Communication")
                    and not same_request_api
                    and file_permission(row, user, "read") is False)):
            return True
    return False


def guard(file):
    previous = file.get_doc_before_save() if not file.is_new() else None
    if file.is_new():
        if file.get(POLICY) or file.get(DELETED):
            frappe.throw(DENIED, frappe.PermissionError)
        if file.file_url and (frappe.db.exists("File", {"file_url": file.file_url, "is_private": 1})
                or frappe.db.exists("File", {"thumbnail_url": file.file_url, "is_private": 1})):
            frappe.throw("برای اتصال به سند دیگر، فایل را دوباره بارگذاری کنید.", frappe.PermissionError)
    elif previous and (previous.is_private or previous.get(POLICY)):
        protected = ("owner", "is_private", "file_url", "file_name", "file_size", "content_hash", POLICY, DELETED)
        if not file.flags.ignore_permissions:
            protected += ("thumbnail_url",)
        if _binding.get() is not file:
            protected += ("attached_to_doctype", "attached_to_name", "attached_to_field")
        if any(previous.get(key) != file.get(key) for key in protected):
            # Domain services bind files with explicit db writes after their own checks.
            frappe.throw("تغییر مالک، محل اتصال یا محرمانگی فایل از این مسیر مجاز نیست.", frappe.PermissionError)


def remove(names):
    from asoud_erp.services import security_audit

    for name in names:
        file = frappe.get_doc("File", name)
        original = policy(file)
        if file.attached_to_doctype != REQUEST or not original.get("parent"):
            frappe.throw(DENIED, frappe.PermissionError)
        original["deleted_by"] = frappe.session.user
        original["deleted_on"] = str(frappe.utils.now_datetime())
        frappe.db.set_value("File", name, {DELETED: 1, POLICY: json.dumps(original, ensure_ascii=False)})
        security_audit.record("attachment.remove", target_type="File", target=name,
                              company=original.get("company"), details={"record": original["parent"]}, strict=True)


def restore(request, names, limits, active, *, check_only=False):
    from asoud_erp.services import security_audit
    from asoud_erp.services.request_attachments import MAX_TOTAL_BYTES
    from asoud_erp.services.workflow_attachment_content import content_matches_extension, safe_filename

    result = []
    for name in sorted(set(names)):
        file = frappe.get_doc("File", name, for_update=not check_only)
        original = policy(file)
        if (file.attached_to_doctype != REQUEST or file.attached_to_name != request.name
                or original.get("parent") != request.name or original.get("company") != request.company
                or not file.is_private or not isinstance(original.get("entry"), dict)
                or original["entry"].get("name") != file.name
                or original["entry"].get("file_url") != file.file_url
                or (original.get("field") or "") != (file.attached_to_field or "")
                or aliases_denied(file, api=True, include_deleted=False)):
            frappe.throw(DENIED, frappe.PermissionError)
        if not file.get(DELETED):
            if any(row["name"] == name for row in active):
                continue
            frappe.throw(DENIED, frappe.PermissionError)
        content = read_content(file, limits["max_bytes"])
        try:
            safe_filename(file.file_name)
        except ValueError:
            frappe.throw("نام فایل برای بازیابی معتبر نیست.")
        suffix = Path(file.file_name).suffix.lower()
        if suffix.lstrip(".") not in limits["extensions"] or not content_matches_extension(content, suffix):
            frappe.throw("فایل قابل بازیابی نیست؛ نوع یا محتوای آن معتبر نیست.")
        result.append({**original["entry"], "size": len(content)})
    if len(active) + len(result) > limits["max_files"] or sum(
            int(row.get("size") or 0) for row in active + result) > MAX_TOTAL_BYTES:
        frappe.throw("تعداد یا مجموع حجم پیوست‌ها بیش از حد مجاز است.")
    if check_only:
        return result
    for row in result:
        frappe.db.set_value("File", row["name"], DELETED, 0)
        security_audit.record("attachment.restore", target_type="File", target=row["name"],
                              company=request.company, details={"record": request.name}, strict=True)
    return result


def has_references(file, *, exclude_task=None):
    """Conservative check of existing attachment-bearing records and histories."""
    for doctype, fields in (
        ('ASOUD Form Entry', ('values_json',)),
        ('ASOUD Workflow Request', ('attachments_json', 'values_json')),
        ('ASOUD Workflow Task', ('draft_json', 'response_json')),
        ('ASOUD Workflow Activity', ('change_json', 'comment')),
        ('ASOUD Personnel Record', ('native_name', 'native_secondary', 'versions_json', 'payload')),
        ('Comment', ('content',)),
        ('Version', ('data',)),
    ):
        columns = [field for field in fields if frappe.get_meta(doctype).has_field(field)]
        conditions = ['(LOCATE(%s, COALESCE(`' + field + '`,\'\'))>0 OR '
                      'LOCATE(%s, COALESCE(`' + field + '`,\'\'))>0)' for field in columns]
        args = tuple(value for _ in columns for value in (file.name, file.file_url or file.name))
        where = '(' + ' OR '.join(conditions) + ')'
        if doctype == 'ASOUD Workflow Task' and exclude_task:
            where += ' AND name!=%s'
            args += (exclude_task,)
        if conditions and frappe.db.sql('SELECT name FROM `tab' + doctype + '` WHERE ' + where + ' LIMIT 1', args):
            return True
    return False


def discard_pending(file, doctype, parent, fields, company, *, check_only=False):
    """Release only an explicitly selected, owner-held, unreferenced upload."""
    from asoud_erp.services import security_audit

    if (file.owner != frappe.session.user or not file.is_private
            or file.attached_to_doctype != doctype or file.attached_to_name != parent
            or file.attached_to_field not in fields
            or not str(file.file_url or "").startswith("/private/files/")
            or policy(file).get("invalid") or policy(file).get("entry_name")):
        return False
    if file.get(DELETED):
        return not check_only
    if (aliases_denied(file) or has_references(file)
            or frappe.db.exists("File", {"file_url": file.file_url, "name": ["!=", file.name]})
            or frappe.db.exists("File", {"thumbnail_url": file.file_url, "name": ["!=", file.name]})):
        return False
    if not check_only:
        frappe.db.set_value("File", file.name, DELETED, 1)
        security_audit.record("attachment.remove", target_type="File", target=file.name,
                              company=company, details={"record": parent}, strict=True)
    return True


def _temporary_candidates(cutoff):
    # Keyset batches keep retained early rows from starving later candidates.
    cursor = None
    while True:
        after = ' AND (creation>%s OR (creation=%s AND name>%s))' if cursor else ''
        args = (cutoff, *cursor) if cursor else (cutoff,)
        rows = frappe.db.sql("""SELECT name, creation, asoud_attachment_policy FROM `tabFile`
            WHERE is_private=1 AND COALESCE(attached_to_name,'')='' AND COALESCE(attached_to_doctype,'')=''
              AND COALESCE(asoud_attachment_deleted,0)=0 AND creation<%s
              AND JSON_VALID(asoud_attachment_policy)
              AND JSON_EXTRACT(asoud_attachment_policy,'$.temporary')=true""" + after +
            ' ORDER BY creation,name LIMIT 100', args, as_dict=True)
        if not rows:
            return
        cursor = (rows[-1].creation, rows[-1].creation, rows[-1].name)
        yield from rows
        if len(rows) < 100:
            return


def expire_temporary():
    """Opt-in daily quarantine; retain original bytes and audit, never purge."""
    from frappe.utils import add_days, get_datetime, now_datetime

    from asoud_erp.services import security_audit

    days = frappe.conf.get('asoud_attachment_temporary_days')
    if days is None:
        return
    days = int(days)
    if not 7 <= days <= 365:
        frappe.throw('مهلت فایل موقت باید بین ۷ تا ۳۶۵ روز باشد.')
    cutoff = add_days(now_datetime(), -days)
    for row in _temporary_candidates(cutoff):
        frappe.db.savepoint('expire_temporary_file')
        try:
            origin = policy(row)
            form = origin.get('form')
            if not form or not frappe.db.exists('ASOUD Form', form):
                continue  # Unproven legacy ownership needs human review.
            parent = frappe.get_doc('ASOUD Form', form, for_update=True)
            file = frappe.get_doc('File', row.name, for_update=True)
            origin = policy(file)
            if (file.get(DELETED) or file.attached_to_doctype or file.attached_to_name
                    or not file.is_private or origin.get('temporary') is not True or origin.get('entry_name')
                    or origin.get('form') != parent.name or origin.get('company') != parent.company
                    or origin.get('owner') != file.owner or get_datetime(origin.get('restored_on') or file.creation) >= get_datetime(cutoff)):
                continue
            if frappe.db.exists('File', {'file_url': file.file_url, 'name': ['!=', file.name]}):
                continue
            if has_references(file):
                continue
            origin.update(expired=True, deleted_on=str(now_datetime()), deleted_by='scheduler')
            frappe.db.set_value('File', file.name, {DELETED: 1, POLICY: json.dumps(origin)})
            security_audit.record('attachment.expire', target_type='File', target=file.name,
                                  company=parent.company, details={'retained': True}, strict=True)
        except Exception:
            frappe.db.rollback(save_point='expire_temporary_file')
            frappe.log_error(title='Temporary attachment quarantine failed', message=row.name)
