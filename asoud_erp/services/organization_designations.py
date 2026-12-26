import json

import frappe

from asoud_erp.services.organization_labels import persian_designation

TEMPLATES = ("مدیرعامل", "مدیر مالی", "مدیر منابع انسانی", "کارشناس منابع انسانی",
             "حسابدار", "کارشناس فروش", "کارشناس پشتیبانی", "کارشناس فناوری اطلاعات")


def _configured(setup):
    try:
        values = json.loads(setup.get("designation_ids") or "[]")
    except ValueError:
        frappe.throw("تنظیمات عناوین شغلی این دفتر معتبر نیست.")
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        frappe.throw("تنظیمات عناوین شغلی این دفتر معتبر نیست.")
    return set(values)


def options(company):
    from asoud_erp.services.personnel_employee import chart_jobs

    if not company or not frappe.has_permission("Designation", "read"):
        return []
    setup_name = frappe.db.get_value("ASOUD Company Setup", {"company": company}, "name")
    names = _configured(frappe.get_doc("ASOUD Company Setup", setup_name)) if setup_name else set()
    names.update(row["designation"] for row in chart_jobs(company) if row["designation"])
    names.update(frappe.get_all("Employee", filters={"company": company, "designation": ["is", "set"]},
                                pluck="designation", distinct=True, limit_page_length=0))
    if not names:
        return []
    rows = frappe.get_list("Designation", filters={"name": ["in", sorted(names)]},
                           fields=["name", "designation_name"], order_by="designation_name",
                           limit_page_length=0)
    return [row for row in rows if persian_designation(row.designation_name)]


def add(company, title):
    if not isinstance(title, str):
        frappe.throw("عنوان شغلی را با حروف فارسی وارد کنید.")
    title = " ".join((title or "").replace("ي", "ی").replace("ك", "ک").split())
    if not persian_designation(title) or len(title) > 100:
        frappe.throw("عنوان شغلی را با حروف فارسی وارد کنید.")
    setup_name = frappe.db.get_value("ASOUD Company Setup", {"company": company}, "name")
    if not setup_name or not frappe.get_meta("ASOUD Company Setup").has_field("designation_ids"):
        frappe.throw("تنظیمات عنوان شغلی این دفتر در دسترس نیست.")
    setup = frappe.get_doc("ASOUD Company Setup", setup_name, for_update=True)
    names = _configured(setup)
    existing = frappe.get_list("Designation", filters={"designation_name": title},
                                pluck="name", limit_page_length=2)
    if len(existing) > 1:
        frappe.throw("چند عنوان هم‌نام ثبت شده است.")
    if existing:
        name = existing[0]
    else:
        name = frappe.get_doc({"doctype": "Designation", "designation_name": title}).insert().name
    if name not in names:
        # The organization endpoint already verifies the office and management role.
        names.add(name)
        setup.db_set("designation_ids", json.dumps(sorted(names), ensure_ascii=False))
    return {"name": name, "designation_name": title}
