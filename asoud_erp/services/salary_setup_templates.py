"""Opt-in Persian metadata templates for native salary setup drafts."""

import frappe

from asoud_erp.services.person_identity import _lock_series

COMPONENTS = (
    ("حقوق پایه", "ASOUD_BASE", "Earning"),
    ("حق مسکن", "ASOUD_HOUSING", "Earning"),
    ("بن کارگری", "ASOUD_FOOD", "Earning"),
    ("حق اولاد", "ASOUD_CHILD", "Earning"),
    ("حق تأهل", "ASOUD_MARRIED", "Earning"),
    ("سنوات", "ASOUD_SENIORITY", "Earning"),
    ("ایاب‌وذهاب", "ASOUD_COMMUTE", "Earning"),
    ("فوق‌العاده مسئولیت", "ASOUD_RESPONSIBILITY", "Earning"),
    ("پاداش", "ASOUD_BONUS", "Earning"),
    ("مساعده", "ASOUD_ADVANCE", "Deduction"),
    ("اقساط", "ASOUD_INSTALLMENT", "Deduction"),
    ("سایر مزایا", "ASOUD_OTHER", "Earning"),
    ("کسورات توافقی", "ASOUD_AGREED_DEDUCTION", "Deduction"),
)
PRESET = "persian_monthly"


def can_create(company=None):
    if not company or not permitted(company, 'Salary Structure', 'create') or not permitted(company, 'Salary Component', 'read'):
        return False
    if permitted(company, 'Salary Component', 'create'):
        return True
    return all(frappe.db.exists('Salary Component', {'salary_component_abbr': abbreviation})
               or frappe.db.exists('Salary Component', label) for label, abbreviation, _ in COMPONENTS)


def options():
    return [{"id": PRESET, "label": "الگوی پایهٔ حقوق و مزایای ماهانه",
             "components": [{"label": label, "type": kind} for label, _, kind in COMPONENTS]}]


def create_draft(company, title, preset):
    if not can_create(company):
        frappe.throw("مجوز ایجاد ساختار و اقلام حقوق را ندارید.", frappe.PermissionError)
    if preset != PRESET or not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        frappe.throw("الگوی معتبر و نام ساختار حقوق را وارد کنید.")
    title = title.strip()
    _lock_series("ASOUD-SALARY-PRESET-SETUP")
    if frappe.db.get_value("Salary Structure", title, "name", for_update=True):
        frappe.throw("ساختار حقوقی با این عنوان وجود دارد. همان ساختار یا عنوان دیگری را انتخاب کنید.")
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not currency:
        frappe.throw("ابتدا واحد پول شرکت را ثبت کنید.")

    frappe.db.savepoint("asoud_salary_setup_draft")
    try:
        rows = {"Earning": [], "Deduction": []}
        for label, abbreviation, kind in COMPONENTS:
            matches = frappe.get_all('Salary Component', or_filters={
                'salary_component': label, 'salary_component_abbr': abbreviation}, pluck='name')
            if len(set(matches)) > 1:
                frappe.throw(f'مؤلفهٔ «{label}» دارای شناسه‌های متعارض است؛ ابتدا اقلام موجود را بررسی کنید.')
            component = frappe.db.get_value("Salary Component", matches[0] if matches else label,
                ["name", "type", "disabled", "statistical_component", "is_income_tax_component",
                 "amount_based_on_formula", "formula", "condition", "depends_on_payment_days",
                 "is_flexible_benefit", "salary_component_abbr"], as_dict=True, for_update=True)
            if component:
                if (component.type != kind or any(component.get(field) for field in (
                    "disabled", "statistical_component", "is_income_tax_component", "amount_based_on_formula",
                    "formula", "condition", "depends_on_payment_days", "is_flexible_benefit",
                ))):
                    frappe.throw(f"مؤلفهٔ «{label}» از قبل با تنظیمات دیگری وجود دارد. آن را در تنظیمات بومی بررسی کنید.")
                if not frappe.has_permission("Salary Component", "read", doc=component.name):
                    frappe.throw("مجوز استفاده از مؤلفهٔ موجود حقوق را ندارید.", frappe.PermissionError)
            else:
                require(company, "Salary Component", "create")
                component = frappe.get_doc({"doctype": "Salary Component", "salary_component": label,
                    "salary_component_abbr": abbreviation, "type": kind, "depends_on_payment_days": 0}).insert()
            rows[kind].append({"salary_component": component.name, "abbr": component.salary_component_abbr})
        draft = frappe.get_doc({"doctype": "Salary Structure", "name": title, "company": company,
            "currency": currency, "is_active": "No", "payroll_frequency": "Monthly",
            "earnings": rows["Earning"], "deductions": rows["Deduction"]}).insert(set_name=title)
    except Exception:
        frappe.db.rollback(save_point="asoud_salary_setup_draft")
        raise
    return {"name": draft.name, "company": draft.company, "docstatus": 0, "is_active": draft.is_active}


