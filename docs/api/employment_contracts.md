# Employment Contracts API (قالب‌ساز و صدور قراردادهای پرسنلی)

`asoud_erp.api.v1.employment_contracts` provides backend services for:
1. **Contract Template Builder** (قالب قرارداد کار): versioned articles/clauses, stable field binding, repeating salary items table, and computed fields.
2. **Field Catalog** (کاتالوگ فیلدهای درج): real sources from Personnel (Employee), Company, Contract form, and Payroll (permission-gated).
3. **Personnel Contracts Issuance** (صدور و مدیریت قراردادها): server-side search, status filtering, draft saving, finalization with Jalali-year numbering, immutable snapshots, workflow integration, and A4 RTL print payload.

---

## 1. Role & Permission Separation

- **Template Design / Edit**: Restricted to `System Manager` and `HR Manager`. Operational HR users (`HR User`) cannot edit template articles or repeating salary configurations.
- **Contract Issuance / Operational**: `System Manager`, `HR Manager`, and `HR User`.
- **Payroll Information Access**: Reading or inserting payroll fields (`payroll.*`) and viewing salary amounts requires payroll access (`Payroll Manager`, `Accounts Manager`, or `System Manager`). For callers without payroll access, payroll fields are flagged unauthorized and amounts are masked.
- **Office / Company Scope**: Every endpoint enforces company and office scope via `require_company(company)`. Cross-office leaks are blocked.

---

## 2. Template Builder Endpoints

### 2.1 `get_contract_template`
Retrieves the contract template for a company.

- **Method**: `GET` or `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.get_contract_template`
- **Arguments**:
  - `company` (str, required): Company name / office.
  - `template_id` (str, optional): The company's existing form identifier.
  - `published_only` (int, optional): Issuance clients send `1`. Only a validated published revision can supply articles and salary bindings.
  - `version` (int, optional): With `published_only=1`, read an immutable revision pinned to an existing draft.
- **Response**:
  ```json
  {
    "ok": true,
    "data": {
      "template_id": "hr-contract-template-...",
      "title": "قالب قرارداد کار",
      "company": "شرکت تابان",
      "version": 1,
      "draft_version": 1,
      "has_draft": false,
      "can_edit_template": true,
      "clauses": [
        {
          "id": "clause_1",
          "title": "طرفین قرارداد",
          "body": "این قرارداد میان {{company.company_name}} به نمایندگی {{company.legal_representative}} و {{personnel.employee_name}} تنظیم می‌شود.",
          "order": 1
        },
        {
          "id": "clause_2",
          "title": "موضوع و محل کار",
          "body": "موضوع همکاری، عنوان شغل و محل انجام کار مطابق اطلاعات درج‌شده در قرارداد تعیین می‌شود.",
          "order": 2
        },
        {
          "id": "clause_3",
          "title": "مدت همکاری",
          "body": "تاریخ شروع همکاری {{contract.start_date}} و تاریخ پایان در قراردادهای مدت‌معین {{contract.end_date}} است.",
          "order": 3
        },
        {
          "id": "clause_4",
          "title": "حقوق و مزایا",
          "body": "حقوق و مزایای طرف قرارداد مطابق اقلام مندرج در جدول زیر و مقررات مربوط تعیین می‌شود.",
          "order": 4
        },
        {
          "id": "clause_5",
          "title": "تعهدات طرفین",
          "body": "شرایط محرمانگی، مسئولیت‌ها و سایر تعهدات مطابق متن مصوب قرارداد خواهد بود.",
          "order": 5
        }
      ],
      "salary_rows": [
        {"id": "row_1", "name": "حقوق پایه", "period": "monthly", "fieldRef": "payroll.base_salary"},
        {"id": "row_2", "name": "حق مسکن", "period": "monthly", "fieldRef": "payroll.housing"},
        {"id": "row_3", "name": "بن خواربار", "period": "monthly", "fieldRef": "payroll.food"}
      ],
      "computed_fields": [
        {"id": "total_monthly", "name": "مجموع ناخالص ماهانه", "period": "monthly"}
      ]
    }
  }
  ```

