import json

import frappe
from frappe import _

from asoud_erp.api.v1.floating_detail import (
    _accessible_companies,
    _linked_company,
    _may_manage_catalogue,
    _require_linked_company,
)
from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services.account_code_service import next_account_code
from asoud_erp.services.chart_template_service import template_rows
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.office_permission_scope import managed
from asoud_erp.services.request_access import require_company


def _authorize(company, action):
    """Chart rights never authorize operations on the shared detail catalogue."""
    require_company(company)
    scoped = managed(frappe.session.user)
    if scoped:
        business.require(company, f"accounting.chart.{action}")
    else:
        require_roles(business.ACCOUNTS if action == "read" else business.CONFIG)
    return scoped


def _deny_shared():
    frappe.throw("دسترسی کدینگ دفتر شامل تغییر تفصیلی شناور و گروه‌های مشترک نیست.", frappe.PermissionError)


def _require_chart_record_access(company, scoped):
    """No active operation-specific referral exists for the chart editor."""
    restricted = scoped and not business.allowed(company, 'accounting.chart.read')
    if restricted:
        frappe.throw('ویرایش یا حذف بدون مشاهده در این سند مسیر ارجاع معتبر ندارد.', frappe.PermissionError)


def _detail_groups(value):
    groups = json.loads(value) if isinstance(value, str) else value
    if not isinstance(groups, list) or any(not isinstance(g, str) or not g for g in groups):
        frappe.throw(_("Invalid detail group selection"))
    groups = list(dict.fromkeys(groups))
    for group in groups:
        if not frappe.db.exists("ASOUD Detail Group", {"name": group, "disabled": 0}):
            frappe.throw(_("Detail group is missing or disabled"))
    return groups


def _selected_groups(company, account):
    return frappe.get_all("ASOUD Account Mapping",
        filters={"company": company, "account": account, "disabled": 0, "allow_floating_detail": 1},
        pluck="detail_group")


def _save_groups(company, account, groups):
    from asoud_erp.api.v1.detail_group import save_account_mapping
    for group in _selected_groups(company, account):
        if group not in groups:
            save_account_mapping(company, account, group, enabled=0)
    for group in groups:
        save_account_mapping(company, account, group)


def _account_level(company: str, account_number: str | None, is_group: int | bool) -> str:
    if not int(is_group):
        return "Ledger"
    setup = frappe.get_doc("ASOUD Company Setup", company)
    length = len(str(account_number or ""))
    return "Group" if length <= int(setup.group_code_digits or 1) else "General"


def _resolve_parent_account(company: str, value: str | None) -> str | None:
    """Accept an ERPNext account name or its ASOUD account code for imports."""
    candidate = str(value or "").strip()
    if not candidate:
        return None
    if frappe.db.exists("Account", {"name": candidate, "company": company, "is_group": 1}):
        return candidate
    return frappe.db.get_value(
        "Account",
        {"company": company, "account_number": candidate, "is_group": 1},
        "name",
    )


@frappe.whitelist()
def list_accounts(company: str) -> dict:
    scoped = _authorize(company, "read")
    fetch = frappe.get_list if scoped else frappe.get_all
    rows = fetch(
        "Account",
        filters={"company": company, "account_number": ["is", "set"]},
        fields=[
            "name",
            "account_number",
            "account_name",
            "parent_account",
            "root_type",
            "is_group",
            "disabled",
            "account_type",
            "asoud_account_level",
        ],
        order_by="account_number asc",
        limit_page_length=0,
    )
    digits = None
    for row in rows:
        level = row.pop("asoud_account_level", None)
        if not level and row.is_group:
            if digits is None:
                digits = int(frappe.db.get_value("ASOUD Company Setup", company, "group_code_digits") or 1)
            level = "Group" if len(str(row.account_number or "")) <= digits else "General"
        row["asoud_level"] = level or "Ledger"
        row["detail_groups"] = []
    if scoped:
        return success(rows)
    accounts = {row.name: row for row in rows}
    mappings = frappe.get_all(
        "ASOUD Account Mapping",
        filters={"company": company, "disabled": 0, "allow_floating_detail": 1},
        fields=["account", "detail_group"],
        limit_page_length=0,
    )
    # A floating detail is a site-wide catalogue row; its linked record is the
    # tenant. Expanded details follow the same rule as
    # `floating_detail.list_floating_details` (F-P4 / F8-remnant).
    allowed_companies = set(_accessible_companies())
    can_see_unlinked = _may_manage_catalogue()
    for mapping in mappings:
        if mapping.account in accounts:
            accounts[mapping.account]["detail_groups"].append(mapping.detail_group)
        details = frappe.get_all(
            "ASOUD Floating Detail",
            filters={"detail_group": mapping.detail_group, "disabled": 0},
            fields=["name", "detail_code", "title", "linked_doctype", "linked_document"],
            order_by="detail_code asc",
            limit_page_length=0,
        )
        for detail in details:
            linked = _linked_company(detail.get("linked_doctype"), detail.get("linked_document"))
            if linked:
                if linked not in allowed_companies:
                    continue
            elif not can_see_unlinked:
                continue
            rows.append(
                {
                    "name": f"DETAIL::{detail.name}::{mapping.account}",
                    "account_number": detail.detail_code,
                    "account_name": detail.title,
                    "parent_account": mapping.account,
                    "root_type": None,
                    "is_group": 0,
                    "disabled": 0,
                    "account_type": "ASOUD Floating Detail",
                    "asoud_level": "Detail",
                }
            )
    return success(rows)


