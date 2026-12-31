"""Request attachments: refs, row files, scopes, limits, update add/remove and thumbnails."""

import base64
import json
from io import BytesIO

import frappe

from asoud_erp.api.v1 import workflow_request
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, ITEM, APITestCase
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.request_helpers import act, clear_request_records, create, valid_office_bytes, valid_pdf_bytes


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def png(width: int, height: int) -> bytes:
    from PIL import Image

    stream = BytesIO()
    Image.new("RGB", (width, height), (30, 90, 200)).save(stream, format="PNG")
    return stream.getvalue()


def jpg(width: int, height: int) -> bytes:
    from PIL import Image

    stream = BytesIO()
    Image.new("RGB", (width, height), (30, 90, 200)).save(stream, format="JPEG")
    return stream.getvalue()


def attachment_bytes(filename: str) -> bytes:
    if filename.endswith(".pdf"):
        return valid_pdf_bytes()
    if filename.endswith(".png"):
        return png(2, 2)
    if filename.endswith((".jpg", ".jpeg")):
        return jpg(2, 2)
    return valid_office_bytes("." + filename.rsplit(".", 1)[-1])


class TestRequestAttachments(APITestCase):
    def setUp(self):
        super().setUp()
        clear_request_records()
        self.definition, _stages = make_definition(self.company)

    def _create(self, uploads, values=None, **kwargs):
        return create(self.company, definition=self.definition, values=values or {}, attachments=uploads, **kwargs)

    def test_refs_allow_duplicate_names_and_resolve_to_fields_and_rows(self):
        uploads = [{"filename": "price.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "att-1"},
                   {"filename": "price.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "att-2"},
                   {"filename": "photo.png", "content_base64": b64(png(8, 8)), "ref": "att-3"},
                   {"filename": "free.docx", "content_base64": b64(valid_office_bytes(".docx")), "ref": "att-4"}]
        detail = self._create(uploads, {"proof": "attachment:att-1", "items": [
            {"item_code": ITEM, "qty": 2, "note": "فوری", "attachment": "attachment:att-3"},
            {"item_code": ITEM, "qty": 1}]})
        entries = {entry["scope"]: entry for entry in detail["attachments"]}
        self.assertEqual(set(entries), {"field:proof", "row:items:0", "general"})
        self.assertEqual(detail["attachment_count"], 4)
        for entry in detail["attachments"]:
            self.assertEqual(set(entry), {"name", "filename", "file_url", "size", "content_type", "is_image",
                                          "scope"})
            self.assertTrue(entry["file_url"].startswith("/private/files/"))
        self.assertEqual(entries["row:items:0"]["is_image"], True)
        self.assertEqual(entries["row:items:0"]["content_type"], "image/png")
        self.assertEqual(detail["values"]["proof"], entries["field:proof"]["file_url"])
        row = detail["values"]["items"][0]
        self.assertEqual(row["attachment"], entries["row:items:0"]["file_url"])
        self.assertEqual(row["attachment_ref"]["name"], entries["row:items:0"]["name"])
        self.assertNotIn("attachment_ref", detail["values"]["items"][1])
        stored = frappe.db.get_value("ASOUD Workflow Request", detail["name"], "values_json")
        self.assertNotIn("attachment_ref", stored)
        self.assertEqual(frappe.db.count("File", {"attached_to_doctype": "ASOUD Workflow Request",
                                                  "attached_to_name": detail["name"], "is_private": 1}), 4)

    def test_references_must_point_at_an_upload(self):
        uploads = [{"filename": "a.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "a"}]
        for values in ({"proof": "attachment:ghost"}, {"proof": "/private/files/other.pdf"}):
            with self.assertRaises(frappe.ValidationError):
                self._create(uploads, values)
        self.assertFalse(frappe.db.exists("ASOUD Workflow Request", {"subject": "درخواست آزمایشی"}))

    def test_limits(self):
        def pdf(index, size=10):
            return {"filename": f"{index}.pdf", "content_base64": b64(valid_pdf_bytes(size)), "ref": f"r{index}"}

        self.assertEqual(self._create([pdf(index) for index in range(10)])["attachment_count"], 10)
        for uploads in ([pdf(index) for index in range(11)],
                        [pdf(0, 10 * 1024 * 1024 + 1)],
                        [pdf(index, 9 * 1024 * 1024) for index in range(3)],
                        [{"filename": "forged.pdf", "content_base64": b64(b"MZ")}],
                        [{"filename": "wrong.xlsx", "content_base64": b64(attachment_bytes("a.docx"))}],
                        [{"filename": "run.exe", "content_base64": b64(b"x")}],
                        [{"filename": "a.pdf", "content_base64": "###"}]):
            with self.assertRaises(frappe.ValidationError):
                self._create(uploads)
        self.assertEqual(self._create([pdf(0, 10 * 1024 * 1024)])["attachment_count"], 1)

    def test_excel_and_word_files_are_allowed(self):
        names = ["a.xls", "b.xlsx", "c.doc", "d.docx", "e.pdf", "f.jpg", "g.jpeg", "h.png"]
        uploads = [
            {"filename": name, "content_base64": b64(attachment_bytes(name)), "ref": f"f{index}"}
            for index, name in enumerate(names)
        ]
        self.assertEqual(self._create(uploads)["attachment_count"], 8)

    def test_update_adds_and_removes_files_and_clears_their_references(self):
        created = self._create(
            [{"filename": "a.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "a"},
             {"filename": "b.png", "content_base64": b64(png(4, 4)), "ref": "b"}],
            {"proof": "attachment:a", "items": [{"item_code": ITEM, "qty": 1, "attachment": "attachment:b"}]})
        proof = next(e for e in created["attachments"] if e["scope"] == "field:proof")
        row_file = next(e for e in created["attachments"] if e["scope"] == "row:items:0")
        frappe.set_user(EMPLOYEE_USER)
        updated = workflow_request.update_request(
            created["name"], "", {"proof": proof["file_url"], "items": [
                {"item_code": ITEM, "qty": 2, "attachment": "attachment:c"}]},
            attachments=[{"filename": "c.pdf", "content_base64": b64(valid_pdf_bytes(512)), "ref": "c"}],
            remove_attachments=[row_file["name"]])["data"]
        names = {entry["name"] for entry in updated["attachments"]}
        self.assertIn(proof["name"], names)
        self.assertNotIn(row_file["name"], names)
        self.assertEqual(len(updated["attachments"]), 2)
        self.assertTrue(frappe.db.exists("File", row_file["name"]))
        self.assertEqual(frappe.db.get_value("File", row_file["name"], "asoud_attachment_deleted"), 1)
        new = next(entry for entry in updated["attachments"] if entry["scope"] == "row:items:0")
        self.assertEqual((new["filename"], updated["values"]["items"][0]["attachment_ref"]["name"]),
                         ("c.pdf", new["name"]))
        cleared = workflow_request.update_request(
            created["name"], "", {"proof": proof["file_url"], "items": [{"item_code": ITEM, "qty": 2}]},
            remove_attachments=[proof["name"]])["data"]
        self.assertIsNone(cleared["values"]["proof"])
        self.assertEqual([entry["name"] for entry in cleared["attachments"]], [new["name"]])
        foreign = frappe.get_doc({"doctype": "File", "file_name": "other.txt", "content": b"other",
                                  "attached_to_doctype": "Item", "attached_to_name": ITEM,
                                  "is_private": 1}).insert(ignore_permissions=True)
        with self.assertRaises(frappe.ValidationError):  # a file of another document
            workflow_request.update_request(created["name"], "", {}, remove_attachments=[foreign.name])
        self.assertTrue(frappe.db.exists("File", foreign.name))
        # Absent and inaccessible IDs expose the same response.
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment(row_file["name"])

    def test_thumbnails_are_at_most_256_px_and_non_images_require_full_download(self):
        from PIL import Image

        workbook = attachment_bytes("sheet.xlsx")
        created = self._create(
            [{"filename": "big.png", "content_base64": b64(png(1024, 512)), "ref": "big"},
             {"filename": "sheet.xlsx", "content_base64": b64(workbook), "ref": "sheet"}])
        image = next(e for e in created["attachments"] if e["filename"] == "big.png")
        sheet = next(e for e in created["attachments"] if e["filename"] == "sheet.xlsx")
        frappe.set_user(EMPLOYEE_USER)
        thumb = workflow_request.get_attachment(image["name"], thumbnail=1)["data"]
        self.assertEqual(thumb["content_type"], "image/png")
        with Image.open(BytesIO(base64.b64decode(thumb["content_base64"]))) as picture:
            self.assertEqual(max(picture.size), 256)
        full = workflow_request.get_attachment(image["name"])["data"]
        with Image.open(BytesIO(base64.b64decode(full["content_base64"]))) as picture:
            self.assertEqual(picture.size, (1024, 512))
        self.assertEqual(full["size"], image["size"])
        with self.assertRaises(frappe.ValidationError):
            workflow_request.get_attachment(sheet["name"], thumbnail=1)
        plain = workflow_request.get_attachment(sheet["name"])["data"]
        self.assertEqual(base64.b64decode(plain["content_base64"]), workbook)
        self.assertEqual(plain["filename"], "sheet.xlsx")

    def test_inventory_scopes_search_before_count_and_hides_storage_identifiers(self):
        created = self._create([{"filename": "inventory.pdf", "content_base64": b64(valid_pdf_bytes())}])
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment_inventory(self.company)
        frappe.set_user("Administrator")
        page = workflow_request.get_attachment_inventory(self.company, search=created["name"])["data"]
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["logical_bytes"], created["attachments"][0]["size"])
        self.assertEqual(page["items"][0]["parent"], created["name"])
        for key in ("file_url", "content_hash", "content_base64"):
            self.assertNotIn(key, page["items"][0])

    def test_only_participants_download_attachments(self):
        created = self._create([{"filename": "a.pdf", "content_base64": b64(valid_pdf_bytes()), "ref": "a"}])
        frappe.set_user("asoud.accountant@example.com")
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment(created["attachments"][0]["name"])


    def test_removed_attachment_restores_in_original_request_with_same_policy(self):
        created = self._create([{'filename': 'proof.pdf', 'content_base64': b64(valid_pdf_bytes()), 'ref': 'proof'}],
                               {'proof': 'attachment:proof'})
        file = created['attachments'][0]
        frappe.set_user(EMPLOYEE_USER)
        workflow_request.update_request(created['name'], '', {}, remove_attachments=[file['name']])
        before = json.loads(frappe.db.get_value('File', file['name'], 'asoud_attachment_policy'))
        restored = workflow_request.update_request(created['name'], '', {}, restore_attachments=[file['name']])['data']
        after = json.loads(frappe.db.get_value('File', file['name'], 'asoud_attachment_policy'))
        self.assertEqual(before, after)
        self.assertEqual(restored['attachments'][0]['name'], file['name'])
        self.assertEqual(restored['attachments'][0]['scope'], 'field:proof')
        self.assertEqual(frappe.db.get_value('File', file['name'], 'is_private'), 1)
        self.assertEqual(base64.b64decode(workflow_request.get_attachment(file['name'])['data']['content_base64']),
                         valid_pdf_bytes())

    def test_restore_returned_request_does_not_resubmit_or_overwrite_values(self):
        created = self._create([{'filename': 'proof.pdf', 'content_base64': b64(valid_pdf_bytes())}],
                               {'reason': 'دلیل اولیه'})
        name, instance = created['name'], created['workflow_instance']
        file = created['attachments'][0]['name']
        frappe.set_user(EMPLOYEE_USER)
        workflow_request.update_request(name, values={'reason': 'دلیل اولیه'}, remove_attachments=[file])
        act(instance, 'Return', comment='اصلاح شود')
        frappe.set_user(EMPLOYEE_USER)
        before = frappe.db.get_value('ASOUD Workflow Request', name, ['subject', 'values_json'], as_dict=True)
        for _ in range(2):
            restored = workflow_request.update_request(name, 'موضوع اشتباه', {'reason': 'مقدار قدیمی'},
                                                       restore_attachments=[file])['data']
            self.assertEqual(restored['status_key'], 'returned')
            self.assertEqual([row['name'] for row in restored['attachments']], [file])
            self.assertEqual(frappe.db.get_value('ASOUD Workflow Request', name,
                ['subject', 'values_json'], as_dict=True), before)
        self.assertFalse(frappe.db.exists('ASOUD Workflow Activity', {
            'workflow_instance': instance, 'action': 'Resubmitted'}))

    def test_exact_upload_retry_at_capacity_keeps_one_file_per_original(self):
        uploads = [{'filename': f'{index}.pdf', 'content_base64': b64(valid_pdf_bytes()), 'ref': f'f{index}'}
                   for index in range(10)]
        created = self._create(uploads)
        frappe.set_user(EMPLOYEE_USER)
        replay = workflow_request.update_request(created['name'], '', {}, attachments=uploads)['data']
        self.assertEqual({row['name'] for row in replay['attachments']},
                         {row['name'] for row in created['attachments']})

    def test_foreign_request_cannot_restore_an_attachment(self):
        created = self._create([{'filename': 'proof.pdf', 'content_base64': b64(valid_pdf_bytes()), 'ref': 'proof'}])
        other = self._create([])
        name = created['attachments'][0]['name']
        frappe.set_user(EMPLOYEE_USER)
        workflow_request.update_request(created['name'], '', {}, remove_attachments=[name])
        with self.assertRaises(frappe.PermissionError):
            workflow_request.update_request(other['name'], '', {}, restore_attachments=[name])
        self.assertEqual(frappe.db.get_value('File', name, 'asoud_attachment_deleted'), 1)


    def test_confidential_restore_keeps_policy_after_field_reference_is_removed(self):
        from asoud_erp.services import attachment_retention

        definition, _ = make_definition(self.company, fields=[
            {'key': 'proof', 'label': 'مدرک محرمانه', 'type': 'Attachment', 'sensitive': True},
        ])
        created = create(self.company, definition=definition, values={'proof': 'attachment:proof'},
            attachments=[{'filename': 'proof.pdf', 'content_base64': b64(valid_pdf_bytes()), 'ref': 'proof'}])
        name = created['attachments'][0]['name']
        frappe.set_user(EMPLOYEE_USER)
        workflow_request.update_request(created['name'], '', {}, remove_attachments=[name])
        original = attachment_retention.policy(frappe.get_doc('File', name))
        self.assertTrue(original['sensitive'])
        restored = workflow_request.update_request(created['name'], '', {}, restore_attachments=[name])['data']
        self.assertFalse(restored['values'].get('proof'))
        current = attachment_retention.policy(frappe.get_doc('File', name))
        self.assertEqual(original, current)
        self.assertTrue(current['sensitive'])
        self.assertEqual(current['scope'], 'field:proof')
        from asoud_erp.integration_tests.fixtures import ACCOUNTANT_USER
        from asoud_erp.services import request_access, request_access_policy

        stage = frappe.db.get_value('ASOUD Workflow Task',
            {'workflow_instance': created['workflow_instance'], 'status': 'Open'}, 'workflow_stage')
        frappe.get_doc({'doctype': 'ASOUD Workflow Task', 'workflow_instance': created['workflow_instance'],
            'workflow_stage': stage, 'task_title': 'بررسی قبلی', 'assigned_to': ACCOUNTANT_USER,
            'status': 'Completed'}).insert(ignore_permissions=True)
        frappe.set_user(ACCOUNTANT_USER)
        request = frappe.get_doc('ASOUD Workflow Request', created['name'])
        self.assertEqual(request_access.request_level(request), request_access_policy.MASKED)
        with self.assertRaises(frappe.PermissionError):
            workflow_request.get_attachment(name)
        self.assertFalse(frappe.get_doc('File', name).is_downloadable())
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc({'doctype': 'File', 'file_name': 'alias.pdf', 'is_private': 1,
                'file_url': frappe.db.get_value('File', name, 'file_url')}).insert(ignore_permissions=True)
