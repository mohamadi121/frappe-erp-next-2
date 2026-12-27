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


def options(company, *, include_legacy=False):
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
    return [row for row in rows if include_legacy or persian_designation(row.designation_name)]


def legacy_review(company):
    """Never relabel a global Designation that another office also uses."""
    rows = [r for r in options(company, include_legacy=True) if not persian_designation(r.designation_name)]
    names = {r.name for r in rows}
    if not names:
        return []
    shared = set(frappe.get_all('Employee', filters={'company': ['!=', company],
        'designation': ['in', sorted(names)]}, pluck='designation', distinct=True, limit_page_length=0))
    for setup in frappe.get_all('ASOUD Company Setup', filters={'company': ['!=', company]},
        fields=['designation_ids'], limit_page_length=0):
        shared.update(_configured(setup) & names)
    for chart in frappe.get_all('ASOUD Organization Chart', filters={'company': ['!=', company]},
        fields=['structure_json'], limit_page_length=0):
        shared.update(r.get('designation_id') for r in json.loads(chart.structure_json or '[]'))
    return [dict(r, can_replace=True, shared=r.name in shared, can_correct=r.name not in shared and frappe.has_permission('Designation', 'write', doc=r.name),
        reason='عنوان مشترک؛ فقط ارجاعات همین دفتر به عنوان فارسی منتقل می‌شوند.' if r.name in shared else '') for r in rows]


def correct_legacy(company, changes, confirmed):
    from asoud_erp.services import security_audit

    if isinstance(changes, str):
        try:
            changes = json.loads(changes)
        except ValueError:
            frappe.throw('ساختار اصلاح عنوان معتبر نیست.')
    if not confirmed or not isinstance(changes, list) or not 1 <= len(changes) <= 50:
        frappe.throw('تأیید مدیر و فهرست حداکثر پنجاه عنوان لازم است.')
    frappe.get_doc('Company', company, for_update=True)
    available = {r['name']: r for r in legacy_review(company)}
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {'name', 'previous', 'title'} or not isinstance(change['name'], str):
            frappe.throw('ساختار اصلاح عنوان معتبر نیست.')
        row = available.get(change['name'])
        if not row or not row['can_correct'] or change['name'] in seen:
            frappe.throw('اصلاح عنوان انتخاب‌شده در این دفتر مجاز نیست.', frappe.PermissionError)
        if row['designation_name'] != change['previous']:
            frappe.throw('عنوان تغییر کرده است؛ فهرست را دوباره دریافت کنید.')
        if not isinstance(change['title'], str) or not persian_designation(change['title']) or len(change['title']) > 100:
            frappe.throw('عنوان اصلاح‌شده باید فارسی باشد.')
        seen.add(change['name'])
    frappe.db.savepoint('designation_label_correction')
    try:
        for change in sorted(changes, key=lambda r: r['name']):
            doc = frappe.get_doc('Designation', change['name'], for_update=True)
            doc.check_permission('write')
            if doc.designation_name != change['previous']:
                frappe.throw('عنوان تغییر کرده است؛ فهرست را دوباره دریافت کنید.')
            # Designation uses field:designation_name naming. save() copies the
            # stable ID back into that field; this reviewed label-only correction
            # must retain every existing Link and is audited below.
            doc.db_set('designation_name', change['title'].strip())
        security_audit.record('organization.designations.correct', company=company,
            target_type='Company', target=company, details={'changes': changes}, strict=True)
    except Exception:
        frappe.db.rollback(save_point='designation_label_correction')
        raise
    return {'corrected': len(changes)}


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