KINDS = {'structure': 'Salary Structure', 'component': 'Salary Component',
         'assignment': 'Salary Structure Assignment', 'additional': 'Additional Salary'}
VARIABLE_FIELDS = ('amount_based_on_formula', 'formula', 'condition', 'depends_on_payment_days',
                   'variable_based_on_taxable_salary', 'is_flexible_benefit', 'statistical_component',
                   'do_not_include_in_total')


def permitted(company, doctype, action, name=None):
    from asoud_erp.services.office_permission_scope import has_grant, managed
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.system_admin import is_system_admin

    if not company_access(company) or not frappe.has_permission(doctype, action, doc=name):
        return False
    if doctype == 'Salary Component':
        return action == 'read' or is_system_admin()
    return not managed(frappe.session.user) or has_grant(frappe.session.user, company, doctype, action)


def require(company, doctype, action, name=None):
    from asoud_erp.services.request_access import require_company

    require_company(company)
    if not permitted(company, doctype, action, name):
        frappe.throw('مجوز این عملیات حقوق و مزایا را در دفتر انتخاب‌شده ندارید.', frappe.PermissionError)


def fixed_rows(structure):
    from asoud_erp.services.personnel_compensation import _amount_text

    return [{'salary_component': row.salary_component, 'type': kind,
             'amount': None if any(row.get(k) for k in VARIABLE_FIELDS) else _amount_text(row.amount),
             'variable': any(bool(row.get(k)) for k in VARIABLE_FIELDS)}
            for table, kind in [('earnings', 'Earning'), ('deductions', 'Deduction')]
            for row in (structure.get(table) or [])]


def component_updates(company, structure, updates):
    """Validate explicit amounts against real component identities; preserve zero."""
    from decimal import Decimal

    from asoud_erp.services.personnel_compensation import parse_value

    if not isinstance(updates, list) or len(updates) > 100:
        frappe.throw('فهرست اقلام ثابت معتبر نیست.')
    parsed = {}
    for row in updates:
        if (not isinstance(row, dict) or set(row) != {'salary_component', 'amount'}
                or not isinstance(row['salary_component'], str) or row['salary_component'] in parsed):
            frappe.throw('اقلام ثابت تکراری یا نامعتبر هستند.')
        try:
            parsed[row['salary_component']] = Decimal(parse_value({'amount': str(row['amount'])})['amount'])
        except ValueError as exc:
            frappe.throw(str(exc))
    if not parsed:
        return {}, {}
    components = {r.name: r for r in frappe.get_list('Salary Component', filters={
        'name': ['in', list(parsed) or ['']], 'disabled': 0, 'statistical_component': 0,
        'is_income_tax_component': 0}, fields=['name', 'type', *VARIABLE_FIELDS], limit_page_length=0)}
    if set(components) != set(parsed):
        frappe.throw('مؤلفهٔ فعال و مجاز حقوق را انتخاب کنید.', frappe.PermissionError)
    existing = {r['salary_component']: r for r in fixed_rows(structure)}
    changed = {}
    for name, amount in parsed.items():
        before = existing.get(name)
        if (before and before['variable']) or any(components[name].get(k) for k in VARIABLE_FIELDS):
            frappe.throw('مبلغ قلم فرمولی یا وابسته به محاسبه قابل جایگزینی با مبلغ ثابت نیست.')
        if before is None or before['amount'] is None or Decimal(before['amount']) != amount:
            changed[name] = amount
    return changed, components