@frappe.whitelist()
def preview_next_code(company: str, level: str, parent_account: str | None = None) -> dict:
    _authorize(company, "read")
    return success({"account_number": next_account_code(company, level, parent_account)})


@frappe.whitelist(methods=["POST"])
def create_account(
    company: str,
    account_name: str,
    level: str,
    parent_account: str | None = None,
    account_number: str | None = None,
    auto_code: int | bool = 1,
    root_type: str | None = None,
    account_type: str | None = None,
    detail_groups: str | list[str] | None = None,
) -> dict:
    scoped = _authorize(company, "create")
    return _create_account(company, account_name, level, parent_account, account_number, auto_code,
                           root_type, account_type, detail_groups, scoped=scoped)


def _create_account(company, account_name, level, parent_account=None, account_number=None, auto_code=1,
                    root_type=None, account_type=None, detail_groups=None, *, scoped):
    if scoped and not business.allowed(company, 'accounting.chart.read') and (level != 'Group' or parent_account):
        frappe.throw('ثبت بدون مشاهده فقط برای گروه جدید با والد تعیین‌شده توسط سرور مجاز است.', frappe.PermissionError)
    if scoped and (level == "Detail" or detail_groups not in (None, [], "[]")):
        _deny_shared()
    if not account_name or len(account_name.strip()) < 3:
        frappe.throw(_("Account name must contain at least 3 characters"))
    groups = _detail_groups(detail_groups) if detail_groups is not None else []
    if level not in {"Group", "General", "Ledger", "Detail"}:
        frappe.throw(_("Invalid account level"))
    if level == "Detail" and groups:
        frappe.throw(_("A floating detail cannot own detail groups"))
    if level == "Detail":
        mapping = frappe.db.get_value(
            "ASOUD Account Mapping",
            {
                "company": company,
                "account": parent_account,
                "disabled": 0,
                "allow_floating_detail": 1,
            },
            ["name", "detail_group"],
            as_dict=True,
        )
        if not mapping:
            frappe.throw(_("Selected ledger is not mapped to a floating detail group"))
        from asoud_erp.api.v1.floating_detail import create_floating_detail

        response = create_floating_detail(
            title=account_name,
            detail_type="Other",
            detail_group=mapping.detail_group,
            detail_code=account_number,
        )
        data = response["data"]
        return success(
            {
                "name": f"DETAIL::{data['name']}::{parent_account}",
                "account_number": data["detail_code"],
                "account_name": data["title"],
                "parent_account": parent_account,
                "root_type": root_type,
                "is_group": 0,
                "disabled": 0,
                "account_type": "ASOUD Floating Detail",
                "asoud_level": "Detail",
            }
        )
    if level == "Group" and not parent_account:
        parent_account = frappe.db.get_value(
            "Account",
            {
                "company": company,
                "root_type": root_type or "Asset",
                "is_group": 1,
                "parent_account": ["is", "not set"],
            },
            "name",
        )
    if not parent_account:
        frappe.throw(_("A valid parent account is required"))
    if not frappe.db.exists(
        "Account", {"name": parent_account, "company": company, "is_group": 1}
    ):
        frappe.throw(_("Parent account is not a group in the selected company"))
    code = next_account_code(company, level, parent_account) if auto_code or not account_number else account_number
    is_group = 1 if level in {"Group", "General"} and not groups else 0
    doc = frappe.get_doc(
        {
            "doctype": "Account",
            "company": company,
            "account_name": account_name.strip(),
            "account_number": code,
            "parent_account": parent_account,
            "is_group": is_group,
            "asoud_account_level": level,
            "root_type": root_type,
            "account_type": account_type,
        }
    )
    doc.insert()
    if groups:
        _save_groups(company, doc.name, groups)
    result = doc.as_dict()
    result["asoud_level"] = level
    result["detail_groups"] = [] if scoped else groups
    return success(result)