### 2.2 `save_contract_template`
Saves draft template changes (articles, order, salary rows).

- **Method**: `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.save_contract_template`
- **Arguments**:
  - `company` (str, required)
  - `clauses` (list of dict, required): `[{id, title, body, order}]`
  - `salary_rows` (list of dict, required): `[{id, name, period, fieldRef}]`
  - `title` (str, optional, default: `"قالب قرارداد کار"`)
  - `expected_version` (int, optional, default: `0`): Optimistic concurrency check.
  - `client_id` (str, optional): Idempotency key.
- **Errors**:
  - 403: `ویرایش قالب قرارداد نیازمند نقش مدیر منابع انسانی یا مدیر سیستم است.`
  - 417: `نسخه پیش‌نویس قالب تغییر کرده است؛ لطفاً صفحه را تازه‌سازی کنید.`

### 2.3 `publish_contract_template`
Publishes the draft template as a new immutable revision.

- **Method**: `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.publish_contract_template`
- **Arguments**:
  - `company` (str, required)
  - `template_id` (str, optional)
  - `expected_version` (int, optional)
  - `change_note` (str, optional): Description of changes.
- **Rule**: Publication requires an explicitly saved, valid draft. When issuance mode has no valid revision, the read returns `is_published: false`, empty articles and the caller's `can_edit_template` flag. Drafting a new contract never creates a form. Existing issued contracts remain unchanged when a new revision is published. A saved issuance draft uses its pinned revision as it is edited.

## Contract dates, overlap and external records

The issuance and external-record write endpoints require a current overlap acknowledgement before saving a changed period. A response with `data.requires_overlap_confirmation = true` contains an `overlap_token` and the matching employee's contract identifiers and dates in `overlapping_contracts`. This response leaves the contract and its attachments untouched. Resend the same request with `overlap_confirmation` only after the user reviews those dates. A changed set of conflicts requires a fresh acknowledgement. An identical active draft or submitted period is rejected. Cancelled or rejected entries and addenda do not count as competing periods.

`personnel_file.save_contract` is the independent route for a preexisting external contract. For `is_signed=1`, callers provide the real `signed_on` date, including for previously recorded digital signatures, and can send `signature_method=physical|digital`. An omitted method uses the stored method or physical for legacy callers. Registration records an existing signature and uses the native private attachment path. The additive `Contract.custom_asoud_external_signature_method` fixture is installed by site migration. Former physical signatures remain readable through the original field. Existing signatures with no recorded method are displayed without inferring digital signing.

The dossier list is scoped to the exact Employee and omits issued contracts belonging to another office. Older template-issued drafts created without a published revision can be continued after a valid form is published and the draft is saved again.

---

## 3. Field Catalog for Insert-Field Drawer

### 3.1 `get_contract_field_catalog`
Returns available insertable fields from real data sources.

- **Method**: `GET` or `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.get_contract_field_catalog`
- **Arguments**:
  - `company` (str, required)
