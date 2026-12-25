from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import setup
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.integration_tests.tenancy import (
    EMPLOYEE_A_USER,
    HR_MANAGER_USER,
    SECOND_COMPANY,
    SYSTEM_APPROVER_USER,
    setup_tenancy,
)
from asoud_erp.services.detail_code_service import next_detail_code
from asoud_erp.services.office_structure import metadata_for


class TestArch01(APITestCase):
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
