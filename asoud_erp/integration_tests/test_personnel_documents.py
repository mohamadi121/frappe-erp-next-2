"""Personnel documents: version chain, financial boundary and module references."""

import base64
import json
from io import BytesIO

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from asoud_erp.api.v1 import personnel, personnel_file
from asoud_erp.asoud_erp.doctype.asoud_personnel_record import test_asoud_personnel_record as fixtures
from asoud_erp.services import office_permission_profiles as access
from asoud_erp.services import personnel_documents as documents
from asoud_erp.services import personnel_native
from asoud_erp.services.request_access import hr_file_denied


def pdf(marker: str) -> str:
    """A real one-page PDF; the page width makes the bytes differ per marker."""
    from pypdf import PdfWriter

    writer, buffer = PdfWriter(), BytesIO()
    writer.add_blank_page(width=100 + sum(marker.encode()), height=72)
    writer.write(buffer)
    return base64.b64encode(buffer.getvalue()).decode()


def account(email: str, *roles: str) -> str:
    if not frappe.db.exists("User", email):
        frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0],
                        "send_welcome_email": 0, "roles": [{"role": role} for role in roles]}).insert()
    return email


class PersonnelFixture(FrappeTestCase):
    rollback_test = fixtures.TestASOUDPersonnelNative.rollback_test

    def setUp(self):
        fixtures.TestASOUDPersonnelNative.setUp(self)
        self.user = account("docs.employee@example.com", "Employee")
        self.employee.reload()
        self.employee.user_id = self.user
        self.employee.save()

    def office_admin(self, email: str) -> str:
        """An unmanaged System Manager scoped to this office."""
        user = account(email, "System Manager", "HR Manager")
        if not frappe.db.exists("User Permission", {"user": user, "allow": "Company", "for_value": self.company}):
            frappe.get_doc({"doctype": "User Permission", "user": user, "allow": "Company",
                            "for_value": self.company, "apply_to_all_doctypes": 1}).insert()
        return user

    def hr_without_grant(self, **grants) -> str:
        """A managed HR Manager of this office with record access but no financial level."""
        manager = frappe.get_doc({"doctype": "Employee", "first_name": "HR", "company": self.company,
                                  "gender": "Male", "date_of_birth": "1985-01-01",
                                  "date_of_joining": "2018-01-01"}).insert()
        operator = access.create_account(self.company, manager.name,
                                         f"hr.{frappe.generate_hash(length=10)}@example.com")
        frappe.get_doc("User", operator["user"]).add_roles("HR Manager")
        access.save_account_access(self.company, manager.name, {
            "ASOUD Party Profile": ["read", "write"],
            "ASOUD Personnel Record": ["read", "write", "create"], **grants}, operator["token"])
        return operator["user"]

    def foreign_hr(self) -> str:
        other = "ASOUD Other Office Test"
        if not frappe.db.exists("Company", other):
            frappe.get_doc({"doctype": "Company", "company_name": other, "abbr": "AOOT",
                            "default_currency": "USD", "country": "United States",
                            "chart_of_accounts": "Standard"}).insert()
        user = account(f"foreign.{frappe.generate_hash(length=10)}@example.com", "HR Manager")
        frappe.get_doc({"doctype": "User Permission", "user": user, "allow": "Company",
                        "for_value": other, "apply_to_all_doctypes": 1}).insert()
        return user


