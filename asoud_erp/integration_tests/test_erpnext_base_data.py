"""A new Company is created only once the ERPNext base data exists.

Proven on the demo server: on a site whose setup wizard never ran, ``save_office``
answered 417 «Could not find Warehouse Type: Transit», because ERPNext's Company
creation needs the fixture records (Warehouse Type, UOMs, Item Groups) that only
``install_fixtures.install`` writes.

The CI site runs the wizard (``erpnext.setup.utils.before_tests``), so the marker
record is always there and the guard never fires. Both branches are therefore
proven by patching the installer and, for the missing branch, the marker lookup;
the marker itself cannot be deleted because the default warehouses of every
Company link to it.
"""

from unittest.mock import patch

import frappe
from erpnext.setup.setup_wizard.operations import install_fixtures

from asoud_erp.api.v1 import setup
from asoud_erp.integration_tests.fixtures import APITestCase
from asoud_erp.services import erpnext_base_data


class TestErpnextBaseData(APITestCase):
    def _office_name(self) -> str:
        return "ASOUD Base Data " + frappe.generate_hash(length=6)

    def test_the_marker_is_present_on_an_installed_site(self):
        self.assertTrue(frappe.db.exists(erpnext_base_data.MARKER_DOCTYPE, erpnext_base_data.MARKER_NAME))

    def test_missing_base_data_installs_it_before_the_company_is_created(self):
        real_exists = frappe.db.exists
        real_install = install_fixtures.install
        installed = []

        def exists(doctype, *args, **kwargs):
            # Only the marker lookup is faked; every other record stays real.
            if doctype == erpnext_base_data.MARKER_DOCTYPE and args == (erpnext_base_data.MARKER_NAME,) \
                    and not installed:
                return False
            return real_exists(doctype, *args, **kwargs)

        def install(country=None):
            installed.append(country)
            return real_install(country)

        with patch.object(frappe.db, "exists", side_effect=exists), \
                patch.object(install_fixtures, "install", side_effect=install):
            office = setup.save_office("Personal", self._office_name())["data"]
        # Back outside the patch: the Company and its warehouses must be real rows.

        self.assertEqual(installed, ["Iran"])
        self.assertTrue(frappe.db.exists("Company", office["company"]))
        self.assertTrue(frappe.db.exists("Warehouse",
                                         {"warehouse_name": "Goods In Transit", "company": office["company"]}))

    def test_present_base_data_installs_nothing_and_creates_the_office(self):
        with patch.object(install_fixtures, "install") as installer:
            office = setup.save_office("Personal", self._office_name())["data"]
        installer.assert_not_called()
        self.assertTrue(frappe.db.exists("Company", office["company"]))

    def test_ensure_reads_the_real_site(self):
        self.assertFalse(erpnext_base_data.base_data_missing())
        self.assertFalse(erpnext_base_data.ensure_erpnext_base_data())
        self.assertTrue(erpnext_base_data.base_data_missing(exists=lambda doctype, name: False))