@frappe.whitelist(methods=["POST"])
def import_accounts(company: str, rows: str | list[dict]) -> dict:
    """Import a validated batch atomically; Frappe rolls the request back on failure."""
    scoped = _authorize(company, "create")
    payload = json.loads(rows) if isinstance(rows, str) else rows
    if not isinstance(payload, list) or not payload or len(payload) > 500:
        frappe.throw(_("The import must contain between 1 and 500 rows"))

    created = []
    for index, row in enumerate(payload, start=2):
        if not isinstance(row, dict):
            frappe.throw(_("Invalid row at line {0}").format(index))
        level = str(row.get("level") or "").strip()
        if level not in {"Group", "General", "Ledger"}:
            frappe.throw(_("Invalid account level at line {0}").format(index))
        parent = _resolve_parent_account(company, row.get("parent_account"))
        if row.get("parent_account") and not parent:
            frappe.throw(_("Parent account was not found at line {0}").format(index))
        response = _create_account(
            scoped=scoped,
            company=company,
            account_name=str(row.get("account_name") or ""),
            level=level,
            parent_account=parent,
            account_number=row.get("account_number"),
            auto_code=0 if row.get("account_number") else 1,
            root_type=row.get("root_type") or "Asset",
            account_type=row.get("account_type"),
        )
        created.append(response["data"])
    return success(created)


@frappe.whitelist()
def preview_chart_template(company: str, template: str = "Iran Standard") -> dict:
    _authorize(company, "read")
    if not frappe.db.exists("Company", company):
        frappe.throw(_("Company does not exist"))
    try:
        rows = template_rows(template)
    except ValueError as exc:
        frappe.throw(_(str(exc)))
    return success({"company": company, "template": template, "rows": rows})


@frappe.whitelist(methods=["POST"])
def apply_chart_template(company: str, template: str = "Iran Standard") -> dict:
    scoped = _authorize(company, "create")
    if not frappe.db.exists("Company", company):
        frappe.throw(_("Company does not exist"))
    existing_coded_accounts = frappe.get_all(
        "Account",
        filters={"company": company, "account_number": ["is", "set"]},
        pluck="name",
        limit_page_length=1,
    )
    if existing_coded_accounts:
        frappe.throw(
            _(
                "Chart template cannot be applied over existing coded accounts. "
                "Remove the current manual chart or continue editing it manually."
            )
        )
    rows = template_rows(template)
    created_by_key: dict[str, str] = {}
    created = []
    for row in rows:
        existing = frappe.db.exists(
            "Account", {"company": company, "account_number": row["key"]}
        )
        if existing:
            created_by_key[row["key"]] = existing
            continue
        parent = created_by_key.get(row.get("parent_key"))
        response = _create_account(
            scoped=scoped,
            company=company,
            account_name=row["title"],
            level=row["level"],
            parent_account=parent,
            account_number=row["key"],
            auto_code=0,
            root_type=row["root_type"],
        )
        data = response["data"]
        created_by_key[row["key"]] = data["name"]
        created.append(data)
    return success(created, meta={"template": template, "created_count": len(created)})


def _validate_detail_company(company: str, account: str) -> None:
    parts = account.split("::", 2)
    if len(parts) != 3:
        frappe.throw(_("Invalid floating detail reference"))
    frappe.get_doc("Company", company).check_permission("read")
    if not frappe.db.exists("Account", {"name": parts[2], "company": company}):
        frappe.throw(_("Account does not belong to the selected company"))
    detail = frappe.db.get_value(
        "ASOUD Floating Detail",
        parts[1],
        ["detail_group", "linked_doctype", "linked_document"],
        as_dict=True,
    )
    if not detail or not detail.detail_group or not frappe.db.exists(
        "ASOUD Account Mapping",
        {"company": company, "account": parts[2], "detail_group": detail.detail_group,
         "disabled": 0, "allow_floating_detail": 1},
    ):
        frappe.throw(_("Floating detail does not belong to the selected account"))
    # The detail itself has no company column; the record it is linked to is the
    # tenant boundary. Refuse to mutate another company's detail through a
    # shared group (F-P2).
    _require_linked_company(detail.linked_doctype, detail.linked_document)


