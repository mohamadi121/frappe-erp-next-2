"""Add opt-in delivery metadata without broadcasting legacy notes."""
def execute():
    from asoud_erp.services.announcement_access import ensure_fields
    ensure_fields()
