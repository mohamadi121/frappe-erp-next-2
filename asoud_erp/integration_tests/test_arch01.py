from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import setup
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    EMPLOYEE_A_USER,
    HR_MANAGER_USER,
    MANAGER_USER,
    SECOND_COMPANY,
    SYSTEM_APPROVER_USER,
    setup_tenancy,
)
from asoud_erp.services.detail_code_service import next_detail_code
from asoud_erp.services.office_structure import metadata_for


class TestArch01(APITestCase):
    def test_policy_is_scoped_versioned_and_only_applied_at_creation(self):
        from asoud_erp.api.v1 import party
        from asoud_erp.services.person_policy import load

        people = setup_tenancy()
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        initial = load(self.company)
        settings = {"prefix": "X-", "width": 6, "start": "000071", "suffix": "Q", "allow_override": False}
        frappe.set_user(EMPLOYEE_A_USER)
        with self.assertRaises(frappe.PermissionError):
            setup.save_person_code_policy(self.company, initial["revision"], settings)
        frappe.set_user(SYSTEM_APPROVER_USER)
        with self.assertRaises(frappe.PermissionError):
            setup.save_person_code_policy(SECOND_COMPANY, initial["revision"], settings)
        frappe.set_user("Administrator")
        saved = setup.save_person_code_policy(self.company, initial["revision"], settings)["data"]
        with self.assertRaises(frappe.ValidationError):
            setup.save_person_code_policy(self.company, initial["revision"], settings)
        employee = frappe.get_doc("Employee", people["employee_a"])
        employee.employee_number = "000173"
        with self.assertRaises(frappe.ValidationError):
            employee.save()
        direct = frappe.get_doc("ASOUD Company Setup", self.company)
        direct.person_code_policy = "{}"
        with self.assertRaises(frappe.PermissionError):
            direct.save()
        group = str(75000000 + uuid4().int % 900000)
        frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": group, "group_name": group}).insert()

        def create(code=None):
            return party.save_party(company=self.company, display_name="Test " + uuid4().hex,
                                    party_type="Individual", roles=["Other"], detail_groups=[group],
                                    identity_request_id=str(uuid4()), manual_person_code=code)["data"]

        first = create()
        self.assertEqual(first["shared_person_code"], "X-000071Q")
        self.assertEqual(create()["shared_person_code"], "X-000072Q")
        setup.save_person_code_policy(self.company, saved["revision"], {**settings, "allocation": "manual"})
        self.assertEqual(create("X-000091Q")["shared_person_code"], "X-000091Q")
        with self.assertRaises(frappe.ValidationError):
            create("X-000091Q")
        self.assertEqual(party.list_parties(self.company, search="X-000071Q")["data"][0]["name"], first["name"])

    def test_native_detail_permissions_follow_the_party_company(self):
        data = setup_tenancy()
        kind = "ASOUD Floating Detail"
        key = data["floating_detail"]
        for owner, visible in [(data["party_a"], True), (data["party_b"], False)]:
            frappe.set_user("Administrator")
            frappe.db.set_value(kind, key, {"linked_doctype": "ASOUD Party Profile", "linked_document": owner})
            frappe.set_user(MANAGER_USER)
            self.assertEqual(key in frappe.get_list(kind, filters={"name": key}, pluck="name"), visible)
            if visible:
                frappe.get_doc(kind, key).check_permission("read")
            else:
                with self.assertRaises(frappe.PermissionError):
                    frappe.get_doc(kind, key).check_permission("read")

    def test_native_branch_stays_with_its_company(self):
        name = "ARCH01-" + uuid4().hex[:12]
        result = setup.create_branch(self.company, name)["data"]
        self.assertEqual(result["company"], self.company)
        self.assertIn(name, metadata_for([self.company])[self.company]["branches"])
        self.assertFalse(frappe.db.exists("Company", name))

    def test_company_boundary_and_native_employee_transfer(self):
        setup_tenancy()
        first, second, foreign = ["ARCH01-" + uuid4().hex[:12] for _ in range(3)]
        for company, branch in [(self.company, first), (self.company, second), (SECOND_COMPANY, foreign)]:
            setup.create_branch(company, branch)
        employee = frappe.get_doc("Employee", frappe.db.get_value(
            "Employee", {"company": self.company, "user_id": EMPLOYEE_A_USER}, "name"))
        employee.employee_number = "000472"
        employee.branch = first
        employee.save()
        employee.branch = second
        employee.save()
        employee.reload()
        self.assertEqual(employee.employee_number, "000472")
        employee.branch = foreign
        with self.assertRaises(frappe.ValidationError):
            employee.save()
        frappe.set_user(SYSTEM_APPROVER_USER)
        with self.assertRaises(frappe.PermissionError):
            setup.create_branch(SECOND_COMPANY, "ARCH01-denied")
        self.assertFalse(frappe.has_permission("Branch", "read", doc=foreign))
        frappe.set_user(HR_MANAGER_USER)
        visible = frappe.get_list("Branch", pluck="name", filters={"name": ["in", [first, foreign]]})
        self.assertIn(first, visible)
        self.assertNotIn(foreign, visible)
        self.assertFalse(frappe.has_permission("Branch", "read", doc=foreign))
        frappe.set_user(EMPLOYEE_A_USER)
        with self.assertRaises(frappe.PermissionError):
            setup.create_branch(self.company, "ARCH01-denied")

    def test_parallel_detail_allocation(self):
        site = frappe.local.site
        start = "0" + str(100000000 + uuid4().int % 800000000)
        group = frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": start,
                                "group_name": "ARCH01 " + start}).insert().name
        frappe.db.commit()
        barrier = Barrier(2)

        def allocate():
            frappe.init(site=site)
            try:
                frappe.connect()
                barrier.wait(timeout=20)
                code = next_detail_code(group, 5)
                frappe.get_doc({"doctype": "ASOUD Floating Detail", "detail_group": group,
                                "detail_code": code, "title": "ARCH01", "detail_type": "Other"}).insert()
                frappe.db.commit()
                return code
            finally:
                frappe.destroy()

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(allocate) for _ in range(2)]
                self.assertEqual({job.result() for job in results}, {start, str(int(start) + 1).zfill(len(start))})
        finally:
            frappe.db.rollback()
            frappe.db.delete("ASOUD Floating Detail", {"detail_group": group})
            frappe.db.delete("ASOUD Detail Group", {"name": group})
            frappe.db.commit()

    def test_native_dedicated_numbers_and_shared_allocation_share_company_space(self):
        from asoud_erp.api.v1 import party

        data = setup_tenancy()
        if not frappe.db.exists("ASOUD Company Setup", self.company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": self.company,
                            "office_type": "Legal"}).insert()
        group_code = str(880000000 + uuid4().int % 9000000)
        frappe.get_doc({"doctype": "ASOUD Detail Group", "group_code": group_code, "group_name": group_code}).insert()
        original = frappe.get_doc("Employee", data["employee_a"])
        original.employee_number = group_code
        original.save()
        shared = party.save_party(company=self.company, display_name="Review " + uuid4().hex,
            party_type="Individual", roles=["Other"], detail_groups=[group_code],
            identity_request_id=str(uuid4()))["data"]["shared_person_code"]
        self.assertEqual(shared, str(int(group_code) + 1))

        candidate = frappe.get_doc({"doctype": "Employee", "first_name": "Review Candidate",
            "company": self.company, "gender": "Male", "date_of_birth": "1994-01-01",
            "date_of_joining": "2025-01-01", "status": "Active"}).insert()
        for value in (group_code, shared):
            candidate.reload()
            candidate.employee_number = value
            with self.assertRaises(frappe.ValidationError):
                candidate.save()
        foreign = frappe.get_doc("Employee", data["employee_b"])
        foreign.employee_number = group_code
        foreign.save()
        original.reload()
        original.emergency_phone_number = "0123456789"
        original.save()
        self.assertEqual(original.employee_number, group_code)