class TestPersonnelDocuments(PersonnelFixture):
    def payload(self, **extra):
        return {"kind": "document", "title": "مدرک آزمایشی", "date": "2026-01-02",
                "file": pdf("one"), "filename": "one.pdf", **extra}

    def add(self, **extra):
        """The two lines ``personnel.add_record`` calls, around the existing create path."""
        data = documents.validate_payload(self.payload(**extra))
        native, secondary = personnel_native.create_native(self.person, data)
        doc = frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": self.company,
                              "party": self.person.name, "kind": "document", "payload": "{}",
                              "request_id": frappe.generate_hash(length=20)})
        personnel_native.link_record(doc, native, secondary, data)
        documents.apply_fields(doc, data)
        doc.insert(ignore_permissions=True)
        return doc.name

    def update(self, name, **changes):
        doc = frappe.get_doc("ASOUD Personnel Record", name)
        payload = self.payload(**changes)
        if "file" not in changes:
            payload.pop("file")
        data = documents.validate_payload(payload, name)
        revision = personnel_native.revision(doc, personnel_native.native_documents(doc, self.person))
        documents.save_update(doc, self.person, data, revision)
        return frappe.get_doc("ASOUD Personnel Record", name)

    def rows(self):
        return personnel_file.get_personnel_file(self.person.name)["data"]["documents"]

    def files(self):
        return frappe.db.count("File", {"attached_to_doctype": "Employee", "attached_to_name": self.employee.name})

    def test_metadata_edit_keeps_the_file_and_replacement_keeps_the_old_version(self):
        name = self.add(document_type="کارت ملی", issue_date="2026-01-01", document_category="Identity",
                        expiry_date=add_days(nowdate(), 10))
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        same = {"document_category": "Identity", "expiry_date": add_days(nowdate(), 10)}
        self.update(name, title="عنوان تازه", notes="توضیح", **same)
        self.assertEqual(self.files(), 1)
        self.assertEqual(frappe.db.get_value("ASOUD Personnel Record", name, "native_name"), first)

        self.update(name, title="عنوان تازه", file=pdf("two"), filename="two.pdf", **same)
        second = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        self.assertNotEqual(first, second)
        [row] = self.rows()
        self.assertEqual((row["id"], row["title"], row["document_type"], row["issue_date"], row["category"]),
                         (name, "عنوان تازه", "کارت ملی", "2026-01-01", "Identity"))
        self.assertEqual((row["expiry_state"], row["status"], row["access_level"], row["read_only"]),
                         ("near_expiry", "expiring", "normal", False))
        self.assertEqual([v["id"] for v in row["versions"]], [f"native:File:{first}"])
        self.assertTrue(row["uploaded_by"] and row["created"] and row["uploaded_on"])
        old = personnel.get_record(f"native:File:{first}")["data"]
        self.assertEqual(old["file"], pdf("one"))

    def test_the_existing_update_endpoint_also_keeps_the_chain(self):
        name = self.add()
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        revision = personnel.get_record(name)["data"]["_revision"]
        personnel.update_record(self.person.name, name, self.payload(file=pdf("two")), revision,
                                "documents-old-path")
        self.assertEqual([row["id"] for row in self.rows()], [name])
        self.assertEqual(self.rows()[0]["versions"][0]["id"], f"native:File:{first}")

    def test_endpoints_store_the_new_fields_and_edit_metadata_without_a_file(self):
        payload = self.payload(document_type="گواهی دوره", issue_date="2026-01-02", document_category="Training")
        name = personnel.add_record(self.person.name, payload, "documents-endpoint-add")["data"]["id"]
        detail = personnel.get_record(name)["data"]
        self.assertEqual((detail["document_type"], detail["issue_date"], detail["document_category"],
                          detail["expiry_state"], detail["access_level"], detail["versions"]),
                         ("گواهی دوره", "2026-01-02", "Training", "none", "normal", []))
        payload.pop("file")
        payload["title"] = "عنوان تازه"
        personnel.update_record(self.person.name, name, payload, detail["_revision"], "documents-endpoint-edit")
        self.assertEqual(self.files(), 1)
        self.assertEqual(personnel.get_record(name)["data"]["title"], "عنوان تازه")

    def test_endpoints_refuse_financial_documents_without_the_grant(self):
        name = self.add(document_category="Financial")
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        self.update(name, file=pdf("two"), document_category="Financial")
        second = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        for user in (self.user, self.hr_without_grant()):
            frappe.set_user(user)
            for identifier in (name, f"native:File:{first}", f"native:File:{second}"):
                with self.assertRaises(frappe.PermissionError, msg=(user, identifier)):
                    personnel.get_record(identifier)
            listed = {row["name"] for row in personnel.get_personnel(self.person.name)["data"]["records"]}
            self.assertFalse(listed & {name, f"native:File:{first}", f"native:File:{second}"}, user)
            frappe.set_user("Administrator")

    def test_training_category_and_dates_before_issue(self):
        name = self.add(document_category="Training", issue_date="2026-01-02")
        self.assertEqual(frappe.db.get_value("ASOUD Personnel Record", name, "document_category"), "Training")
        with self.assertRaisesRegex(frappe.ValidationError, "تاریخ انقضا"):
            documents.validate_payload(self.payload(issue_date="2026-03-01", expiry_date="2026-02-01"))

    def test_existing_records_and_chains_are_rebuilt_from_versions_twice(self):
        name = self.add()
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        self.update(name, file=pdf("two"))
        # A record replaced before the chain existed; tests do not write Versions themselves.
        second = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        frappe.get_doc({"doctype": "Version", "ref_doctype": "ASOUD Personnel Record", "docname": name,
                        "data": json.dumps({"changed": [["native_name", first, second]]})}).insert()
        frappe.db.set_value("ASOUD Personnel Record", name, "versions_json", None, update_modified=False)
        self.assertEqual(len(self.rows()), 2)
        documents.backfill_versions()
        stored = frappe.db.get_value("ASOUD Personnel Record", name, ["versions_json", "modified"])
        documents.backfill_versions()
        self.assertEqual(frappe.db.get_value("ASOUD Personnel Record", name, ["versions_json", "modified"]), stored)
        self.assertEqual([v["file"] for v in json.loads(stored[0])], [first])
        [row] = self.rows()
        self.assertEqual((row["issue_date"], row["document_type"], row["expiry_state"]), ("2026-01-02", "", "none"))

    def test_financial_documents_need_the_grant_everywhere(self):
        name = self.add(document_category="Financial")
        first = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        self.update(name, file=pdf("two"), document_category="Financial")
        second = frappe.db.get_value("ASOUD Personnel Record", name, "native_name")
        doc = frappe.get_doc("ASOUD Personnel Record", name)
        listed = [{"name": name}, {"name": f"native:File:{first}"}]

        system = self.office_admin("docs.system@example.com")
        frappe.set_user(system)
        self.assertEqual(self.rows()[0]["access_level"], "financial")
        documents.require_document_read(doc, self.person)
        self.assertFalse(documents.file_denied(frappe.get_doc("File", second)))
        frappe.set_user("Administrator")

        for user in (self.user, self.hr_without_grant()):
            frappe.set_user(user)
            self.assertEqual(self.rows(), [], user)
            with self.assertRaises(frappe.PermissionError):
                documents.require_document_read(doc, self.person)
            for file in (first, second):
                stored = frappe.get_doc("File", file)
                self.assertTrue(documents.file_denied(stored), (user, file))
                with self.assertRaises(frappe.PermissionError):
                    documents.require_file_read(stored, self.person)
            self.assertEqual(documents.visible_records(self.person, listed), [], user)
            frappe.set_user("Administrator")

        frappe.set_user(self.foreign_hr())
        with self.assertRaises(frappe.PermissionError):
            personnel_file.get_personnel_file(self.person.name)

    def test_a_managed_account_cannot_create_a_financial_document(self):
        user = self.hr_without_grant()
        frappe.set_user(user)
        with self.assertRaises(frappe.PermissionError):
            documents.apply_fields(frappe._dict(company=self.company, set=lambda *args: None),
                                   {"kind": "document", "document_category": "Financial"})

    def entry(self, doctype, name, **values):
        row = frappe.get_doc({"doctype": "ASOUD Form Entry", "name": frappe.generate_hash(length=14),
                              "company": self.company, "reference_doctype": doctype, "reference_name": name,
                              "values_json": json.dumps({"employee": self.employee.name, "name": name, **values})})
        row.db_insert()
        return row.name

    def test_other_modules_are_read_only_references_and_are_not_copied(self):
        contract = frappe.get_doc({"doctype": "Contract", "party_type": "Employee",
                                   "party_name": self.employee.name, "start_date": "2026-01-01",
                                   "contract_terms": "قرارداد آزمایشی"}).insert()
        contract.submit()
        frappe.get_doc({"doctype": "File", "file_name": "contract.pdf", "content": base64.b64decode(pdf("c")),
                        "is_private": 1, "attached_to_doctype": "Contract",
                        "attached_to_name": contract.name}).insert()
        certificate = f"CERT-{frappe.generate_hash(length=8)}"
        letter = f"INTRO-{frappe.generate_hash(length=8)}"
        self.entry("ASOUD Employment Certificate", certificate, status="Final", number="C-1")
        self.entry("ASOUD Personnel Introduction Letter", letter, status="Draft")
        order = self.entry("ASOUD Salary Change Order", "order", status="final")
        slip = frappe.get_doc({"doctype": "Salary Slip", "name": f"SLIP-{frappe.generate_hash(length=8)}",
                               "employee": self.employee.name, "company": self.company, "docstatus": 1,
                               "start_date": "2026-01-01", "end_date": "2026-01-31"})
        slip.db_insert()
        before = frappe.db.count("File")

        rows = {row["id"]: row for row in self.rows()}
        self.assertEqual(frappe.db.count("File"), before)
        self.assertEqual(rows[f"ref:contract:{contract.name}"]["download"], {
            "method": "asoud_erp.api.v1.personnel_file.get_contract_file", "args": {"contract": contract.name}})
        self.assertEqual(rows[f"ref:employment_certificate:{certificate}"]["download"]["args"],
                         {"name": certificate})
        self.assertNotIn(f"ref:introduction_letter:{letter}", rows)
        self.assertEqual(rows[f"ref:salary_change_order:{order}"]["access_level"], "financial")
        self.assertEqual(rows[f"ref:salary_slip:{slip.name}"]["access_level"], "financial")
        self.assertTrue(all(row["read_only"] for row in rows.values()))

        frappe.set_user(self.user)
        own = {row["id"] for row in self.rows()}
        self.assertEqual(own, {f"ref:contract:{contract.name}"})
        frappe.set_user("Administrator")
        frappe.set_user(self.hr_without_grant())
        self.assertFalse([row for row in self.rows() if row["access_level"] == "financial"])


