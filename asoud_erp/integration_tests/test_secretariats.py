import json
from unittest.mock import patch

import frappe
from frappe.client import get, get_list

from asoud_erp.api.v1 import secretariat_coverage as coverage
from asoud_erp.api.v1 import secretariat_members as membership
from asoud_erp.api.v1 import secretariat_registers as registers
from asoud_erp.api.v1 import secretariats as api
from asoud_erp.api.v1 import sync
from asoud_erp.api.v1.secretariats import (
    create_secretariat,
    get_create_options,
    list_create_people,
    list_secretariats,
)
from asoud_erp.asoud_erp.doctype.asoud_secretariat_coverage.asoud_secretariat_coverage import (
    ASOUDSecretariatCoverage,
)
from asoud_erp.asoud_erp.doctype.asoud_secretariat_register.asoud_secretariat_register import (
    ASOUDSecretariatRegister,
)
from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER, APITestCase, _user
from asoud_erp.integration_tests.tenancy import setup_tenancy
from asoud_erp.services.secretariat_create import secretariat_insert
from asoud_erp.services.secretariat_numbering import DOCTYPE as NUMBERING
from asoud_erp.services.secretariat_register_create import METHOD
from asoud_erp.services.secretariat_registers import REGISTER
from asoud_erp.services.secretariat_scope import DOCTYPE, branch_has_company


