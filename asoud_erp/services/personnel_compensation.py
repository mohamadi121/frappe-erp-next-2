"""Native fixed-pay drafts and separate Additional Salary records; no payroll posting."""

import json
from datetime import date
from decimal import Decimal
from re import fullmatch

import frappe
from frappe.utils import getdate

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.office_permission_scope import hr_subject_access
from asoud_erp.services.personnel_native import fingerprint
from asoud_erp.services.request_access import require_company
from asoud_erp.services.transaction_lines import paging

RECORD = "Additional Salary"
ASSIGNMENT = "Salary Structure Assignment"
ROLES = ("System Manager", "HR Manager", "HR User", "Payroll Manager")
ORDER_TYPES = {"ASOUD Hiring Order": "حکم استخدام", "ASOUD Salary Change Order": "حکم تغییر حقوق"}
FIELDS = {"salary_component", "amount", "payroll_date", "is_recurring", "from_date", "to_date",
          "ref_doctype", "ref_docname", "currency"}
AUDITED_FIELDS = ("salary_component", "amount", "currency", "is_recurring", "payroll_date", "from_date", "to_date")
RECORD_FIELDS = sorted((FIELDS - {"currency"}) | {"name", "type", "docstatus", "disabled", "modified", "currency"})


def _subject(company, employee):
    require_roles(ROLES, company)
    require_company(company)
    subject = frappe.db.get_value("Employee", {"company": company, "name": employee},
                                  ["name", "company", "status"], as_dict=True)
    if not subject or not frappe.has_permission("Employee", "read", doc=employee):
        frappe.throw("پرسنل انتخاب‌شده در این شرکت در دسترس نیست.", frappe.PermissionError)
    return subject


def _may(subject, permission):
    return (hr_subject_access(subject.company, subject.name, RECORD, permission)
            and frappe.has_permission(RECORD, permission))


def _assignment(subject, effective_date):
    if not hr_subject_access(subject.company, subject.name, ASSIGNMENT):
        return None
    fields = ["name", "salary_structure", "from_date", "base", "variable", "currency"]
    filters = {"company": subject.company, "employee": subject.name,
               "docstatus": 1, "from_date": ["<=", effective_date]}
    if not frappe.has_permission(ASSIGNMENT, "read"):
        return None
    rows = frappe.get_list(ASSIGNMENT, filters=filters, fields=fields,
                           order_by="from_date desc, name asc", limit_page_length=2)
    # Two effective assignments on the same day do not have a known winner.
    if not rows or (len(rows) > 1 and rows[0].from_date == rows[1].from_date):
        return None
    return rows[0]


def _definition(subject, assignment):
    if not assignment or not frappe.has_permission("Salary Structure", "read"):
        return None, []
    structures = frappe.get_list("Salary Structure", filters={"name": assignment.salary_structure,
        "company": subject.company}, fields=["name", "currency", "payroll_frequency"], limit_page_length=1)
    if not structures:
        return None, []
    structure = structures[0]
    definitions = frappe.get_all("Salary Detail", filters={"parenttype": "Salary Structure", "parent": structure.name,
        "parentfield": ["in", ["earnings", "deductions"]]}, fields=["salary_component", "parentfield", "amount",
        "amount_based_on_formula", "formula", "condition", "depends_on_payment_days",
        "variable_based_on_taxable_salary", "is_flexible_benefit"], order_by="parentfield asc, idx asc",
        limit_page_length=0)
    components = []
    for row in definitions:
        variable = any(row.get(key) for key in ("amount_based_on_formula", "formula", "condition",
                       "depends_on_payment_days", "variable_based_on_taxable_salary", "is_flexible_benefit"))
        components.append({"salary_component": row.salary_component, "source": "Salary Detail",
                           "type": "Earning" if row.parentfield == "earnings" else "Deduction",
                           "amount": _amount_text(row.amount) if not variable else None,
                           "variable": variable, "currency": structure.currency,
                           "frequency": structure.payroll_frequency})
    return {"name": assignment.name, "salary_structure": structure.name, "from_date": str(assignment.from_date),
            "base": _amount_text(assignment.base), "variable": _amount_text(assignment.variable),
            "currency": structure.currency, "frequency": structure.payroll_frequency}, components