def private_structure(company, structure, updates, assignment=None):
    """Copy only for changed detail amounts; never mutate a shared submitted structure."""
    changed, components = component_updates(company, structure, updates)
    if not changed:
        return structure, False
    shared = frappe.db.exists('Salary Structure Assignment', {
        'salary_structure': structure.name, 'name': ['!=', assignment or '']})
    if structure.docstatus != 0 or shared:
        require(company, 'Salary Structure', 'create')
        structure = frappe.copy_doc(structure)
        structure.name = 'حقوق اختصاصی ' + frappe.generate_hash(length=16)
        structure.docstatus = 0
        for child in structure.get_all_children():
            child.docstatus = 0
    else:
        require(company, 'Salary Structure', 'write', structure.name)
    for table in ('earnings', 'deductions'):
        for row in (structure.get(table) or []):
            if row.salary_component in changed:
                row.amount = changed.pop(row.salary_component)
    for name, amount in changed.items():
        structure.append('deductions' if components[name].type == 'Deduction' else 'earnings',
                         {'salary_component': name, 'amount': amount, 'amount_based_on_formula': 0})
    structure.save()
    remaining, _ = component_updates(company, structure, updates)
    if remaining:
        frappe.throw('پیش‌فرض بومی مؤلفه مبلغ درخواستی را جایگزین کرد؛ ابتدا تنظیمات مؤلفه را اصلاح کنید.')
    return structure, True


def record(company, doc):
    result = {key: doc.get(key) for key in ('name', 'docstatus', 'is_active', 'currency',
        'payroll_frequency', 'type', 'description', 'salary_component_abbr', 'disabled')}
    result['revision'] = str(doc.modified)
    result['permissions'] = {a: permitted(company, doc.doctype, a, doc.name)
                             for a in ('read', 'write', 'submit', 'cancel')}
    if doc.doctype == 'Salary Structure':
        result['components'] = fixed_rows(doc)
    return result


def read_settings(company, kind='structure', name=None, search='', state='', start=0, page_length=50):
    from asoud_erp.services.transaction_lines import paging

    if kind not in ('structure', 'component') or not isinstance(search, str) or len(search) > 140:
        frappe.throw('نوع یا عبارت جست‌وجوی تنظیمات معتبر نیست.')
    dt = KINDS[kind]
    require(company, dt, 'read')
    start, length = paging(start, page_length, maximum=100)
    filters = {'company': company} if kind == 'structure' else {}
    if state not in ('', 'draft', 'submitted', 'inactive', 'active'):
        frappe.throw('وضعیت انتخاب‌شده معتبر نیست.')
    if kind == 'structure':
        if state in ('draft', 'submitted'):
            filters['docstatus'] = 0 if state == 'draft' else 1
        elif state in ('inactive', 'active'):
            filters['is_active'] = 'No' if state == 'inactive' else 'Yes'
    elif state in ('inactive', 'active'):
        filters['disabled'] = int(state == 'inactive')
    if search:
        filters['name'] = ['like', '%' + search.strip() + '%']
    fields = ['name', 'docstatus', 'modified'] + (['is_active', 'currency', 'payroll_frequency']
        if kind == 'structure' else ['type', 'disabled', 'salary_component_abbr', 'description'])
    rows = frappe.get_list(dt, filters=filters, fields=fields, order_by='modified desc, name',
                           limit_start=start, limit_page_length=length + 1)
    result = {'company_id': company, 'rows': [{**r, 'revision': str(r.modified)} for r in rows[:length]],
              'next_start': start + length if len(rows) > length else None,
              'permissions': {a: permitted(company, dt, a) for a in ('read', 'create', 'write', 'submit', 'cancel')}}
    if name:
        require(company, dt, 'read', name)
        doc = frappe.get_doc(dt, name)
        if kind == 'structure' and doc.company != company:
            frappe.throw('ساختار متعلق به این دفتر نیست.', frappe.PermissionError)
        result['record'] = record(company, doc)
    return result


