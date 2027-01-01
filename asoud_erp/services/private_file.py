import re
import shutil
from pathlib import Path
from uuid import uuid4

import frappe
from frappe.core.doctype.file.file import File
from frappe.utils import cint

from asoud_erp.services.communication_access import COMMUNICATION, file_access, guard_file, related_file
from asoud_erp.services.directive_access import file_permission as directive_file_permission
from asoud_erp.services.native_bank_reports import bank_report_file_denied
from asoud_erp.services.request_access import file_permission, guarded_file_denied, hr_file_denied


def _local_url(url):
    return bool(url and url.startswith(("/files/", "/private/files/")))


def _correspondence_url(url):
    if not _local_url(url):
        return False
    # Recognize the reserved locator even if a concurrent native hash lookup
    # sees a newly committed correspondence File; include older paths.
    if url.startswith(("/private/files/asoud-correspondence-", "/files/asoud-correspondence-",
                       "/private/files/asoud-mailbox-", "/files/asoud-mailbox-")):
        return True
    # Directives share the communication doctype but own their attachment
    # policy, including moving pending report files to workflow tasks. Inspect
    # every alias so a directive cannot hide a correspondence-owned locator.
    return bool(frappe.db.sql("""SELECT f.name FROM `tabFile` f
        LEFT JOIN `tabASOUD Internal Communication` c ON c.name=f.attached_to_name
        WHERE f.file_url=%s AND f.attached_to_doctype=%s
          AND COALESCE(c.communication_type,'')!='Directive' LIMIT 1""", (url, COMMUNICATION)))


