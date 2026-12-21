"""ERPNext base data (setup-wizard fixtures) that a fresh site never got.

Creating a Company needs records the ERPNext setup wizard installs once
(`Warehouse Type: Transit`, UOMs, Item Groups, ...). On a site where the wizard
never ran those are missing and the Company insert fails. Installing them here,
only while they are missing, keeps office creation self-sufficient and never
re-runs the wizard on a site that already has the data.
"""

MARKER_DOCTYPE = "Warehouse Type"
MARKER_NAME = "Transit"


def base_data_missing(exists=None) -> bool:
    """True when the marker record of the ERPNext base data does not exist."""
    if exists is None:
        import frappe

        exists = frappe.db.exists
    return not exists(MARKER_DOCTYPE, MARKER_NAME)


def ensure_erpnext_base_data(country="Iran", exists=None, installer=None) -> bool:
    """Install the ERPNext base data when it is missing; returns True when it was installed."""
    if not base_data_missing(exists):
        return False
    if installer is None:
        from erpnext.setup.setup_wizard.operations.install_fixtures import install

        installer = install
    installer(country)
    return True