def _amount_text(value):
    return format(Decimal(str(value)), "f") if value is not None else None


def _order_reference(row, employee):
    try:
        data = json.loads(row.values_json or "{}")
    except (ValueError, TypeError):
        return None
    person = data.get("employee") if isinstance(data, dict) else None
    if person != employee:
        return None
    title = ORDER_TYPES[row.reference_doctype]
    return {"doctype": "ASOUD Form Entry", "name": row.name,
            "label": " · ".join(filter(None, (title, str(data.get("number") or ""))))}


def _references(subject, *, selected=None):
    references = []
    if frappe.has_permission("Contract", "read") and hr_subject_access(
        subject.company, subject.name, "Contract",
    ):
        filters = {"party_type": "Employee", "party_name": subject.name, "docstatus": ["<", 2]}
        if selected and selected[0] == "Contract":
            filters["name"] = selected[1]
        rows = frappe.get_list("Contract", filters=filters, fields=["name", "start_date"],
                               order_by="start_date desc, name asc", limit_page_length=60)
        offices = {}
        if rows:
            for entry in frappe.get_all("ASOUD Form Entry", filters={"reference_doctype": "Contract",
                "reference_name": ["in", [row.name for row in rows]]}, fields=["reference_name", "company"],
                limit_page_length=0):
                offices.setdefault(entry.reference_name, set()).add(entry.company)
        references.extend({"doctype": "Contract", "name": row.name,
                           "label": f"قرارداد · {row.start_date}" if row.start_date else "قرارداد"}
                          for row in rows if offices.get(row.name, {subject.company}) == {subject.company})
    if frappe.has_permission("ASOUD Form Entry", "read"):
        filters = {"company": subject.company, "reference_doctype": ["in", list(ORDER_TYPES)],
                   "values_json": ["like", f"%{subject.name}%"]}
        if selected and selected[0] == "ASOUD Form Entry":
            filters["name"] = selected[1]
        rows = frappe.get_list("ASOUD Form Entry", filters=filters, fields=["name", "reference_doctype", "values_json"],
                               order_by="modified desc, name asc", limit_page_length=120)
        references.extend(item for row in rows if (item := _order_reference(row, subject.name)))
    return references


def _row(subject, row, labels, can_edit):
    output = {key: row.get(key) for key in RECORD_FIELDS
              if key not in {"modified", "ref_doctype", "ref_docname"}}
    for field in ("payroll_date", "from_date", "to_date"):
        output[field] = str(output[field]) if output[field] else None
    reference = labels.get((row.ref_doctype, row.ref_docname))
    return {**output, "company_id": subject.company, "employee_id": subject.name,
            "amount": _amount_text(row.amount), "source": RECORD, "reference": reference,
            "can_edit": bool(can_edit and row.docstatus == 0),
            "revision": fingerprint([subject.company, subject.name, row.name, str(row.modified)])}


def _record_history(subject, names):
    history = {name: [] for name in names}
    if not history:
        return history
    operations = frappe.get_all(
        "ASOUD Personnel Operation",
        filters={"employee": subject.name, "action": ["in", [f"compensation:{name}" for name in names]]},
        fields=["action", "owner", "creation"], order_by="creation desc, name desc", limit_page_length=250,
    )
    for operation in operations:
        history[operation.action.removeprefix("compensation:")].append({
            "by": operation.owner, "at": str(operation.creation),
        })
    return history


