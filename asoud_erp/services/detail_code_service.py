import frappe
from frappe import _


def next_detail_code(detail_group: str, digits: int, *, policy=None, manual=None) -> str:
    """Use the numeric group code as the first detail code, then increment it.

    ``digits`` is retained for API compatibility with older ASOUD clients; the
    configured group code now defines both the range and its starting value.
    """
    # Group ranges can overlap. Serialize allocation site-wide, but preserve
    # the configured starting point and the historical codes of each group.
    from asoud_erp.services.person_identity import _lock_series

    _lock_series("ASOUD-FLOATING-DETAIL-ALLOCATION")
    group_rows = frappe.db.sql(
        """
        select group_code
        from `tabASOUD Detail Group`
        where name = %s and disabled = 0
        for update
        """,
        (detail_group,),
        as_dict=True,
    )
    if not group_rows:
        frappe.throw(_("Active detail group does not exist"))
    start_code = str(group_rows[0]["group_code"]).strip()
    if not start_code.isdigit():
        frappe.throw(_("Detail group code must be numeric"))

    # This must also be a locking/current read. A regular get_all under
    # MariaDB REPEATABLE READ can retain the snapshot from before waiting for
    # the group lock and calculate the same code in concurrent requests.
    existing_rows = frappe.db.sql(
        """
        select detail_code
        from `tabASOUD Floating Detail`
        where detail_group = %s
        for update
        """,
        (detail_group,),
        as_list=True,
    )
    if policy:
        from asoud_erp.services.person_policy import code_format

        fmt = code_format(policy, start_code)
        if policy["allocation"] == "manual":
            number = fmt.parse(manual) if isinstance(manual, str) and len(manual) <= 34 else None
            if number is None or number < fmt.start:
                frappe.throw("کد دستی با قالب یا شمارهٔ آغازین گروه سازگار نیست.")
            if frappe.db.get_value("ASOUD Floating Detail", {"detail_code": manual}, "name", for_update=True):
                frappe.throw("این کد قبلاً استفاده شده و نیازمند بررسی است.")
            return manual
        if policy["prefix"] or policy["suffix"] or policy["start"] != "group_code" or policy["width"] != "group_code":
            used = [fmt.parse(str(row[0])) for row in existing_rows if row and row[0]]
            candidate = max([fmt.start - 1, *(n for n in used if n is not None)]) + 1
            while frappe.db.get_value("ASOUD Floating Detail", {"detail_code": fmt.render(candidate)},
                                      "name", for_update=True):
                candidate += 1
            return fmt.render(candidate)
    numeric_codes = [
        int(str(row[0]).strip())
        for row in existing_rows
        if row and str(row[0]).strip().isdigit()
    ]
    start = int(start_code)
    candidate = max([start - 1, *numeric_codes]) + 1
    while True:
        code = str(candidate).zfill(len(start_code))
        if not frappe.db.get_value(
            "ASOUD Floating Detail", {"detail_code": code}, "name", for_update=True,
        ):
            return code
        candidate += 1