def save_settings(company, kind, values, name=None, revision=None):
    from asoud_erp.services.action_permissions import atomic
    from asoud_erp.services.security_audit import record as audit

    if kind not in ('structure', 'component'):
        frappe.throw('نوع تنظیمات معتبر نیست.')
    dt = KINDS[kind]
    require(company, dt, 'write' if name else 'create', name)
    values = frappe.parse_json(values) if isinstance(values, str) else values
    allowed = {'title', 'components', 'currency', 'payroll_frequency'} if kind == 'structure' else {
        'title', 'salary_component_abbr', 'type', 'description'}
    if not isinstance(values, dict) or set(values) - allowed:
        frappe.throw('فیلدهای تنظیمات حقوق معتبر نیستند.')
    with atomic('salary_settings'):
        doc = frappe.get_doc(dt, name, for_update=True) if name else frappe.new_doc(dt)
        if name and (str(doc.modified) != revision or doc.docstatus != 0):
            frappe.throw('فقط پیش‌نویس با نسخهٔ جاری قابل ویرایش است.', frappe.TimestampMismatchError)
        if kind == 'structure':
            if name and doc.company != company:
                frappe.throw('ساختار متعلق به این دفتر نیست.', frappe.PermissionError)
            if not name:
                doc.company = company
                doc.currency = frappe.db.get_value('Company', company, 'default_currency')
                doc.is_active = 'No'
            if values.get('currency') and values['currency'] != doc.currency:
                frappe.throw('واحد پول ساختار باید با واحد پول دفتر سازگار باشد.')
            frequency = values.get('payroll_frequency', doc.payroll_frequency or 'Monthly')
            if frequency not in {'Monthly', 'Fortnightly', 'Bimonthly', 'Weekly', 'Daily'}:
                frappe.throw('دورهٔ ساختار حقوق معتبر نیست.')
            doc.payroll_frequency = frequency
            changed, components = component_updates(company, doc, values.get('components', []))
            for table in ('earnings', 'deductions'):
                for row in (doc.get(table) or []):
                    if row.salary_component in changed:
                        row.amount = changed.pop(row.salary_component)
            for key, amount in changed.items():
                doc.append('deductions' if components[key].type == 'Deduction' else 'earnings',
                           {'salary_component': key, 'amount': amount})
        else:
            if name and any(values.get(k, doc.get(k)) != doc.get(k) for k in ('type', 'salary_component_abbr')):
                frappe.throw('نوع و اختصار مؤلفهٔ موجود قابل تغییر نیست.')
            if not name:
                if values.get('type') not in ('Earning', 'Deduction'):
                    frappe.throw('نوع مؤلفه را انتخاب کنید.')
                abbreviation = values.get('salary_component_abbr')
                if not isinstance(abbreviation, str) or not abbreviation.strip() or len(abbreviation) > 30:
                    frappe.throw('اختصار معتبر برای مؤلفه وارد کنید.')
                doc.update({'type': values['type'], 'salary_component_abbr': abbreviation.strip(),
                            'depends_on_payment_days': 0})
            description = values.get('description', doc.description or '')
            if not isinstance(description, str) or len(description) > 1000:
                frappe.throw('توضیح مؤلفه معتبر نیست.')
            doc.description = description
        if not name:
            title = values.get('title')
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
                frappe.throw('نام معتبر را وارد کنید.')
            if kind == 'component':
                doc.salary_component = title.strip()
            doc.insert(set_name=title.strip())
        else:
            doc.save()
        if kind == 'structure':
            remaining, _ = component_updates(company, doc, values.get('components', []))
            if remaining:
                frappe.throw('پیش‌فرض بومی مؤلفه با مبلغ درخواستی سازگار نیست.')
        audit('salary.settings.save', company=company, target_type=dt, target=doc.name, strict=True)
        return {'company_id': company, 'record': record(company, doc)}