def _record_versions(names):
    history = {name: [] for name in names}
    if not history:
        return history
    for event in frappe.get_all("Version", filters={"ref_doctype": RECORD, "docname": ["in", names]},
                                fields=["docname", "owner", "creation", "data"], order_by="creation desc, name desc",
                                limit_page_length=250):
        try:
            data = json.loads(event.data or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and "asoud_change_reason" in data:
            history[event.docname].append({"by": event.owner, "at": str(event.creation),
                "reason": data["asoud_change_reason"],
                "changes": [row for row in data.get("changed", []) if len(row) == 3 and row[0] in AUDITED_FIELDS]})
    return history


def read(company, employee, limit_start, limit_page_length, effective_date=None):
    subject = _subject(company, employee)
    if not _may(subject, "read"):
        frappe.throw("برای مشاهدهٔ این اقلام حقوقی در این دفتر مجوز ندارید.", frappe.PermissionError)
    start, length = paging(limit_start, limit_page_length, maximum=50)
    try:
        effective = date.fromisoformat(effective_date) if effective_date else getdate()
    except (ValueError, TypeError):
        frappe.throw('تاریخ مؤثر معتبر نیست.')
    assignment = _assignment(subject, effective)
    can_edit = bool(subject.status == "Active" and assignment and _may(subject, "create"))
    can_update = subject.status == "Active" and _may(subject, "write")
    definition, structure_rows = _definition(subject, assignment)
    records = frappe.get_list(RECORD, filters={"company": company, "employee": employee},
                              fields=RECORD_FIELDS, order_by="modified desc, name asc",
                              limit_start=start, limit_page_length=length + 1)
    history = _record_history(subject, [row.name for row in records[:length]])
    versions = _record_versions([row.name for row in records[:length]])
    references = _references(subject)
    label_lookup = {(row["doctype"], row["name"]): row for row in references}
    components = frappe.get_list("Salary Component", filters={"disabled": 0, "statistical_component": 0,
                                 "is_income_tax_component": 0}, fields=["name", "type"],
                                 order_by="name", limit_page_length=200) if (can_edit or can_update) and frappe.has_permission(
                                     "Salary Component", "read",
                                 ) else []
    return {"company_id": company, "employee_id": employee, "can_edit": can_edit,
            "can_edit_fixed": bool(definition and _fixed_permission(subject, 'create')),
            "effective_date": str(effective),
            "fixed_source_revision": _source_revision(assignment) if definition else None,
            "fixed_drafts": _fixed_drafts(subject),
            "currency": assignment.currency if assignment else None, "components": components,
            "assignment": definition, "structure_components": structure_rows, "references": references,
            "records": [{**_row(subject, row, label_lookup, can_update), "history": history[row.name],
                         "change_history": versions[row.name]}
                        for row in records[:length]],
            "next_start": start + length if len(records) > length else None}


def parse_value(values):
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError as exc:
            raise ValueError("ساختار اطلاعات حقوق معتبر نیست.") from exc
    if not isinstance(values, dict) or not values or values.keys() - FIELDS:
        raise ValueError("فیلدهای اطلاعات حقوق معتبر نیستند.")
    parsed = {}
    for field, value in values.items():
        if field == "amount":
            if not isinstance(value, str) or not fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,6})?", to_ascii_digits(value)):
                raise ValueError("مبلغ باید عدد نامنفی با حداکثر چهارده رقم و شش رقم اعشار باشد.")
            parsed[field] = to_ascii_digits(value)
        elif field == "is_recurring":
            if not (isinstance(value, (bool, int)) and value in (0, 1)):
                raise ValueError("دورهٔ پرداخت معتبر نیست.")
            parsed[field] = int(value)
        else:
            if value is not None and (not isinstance(value, str) or len(value) > 140):
                raise ValueError("مقدار واردشده معتبر نیست.")
            parsed[field] = (value.strip() or None) if value else None
    return parsed


def _dates(doc):
    required = ("from_date", "to_date") if doc.is_recurring else ("payroll_date",)
    try:
        parsed = [date.fromisoformat(str(doc.get(field) or "")) for field in required]
    except ValueError:
        frappe.throw("تاریخ‌های معتبر دورهٔ پرداخت را وارد کنید.")
    if len(parsed) == 2 and parsed[1] < parsed[0]:
        frappe.throw("تاریخ پایان نمی‌تواند پیش از تاریخ شروع باشد.")
    return parsed[0]