- **Response**:
  ```json
  {
    "ok": true,
    "data": {
      "categories": [
        {
          "key": "personnel",
          "label": "اطلاعات پرسنل",
          "fields": [
            {"id": "personnel.employee_name", "label": "نام و نام خانوادگی", "type": "Text", "source": "Employee.employee_name"},
            {"id": "personnel.national_id", "label": "کد ملی", "type": "Text", "source": "Employee.national_id"},
            {"id": "personnel.father_name", "label": "نام پدر", "type": "Text", "source": "Employee.father_name"},
            {"id": "personnel.employee_number", "label": "کد پرسنلی", "type": "Text", "source": "Employee.name"},
            {"id": "personnel.department", "label": "واحد سازمانی", "type": "Text", "source": "Employee.department"},
            {"id": "personnel.job_title", "label": "عنوان شغلی", "type": "Text", "source": "Employee.designation"},
            {"id": "personnel.date_of_joining", "label": "تاریخ شروع همکاری", "type": "Date", "source": "Employee.date_of_joining"}
          ]
        },
        {
          "key": "company",
          "label": "اطلاعات شرکت",
          "fields": [
            {"id": "company.company_name", "label": "نام قانونی شرکت", "type": "Text", "source": "Company.company_name"},
            {"id": "company.national_id", "label": "شناسه ملی شرکت", "type": "Text", "source": "Company.tax_id"},
            {"id": "company.legal_representative", "label": "نام نماینده قانونی", "type": "Text", "source": "Company.asoud_legal_representative"},
            {"id": "company.address", "label": "نشانی شرکت", "type": "Text", "source": "Company.address"}
          ]
        },
        {
          "key": "contract",
          "label": "مشخصات قرارداد",
          "fields": [
            {"id": "contract.contract_type", "label": "نوع قرارداد", "type": "Select"},
            {"id": "contract.start_date", "label": "تاریخ شروع", "type": "Date"},
            {"id": "contract.end_date", "label": "تاریخ پایان", "type": "Date"},
            {"id": "contract.work_location", "label": "محل انجام کار", "type": "Text"},
            {"id": "contract.creation_date", "label": "تاریخ تنظیم قرارداد", "type": "Date"}
          ]
        },
        {
          "key": "payroll",
          "label": "اقلام حقوق و دستمزد",
          "authorized": true,
          "fields": [
            {"id": "payroll.base_salary", "label": "حقوق پایه", "type": "Money", "group": "حقوق"},
            {"id": "payroll.housing", "label": "حق مسکن", "type": "Money", "group": "مزایا"},
            {"id": "payroll.food", "label": "بن خواربار", "type": "Money", "group": "مزایا"},
            {"id": "payroll.child", "label": "حق اولاد", "type": "Money", "group": "مزایا"},
            {"id": "payroll.seniority", "label": "پایه سنوات", "type": "Money", "group": "حقوق"}
          ]
        }
      ]
    }
  }
  ```

---

## 4. Contract Issuance & Management Endpoints

### 4.1 `prepare_contract`
Pre-populates contract data for an employee, rendering clauses and resolving salary rows from active HRMS salary assignment.

- **Method**: `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.prepare_contract`
- **Arguments**:
  - `company` (str, required)
  - `employee` (str, required): Employee ID (e.g. `HR-EMP-00001`).
  - `template_version` (int, optional): Specific published version (defaults to latest active revision).
  - `start_date` (ISO date, optional): use the salary assignment effective on the contract's start date. Defaults to today for existing callers.
- **Behavior**:
  - Missing salary values are explicitly flagged: `has_value: false`, `formatted_amount: "اطلاعات موجود نیست"`. Never silently 0.
  - Calculates total monthly gross from available items.
  - Clause placeholders are never silently dropped. A known field with no value renders a neutral placeholder (`—`) and is reported; an unknown (legacy) token renders the same placeholder and is reported. The technical key never appears in the rendered clause text.
- **Response** (additive keys, existing keys unchanged):
  - `missing_fields` (list[str]): Persian titles of known fields that had no value, de-duplicated in order of first appearance. Lets the designer see which field is empty in the preview. Note: `{{payroll.*}}` tokens in a clause body are always reported here (and render `—`) because the clause render context carries no `payroll` group — payroll values feed only the salary table, so a payroll token in a clause is treated as a known field with no value even for a payroll-authorized caller.
  - `missing_employment_fields` (list): empty fields of the employee's record as `{field,label,section,blocking}` (`section`: `personal`, `organization`, `employment`), so the client can open the section that owns each one.
  - `unknown_tokens` (list[str]): raw unknown (legacy) tokens found in the template, de-duplicated in order of first appearance. For the designer/support to migrate or remove them; never rendered into the clause text. Any `{{...}}` span that is not a known field — including a malformed spelling that does not match the strict token grammar (a space, Persian digits, or nested braces, e.g. `{{employee name}}`, `{{personnel.۱۲۳}}`, `{{a.{{b}}}}`) — is reported here as the raw span text *without* the surrounding braces and replaced with `—`; such a span is never resolved (no whitespace-trimming).

### 4.2 `list_contracts`
Lists personnel contracts with server-side search, filtering, and pagination.