class ASOUDPrivateFile(File):
    """Keep standard storage; apply request authorization to the download route."""

    def has_permission(self, permtype="read", *, debug=False, user=None):
        if permtype in ("read", "select") and not self.flags.ignore_permissions:
            from asoud_erp.services.attachment_retention import aliases_denied

            if aliases_denied(self, user):
                return False
            if (file_access(self, user, permtype) is False
                    or directive_file_permission(self, user, permtype) is False
                    or hr_file_denied(self, user) or bank_report_file_denied(self, user)):
                return False
        return super().has_permission(permtype, debug=debug, user=user)

    def before_insert(self):
        from asoud_erp.services.attachment_retention import guard

        guard(self)
        content = self.get("content")
        protected = {"ASOUD Workflow Request", "ASOUD Workflow Task", "ASOUD Form Entry",
                     "ASOUD Internal Communication", "Salary Structure Assignment"}
        sensitive = self.attached_to_doctype in protected | {"Contract", "ASOUD Personnel Record"} or (
            self.attached_to_doctype == "Employee" and self.attached_to_field != "image")
        if sensitive and not cint(self.is_private):
            frappe.throw("پیوست این رکورد باید خصوصی باشد.", frappe.PermissionError)
        request = getattr(frappe.local, "request", None)
        path = getattr(request, "path", "") or ""
        native_upload = (path.startswith(("/api/resource/File", "/api/v1/resource/File", "/api/v2/document/File"))
                         or path.endswith(("/upload_file", "/frappe.handler.upload_file", "/frappe.client.insert",
                                           "/frappe.client.insert_many")))
        if (not self.is_folder and self.attached_to_doctype in {
                "ASOUD Workflow Request", "ASOUD Workflow Task", "ASOUD Form Entry"}
                and (native_upload or not self.flags.ignore_permissions)):
            # A native File insert cannot update request references or reserve
            # the task/form budget atomically. Use the existing domain upload.
            frappe.throw("پیوست را از عملیات مجاز همان رکورد بارگذاری کنید.", frappe.PermissionError)
        if (not self.is_folder and sensitive and not content
                and (native_upload or not self.flags.ignore_permissions)):
            frappe.throw("بارگذاری پیوست باید با محتوای فایل انجام شود.", frappe.PermissionError)
        if content and self.is_private and (not self.attached_to_doctype or self.attached_to_doctype in protected | {
                "Employee", "Contract", "ASOUD Party Profile", "ASOUD Personnel Record"}):
            import base64

            from asoud_erp.services.workflow_attachment_content import content_matches_extension, safe_filename

            try:
                self.file_name = safe_filename(self.file_name)
                if isinstance(content, str):
                    if len(content) > 14 * 1024 * 1024:
                        raise ValueError()
                    content = base64.b64decode(content, validate=True) if self.decode else content.encode()
                maximum = (5 if self.attached_to_doctype in {
                    'Employee', 'ASOUD Party Profile', 'ASOUD Personnel Record'} else 10) * 1024 * 1024
                if (not isinstance(content, bytes) or len(content) > maximum
                        or not content_matches_extension(content, Path(self.file_name).suffix.lower())):
                    raise ValueError()
            except (ValueError, TypeError):
                frappe.throw("محتوای فایل خراب است یا با نوع و حجم مجاز مطابقت ندارد.")
        # Frappe's File.before_insert can write the blob before validate runs.
        guard_file(self, 'before_insert')
        target = related_file(self)
        if target and not cint(self.is_private):
            frappe.throw("پیوست مکاتبه باید خصوصی باشد.", frappe.PermissionError)
        self.flags.asoud_correspondence_upload = bool(
            self.is_new() and cint(self.is_private) and not self.file_url
            and self.get("content") and target
        )
        self._guard_correspondence_locator()
        if self.flags.asoud_correspondence_upload:
            # Native File.before_insert also performs a second deduplication
            # check after save_file. Its normal behavior remains everywhere else.
            self.flags.ignore_duplicate_entry_error = True
        return super().before_insert()

    def before_validate(self):
        from asoud_erp.services.attachment_retention import guard

        guard(self)
        # Native File.validate can move a private blob before doc_events validate.
        guard_file(self, "before_validate")
        self._guard_correspondence_locator()
        before_validate = getattr(super(), "before_validate", None)
        if before_validate:
            return before_validate()

    def _save_independent(self, content, decode, *, correspondence=False):
        original_name = self.file_name
        prefix = "correspondence" if correspondence else "upload"
        extension = self.get_extension()[1]
        self.file_name = f"asoud-{prefix}-{uuid4().hex}{extension}"
        self.file_url = None
        self.flags.ignore_duplicate_entry_error = True
        try:
            return super().save_file(content=content, decode=decode, ignore_existing_file_check=True)
        finally:
            self.file_name = original_name

    def _guard_correspondence_locator(self):
        if self.is_new() and self.flags.asoud_correspondence_upload:
            return
        # A protected locator is not a reusable upload token. A new
        # correspondence attachment must arrive as bytes, not an existing URL.
        if self.is_new():
            blocked = _correspondence_url(self.file_url) or (
                self.file_url and related_file(self)
                and frappe.db.exists("File", {"file_url": self.file_url})
            )
        else:
            previous = self.get_doc_before_save()
            blocked = (
                (self.attached_to_doctype != COMMUNICATION and _correspondence_url(self.file_url))
                or (previous and previous.attached_to_doctype != COMMUNICATION
                    and (_correspondence_url(previous.file_url) or related_file(self)))
            )
        if blocked:
            frappe.throw("برای پیوست مستقل، فایل را دوباره بارگذاری کنید؛ تغییر مسیر پیوست مکاتبه مجاز نیست.",
                         frappe.PermissionError)

    def save_file(self, content=None, decode=False, ignore_existing_file_check=False, overwrite=False):
        if not self.is_new() and self.is_private and (content is not None or overwrite):
            frappe.throw("بازنویسی فایل خصوصی مجاز نیست؛ نسخهٔ جدید بارگذاری کنید.", frappe.PermissionError)
        # Native optimize_file calls save_file before Document.save/validate.
        guard_file(self, "save_file")
        self._guard_correspondence_locator()
        if self.is_new() and self.flags.asoud_correspondence_upload:
            # Use Frappe's own storage and hash calculation, but never borrow
            # another record's URL. Keep the original display filename/bytes.
            return self._save_independent(content, decode, correspondence=True)

        # Only a new private upload backed by supplied bytes may get a fresh
        # blob. Never treat a client-supplied URL/hash as proof of possession.
        self._asoud_raw_upload = bool(self.is_new() and cint(self.is_private) and
                                      not self.file_url and self.get("content") and not overwrite)
        # A missing protected blob must not be recreated at its old URL by
        # an ordinary upload that happens to use the same filename.
        if self.is_new() and not self.file_url and self.get("content") and not overwrite:
            prospective = ("/private/files/" if cint(self.is_private) else "/files/") + re.sub(
                r"[/\\%?#]", "_", self.file_name or "")
            if _correspondence_url(prospective):
                return self._save_independent(content, decode)
        if self._asoud_raw_upload:
            return self._save_independent(content, decode)
        result = super().save_file(content=content, decode=decode,
                                   ignore_existing_file_check=ignore_existing_file_check, overwrite=overwrite)
        if self._asoud_raw_upload and result is None and _correspondence_url(self.file_url):
            # Native dedup selected a protected locator. Use the already
            # submitted content, not a read from that locator.
            return self._save_independent(self._content, False)
        return result

    def validate_duplicate_entry(self):
        # Frappe checks the hash again after save_file; keep the safe locator
        # if this second lookup selects a correspondence path instead.
        if getattr(self, "_asoud_raw_upload", False):
            return
        url = self.file_url
        result = super().validate_duplicate_entry()
        if (getattr(self, "_asoud_raw_upload", False) and self.file_url != url
                and _correspondence_url(self.file_url)):
            self.file_url = url
        return result

    def handle_is_private_changed(self):
        # Frappe v15 moves the blob, then updates *every* File with the same
        # content hash. Independently stored correspondence attachments can
        # share hashes, not locators. Preserve the native move/rollback/parent-field
        # contract while updating only aliases of the physical source.
        if self.is_remote_file:
            return
        old_url = self.file_url or ""
        if not _local_url(old_url):
            frappe.throw("مسیر فایل برای تغییر محرمانگی معتبر نیست.")
        if _correspondence_url(old_url):
            frappe.throw("تغییر محرمانگی مسیر پیوست مکاتبه مجاز نیست.", frappe.PermissionError)

        old_private = old_url.startswith("/private/files/")
        new_private = bool(cint(self.is_private))
        if old_private == new_private:
            return
        relative = old_url[len("/private/files/" if old_private else "/files/"):]
        if not relative or any(part in ("", ".", "..") for part in relative.split("/")):
            frappe.throw("مسیر فایل برای تغییر محرمانگی معتبر نیست.")
        new_url = ("/private/files/" if new_private else "/files/") + relative
        if _correspondence_url(new_url):
            frappe.throw("مسیر مقصد متعلق به پیوست مکاتبه است.", frappe.PermissionError)
        source = Path(self.get_full_path())
        target = Path(frappe.get_site_path("private" if new_private else "public", "files", relative))
        if not source.is_file():
            frappe.throw("فایل در مسیر ذخیره‌سازی پیدا نشد.", exc=FileNotFoundError)
        if target.exists():
            frappe.throw("فایلی با همین نام در مسیر مقصد وجود دارد.", exc=FileExistsError)

        shutil.move(source, target)
        self.flags.original_path = {"old": source, "new": target}
        frappe.db.after_rollback.add(self.on_rollback)
        self.file_url = new_url
        frappe.db.set_value(
            "File", {"file_url": old_url, "name": ["!=", self.name]},
            {"file_url": new_url, "is_private": self.is_private}, update_modified=False,
        )

        if not (self.attached_to_doctype and self.attached_to_name
                and self.fetch_attached_to_field(old_url)):
            return
        parent_meta = frappe.get_meta(self.attached_to_doctype)
        if not parent_meta.has_field(self.attached_to_field):
            return
        if parent_meta.issingle:
            if frappe.db.get_single_value(self.attached_to_doctype, self.attached_to_field) == old_url:
                frappe.db.set_single_value(self.attached_to_doctype, self.attached_to_field, new_url)
        elif frappe.db.exists(self.attached_to_doctype,
                              {"name": self.attached_to_name, self.attached_to_field: old_url}):
            frappe.db.set_value(self.attached_to_doctype, self.attached_to_name, self.attached_to_field, new_url)

    def _delete_file_on_disk(self):
        # Local blobs with identical hashes can have different URLs, including
        # an ordinary upload made before its independently stored correspondence copy.
        url = self.file_url or ""
        if _local_url(url) and self.content_hash and not self.is_folder:
            if not frappe.db.get_value("File", {"file_url": url, "name": ["!=", self.name]},
                                       "name", for_update=True):
                self.delete_file_data_content()
            elif self.thumbnail_url and not frappe.db.exists(
                    "File", {"thumbnail_url": self.thumbnail_url, "name": ["!=", self.name]}):
                self.delete_file_data_content(only_thumbnail=True)
            return
        return super()._delete_file_on_disk()

    def on_trash(self):
        from asoud_erp.services.attachment_retention import has_references

        if (self.attached_to_doctype in {"ASOUD Workflow Request", "ASOUD Form Entry", "ASOUD Workflow Task",
                                         "Contract", "Salary Structure Assignment", "ASOUD Personnel Record"}
                or (self.attached_to_doctype == "Employee" and self.attached_to_field != "image")
                or (self.attached_to_doctype == COMMUNICATION and self.attached_to_field in {"directive", "directive_pending"})
                or self.get("asoud_attachment_policy") or self.get("asoud_attachment_deleted")):
            frappe.throw("حذف دائمی این پیوست مجاز نیست؛ از حذف اتصال در سند استفاده کنید.", frappe.PermissionError)
        if self.is_private and has_references(self):
            frappe.throw("این فایل در سند یا تاریخچه استفاده شده است و حذف دائمی آن مجاز نیست.", frappe.PermissionError)
        # Run the existing correspondence authorization before native physical
        # deletion, not only in the later doc_events hook.
        guard_file(self, "on_trash")
        return super().on_trash()

    def is_downloadable(self):
        from asoud_erp.services.attachment_retention import aliases_denied

        if aliases_denied(self):
            return False
        if guarded_file_denied(self) or hr_file_denied(self) or bank_report_file_denied(self):
            return False
        rows = []
        if self.is_private and self.file_url:
            rows = frappe.get_all("File", filters={
                "file_url": self.file_url,
                "name": ["!=", self.name],
                "attached_to_doctype": ["in", [COMMUNICATION, "ASOUD Workflow Task",
                                                "ASOUD Workflow Request", "ASOUD Form Entry"]],
            }, fields=["name", "owner", "is_private", "attached_to_doctype",
                       "attached_to_name", "attached_to_field"], limit_page_length=0)
            # Frappe resolves a storage URL through every alias. The same bytes
            # must remain protected even when a different File row is selected.
            for row in rows:
                row.doctype = "File"
                if (row.attached_to_doctype in {"ASOUD Workflow Request", "ASOUD Form Entry"}
                        and self.attached_to_doctype not in {"ASOUD Workflow Request", "ASOUD Form Entry",
                                                            "ASOUD Workflow Task", COMMUNICATION}
                        and file_permission(row, permission_type="read") is not True):
                    return False
                if directive_file_permission(row, permission_type="read") is False:
                    return False
        permission = file_permission(self, permission_type="read")
        if permission is False:
            return False
        request = getattr(frappe.local, "request", None)
        form = getattr(frappe.local, "form_dict", None)
        # Frappe binds fid and file_url together before calling this method.
        # Only a positively authorized correspondence record may use that binding;
        # a generic File alias must never stand in for the protected attachment.
        if (permission is True and self.is_private and self.attached_to_doctype == COMMUNICATION
                and request is not None and request.path == self.file_url
                and form and form.get("fid") == self.name):
            return True
        # A private path may represent several File records. A more permissive
        # alias may not grant access to the protected attachment's bytes.
        if self.file_url and self.is_private:
            for row in rows:
                if row.attached_to_doctype == COMMUNICATION and file_access(row) is False:
                    return False
        if permission is not None:
            return permission
        try:
            return super().is_downloadable()
        except frappe.PermissionError:
            # Linked personnel controllers raise to prevent native share fallback.
            # The download predicate must still answer a boolean denial.
            return False