def save(company, employee, values, request_id, name=None, revision=None, reason=None):
    subject = _subject(company, employee)
    raw = frappe.parse_json(values) if isinstance(values, str) else values
    if isinstance(raw, dict) and raw.get('record_type') == 'fixed':
        return _save_fixed(subject, raw, request_id, name, revision, reason)
    permission = "write" if name else "create"
    if not _may(subject, permission):
        frappe.throw("مجوز ثبت پیش‌نویس این قلم حقوقی را ندارید.", frappe.PermissionError)
    if subject.status != "Active":
        frappe.throw("ثبت قلم حقوقی فقط برای دورهٔ همکاری فعال ممکن است.")
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
        frappe.throw("شناسهٔ درخواست معتبر نیست.")
    try:
        values = parse_value(values)
    except ValueError as exc:
        frappe.throw(str(exc))
    if name and not frappe.db.exists(RECORD, {"name": name, "company": company, "employee": employee}):
        frappe.throw("قلم حقوقی در پروندهٔ انتخاب‌شده یافت نشد.", frappe.DoesNotExistError)
    if name and not frappe.has_permission(RECORD, "write", doc=name):
        frappe.throw("مجوز ویرایش این قلم حقوقی را ندارید.", frappe.PermissionError)
    locked = frappe.db.get_value("Employee", employee, ["company", "status"], as_dict=True, for_update=True)
    if not locked or locked.company != company or locked.status != "Active":
        frappe.throw("وضعیت یا دفتر پرسنل تغییر کرده است؛ پیش از ثبت، پرونده را تازه کنید.")
    if reason is not None and (not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500):
        frappe.throw("دلیل تغییر را در حداکثر ۵۰۰ نویسه وارد کنید.")
    reason = reason.strip() if reason else None
    digest = fingerprint([frappe.session.user, company, employee, name, revision, values, *([reason] if reason else [])])
    receipt = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": request_id},
                                   ["employee", "action", "fingerprint"], as_dict=True, for_update=True)
    if receipt:
        if receipt.employee != employee or not receipt.action.startswith("compensation:") or receipt.fingerprint != digest:
            frappe.throw("این شناسهٔ درخواست قبلاً برای عملیات دیگری ثبت شده است.")
        stored = receipt.action.removeprefix("compensation:")
        if not frappe.db.exists(RECORD, {"name": stored, "company": company, "employee": employee}):
            frappe.throw("پیش‌نویس ثبت‌شده دیگر در پروندهٔ انتخاب‌شده در دسترس نیست.")
        doc = frappe.get_doc(RECORD, stored)
        doc.check_permission("read")
        return _written(subject, doc)
    if frappe.db.exists("ASOUD Personnel Record", {"request_id": request_id}):
        frappe.throw("این شناسهٔ درخواست قبلاً برای عملیات دیگری ثبت شده است.")
    doc = frappe.get_doc(RECORD, name, for_update=True) if name else frappe.new_doc(RECORD)
    before = {field: str(doc.get(field)) if doc.get(field) is not None else None for field in AUDITED_FIELDS} if name else {}
    if name:
        if doc.company != company or doc.employee != employee or doc.docstatus != 0:
            frappe.throw("فقط پیش‌نویس همین پرسنل قابل ویرایش است.")
        if _row(subject, doc, {}, True)["revision"] != revision:
            frappe.throw("قلم حقوقی تغییر کرده است؛ پیش از ذخیره دوباره بارگیری کنید.", frappe.TimestampMismatchError)
    else:
        doc.company = company
        doc.employee = employee
        if "amount" not in values:
            frappe.throw("مبلغ قلم حقوقی را وارد کنید.")
    expected_currency = values.pop("currency", None)
    if "amount" in values:
        values["amount"] = Decimal(values["amount"])
    doc.update(values)
    effective = _dates(doc)
    assignment = _assignment(subject, effective)
    if not assignment:
        frappe.throw("تخصیص حقوق تأییدشده و بدون تعارض برای تاریخ این قلم یافت نشد.")
    if expected_currency and expected_currency != assignment.currency:
        frappe.throw(f"واحد پول تخصیص در این تاریخ «{assignment.currency}» است.")
    doc.currency = assignment.currency
    component = frappe.db.get_value("Salary Component", doc.salary_component or "",
        ["type", "disabled", "statistical_component", "is_income_tax_component"], as_dict=True)
    if not component or component.disabled or component.statistical_component or component.is_income_tax_component:
        frappe.throw("مؤلفهٔ فعال حقوق یا مزایا را انتخاب کنید.")
    doc.type = component.type
    pair = (doc.ref_doctype, doc.ref_docname)
    changed_reference = "ref_doctype" in values or "ref_docname" in values
    if changed_reference and any(pair) and not any(
        (ref["doctype"], ref["name"]) == pair for ref in _references(subject, selected=pair)
    ):
        frappe.throw("مرجع باید قرارداد یا حکم مجاز همین پرسنل باشد.")
    doc.save(ignore_version=True) if name and reason else doc.save() if name else doc.insert()
    if reason:
        changes = [[field, before.get(field), after]
                   for field in AUDITED_FIELDS if before.get(field) !=
                   (after := str(doc.get(field)) if doc.get(field) is not None else None)]
        if changes:
            frappe.get_doc({"doctype": "Version", "ref_doctype": RECORD, "docname": doc.name,
                "data": json.dumps({"changed": changes, "asoud_change_reason": reason}, ensure_ascii=False),
            }).insert(ignore_permissions=True)
    frappe.get_doc({"doctype": "ASOUD Personnel Operation", "request_id": request_id, "employee": employee,
                    "fingerprint": digest, "action": f"compensation:{doc.name}"}).insert(ignore_permissions=True)
    return _written(subject, doc)