- **Method**: `GET` or `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.list_contracts`
- **Arguments**:
  - `company` (str, required)
  - `search` (str, optional): Search by employee name, personnel code, or contract number. Automatically normalizes Persian/Arabic characters (ی/ي, ک/ك) and Persian/Arabic/English digits.
  - `status` (str, optional): Filter by `all` (همه), `draft` (پیش‌نویس), `in_progress` (در جریان), or `final` (نهایی).
  - `start` (int, optional, default: 0)
  - `page_length` (int, optional, default: 20)
- **`contract_type`** is `null` when the contract has none recorded; no default type is reported.
- **Response**:
  ```json
  {
    "ok": true,
    "data": [
      {
        "name": "CNT-1405-00001",
        "contract_id": "CONT-00001",
        "employee": "HR-EMP-00001",
        "employee_name": "محمد رضایی",
        "department": "امور اداری",
        "job_title": "کارشناس اداری",
        "contract_type": "مدت‌معین",
        "start_date": "2026-10-23",
        "end_date": "2027-10-22",
        "jalali_start_date": "۱۴۰۵/۰۸/۰۱",
        "jalali_end_date": "۱۴۰۶/۰۷/۳۰",
        "status": "نهایی",
        "status_code": "final",
        "docstatus": 1,
        "is_signed": 1,
        "template_version": 1
      }
    ],
    "meta": {
      "total": 1,
      "start": 0,
      "page_length": 20
    }
  }
  ```

### 4.3 `get_contract`
Retrieves a single contract by ID with complete rendered snapshot and print payload.

- **Method**: `GET` or `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.get_contract`
- **Arguments**:
  - `contract_id` (str, required): Document name / ID.
- Every IBAN in the response (clauses, print payload and HTML; also through `get_contract_print`) is masked
  (`IR********************1234`) unless the caller is the employee or holds the personnel financial grant.
  `prepare_contract` fills `{{personnel.iban}}` for grant holders only.

### 4.4 `save_contract_draft`

An addendum uses `addendum: {"parent": "<Contract id>", "reason": "...",
"changes": {"work_hours": "35", "payroll.base_salary": "..."}}` and
`start_date` as the effective date. It cannot change the end date, choose
another workflow, or be combined with a renewal. The base must be an issued
contract for the same Employee and recorded office. `client_id` is required
when creating an addendum. The server captures the old value at finalization,
serializes issuance against the same parent and rejects conflicts for the same
condition and date before issuing a number. The same template and approval flow
are used. No Employee or payroll assignment is rewritten.

Contract detail returns `related_addenda` and the authorized `addendum_fields`
as of `effective_terms_on`. Only finalized conditions effective by that date
overlay the original snapshot; financial terms use the existing payroll gate.
The persisted native Contract markup contains no addendum salary figures; the
authorized print endpoint renders them from the protected snapshot.

Optional `renewed_from` identifies a finalized, signed, dated native Contract
with an existing Form Entry in the same office and the same Employee. The new
period must start after the previous contract ends. Renewals reuse the normal
document template and approval flow and have a separate Contract and Form
Entry; the parent is not edited. Creation requires `client_id`. The existing
unique Form Entry `request_key` handles retries independently of the workflow
fingerprint, and the parent lock serializes competing creation requests. A
future renewal is not used as the current contract and does not immediately
change the Employee end-date mirror. No scheduler or backfill is added.
Creates or updates a contract draft.

- **Method**: `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.save_contract_draft`
- **Arguments**:
  - `company` (str, required)
  - `employee` (str, required)
  - `start_date` (str, required): ISO Date `YYYY-MM-DD`.
  - `end_date` (str, optional): ISO Date `YYYY-MM-DD`.
  - `contract_type` (str, optional, default: `"مدت‌معین"`)
  - `work_location` (str, optional)
  - `subject` (str, optional)
  - `notes` (str, optional)
  - `salary_values` (dict, optional): Custom override or verified amounts `{"fieldRef": amount}`.
  - `contract_id` (str, optional): For updating existing draft.
  - `client_id` (str, optional): Idempotency key.