def change_state(company, kind, name, revision, action, reason):
    from asoud_erp.services.action_permissions import atomic
    from asoud_erp.services.office_permission_scope import hr_subject_access
    from asoud_erp.services.security_audit import record as audit

    if kind not in KINDS or action not in ('submit', 'cancel', 'enable', 'disable'):
        frappe.throw('عملیات حقوق معتبر نیست.')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        frappe.throw('دلیل عملیات را وارد کنید.')
    dt = KINDS[kind]
    permission = action if action in ('submit', 'cancel') else 'write'
    require(company, dt, permission, name)
    with atomic('salary_state'):
        if kind in ('assignment', 'additional'):
            person = frappe.db.get_value(dt, name, 'employee')
            if not hr_subject_access(company, person, dt, permission):
                frappe.throw('مجوز این عملیات برای پرسنل را ندارید.', frappe.PermissionError)
            frappe.db.get_value('Employee', person, 'name', for_update=True)
        doc = frappe.get_doc(dt, name, for_update=True)
        if kind != 'component' and doc.company != company:
            frappe.throw('سند متعلق به این دفتر نیست.', frappe.PermissionError)
        if str(doc.modified) != revision:
            frappe.throw('سند تغییر کرده است؛ دوباره دریافت کنید.', frappe.TimestampMismatchError)
        if kind in ('assignment', 'additional'):
            if not hr_subject_access(company, doc.employee, dt, permission):
                frappe.throw('مجوز این عملیات برای پرسنل را ندارید.', frappe.PermissionError)
            if action == 'submit' and frappe.db.get_value('Employee', doc.employee, 'status') != 'Active':
                frappe.throw('همکاری پرسنل فعال نیست.')
        if kind == 'additional' and action == 'submit':
            from asoud_erp.services.personnel_compensation import (
                _assignment,
                _dates,
                _references,
                _subject,
                validate_effective,
            )

            subject = _subject(company, doc.employee)
            effective = _dates(doc)
            validate_effective(subject, effective)
            current = _assignment(subject, effective)
            if not current or current.currency != doc.currency:
                frappe.throw('تخصیص یا واحد پول تاریخ اثر قلم تغییر کرده است.')
            require(company, 'Salary Component', 'read', doc.salary_component)
            if frappe.db.get_value('Salary Component', doc.salary_component, 'disabled'):
                frappe.throw('مؤلفهٔ قلم حقوق غیرفعال است.')
            pair = (doc.ref_doctype, doc.ref_docname)
            if any(pair) and not any((ref['doctype'], ref['name']) == pair for ref in _references(subject, selected=pair)):
                frappe.throw('مرجع باید متعلق به همین پرسنل و دفتر باشد.')
        if kind == 'assignment' and action == 'cancel':
            frappe.throw('لغو تخصیص رسمی باید در مسیر بومی و با بررسی وابستگی‌ها انجام شود.')
        if kind == 'assignment' and action == 'submit':
            frappe.db.get_value('Employee', doc.employee, 'name', for_update=True)
            if frappe.db.exists(dt, {'employee': doc.employee, 'company': company, 'docstatus': 1}):
                frappe.throw('تغییر رسمی حقوق باید از مسیر حکم تأییدشده اعمال شود.')
            structure = frappe.get_doc('Salary Structure', doc.salary_structure, for_update=True)
            if structure.company != company:
                frappe.throw('ساختار متعلق به این دفتر نیست.', frappe.PermissionError)
            if structure.docstatus == 0:
                require(company, 'Salary Structure', 'submit', structure.name)
                structure.is_active = 'Yes'
                structure.submit()
        if action in ('submit', 'cancel'):
            if kind == 'component' or doc.docstatus != (0 if action == 'submit' else 1):
                frappe.throw('وضعیت سند برای این عملیات معتبر نیست.')
            if kind == 'structure' and action == 'submit':
                doc.is_active = 'Yes'
            getattr(doc, action)()
        else:
            if kind == 'assignment' or doc.docstatus == 2 or (kind == 'additional' and not doc.is_recurring):
                frappe.throw('فعال‌سازی فقط برای ساختار، مؤلفه یا قلم تکرارشونده مجاز است.')
            doc.set('is_active' if kind == 'structure' else 'disabled',
                    ('Yes' if action == 'enable' else 'No') if kind == 'structure' else int(action == 'disable'))
            doc.save()
        doc.add_comment('Comment', text=reason.strip())
        audit('salary.' + action, company=company, target_type=dt, target=doc.name, strict=True)
        return {'company_id': company, 'employee_id': doc.get('employee'), 'record': record(company, doc)}