class TestFinancialFiles(PersonnelFixture):
    payload = TestPersonnelDocuments.payload
    add = TestPersonnelDocuments.add

    def file_of(self, record: str):
        return frappe.get_doc("File", frappe.db.get_value("ASOUD Personnel Record", record, "native_name"))

    def readers(self, document) -> tuple[bool, bool, bool]:
        """(native read permission, download route, listed by name) for the session user."""
        document = frappe.get_doc("File", document.name)
        try:
            readable = bool(frappe.has_permission("File", "read", document))
        except frappe.PermissionError:
            readable = False
        listed = frappe.get_list("File", filters={"name": document.name}, pluck="name")
        return readable, bool(document.is_downloadable()), bool(listed)

    def test_financial_file_is_closed_to_accounts_without_the_grant(self):
        secret = self.file_of(self.add(document_category="Financial", title="فیش محرمانه"))
        plain = self.file_of(self.add(document_category="Identity", title="کارت", file=pdf("two")))
        clerk = account(f"clerk.{frappe.generate_hash(length=8)}@example.com", "HR User")
        managed = self.hr_without_grant()
        for user in (self.user, clerk, managed):
            frappe.set_user(user)
            self.assertEqual(self.readers(secret), (False, False, False), user)
        frappe.set_user(managed)
        # This account has no Employee read, so only the list answers for it; the rule itself is silent.
        self.assertFalse(hr_file_denied(plain))
        self.assertFalse(plain.is_downloadable())
        self.assertTrue(self.readers(plain)[2])
        frappe.set_user(clerk)
        self.assertFalse(hr_file_denied(plain))
        frappe.set_user("Administrator")
        frappe.set_user(self.office_admin("files.system@example.com"))
        self.assertEqual(self.readers(secret), (True, True, True))

    def test_an_alias_and_a_replaced_version_stay_closed(self):
        record = self.add(document_category="Financial")
        first = self.file_of(record)
        TestPersonnelDocuments.update(self, record, document_category="Financial", file=pdf("two"))
        alias = frappe.get_doc({"doctype": "File", "file_name": first.file_name, "file_url": first.file_url,
                                "is_private": 1}).insert(ignore_permissions=True)
        frappe.db.set_value("File", alias.name, "owner", self.user)
        frappe.set_user(self.user)
        for document in (first, self.file_of(record), alias):
            self.assertEqual(self.readers(document)[1:], (False, False), document.name)

    def test_activity_names_financial_documents_only_to_grant_holders(self):
        self.add(document_category="Financial", title="فیش محرمانه")
        self.add(title="مدرک عادی", file=pdf("two"))

        def titles():
            data = personnel_file.get_personnel_file(self.person.name)["data"]
            return [row["details"] for row in data["activity"]]

        self.assertIn("فیش محرمانه", titles())
        for user in (self.user, self.hr_without_grant()):
            frappe.set_user(user)
            self.assertNotIn("فیش محرمانه", titles(), user)
            self.assertIn("مدرک عادی", titles(), user)