- **Behavior**:
  - Draft contracts receive temporary placeholder number («پیش‌نویس») until finalized.
  - Saves rendered snapshot in `values_json`.
  - The stored snapshot is rendered with the **same full personnel and company context** as `prepare_contract` (built from the shared `build_personnel_context`/`build_company_context` helpers), so the issued document no longer blanks identity fields (father's name, national ID, job title, department, …) that the preview shows. The `contract` group (dates, work location) is unchanged.
  - Rendered clauses never silently drop a token: a known field with no value or an unknown (legacy) token renders a neutral placeholder (`—`) in the stored snapshot and draft print, so the technical key never appears in the document. (The `missing_fields`/`unknown_tokens` report is returned by `prepare_contract`, not here.)

### 4.5 `finalize_contract`
Finalizes or submits an employment contract through direct issuance or a configured approval workflow.

- **Method**: `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.finalize_contract`
- **Arguments**:
  - `contract_id` (str, required)
  - `client_id` (str, optional): Idempotent request replay key.
  - `revision` (int, optional): Current revision for optimistic concurrency lock.
  - `request_id` (str, optional): Idempotent request replay key.
- **Behavior**:
  - Requires row lock (`for_update`) and revision match.
  - Replays existing result if matching request key is re-submitted; double finalize with a different key is rejected with Persian error.
  - If a workflow definition is configured for `Contract`, starts a real workflow instance with status `در جریان`; no official number is issued.
  - Official document number (`CNT-1405-#####`) is assigned only at the real final event (workflow completion or direct issuance policy).
  - A rejected workflow transitions contract to `ردشده` and issues no official number.
  - If no workflow is configured, follows direct issuance policy: submits contract (`docstatus = 1`, status `نهایی`), assigns official number, and synchronizes `Employee.contract_end_date`.

### 4.6 `get_contract_print`
Returns A4 RTL print payload including company letterhead and draft banner.

- **Method**: `GET` or `POST`
- **Path**: `asoud_erp.api.v1.employment_contracts.get_contract_print`
- **Arguments**:
  - `contract_id` (str, required)
- **Response**:
  ```json
  {
    "ok": true,
    "data": {
      "contract_id": "CONT-00001",
      "contract_number": "CNT-1405-00001",
      "is_draft": false,
      "draft_banner": null,
      "letterhead_html": "<img ... />",
      "issue_date_jalali": "۱۴۰۵/۰۸/۰۱",
      "employee_name": "محمد رضایی",
      "rendered_clauses": [
        {"order": 1, "title": "ماده ۱: طرفین قرارداد", "body": "..."}
      ],
      "salary_table": [
        {"name": "حقوق پایه", "period": "ماهانه", "amount_formatted": "۲۳۵٬۰۰۰٬۰۰۰ ریال"}
      ],
      "total_monthly_formatted": "۲۶۶٬۰۰۰٬۰۰۰ ریال",
      "html": "<!doctype html>..."
    }
  }
  ```
- **Behavior**:
  - `rendered_clauses` and the print `html` are read from the stored snapshot (`ASOUD Form Entry.values_json`), never re-rendered from the template. Already-issued documents are therefore byte-identical to what was saved at draft/finalize time; the token-reporting change does not rewrite them.
  *Note*: If `is_draft` is true, `draft_banner` is `«پیش‌نویس ـ فاقد اعتبار نهایی»` and `contract_number` is `«شماره پس از صدور»`.


## ثبت نتیجهٔ نهایی پس از تأیید

وقتی گردش‌کار سند به `Completed` می‌رسد، نهایی‌سازی/صدور سند در یک savepoint اجرا می‌شود. اگر در این مرحله خطایی رخ دهد، تغییرات به savepoint بازمی‌گردند، سند در وضعیت ناموفق ثبت می‌شود (با دلیل فارسی در `failure_reason`) و خود تأیید/تکمیل گردش‌کار حفظ می‌شود؛ خطا در Error Log ثبت می‌گردد و هیچ‌گاه بی‌صدا قورت داده نمی‌شود. این محافظت با مسیر بومی درخواست‌ها (`dispatch_native_document`) مشترک است.