def order_values(company, rows):
    """Resolve published order rows by exact identity, never fuzzy name matching."""
    if not isinstance(rows, list) or not rows or len(rows) > 100:
        frappe.throw('اقلام حکم معتبر نیستند.')
    values, updates, seen = {}, [], set()
    for row in rows:
        if not isinstance(row, dict):
            frappe.throw('قلم حکم معتبر نیست.')
        if row.get('new_amount') is None:
            continue  # Legacy optional template rows have no proposed change.
        if row.get('period', 'monthly') != 'monthly':
            frappe.throw('قلم غیرماهانه باید از مسیر اقلام موردی ثبت شود.')
        key, reference = row.get('id'), row.get('old_ref') or ''
        if not isinstance(reference, str):
            frappe.throw('شناسهٔ مرجع قلم حکم معتبر نیست.')
        field = ('base' if key == 'base_salary' or reference == 'payroll.base_salary' else
                 'variable' if key in ('variable', 'variable_pay') or reference == 'payroll.variable' else None)
        component = row.get('salary_component')
        if not field:
            if not component and reference.startswith('component.'):
                component = reference.removeprefix('component.')
            if not component and key in ('housing', 'food'):
                abbreviation = 'ASOUD_HOUSING' if key == 'housing' else 'ASOUD_FOOD'
                matches = frappe.get_list('Salary Component', or_filters={'salary_component_abbr': abbreviation,
                    'name': 'حق مسکن' if key == 'housing' else 'بن کارگری'}, pluck='name', limit_page_length=2)
                if len(matches) == 1:
                    component = matches[0]
            if not component and isinstance(key, str) and frappe.db.exists('Salary Component', key):
                component = key
            if not component:
                frappe.throw('قلم حکم فاقد نگاشت معتبر به مؤلفهٔ حقوق است: ' + str(key))
            require(company, 'Salary Component', 'read', component)
            if row.get('type') and frappe.db.get_value('Salary Component', component, 'type') != row['type']:
                frappe.throw('نوع قلم حکم با مؤلفهٔ حقوق سازگار نیست.')
        identity = ('field', field) if field else ('component', component)
        if identity in seen:
            frappe.throw('یک قلم حقوق در حکم بیش از یک بار تغییر کرده است.')
        seen.add(identity)
        if field:
            values[field] = str(row['new_amount'])
        else:
            updates.append({'salary_component': component, 'amount': str(row['new_amount'])})
    if not values and not updates:
        frappe.throw('حکم تغییر قابل اعمال ندارد.')
    return {**values, 'components': updates}