def replace_preview_or_apply(company, changes, *, confirmed=False, preview=False, expected_preview=None):
    """Review current-office links; never rename a shared native Designation."""
    from asoud_erp.services import security_audit
    from asoud_erp.services.personnel_native import fingerprint

    if isinstance(changes, str):
        try:
            changes = json.loads(changes)
        except ValueError:
            frappe.throw('ساختار اصلاح عنوان معتبر نیست.')
    if not isinstance(changes, list) or not 1 <= len(changes) <= 50:
        frappe.throw('فهرست حداکثر پنجاه عنوان لازم است.')
    # Match the organization save lock order before computing the review token.
    frappe.db.sql('select name from tabCompany where name=%s for update', company)
    frappe.db.sql('select name from tabEmployee where company=%s order by name for update', company)
    available = {r['name']: r for r in legacy_review(company)}
    prepared, seen = [], set()
    for change in changes:
        if not isinstance(change, dict) or set(change) - {'name', 'previous', 'title', 'replace'}:
            frappe.throw('ساختار اصلاح عنوان معتبر نیست.')
        name, title = change.get('name'), change.get('title')
        row = available.get(name) if isinstance(name, str) else None
        if not row or name in seen or row['designation_name'] != change.get('previous'):
            frappe.throw('عنوان تغییر کرده است؛ فهرست را دوباره دریافت کنید.')
        replace = change.get('replace') is True
        if not replace and not row['can_correct']:
            frappe.throw('عنوان مشترک فقط با انتقال ارجاعات دفتر اصلاح می‌شود.')
        if not isinstance(title, str):
            frappe.throw('عنوان فارسی معتبر وارد کنید.')
        title = ' '.join(title.replace('ي', 'ی').replace('ك', 'ک').split())
        if not persian_designation(title) or len(title) > 100:
            frappe.throw('عنوان فارسی معتبر وارد کنید.')
        seen.add(name)
        prepared.append({'name': name, 'previous': row['designation_name'], 'title': title, 'replace': replace})
    moving = {r['name'] for r in prepared if r['replace']}
    employees = frappe.get_all('Employee', filters={'company': company, 'designation': ['in', sorted(moving)]},
        fields=['name', 'designation', 'modified'], order_by='name', limit_page_length=0) if moving else []
    chart_name = frappe.db.get_value('ASOUD Organization Chart', {'company': company}, 'name')
    chart = frappe.get_doc('ASOUD Organization Chart', chart_name, for_update=True) if chart_name else None
    rows = json.loads(chart.structure_json or '[]') if chart else []
    setup_name = frappe.db.get_value('ASOUD Company Setup', {'company': company}, 'name')
    if not setup_name:
        frappe.throw('ابتدا تنظیمات دفتر را تکمیل کنید.')
    setup = frappe.get_doc('ASOUD Company Setup', setup_name, for_update=True)
    configured = _configured(setup)
    token = fingerprint([prepared, [dict(r, modified=str(r.modified)) for r in employees],
        rows, chart and chart.revision, sorted(configured)])
    summary = [{'source': r['previous'], 'target': r['title'], 'replace': r['replace'],
        'employees': sum(e.designation == r['name'] for e in employees),
        'positions': sum(row.get('designation_id') == r['name'] for row in rows) if r['replace'] else 0}
        for r in prepared]
    for employee in employees:
        from asoud_erp.api.v1.personnel import _employee_permission
        _employee_permission(employee.name, company, write=True)
    if chart and any(row.get('designation_id') in moving for row in rows):
        chart.check_permission('write')
    if preview:
        return {'preview_token': token, 'changes': summary}
    if not confirmed or token != expected_preview:
        frappe.throw('پیش‌نمایش معتبر و تأیید مدیر لازم است؛ تغییرات را دوباره بررسی کنید.')
    frappe.db.savepoint('designation_office_replacement')
    try:
        targets = {r['name']: add(company, r['title'])['name'] for r in prepared if r['replace']}
        if chart and any(row.get('designation_id') in targets for row in rows):
            chart.check_permission('write')
            for row in rows:
                if row.get('designation_id') in targets:
                    row['designation_id'] = targets[row['designation_id']]
            chart.structure_json = json.dumps(rows, ensure_ascii=False)
            chart.save()  # Existing validation, revision and assignment history.
        for item in employees:
            employee = frappe.get_doc('Employee', item.name)
            employee.designation = targets[item.designation]
            employee.save(ignore_version=False)
        setup.reload()
        configured = _configured(setup) - set(targets)
        configured.update(targets.values())
        setup.db_set('designation_ids', json.dumps(sorted(configured), ensure_ascii=False))
        labels = [{k: r[k] for k in ('name', 'previous', 'title')} for r in prepared if not r['replace']]
        if labels:
            correct_legacy(company, labels, True)
        security_audit.record('organization.designations.replace', company=company,
            target_type='Company', target=company, details={'changes': prepared, 'targets': targets,
                'employees': [r.name for r in employees]}, strict=True)
    except Exception:
        frappe.db.rollback(save_point='designation_office_replacement')
        raise
    return {'corrected': len(prepared), 'changes': summary}
