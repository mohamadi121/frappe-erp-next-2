"""Register reads; ownership comes exclusively from the parent."""

import frappe

from asoud_erp.services.secretariat_scope import current_office
from asoud_erp.services.secretariat_search import normalise, sql_normalise
from asoud_erp.services.secretariats import _can_edit, _document, _edit_doc

REGISTER = "ASOUD Secretariat Register"
PAGE = 30
STATUSES = ("all", "active", "inactive")
TYPES = ("all", "Incoming", "Outgoing")
TYPE_LABEL = "case r.register_type when 'Incoming' then 'نامه‌های وارده دفاتر وارده' else 'نامه‌های صادره دفاتر صادره' end"
BASE = " from `tabASOUD Secretariat Register` r where r.secretariat=%(secretariat)s"
FIELDS = "select r.name as id, r.register_name as title, r.register_code as code, r.register_type as type, r.is_active as active"


def _parent(company, secretariat_id):
    if not frappe.db.get_value("User", frappe.session.user, "enabled") or frappe.session.user == "Guest":
        frappe.throw("حساب کاربری فعال نیست.", frappe.PermissionError)
    return _document(current_office(company), secretariat_id)


def _writable_parent(company, secretariat_id, *, lock=False, capability="registers.manage"):
    _parent(company, secretariat_id)
    return _edit_doc(company, secretariat_id, lock=lock, capability=capability)


def _header(doc):
    return dict(id=doc.name, title=doc.title, code=doc.code, active=bool(doc.active), company=doc.company,
                company_name=frappe.db.get_value("Company", doc.company, "company_name") or doc.company)


def _serialize(row):
    return dict(row, active=bool(row.active))


def listing(company, secretariat_id, search, status, register_type, start):
    doc = _parent(company, secretariat_id)
    if status not in STATUSES or register_type not in TYPES or len(search) > 120 or not 0 <= start <= 1_000_000:
        frappe.throw("فیلتر یا شمارهٔ صفحهٔ دفاتر ثبت معتبر نیست.")
    values = dict(secretariat=doc.name, start=start, limit=PAGE)
    counts = frappe.db.sql(
        "select count(*) as `all`, coalesce(sum(r.is_active=1),0) as active, "
        "coalesce(sum(r.is_active=0),0) as inactive" + BASE, values, as_dict=True)[0]
    where = []
    if status != "all":
        values["active"] = int(status == "active")
        where.append("r.is_active=%(active)s")
    if register_type != "all":
        values["type"] = register_type
        where.append("r.register_type=%(type)s")
    if needle := normalise(search):
        values["needle"] = needle
        expressions = (sql_normalise(column) for column in ("r.register_name", "r.register_code", TYPE_LABEL))
        where.append("(" + " or ".join(f"locate(%(needle)s, {expr})>0" for expr in expressions) + ")")
    filtered = BASE + "".join(" and " + clause for clause in where)
    total = frappe.db.sql("select count(*)" + filtered, values)[0][0]
    rows = frappe.db.sql(FIELDS + filtered + " order by r.register_name,r.name limit %(limit)s offset %(start)s",
                         values, as_dict=True)
    return dict(company=doc.company, secretariat=_header(doc), can_manage=_can_edit(doc, "registers.manage"),
                counts={key: int(counts[key]) for key in STATUSES}, total=total,
                next_start=start + PAGE if start + PAGE < total else None,
                items=[_serialize(row) for row in rows])


def details(company, secretariat_id, register_id):
    parent = _parent(company, secretariat_id)
    doc = _register(parent, register_id)
    from asoud_erp.services.secretariat_numbering import summary

    return dict(_detail_data(parent, doc), numbering_saved_year=summary(parent.company, doc.name))


def _register(parent, register_id, *, lock=False):
    filters = {"name": register_id, "secretariat": parent.name}
    name = frappe.db.get_value(REGISTER, filters, "name", for_update=lock) if register_id else None
    if not name:
        frappe.throw("دفتر ثبت در این دبیرخانه یافت نشد.", title="SECRETARIAT_REGISTER_NOT_FOUND")
    doc = frappe.get_doc(REGISTER, name, for_update=lock)
    if doc.secretariat != parent.name:
        frappe.throw("دفتر ثبت در این دبیرخانه یافت نشد.", title="SECRETARIAT_REGISTER_NOT_FOUND")
    return doc


def _detail_data(parent, doc):
    manage = _can_edit(parent, "registers.manage")
    return dict(company=parent.company, secretariat=_header(parent),
                register=dict(id=doc.name, title=doc.register_name, code=doc.register_code,
                              type=doc.register_type, active=bool(doc.is_active)),
                revision=str(doc.modified), can_edit=manage, can_view_history=manage, can_view_numbering=True)