class TestSecretariats(APITestCase):
    def setUp(self):
        super().setUp()
        self.second = setup_tenancy()["second"]
        for company in (self.company, self.second):
            doc = (frappe.get_doc("ASOUD Company Setup", company)
                   if frappe.db.exists("ASOUD Company Setup", company)
                   else frappe.new_doc("ASOUD Company Setup"))
            doc.company, doc.office_saved = company, 1
            doc.save(ignore_permissions=True)
        # Frappe's set_default is a no-op when the SQL value is already right.
        # A prior test can leave the other office in Redis after rolling back.
        frappe.defaults.set_user_default("company", self.company)
        frappe.cache.hdel("defaults", "Administrator")

    def tearDown(self):
        super().tearDown()
        frappe.cache.hdel("defaults", "Administrator")

    def _add(self, code, company=None, **kwargs):
        with secretariat_insert():
            return frappe.get_doc(dict(doctype=DOCTYPE, title="دبیرخانه مرکزی", code=code,
                                       company=company or self.company, **kwargs)).insert()

    def test_delegated_register_manager_cannot_edit_members_or_settings(self):
        from asoud_erp.services import office_permission_profiles as access
        from asoud_erp.services.secretariat_scope import navigation

        parent = self._add("DELEGATED", active=1)
        employee = frappe.get_doc(dict(doctype="Employee", first_name="Office Register", gender="Male",
            date_of_birth="1990-01-01", date_of_joining="2020-01-01", company=self.company, status="Active",
            create_user_permission=0)).insert(ignore_permissions=True)
        login = "register." + frappe.generate_hash(length=12) + "@example.com"
        account = access.create_account(self.company, employee.name, login)
        access.save_account_access(self.company, employee.name, {DOCTYPE: ["read", "write"]}, account["token"],
            action_permissions=["secretariat.settings.read", "secretariat.registers.manage"])
        user = account["user"]
        frappe.defaults.set_user_default("company", self.company, user=user)
        try:
            frappe.set_user(user)
            self.assertIn("secretariat.settings.open", navigation(self.company))
            data = api.get_secretariat(self.company, parent.name)["data"]
            self.assertTrue(data["can_manage_registers"])
            self.assertFalse(data["can_edit"])
            self.assertFalse(data["can_manage_members"])
            self.assertFalse(data["can_configure_numbering"])
            self.assertFalse(data["can_read_letters"])
            with self.assertRaises(frappe.PermissionError):
                api.get_secretariat_edit(self.company, parent.name)
            with self.assertRaises(frappe.PermissionError):
                api.get_secretariat(self.second, parent.name)
        finally:
            frappe.set_user("Administrator")

    def test_numbering_settings_history_rollbacks_uniqueness_and_rollover(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("NUMBERING-PARENT", active=0)
        other = self._add("NUMBERING-OTHER", active=0)
        make = registers.create_secretariat_register
        get_options = registers.get_secretariat_numbering_settings
        save = registers.save_secretariat_numbering_settings
        history = registers.get_secretariat_numbering_history
        args = dict(company=self.company, secretariat_id=parent.name)
        fixture = dict(register_name="دفتر وارده", register_type="Incoming", active=False)
        first = make(**args, **fixture, register_code="IN-01", request_key=frappe.generate_hash(length=25))
        second = make(**args, **fixture, register_code="IN-02", request_key=frappe.generate_hash(length=25))
        rival = make(company=self.company, secretariat_id=other.name, **fixture,
                     register_code="IN-01", request_key=frappe.generate_hash(length=25))
        args["register_id"] = first["data"]["register"]["id"]
        same_parent = dict(args, register_id=second["data"]["register"]["id"])
        same_company = dict(args, secretariat_id=other.name, register_id=rival["data"]["register"]["id"])
        snapshot = frappe.db.sql("select name,current from `tabSeries` order by name")
        draft = dict(year=1405, shared_abbreviation="م", register_abbreviation="و۱",
                     separator="/", digit_width="۴", start_number="۵۸۰")
        with patch("asoud_erp.services.secretariat_numbering._period", return_value=(None, None, None)):
            blocked = get_options(**args)["data"]
            self.assertIsNone(blocked["year"])
            self.assertTrue(blocked["can_prepare"])
            self.assertFalse(blocked["can_edit"])
            with self.assertRaisesRegex(frappe.ValidationError, "زمانی"):
                save(**args, revision="missing", **draft)
        with patch("asoud_erp.services.secretariat_numbering._period", return_value=(1405, "Asia/Tehran", "fixture")):
            initial = get_options(**args)["data"]
            self.assertFalse(initial["saved"])
            self.assertFalse(initial["secretariat"]["active"])
            self.assertFalse(initial["register"]["active"])
            self.assertEqual(registers.preview_secretariat_numbering(**args, **draft)["data"]["samples"],
                             ["1405/م/و1/0580", "1405/م/و1/0581", "1405/م/و1/0582"])
            self.assertFalse(frappe.db.exists(NUMBERING, {"register": args["register_id"]}))
            with patch("asoud_erp.services.secretariat_numbering._verified_version", side_effect=RuntimeError("fixture")):
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    save(**args, revision=initial["revision"], **draft)
            self.assertFalse(frappe.db.get_value(DOCTYPE, parent.name, "numbering_abbreviation"))
            saved = save(**args, revision=initial["revision"], **draft)["data"]
            self.assertTrue(saved["saved"])
            self.assertTrue(saved["shared_locked"])
            details = api.get_secretariat(self.company, parent.name)["data"]
            self.assertEqual(details["numbering_abbreviation"], "م")
            self.assertEqual(details["active_register_count"], 0)
            self.assertEqual(save(**args, revision=initial["revision"], **draft)["data"], saved)
            self.assertEqual(registers.get_secretariat_register(**args)["data"]["numbering_saved_year"], 1405)
            with self.assertRaisesRegex(frappe.ValidationError, "تغییر کرده"):
                save(**args, revision=initial["revision"], **dict(draft, separator="."))
            with self.assertRaisesRegex(frappe.ValidationError, "در همین دفتر"):
                save(**same_company, revision=get_options(**same_company)["data"]["revision"], **draft)
            with self.assertRaisesRegex(frappe.ValidationError, "دفاتر ثبت"):
                save(**same_parent, revision=get_options(**same_parent)["data"]["revision"], **draft)
            new_draft = dict(draft, register_abbreviation="و۲", separator="-", digit_width=6)
            changed = save(**args, revision=saved["revision"], **new_draft)["data"]
            with self.assertRaisesRegex(frappe.ValidationError, "تداخل"):
                save(**same_parent, revision=get_options(**same_parent)["data"]["revision"], **draft)
            with patch("asoud_erp.services.secretariat_numbering._verified_version", side_effect=RuntimeError("fixture")):
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    save(**args, revision=changed["revision"], **dict(new_draft, start_number=90))
            self.assertEqual(get_options(**args)["data"]["start_number"], 580)
            self.assertEqual([event["kind"] for event in history(**args)["data"]["events"]],
                             ["numbering_edited", "numbering_created", "numbering_shared"])
            period = frappe.get_doc(NUMBERING, {"register": args["register_id"], "jalali_year": 1405})
            period.start_number = 1
            with self.assertRaises(frappe.PermissionError):
                period.save(ignore_permissions=True)
        with patch("asoud_erp.services.secretariat_numbering._period", return_value=(1406, "Asia/Tehran", "fixture")):
            next_period = get_options(**args)["data"]
            self.assertEqual(next_period["start_number"], 1)
            self.assertFalse(next_period["saved"])
            with self.assertRaisesRegex(frappe.ValidationError, "دوره"):
                save(**args, revision=changed["revision"], **draft)
            save(**args, revision=next_period["revision"], **dict(new_draft, year=1406, start_number=1))
        self.assertEqual(frappe.db.get_value(NUMBERING, {"register": args["register_id"], "jalali_year": 1405},
                                            "start_number"), 580)
        frappe.defaults.set_user_default("company", self.second)
        external = self._add("NUMBERING-OTHER-OFFICE", self.second)
        different = dict(company=self.second, secretariat_id=external.name)
        outside = make(**different, **fixture, register_code="IN-01", request_key=frappe.generate_hash(length=25))
        different["register_id"] = outside["data"]["register"]["id"]
        with patch("asoud_erp.services.secretariat_numbering._period", return_value=(1405, "Asia/Tehran", "fixture")):
            outside_revision = get_options(**different)["data"]["revision"]
            self.assertTrue(save(**different, revision=outside_revision, **draft)["data"]["saved"])
        self.assertEqual(snapshot, frappe.db.sql("select name,current from `tabSeries` order by name"))

    def test_register_edit_records_native_version_and_rolls_back_without_it(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("REGISTER-EDIT-A", active=0)
        args = dict(company=self.company, secretariat_id=parent.name)
        creation = dict(register_name="دفتر مرکزی", register_code="IN-01",
                        register_type="Incoming", request_key=frappe.generate_hash(length=24))
        create = registers.create_secretariat_register
        original = create(**args, **creation)["data"]["register"]
        create(**args, **dict(creation, register_code="IN-02", active=False,
                              request_key=frappe.generate_hash(length=24)))
        args["register_id"] = original["id"]
        detail = registers.get_secretariat_register(**args)["data"]
        revision = detail["revision"]
        update = registers.update_secretariat_register
        history = lambda: registers.get_secretariat_register_history(**args)["data"]  # noqa: E731
        version_filters = {"ref_doctype": REGISTER, "docname": original["id"]}
        initial = frappe.get_doc(REGISTER, original["id"])
        numbers = frappe.db.sql("select name,current from `tabSeries` order by name")
        initial_history = history()
        self.assertFalse(initial_history["partial"])
        self.assertEqual([row["kind"] for row in initial_history["events"]], ["created"])
        self.assertEqual(initial_history["events"][0]["at"], str(initial.creation))

        changes = dict(register_name="دفتر امور اداری", register_code="admin-۰٣",
                       register_type="Outgoing", active=False)
        with self.assertRaisesRegex(frappe.ValidationError, "همین دبیرخانه"):
            update(**args, revision=revision, **dict(changes, register_code="in-۰۲"))
        with self.assertRaises(frappe.ValidationError):
            update(**args, revision=revision, **dict(changes, owner="Other"))
        with patch.object(ASOUDSecretariatRegister, "save_version", return_value=None):
            with self.assertRaisesRegex(frappe.ValidationError, "تاریخچه"):
                update(**args, revision=revision, **changes)
        self.assertEqual(registers.get_secretariat_register(**args)["data"], detail)
        self.assertEqual(frappe.db.count("Version", version_filters), 0)
        saved = update(**args, revision=revision, **changes)["data"]
        self.assertNotEqual(revision, saved["revision"])
        self.assertEqual(saved["register"], dict(original, title="دفتر امور اداری", code="ADMIN-03",
                                                 type="Outgoing", active=False))
        current = frappe.get_doc(REGISTER, original["id"])
        self.assertEqual((current.name, current.secretariat, current.owner, current.creation),
                         (initial.name, initial.secretariat, initial.owner, initial.creation))
        self.assertFalse(frappe.db.get_value(DOCTYPE, parent.name, "active"))
        with self.assertRaisesRegex(frappe.ValidationError, "تغییر کرده"):
            update(**args, revision=revision, **changes)
        self.assertEqual(update(**args, revision=saved["revision"], **changes)["data"], saved)
        self.assertEqual(frappe.db.count("Version", version_filters), 1)
        events = history()
        self.assertFalse(events["partial"])
        self.assertEqual([event["kind"] for event in events["events"]], ["edited", "created"])
        self.assertEqual(len(events["events"][0]["changes"]), 4)
        self.assertIn({"field": "register_code", "before": "IN-01", "after": "ADMIN-03"},
                      events["events"][0]["changes"])
        self.assertTrue(events["events"][0]["actor"])
        update(**args, revision=saved["revision"], **dict(changes, active=True))
        self.assertEqual(history()["events"][0]["kind"], "activated")
        self.assertEqual(create(company=self.company, secretariat_id=parent.name, **creation)["data"]["register"],
                         original)
        self.assertEqual(numbers, frappe.db.sql("select name,current from `tabSeries` order by name"))
        with (patch("asoud_erp.services.secretariats._can_edit", return_value=False),
              patch("asoud_erp.services.secretariat_registers._can_edit", return_value=False)):
            self.assertFalse(registers.get_secretariat_register(**args)["data"]["can_edit"])
            with self.assertRaises(frappe.PermissionError):
                history()
            with self.assertRaises(frappe.PermissionError):
                update(**args, revision=saved["revision"], **changes)
        frappe.defaults.set_user_default("company", self.second)
        with self.assertRaises(frappe.ValidationError):
            history()

    def test_register_history_paginates_and_reports_missing_native_versions(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("REGISTER-EDIT-HISTORY")
        args = dict(company=self.company, secretariat_id=parent.name)
        created = registers.create_secretariat_register(
            **args, register_name="دفتر اولیه", register_code="IN-10", register_type="Incoming",
            request_key=frappe.generate_hash(length=24))["data"]["register"]
        args["register_id"] = created["id"]
        detail = registers.get_secretariat_register(**args)["data"]
        for step in range(20):
            detail = registers.update_secretariat_register(
                **args, revision=detail["revision"], register_name=f"دفتر ثبت {step}",
                register_code="IN-10", register_type="Incoming", active=True)["data"]
        first = registers.get_secretariat_register_history(**args)["data"]
        self.assertEqual(len(first["events"]), 20)
        self.assertEqual(first["next_start"], 20)
        tail = registers.get_secretariat_register_history(**args, start=20)["data"]
        self.assertEqual([event["kind"] for event in tail["events"]], ["created"])
        self.assertIsNone(tail["next_start"])
        # Simulate retention or legacy metadata gaps in the isolated fixture.
        frappe.db.delete("Version", {"ref_doctype": REGISTER, "docname": created["id"]})
        limited = registers.get_secretariat_register_history(**args)["data"]
        self.assertTrue(limited["partial"])
        self.assertEqual([event["kind"] for event in limited["events"]], ["created"])

    def test_register_create_defaults_canonical_codes_and_receipt(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("CREATE-REGISTER-1", active=0)
        sibling = self._add("CREATE-REGISTER-2")
        args = dict(company=self.company, secretariat_id=parent.name)
        create = registers.create_secretariat_register
        before = frappe.db.sql("select name,current from `tabSeries` order by name")
        # Real table characteristics: all five fields are inherited from Phase 5.1.
        columns = frappe.db.sql("show full columns from `tabASOUD Secretariat Register`", as_dict=True)
        code_column = next(row for row in columns if row.Field == "register_code")
        self.assertEqual(code_column.Type, "varchar(140)")
        self.assertTrue(code_column.Collation)
        self.assertFalse(registers.get_register_create_context(**args)["data"]["secretariat"]["active"])
        self.assertEqual(registers.suggest_secretariat_register_code(
            **args, register_type="Incoming")["data"]["code"], "IN-01")
        self.assertFalse(frappe.db.exists(REGISTER, {"secretariat": parent.name}))

        def key():
            return frappe.generate_hash(length=24)

        values = dict(register_name="  نامه‌های داخلی  ", register_code=" in-۰١ ",
                      register_type="Outgoing", active=False, request_key=key())
        first = create(**args, **values)["data"]["register"]
        self.assertEqual((first["title"], first["code"], first["type"], first["active"]),
                         ("نامه‌های داخلی", "IN-01", "Outgoing", False))
        self.assertEqual(len(first["id"]), 10)
        self.assertFalse(frappe.db.get_value(DOCTYPE, parent.name, "active"))
        self.assertEqual(first, create(**args, **dict(values, register_code="IN-01"))["data"]["register"])
        with self.assertRaisesRegex(frappe.ValidationError, "اطلاعات|درخواست دیگری"):
            create(**args, **dict(values, register_name="نام متفاوت"))
        with self.assertRaises(frappe.ValidationError):
            create(company=self.company, secretariat_id=sibling.name, **values)
        with self.assertRaisesRegex(frappe.ValidationError, "همین دبیرخانه"):
            create(**args, **dict(values, register_code="IN-01", request_key=key(), register_type="Incoming"))
        another = create(company=self.company, secretariat_id=sibling.name,
                         **dict(values, request_key=key()))["data"]["register"]
        self.assertNotEqual(first["id"], another["id"])
        self.assertEqual(registers.suggest_secretariat_register_code(
            **args, register_type="Incoming")["data"]["code"], "IN-02")
        legacy = frappe.get_doc(doctype=REGISTER, name=frappe.generate_hash(length=10), secretariat=parent.name,
                                register_name="قدیمی", register_code="كي-۲", register_type="Incoming", is_active=0)
        legacy.db_insert()
        with self.assertRaisesRegex(frappe.ValidationError, "همین دبیرخانه"):
            create(**args, **dict(values, register_code="کی-2", request_key=key()))
        self.assertEqual(frappe.db.get_value(REGISTER, legacy.name, "register_code"), "كي-۲")
        for change in ({"register_type": "General"}, {"register_code": "A B"}, {"register_code": "A\t"},
                       {"register_code": ""}, {"register_name": " "}, {"register_name": "ن\u202eام"},
                       {"active": 3}, {"register_code": "A" * 141}, {"owner": "Other"}):
            with self.subTest(change=change), self.assertRaises(frappe.ValidationError):
                create(**args, **dict(values, request_key=key(), **change))
        self.assertEqual(sync.execute_mutation(key(), METHOD, {**args, **values})["error"]["code"],
                         "METHOD_NOT_ALLOWED")
        self.assertEqual(before, frappe.db.sql("select name,current from `tabSeries` order by name"))

    def test_register_create_rolls_back_after_insert_and_rechecks_replay_scope(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("CREATE-REGISTER-3")
        args = dict(company=self.company, secretariat_id=parent.name, register_name="دفتر وارده",
                    register_code="IN-01", register_type="Incoming", request_key=frappe.generate_hash(length=24))
        with patch.object(ASOUDSecretariatRegister, "after_insert", create=True, side_effect=RuntimeError("fixture")):
            with self.assertRaisesRegex(RuntimeError, "fixture"):
                registers.create_secretariat_register(**args)
        self.assertFalse(frappe.db.exists(REGISTER, {"secretariat": parent.name}))
        stored = registers.create_secretariat_register(**args)["data"]["register"]
        self.assertTrue(stored["active"])
        frappe.defaults.set_user_default("company", self.second)
        with self.assertRaises(frappe.ValidationError):
            registers.create_secretariat_register(**args)
        frappe.defaults.set_user_default("company", self.company)
        with patch("asoud_erp.services.secretariats._can_edit", return_value=False):
            with self.assertRaises(frappe.PermissionError):
                registers.create_secretariat_register(**args)
        self.assertEqual(registers.create_secretariat_register(**args)["data"]["register"], stored)

    def test_register_suggestion_reads_beyond_first_page_without_allocating(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = self._add("CREATE-REGISTER-4")
        before = frappe.db.sql("select name,current from `tabSeries` order by name")
        for number in range(1, 100):
            frappe.get_doc(doctype=REGISTER, name=frappe.generate_hash(length=10), secretariat=parent.name,
                           register_name=f"Existing record {number}", register_code=f"IN-{number:02}",
                           register_type="Outgoing", is_active=0).db_insert()
        args = dict(company=self.company, secretariat_id=parent.name)
        self.assertEqual(len(registers.list_secretariat_registers(**args)["data"]["items"]), 30)
        for _ in range(2):
            self.assertEqual(registers.suggest_secretariat_register_code(
                **args, register_type="Incoming")["data"]["code"], "IN-100")
        self.assertEqual(frappe.db.count(REGISTER, {"secretariat": parent.name}), 99)
        self.assertEqual(before, frappe.db.sql("select name,current from `tabSeries` order by name"))

    def test_registers_filter_paginate_scope_and_never_consume_a_number(self):
        frappe.defaults.set_user_default("company", self.company)
        baseline = frappe.db.sql("select name,current from `tabSeries` order by name")
        parent = self._add("REGISTER-A", active=0)
        sibling = self._add("REGISTER-B")
        foreign = self._add("REGISTER-C", self.second)

        def seed(secretariat, code, kind="Incoming", active=True, title="دفتر مرکزی"):
            row = frappe.get_doc(dict(doctype=REGISTER, name=frappe.generate_hash(length=10),
                                      secretariat=secretariat, register_name=title,
                                      register_code=code, register_type=kind, is_active=int(active)))
            row.db_insert()  # Private test fixture only; application writes must be refused.
            return row

        key = dict(company=self.company, secretariat_id=parent.name)
        empty = registers.list_secretariat_registers(**key)["data"]
        self.assertEqual(empty["counts"], dict(all=0, active=0, inactive=0))
        self.assertFalse(empty["secretariat"]["active"])
        self.assertEqual(empty["secretariat"]["company"], self.company)
        self.assertNotIn("company", frappe.get_meta(REGISTER).get_valid_columns())
        self.assertEqual(set(f.fieldname for f in frappe.get_meta(REGISTER).fields),
                         {"secretariat", "register_name", "register_code", "register_type", "is_active"})
        incoming = seed(parent.name, "REG-001", title="دفتر قرارداد‌های مرکزی")
        seed(parent.name, "REG-002", kind="Outgoing")
        seed(parent.name, "REG-003", kind="Outgoing", active=False)
        for index in range(4, 36):
            seed(parent.name, f"REG-{index:03d}")
        other = seed(sibling.name, "REG-001")
        outsider = seed(foreign.name, "REG-001")
        with self.assertRaises((frappe.UniqueValidationError, frappe.DuplicateEntryError)):
            seed(parent.name, "REG-001")
        first = registers.list_secretariat_registers(**key)["data"]
        self.assertEqual(first["counts"], dict(all=35, active=34, inactive=1))
        self.assertEqual((len(first["items"]), first["total"], first["next_start"]), (30, 35, 30))
        next_page = registers.list_secretariat_registers(**key, start=30)["data"]
        self.assertEqual((len(next_page["items"]), next_page["next_start"]), (5, None))
        self.assertTrue({r["id"] for r in first["items"]}.isdisjoint(r["id"] for r in next_page["items"]))
        for query in ("دفتر قراردادهای مركزي", "reg-۰۰۱", "reg-٠٠١"):
            result = registers.list_secretariat_registers(**key, search=query)["data"]
            self.assertEqual([r["id"] for r in result["items"]], [incoming.name])
            self.assertEqual(result["counts"], first["counts"])
        result = registers.list_secretariat_registers(
            **key, search="نامه هاي صادره", register_type="Outgoing", status="inactive")["data"]
        self.assertEqual([r["code"] for r in result["items"]], ["REG-003"])
        self.assertEqual(result["counts"], first["counts"])
        self.assertEqual(registers.get_secretariat_register(**key, register_id=incoming.name)["data"]["register"]["id"],
                         incoming.name)
        for invalid in (other.name, outsider.name, "missing"):
            with self.assertRaisesRegex(frappe.ValidationError, "دفتر ثبت در این دبیرخانه یافت نشد"):
                registers.get_secretariat_register(**key, register_id=invalid)
        with self.assertRaises(frappe.ValidationError):
            registers.list_secretariat_registers()
        with self.assertRaises(frappe.ValidationError):
            registers.list_secretariat_registers(company=self.company)
        with patch("asoud_erp.services.secretariat_registers._can_edit", return_value=False):
            self.assertFalse(registers.list_secretariat_registers(**key)["data"]["can_manage"])
        self.assertEqual(get(REGISTER, outsider.name)["name"], outsider.name)  # Native Administrator exception.
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(dict(doctype=REGISTER, secretariat=parent.name, register_name="ثبت مستقیم",
                                register_code="DIRECT", register_type="Outgoing")).insert()
        incoming.register_name = "ویرایش مستقیم"
        with self.assertRaises(frappe.PermissionError):
            incoming.save()
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(REGISTER, incoming.name)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            registers.get_secretariat_register(**key, register_id=incoming.name)
        with self.assertRaises(frappe.PermissionError):
            registers.list_secretariat_registers(**key)
        self.assertEqual(frappe.db.sql("select name,current from `tabSeries` order by name"), baseline)

    def test_coverage_explicit_units_versions_and_rollback(self):
        frappe.defaults.set_user_default("company", self.company)
        parent = frappe.get_doc(dict(doctype="Department", department_name="حوزه مادر آزمون",
                                     company=self.company, is_group=1)).insert().name
        child = frappe.get_doc(dict(doctype="Department", department_name="حوزه فرزند آزمون",
                                    company=self.company, parent_department=parent)).insert().name
        foreign = frappe.get_doc(dict(doctype="Department", department_name="حوزه نامعتبر",
                                      company=self.second)).insert().name
        doc = self._add("COVERAGE", active=0)
        key = dict(company=self.company, secretariat_id=doc.name)
        original = coverage.get_coverage(**key)["data"]
        self.assertEqual(original["coverage"], "Company")
        self.assertTrue({parent, child}.issubset({r["id"] for r in original["options"]}))
        self.assertFalse(coverage.get_coverage_history(**key)["data"]["events"])

        def save(revision, mode, units):
            return coverage.update_coverage(**key, revision=revision, coverage=mode, departments=units)["data"]

        for bad in ([], [parent, foreign], [parent, parent]):
            with self.assertRaises(frappe.ValidationError):
                save(original["revision"], "Selected", bad)
        first = save(original["revision"], "Selected", [parent])
        self.assertEqual([r["id"] for r in first["units"]], [parent])
        self.assertFalse(first["active"])
        self.assertEqual((first["code"], first["company"]), (doc.code, doc.company))
        with self.assertRaisesRegex(frappe.ValidationError, "تغییر کرده است"):
            save(original["revision"], "Selected", [child])
        with patch.object(type(doc), "save_version", lambda self: None):
            with self.assertRaisesRegex(frappe.ValidationError, "تاریخچه معتبر"):
                save(first["revision"], "Selected", [parent, child])
        self.assertEqual(coverage.get_coverage(**key)["data"]["revision"], first["revision"])
        second = save(first["revision"], "Selected", [parent, child])
        self.assertEqual(save(second["revision"], "Selected", [child, parent])["revision"], second["revision"])
        frappe.db.set_value("Department", parent, "disabled", 1)
        self.assertEqual(coverage.get_coverage(**key)["data"]["units"][0]["issue"], "disabled")
        with self.assertRaises(frappe.ValidationError):
            save(second["revision"], "Selected", [parent])
        third = save(second["revision"], "Company", [])
        self.assertFalse(third["units"])
        self.assertTrue(frappe.db.exists("Department", child))
        events = coverage.get_coverage_history(**key)["data"]["events"]
        self.assertEqual([(e["before"]["coverage"], e["after"]["coverage"]) for e in events],
                         [("Selected", "Company"), ("Selected", "Selected"), ("Company", "Selected")])
        self.assertEqual({u["id"] for u in events[0]["before"]["units"]}, {parent, child})
        self.assertIn(child, {u["id"] for u in events[1]["after"]["units"]})
        self.assertTrue(all(event["actor"] and event["at"] for event in events))
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            coverage.get_coverage_history(**key)

    def test_coverage_rejects_child_changes_and_preserves_legacy_branch(self):
        frappe.defaults.set_user_default("company", self.company)
        unit = frappe.get_doc(dict(doctype="Department", department_name="حوزه اول آزمایشی",
                                   company=self.company)).insert().name
        second = frappe.get_doc(dict(doctype="Department", department_name="حوزه دوم آزمایشی",
                                     company=self.company)).insert().name
        record = self._add("COVERAGE-LEGACY", coverage="Selected", coverage_items=[{"department": unit}])
        foreign = self._add("COVERAGE-FOREIGN", company=self.second)
        # The native Frappe Administrator bypasses record read hooks; the scoped app API still rejects it.
        self.assertEqual(get(DOCTYPE, foreign.name)["name"], foreign.name)
        with self.assertRaises(frappe.ValidationError):
            coverage.get_coverage(self.second, foreign.name)
        key = dict(company=self.company, secretariat_id=record.name)
        baseline = coverage.get_coverage(**key)["data"]
        row = frappe.get_doc("ASOUD Secretariat Coverage", record.coverage_items[0].name)
        row.department = second
        with self.assertRaises(frappe.PermissionError):
            row.save()
        frappe.db.set_value(row.doctype, row.name, "department", second)
        with self.assertRaisesRegex(frappe.ValidationError, "تغییر کرده است"):
            coverage.update_coverage(**key, revision=baseline["revision"], coverage="Company", departments=[])
        branch = frappe.get_doc(dict(doctype="Branch", branch="شعبه قدیمی آزمایشی")).insert()
        frappe.db.set_value(row.doctype, row.name, {"department": None, "branch": branch.name})
        existing = coverage.get_coverage(**key)["data"]
        self.assertTrue(existing["has_branch"])
        self.assertFalse(existing["can_edit"])
        self.assertEqual(existing["units"][0]["issue"], "branch")
        with self.assertRaisesRegex(frappe.ValidationError, "شعبهٔ ثبت‌شده"):
            coverage.update_coverage(**key, revision=existing["revision"], coverage="Company", departments=[])
        self.assertEqual(frappe.db.get_value(row.doctype, row.name, "branch"), branch.name)

    def test_membership_lifecycle_atomicity_and_scope(self):
        kind = "ASOUD Secretariat Member"
        frappe.defaults.set_user_default("company", self.company)
        contact = frappe.db.get_value("Employee", {"company": self.company, "user_id": EMPLOYEE_USER}, "name")
        foreign = frappe.db.get_value("Employee", {"company": self.second}, "name")
        first = self._add("MEMBERS-A", primary_contact=contact, active=0)
        second = self._add("MEMBERS-B")
        a = dict(company=self.company, secretariat_id=first.name)
        b = dict(company=self.company, secretariat_id=second.name)
        page = membership.list_members(**a)["data"]
        self.assertEqual(page["counts"]["total"], 0)
        self.assertFalse(page["secretariat"]["primary_active"])
        self.assertIn(contact, {r.id for r in membership.list_candidates(**a, search=contact)["data"]["items"]})
        with self.assertRaises(frappe.ValidationError):
            membership.add_members(**a, employees=[contact, foreign])
        self.assertEqual(frappe.db.count(kind, {"secretariat": first.name}), 0)
        self.assertEqual(membership.add_members(**a, employees=[contact])["data"]["added"], 1)
        self.assertEqual(membership.add_members(**b, employees=[contact])["data"]["added"], 1)
        self.assertEqual(api.get_secretariat(**a)["data"]["member_count"], 1)
        self.assertEqual(api.get_secretariat(**b)["data"]["member_count"], 1)
        with self.assertRaises(frappe.ValidationError):
            membership.add_members(**a, employees=[contact])
        page = membership.list_members(**a)["data"]
        row = page["items"][0]
        self.assertIn("closed", row["reasons"])
        self.assertTrue(page["secretariat"]["primary_active"])
        args = dict(**a, member_id=row["id"])
        with self.assertRaises(frappe.ValidationError):
            membership.get_history(**b, member_id=row["id"])
        membership.end_membership(**args, modified=row["modified"])
        self.assertEqual(api.get_secretariat(**a)["data"]["member_count"], 0)
        listed = list_secretariats(self.company, search="MEMBERS-")["data"]["items"]
        self.assertEqual({item["id"]: item["member_count"] for item in listed},
                         {first.name: 0, second.name: 1})
        self.assertFalse(membership.list_candidates(**a, search=contact)["data"]["items"])
        ended = membership.get_member(**args)["data"]["member"]
        self.assertEqual(ended["status"], "Ended")
        self.assertEqual(frappe.db.get_value(first.doctype, first.name, "primary_contact"), contact)
        with self.assertRaises(frappe.ValidationError):
            membership.reactivate_membership(**args, modified=row["modified"])
        membership.reactivate_membership(**args, modified=ended["modified"])
        self.assertEqual([e["event"] for e in membership.get_history(**args)["data"]["events"]],
                         ["reactivated", "ended", "created"])
        self.assertIn("unique_secretariat_employee", {x.Key_name for x in frappe.db.sql(
            "show index from `tabASOUD Secretariat Member`", as_dict=True)})
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(kind, row["id"])
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            membership.get_history(**args)

    def test_details_checks_current_office_record_and_write_grant(self):
        local = self._add("DETAILS-A")
        foreign = self._add("DETAILS-B", self.second)
        frappe.defaults.set_user_default("company", self.company)
        result = api.get_secretariat(self.company, local.name)["data"]
        self.assertEqual((result["id"], result["code"], result["coverage"], result["active"]),
                         (local.name, "DETAILS-A", "Company", True))
        self.assertEqual(result["company_name"], frappe.db.get_value("Company", self.company, "company_name"))
        self.assertIsNone(result["primary_contact"])
        self.assertTrue(result["can_edit"])
        self.assertFalse(result["units"])
        for invalid in (foreign.name, "missing"):
            with self.assertRaisesRegex(frappe.ValidationError, "دبیرخانه در دفتر جاری یافت نشد"):
                api.get_secretariat(self.company, invalid)
        with self.assertRaises(frappe.ValidationError):
            api.get_secretariat(self.second, foreign.name)
        with patch("asoud_erp.services.secretariats.has_grant", return_value=False):
            self.assertFalse(api.get_secretariat(self.company, local.name)["data"]["can_edit"])
        with patch.object(type(local), "has_permission", return_value=False):
            with self.assertRaises(frappe.PermissionError):
                api.get_secretariat(self.company, local.name)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            api.get_secretariat(self.company, local.name)

    def test_edit_keeps_code_and_coverage_versions_changes_and_rejects_stale_input(self):
        frappe.defaults.set_user_default("company", self.company)
        unit = frappe.get_doc(dict(doctype="Department", department_name="واحد آزمون ویرایش",
                                  company=self.company)).insert().name
        original = self._add("EDIT-SEC", coverage="Selected", coverage_items=[{"department": unit}])
        before = frappe.get_doc(DOCTYPE, original.name)
        current = api.get_secretariat_edit(self.company, original.name)["data"]
        args = dict(company=self.company, secretariat_id=original.name, modified=current["modified"],
                    title=" دبیرخانه ویرایش‌شده ", primary_contact="", active=False)
        updated = api.update_secretariat(**args)["data"]
        self.assertEqual((updated["title"], updated["code"], updated["company"], updated["active"]),
                         ("دبیرخانه ویرایش‌شده", "EDIT-SEC", self.company, False))
        self.assertEqual(frappe.get_doc(DOCTYPE, original.name).coverage_items[0].as_dict(),
                         before.coverage_items[0].as_dict())
        with self.assertRaisesRegex(frappe.ValidationError, "کاربر دیگری تغییر کرده"):
            api.update_secretariat(**args)
        with self.assertRaises(frappe.ValidationError):
            api.update_secretariat(**(args | {"modified": updated["modified"], "code": "changed"}))
        version = frappe.get_list("Version", filters={"ref_doctype": DOCTYPE, "docname": original.name},
                                  fields=["data", "owner"], order_by="creation desc")[0]
        self.assertEqual(version.owner, "Administrator")
        self.assertIn(["title", before.title, "دبیرخانه ویرایش‌شده"], json.loads(version.data)["changed"])
        original.reload()
        original.title = "Generic"
        with self.assertRaises(frappe.PermissionError):
            original.save()

    def test_edit_contact_can_be_changed_cleared_or_kept_when_inactive(self):
        frappe.defaults.set_user_default("company", self.company)
        contact = frappe.db.get_value("Employee", {"user_id": EMPLOYEE_USER, "company": self.company}, "name")
        foreign = frappe.db.get_value("Employee", {"company": self.second}, "name")
        original = self._add("EDIT-CONTACT", active=0)
        current = api.get_secretariat_edit(self.company, original.name)["data"]
        key = dict(company=self.company, secretariat_id=original.name)
        args = dict(**key, modified=current["modified"], title=original.title, active=True)
        self.assertIn(contact, {row.id for row in api.list_edit_people(**key, search=contact)["data"]["items"]})
        self.assertFalse(api.list_edit_people(**key, search=foreign)["data"]["items"])
        roles_before = frappe.get_roles(EMPLOYEE_USER)
        with self.assertRaises(frappe.ValidationError):
            api.update_secretariat(**args, primary_contact=foreign)
        updated = api.update_secretariat(**args, primary_contact=contact)["data"]
        self.assertEqual(updated["contact"]["id"], contact)
        self.assertTrue(updated["active"])
        try:
            frappe.db.set_value("Employee", contact, "status", "Inactive")
            current = api.get_secretariat_edit(**key)["data"]
            self.assertFalse(current["contact"]["eligible"])
            kept = api.update_secretariat(**key, modified=current["modified"], title="نام دوم",
                                           active=True, primary_contact=contact)["data"]
            self.assertEqual(kept["contact"]["id"], contact)
            cleared = api.update_secretariat(**key, modified=kept["modified"], title=kept["title"],
                                              active=True, primary_contact=None)["data"]
            self.assertIsNone(cleared["contact"])
            self.assertEqual(frappe.get_roles(EMPLOYEE_USER), roles_before)
        finally:
            frappe.db.set_value("Employee", contact, "status", "Active")

    def test_create_is_office_scoped_and_retry_safe(self):
        frappe.defaults.set_user_default("company", self.company)
        unit = frappe.get_doc(dict(doctype="Department", department_name="واحد ثبت دبیرخانه",
                                   company=self.company)).insert().name
        foreign = frappe.get_doc(dict(doctype="Department", department_name="واحد نامجاز",
                                      company=self.second)).insert().name
        contact = frappe.db.get_value("Employee", {"user_id": EMPLOYEE_USER, "company": self.company}, "name")
        units = {row["id"] for row in get_create_options(self.company)["data"]["units"]}
        self.assertIn(unit, units)
        self.assertNotIn(foreign, units)
        self.assertIn(contact, {row.id for row in list_create_people(self.company, search=contact)["data"]["items"]})
        args = dict(company=self.company, title=" دبیرخانه ثبت ", coverage="Selected",
                    departments=[unit], primary_contact=contact, active=0, request_key="create-test-unique-key")
        result = create_secretariat(**args)["data"]
        self.assertRegex(result["code"], r"^SEC-\d{3,}$")
        self.assertEqual(create_secretariat(**args)["data"], result)
        doc = frappe.get_doc(DOCTYPE, result["id"])
        self.assertEqual((doc.title, doc.active, doc.primary_contact), ("دبیرخانه ثبت", 0, contact))
        self.assertEqual([row.department for row in doc.coverage_items], [unit])
        for changed in ({"title": "متفاوت"}, {"departments": [foreign]}, {"departments": []},
                        {"departments": [unit, unit]}, {"branch": "foreign"}, {"code": "SEC-999"}):
            with self.assertRaises(frappe.ValidationError):
                create_secretariat(**(args | changed))
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(dict(doctype=DOCTYPE, title="Generic", company=self.company, code="BYPASS")).insert()
        frappe.defaults.set_user_default("company", self.second)
        with self.assertRaises(frappe.ValidationError):
            create_secretariat(**args)
        frappe.set_user(EMPLOYEE_USER)
        with self.assertRaises(frappe.PermissionError):
            create_secretariat(**args)

    def test_coverage_write_failure_rolls_back_parent_and_allows_retry(self):
        frappe.defaults.set_user_default("company", self.company)
        unit = frappe.get_doc(dict(doctype="Department", department_name="واحد آزمون تراکنش",
                                  company=self.company)).insert().name
        foreign_contact = frappe.db.get_value("Employee", {"company": self.second}, "name")
        self.assertTrue(foreign_contact)
        args = dict(company=self.company, title="آزمون بازگشت تراکنش", coverage="Selected",
                    departments=[unit], active=True, request_key="create-test-rollback-key")
        with self.assertRaises(frappe.ValidationError):
            create_secretariat(**args, primary_contact=foreign_contact)
        with self.assertRaises(frappe.ValidationError):
            create_secretariat(**(args | {"company": ""}))
        with self.assertRaises(frappe.ValidationError):
            create_secretariat(**(args | {"title": " "}))
        with patch.object(ASOUDSecretariatCoverage, "db_insert", side_effect=RuntimeError("fixture write failure")):
            with self.assertRaisesRegex(RuntimeError, "fixture write failure"):
                create_secretariat(**args)
        self.assertFalse(frappe.db.exists(DOCTYPE, {"company": self.company, "title": args["title"]}))
        created = create_secretariat(**args)["data"]
        self.assertEqual(frappe.db.get_value(DOCTYPE, created["id"], "active"), 1)
        self.assertEqual(frappe.db.count("ASOUD Secretariat Coverage", {"parent": created["id"]}), 1)

    def test_search_filters_pagination_and_permission_boundaries(self):
        admin = _user("secretariat-test-admin@example.com", ["System Manager"])
        frappe.get_doc(dict(doctype="User Permission", user=admin, allow="Company", for_value=self.company,
                            apply_to_all_doctypes=1)).insert(ignore_permissions=True)
        frappe.set_user(admin)
        frappe.defaults.set_user_default("company", self.company, user=admin)
        with self.assertRaises(frappe.PermissionError):
            list_secretariats(self.company)  # Native System Manager alone is not site authority.
        frappe.set_user("Administrator")
        from asoud_erp.services.system_admin import bootstrap

        bootstrap(admin, "Explicit secretariat integration fixture")
        frappe.set_user(admin)
        baseline = list_secretariats(self.company)["data"]["counts"]
        frappe.set_user("Administrator")
        foreign_unit = frappe.get_doc(dict(doctype="Department", department_name="واحد خارجی دفتر", company=self.second)).insert()
        foreign = self._add("SEC-A", self.second, active=0, coverage="Selected",
                            coverage_items=[{"department": foreign_unit.name}])
        contact = frappe.db.get_value("Employee", {"user_id": EMPLOYEE_USER, "company": self.company}, "name")
        first = self._add("sec-a", primary_contact=contact)
        self._add("SEC-B", active=0)
        frappe.set_user(admin)
        before = list_secretariats(self.company)["data"]
        self.assertEqual(before["company"], self.company)
        self.assertNotIn("companies", before)
        self.assertEqual(before["counts"], {"all": baseline["all"] + 2,
                                           "active": baseline["active"] + 1,
                                           "inactive": baseline["inactive"] + 1})
        self.assertTrue(before["can_create"])
        result = list_secretariats(self.company, "active", "دبيرخانه‌ مركزي")["data"]
        self.assertEqual(result["counts"], before["counts"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0].code, "SEC-A")
        self.assertTrue(result["items"][0].primary_contact)
        detail = api.get_secretariat(self.company, first.name)["data"]
        self.assertEqual(detail["primary_contact"], result["items"][0].primary_contact)
        self.assertEqual(list_secretariats(self.company, search="%_")["data"]["total"], 0)
        self.assertEqual(len(list_secretariats(self.company, start=1)["data"]["items"]), min(30, before["total"] - 1))
        with self.assertRaisesRegex(frappe.ValidationError, "دفتر کار را انتخاب کنید"):
            list_secretariats()
        with self.assertRaisesRegex(frappe.ValidationError, "دفتر جاری تغییر کرده"):
            list_secretariats(self.second)
        self.assertTrue(frappe.has_permission(DOCTYPE, "read", doc=first))
        self.assertFalse(frappe.has_permission(DOCTYPE, "read", doc=foreign))
        self.assertNotIn(foreign.name, frappe.get_list(DOCTYPE, pluck="name"))
        self.assertFalse(get_list("ASOUD Secretariat Coverage", parent=DOCTYPE, filters={"parent": foreign.name},
                                  fields=["name", "department"]))
        for user in (EMPLOYEE_USER, "Guest"):
            frappe.set_user(user)
            with self.assertRaises(frappe.PermissionError):
                list_secretariats(self.company)

    def test_active_office_is_required_even_when_both_offices_are_authorised(self):
        a = self._add("E2E-A-SCOPE", active=1)
        b = self._add("E2E-B-SCOPE", self.second, active=0)
        frappe.defaults.set_user_default("company", self.company)
        first = list_secretariats(self.company, search=a.code)["data"]
        self.assertEqual(first["items"][0].id, a.name)
        with self.assertRaisesRegex(frappe.ValidationError, "دفتر جاری تغییر کرده"):
            list_secretariats(self.second)
        frappe.defaults.set_user_default("company", self.second)
        with self.assertRaisesRegex(frappe.ValidationError, "دفتر جاری تغییر کرده"):
            list_secretariats(self.company)
        second = list_secretariats(self.second, search=b.code)["data"]
        self.assertEqual(second["items"][0].id, b.name)
        self.assertEqual(list_secretariats(self.second, search=a.code)["data"]["total"], 0)
        self.assertEqual(second["counts"]["all"], frappe.db.count(DOCTYPE, {"company": self.second}))
        self.assertEqual(first["counts"]["all"], frappe.db.count(DOCTYPE, {"company": self.company}))

    def test_validates_multiple_departments_branch_owner_and_unique_code(self):
        def unit(title, company):
            return frappe.get_doc(dict(doctype="Department", department_name=title, company=company)).insert().name

        a = unit("واحد آزمایشی دبیرخانه", self.company)
        b = unit("دوم آزمایشی دبیرخانه", self.company)
        foreign = unit("واحد بیگانه دبیرخانه", self.second)
        d = self._add("SEC-D", coverage="Selected", coverage_items=[{"department": a}, {"department": b}])
        frappe.defaults.set_user_default("company", self.company)
        result = list_secretariats(self.company, search="دوم آزمايشي")["data"]
        self.assertEqual(result["items"][0].id, d.name)
        self.assertEqual(len(result["items"][0].units), 2)
        detail = api.get_secretariat(self.company, d.name)["data"]
        self.assertEqual((detail["coverage"], detail["units"], detail["branches"]),
                         ("Selected", result["items"][0].units, []))
        self.assertIn("unique_secretariat_office_code", {row.Key_name for row in frappe.db.sql(
            "show index from `tabASOUD Secretariat`", as_dict=True)})
        with self.assertRaises(frappe.ValidationError):
            self._add(" sec-d ")
        with self.assertRaises(frappe.ValidationError):
            self._add("SEC-E", coverage="Selected", coverage_items=[{"department": foreign}])
        if not branch_has_company():
            branch = frappe.get_doc(dict(doctype="Branch", branch="شعبه آزمایشی دبیرخانه")).insert()
            with self.assertRaisesRegex(frappe.ValidationError, "مالکیت شرکت"):
                self._add("SEC-F", coverage="Selected", coverage_items=[{"branch": branch.name}])