def _written(subject, doc):
    pair = (doc.ref_doctype, doc.ref_docname)
    labels = {(ref["doctype"], ref["name"]): ref for ref in _references(subject, selected=pair)} if all(pair) else {}
    return _row(subject, doc, labels, subject.status == "Active" and _may(subject, "write"))


def _fixed_permission(subject, permission):
    return subject.status == 'Active' and all(
        hr_subject_access(subject.company, subject.name, dt, permission) and frappe.has_permission(dt, permission)
        for dt in (ASSIGNMENT, 'Salary Structure'))


def _source_revision(assignment):
    if not assignment:
        return None
    return fingerprint([assignment.name, str(frappe.db.get_value(ASSIGNMENT, assignment.name, 'modified')),
        assignment.salary_structure, str(frappe.db.get_value('Salary Structure', assignment.salary_structure, 'modified'))])


def _fixed_revision(row):
    return fingerprint([row.name, str(row.modified), row.salary_structure])


def _fixed_drafts(subject):
    if not all(hr_subject_access(subject.company, subject.name, dt) and frappe.has_permission(dt, 'read')
               for dt in (ASSIGNMENT, 'Salary Structure')):
        return []
    rows = frappe.get_list(ASSIGNMENT, filters={'company': subject.company, 'employee': subject.name, 'docstatus': 0},
        fields=['name', 'salary_structure', 'from_date', 'base', 'variable', 'currency', 'modified'],
        order_by='from_date desc, name', limit_page_length=30)
    allowed = set(frappe.get_list('Salary Structure', filters={'company': subject.company,
        'name': ['in', [r.salary_structure for r in rows]]}, pluck='name', limit_page_length=0)) if rows else set()
    rows = [r for r in rows if r.salary_structure in allowed]
    editable = _fixed_permission(subject, 'write')
    definitions = frappe.get_all('Salary Detail', filters={'parenttype': 'Salary Structure',
        'parent': ['in', [r.salary_structure for r in rows]]}, fields=['parent', 'salary_component', 'amount',
        'amount_based_on_formula', 'formula', 'condition', 'depends_on_payment_days',
        'variable_based_on_taxable_salary', 'is_flexible_benefit', 'parentfield'], limit_page_length=0) if rows else []
    return [dict(name=r.name, salary_structure=r.salary_structure, from_date=str(r.from_date),
        base=_amount_text(r.base), variable=_amount_text(r.variable), currency=r.currency, revision=_fixed_revision(r),
        can_edit=editable and frappe.has_permission(ASSIGNMENT, 'write', doc=r.name), components=[{
            'salary_component': d.salary_component, 'type': 'Deduction' if d.parentfield == 'deductions' else 'Earning',
            'amount': None if any(d.get(key) for key in ('amount_based_on_formula', 'formula', 'condition',
                'depends_on_payment_days', 'variable_based_on_taxable_salary', 'is_flexible_benefit')) else _amount_text(d.amount),
            'variable': bool(any(d.get(key) for key in ('amount_based_on_formula', 'formula', 'condition',
                'depends_on_payment_days', 'variable_based_on_taxable_salary', 'is_flexible_benefit')))}
            for d in definitions if d.parent == r.salary_structure]) for r in rows]