@frappe.whitelist(methods=["POST"])
def delete_account(company: str, account: str) -> dict:
    """Delete an unused leaf account while preserving ERPNext accounting integrity."""
    scoped = _authorize(company, "delete")
    if account.startswith("DETAIL::"):
        if scoped:
            _deny_shared()
        _validate_detail_company(company, account)
        detail_name = account.split("::", 2)[1]
        if not frappe.db.exists("ASOUD Floating Detail", detail_name):
            frappe.throw(_("Floating detail does not exist"))
        frappe.delete_doc("ASOUD Floating Detail", detail_name)
        return success({"name": account, "deleted": True})
    if not frappe.db.exists("Account", {"name": account, "company": company}):
        frappe.throw(_("Account does not belong to the selected company"))
    doc = frappe.get_doc("Account", account)
    _require_chart_record_access(company, scoped)
    if frappe.db.exists("Account", {"parent_account": account, "company": company}):
        frappe.throw(_("Delete child accounts before deleting this account"))
    if scoped and _selected_groups(company, account):
        _deny_shared()
    doc.check_permission("delete")
    frappe.delete_doc("Account", account)
    return success({"name": account, "deleted": True})


@frappe.whitelist(methods=["POST"])
def update_account(
    company: str,
    account: str,
    account_name: str,
    parent_account: str | None = None,
    disabled: int | bool = 0,
    root_type: str | None = None,
    account_type: str | None = None,
    detail_groups: str | list[str] | None = None,
) -> dict:
    scoped = _authorize(company, "edit")
    if account.startswith("DETAIL::"):
        if scoped:
            _deny_shared()
        _validate_detail_company(company, account)
        detail_name = account.split("::", 2)[1]
        if not frappe.db.exists("ASOUD Floating Detail", detail_name):
            frappe.throw(_("Floating detail does not exist"))
        doc = frappe.get_doc("ASOUD Floating Detail", detail_name)
        doc.title = str(account_name or "").strip()
        doc.disabled = int(bool(disabled))
        doc.save()
        return success(
            {
                "name": account,
                "account_number": doc.detail_code,
                "account_name": doc.title,
                "parent_account": parent_account or account.split("::", 2)[2],
                "root_type": root_type,
                "is_group": 0,
                "disabled": doc.disabled,
                "account_type": "ASOUD Floating Detail",
                "asoud_level": "Detail",
            }
        )
    if not frappe.db.exists("Account", {"name": account, "company": company}):
        frappe.throw(_("Account does not belong to the selected company"))
    doc = frappe.get_doc("Account", account)
    _require_chart_record_access(company, scoped)
    title = str(account_name or "").strip()
    if len(title) < 3:
        frappe.throw(_("Account name must contain at least 3 characters"))
    if parent_account and not frappe.db.exists(
        "Account", {"name": parent_account, "company": company, "is_group": 1}
    ):
        frappe.throw(_("Parent account is not a group in the selected company"))
    level = doc.get("asoud_account_level") or _account_level(company, doc.account_number, doc.is_group)
    if scoped and detail_groups not in (None, [], "[]"):
        _deny_shared()
    groups = _selected_groups(company, account) if scoped or detail_groups is None else _detail_groups(detail_groups)
    target_group = int(level in {"Group", "General"} and not groups)
    if groups and frappe.db.exists("Account", {"parent_account": account}):
        frappe.throw(_("An account with children cannot become terminal"))
    if target_group != int(doc.is_group) and frappe.db.exists("GL Entry", {"account": account}):
        frappe.throw(_("An account with posted entries cannot change group status"))
    # Remove mappings while the account is still a leaf, before converting back.
    if not scoped and not groups:
        _save_groups(company, account, [])
    doc.is_group = target_group
    doc.asoud_account_level = level
    doc.account_name = title
    doc.parent_account = parent_account
    doc.disabled = int(bool(disabled))
    if root_type:
        doc.root_type = root_type
    if account_type is not None:
        doc.account_type = account_type
    doc.save()
    if not scoped and groups:
        _save_groups(company, account, groups)
    result = doc.as_dict()
    result["asoud_level"] = level
    result["detail_groups"] = [] if scoped else groups
    return success(result)