def _save_fixed(subject, values, request_id, name, revision, reason):
    if not _fixed_permission(subject, 'write' if name else 'create'):
        frappe.throw('مجوز تنظیم اقلام ثابت حقوق در این دفتر را ندارید.', frappe.PermissionError)
    if name and (not frappe.db.exists(ASSIGNMENT, {
        'name': name, 'company': subject.company, 'employee': subject.name,
    }) or not frappe.has_permission(ASSIGNMENT, 'write', doc=name)):
        frappe.throw('پیش‌نویس در این پرونده در دسترس نیست.', frappe.PermissionError)
    if (set(values) - {'record_type', 'from_date', 'base', 'variable', 'components', 'source_revision'}
            or not {'record_type', 'from_date'}.issubset(values)
            or not isinstance(values.get('components', []), list) or len(values.get('components', [])) > 100):
        frappe.throw('ساختار اقلام ثابت حقوق معتبر نیست.')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        frappe.throw('دلیل و تاریخ مؤثر تغییر حقوق را وارد کنید.')
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
        frappe.throw('شناسهٔ درخواست معتبر نیست.')
    try:
        effective = date.fromisoformat(values['from_date'])
        amounts = {key: Decimal(parse_value({'amount': values[key]})['amount']) for key in ('base', 'variable') if key in values}
        updates = {}
        for row in values.get('components', []):
            if (not isinstance(row, dict) or set(row) != {'salary_component', 'amount'} or not isinstance(row['salary_component'], str)
                    or not row['salary_component'] or row['salary_component'] in updates):
                raise ValueError('اقلام ثابت تکراری یا نامعتبر هستند.')
            updates[row['salary_component']] = Decimal(parse_value({'amount': row['amount']})['amount'])
    except (ValueError, TypeError, KeyError) as error:
        frappe.throw(str(error) if isinstance(error, ValueError) else 'مقادیر حقوق معتبر نیستند.')
    locked = frappe.db.get_value('Employee', subject.name, ['company', 'status'], as_dict=True, for_update=True)
    if not locked or locked.company != subject.company or locked.status != 'Active':
        frappe.throw('وضعیت همکاری یا دفتر تغییر کرده است.')
    digest = fingerprint([frappe.session.user, subject.company, subject.name, name, revision, values, reason])
    old = frappe.db.get_value('ASOUD Personnel Operation', {'request_id': request_id},
        ['employee', 'action', 'fingerprint'], as_dict=True, for_update=True)
    if old:
        if old.employee != subject.name or old.fingerprint != digest or not old.action.startswith('fixed-pay:'):
            frappe.throw('شناسهٔ درخواست قبلاً با اطلاعات دیگری ثبت شده است.')
        stored = frappe.get_doc(ASSIGNMENT, old.action.removeprefix('fixed-pay:'))
        stored.check_permission('read')
        if stored.company != subject.company or stored.employee != subject.name:
            frappe.throw('پیش‌نویس در این پرونده در دسترس نیست.', frappe.PermissionError)
        return {'company_id': subject.company, 'employee_id': subject.name, 'name': stored.name,
                'docstatus': stored.docstatus}
    if frappe.db.exists('ASOUD Personnel Record', {'request_id': request_id}):
        frappe.throw('شناسهٔ درخواست قبلاً ثبت شده است.')
    assignment = frappe.get_doc(ASSIGNMENT, name, for_update=True) if name else None
    if assignment:
        assignment.check_permission('write')
        if assignment.company != subject.company or assignment.employee != subject.name or assignment.docstatus != 0:
            frappe.throw('فقط پیش‌نویس همین پرسنل قابل ویرایش است.', frappe.PermissionError)
        if revision != _fixed_revision(assignment):
            frappe.throw('پیش‌نویس حقوق تغییر کرده است؛ دوباره دریافت کنید.', frappe.TimestampMismatchError)
    source = assignment or _assignment(subject, effective)
    if not source:
        frappe.throw('ابتدا ساختار و تخصیص اولیه حقوق را در تنظیمات حقوق ثبت کنید.')
    if frappe.db.exists(ASSIGNMENT, {'employee': subject.name, 'company': subject.company,
            'from_date': effective, 'docstatus': ['<', 2], 'name': ['!=', name or '']}):
        frappe.throw('برای این تاریخ اثر تخصیص دیگری ثبت شده است؛ همان پیش‌نویس را ویرایش کنید.')
    if not assignment:
        source = frappe.get_doc(ASSIGNMENT, source.name, for_update=True)
        source.check_permission('read')
        if source.docstatus != 1 or source.employee != subject.name or source.company != subject.company:
            frappe.throw('تخصیص مؤثر تغییر کرده است؛ دوباره دریافت کنید.', frappe.TimestampMismatchError)
    structure = frappe.get_doc('Salary Structure', source.salary_structure, for_update=True)
    if not assignment and values.get('source_revision') and values['source_revision'] != _source_revision(source):
        frappe.throw('تخصیص یا ساختار مؤثر تغییر کرده است؛ مبالغ را دوباره دریافت کنید.', frappe.TimestampMismatchError)
    structure.check_permission('read')
    if structure.company != subject.company:
        frappe.throw('ساختار حقوق متعلق به این دفتر نیست.', frappe.PermissionError)
    components = {r.name: r for r in frappe.get_list('Salary Component', filters={'name': ['in', list(updates)],
        'disabled': 0, 'statistical_component': 0, 'is_income_tax_component': 0}, fields=['name', 'type'], limit_page_length=0)}
    if set(components) != set(updates):
        frappe.throw('مؤلفهٔ حقوقی انتخاب‌شده مجاز نیست.')
    # A private draft is editable; a submitted/shared structure is never rewritten.
    shared = frappe.db.count(ASSIGNMENT, {'salary_structure': structure.name, 'name': ['!=', name or '']})
    if structure.docstatus != 0 or shared:
        if not _fixed_permission(subject, 'create'):
            frappe.throw('مجوز ایجاد نسخهٔ جدید ساختار حقوق لازم است.', frappe.PermissionError)
        structure = frappe.copy_doc(structure)
        structure.docstatus = 0
        for child in structure.get_all_children():
            child.docstatus = 0
        structure.name = f'حقوق {subject.name} {frappe.generate_hash(length=8)}'
    else:
        structure.check_permission('write')
    for field in ('earnings', 'deductions'):
        for row in structure.get(field):
            if row.salary_component in updates:
                if any(row.get(key) for key in ('amount_based_on_formula', 'formula', 'condition',
                    'depends_on_payment_days', 'variable_based_on_taxable_salary', 'is_flexible_benefit')):
                    frappe.throw('قلم فرمولی باید در تنظیمات ساختار حقوق ویرایش شود.')
                row.amount = updates.pop(row.salary_component)
    for component, amount in updates.items():
        structure.append('deductions' if components[component].type == 'Deduction' else 'earnings',
            {'salary_component': component, 'amount': amount, 'amount_based_on_formula': 0})
    frappe.db.savepoint('personnel_fixed_pay')
    try:
        structure.save()
        if assignment is None:
            assignment = frappe.copy_doc(frappe.get_doc(ASSIGNMENT, source.name))
            assignment.name = None
            assignment.docstatus = 0
            for child in assignment.get_all_children():
                child.docstatus = 0
        assignment.update({'salary_structure': structure.name, 'from_date': effective, **amounts})
        assignment.save()
        assignment.add_comment('Comment', text=reason.strip())
        frappe.get_doc({'doctype': 'ASOUD Personnel Operation', 'request_id': request_id, 'employee': subject.name,
            'fingerprint': digest, 'action': f'fixed-pay:{assignment.name}'}).insert(ignore_permissions=True)
        return {'company_id': subject.company, 'employee_id': subject.name, 'name': assignment.name,
                'docstatus': assignment.docstatus}
    except Exception:
        frappe.db.rollback(save_point='personnel_fixed_pay')
        raise
