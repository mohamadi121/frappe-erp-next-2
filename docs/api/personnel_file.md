# Personnel file — `asoud_erp.api.v1.personnel_file`

The personnel file (پرونده پرسنلی) HR builds for every employee, and the employee's
own panel (خانه · اطلاعات من). Everything is read from standard records:

| Section | Source |
| --- | --- |
| header, personal, organization, employment | Employee (+ Iranian fields on ASOUD Party Profile) |
| education, previous work | Employee *Education* and *External Work History* tables (previous salary is never returned) |
| contracts | ERPNext **Contract** with `party_type = Employee`; signed copy as a private File on the Contract |
| salary | HRMS Salary Structure Assignment (current and history) and the latest submitted Salary Slip, scoped to the Employee and their office |
| documents | private Files on the Employee, with category/number/expiry kept on ASOUD Personnel Record |
| history | joining date, internal work history, HRMS Employee Promotion and Transfer, contracts, salary assignments, relieving date |
| attendance | this month's submitted Attendance and the last Employee Checkin |
| leave | HRMS `get_leave_details` balances |
| activity | Employee change Versions (field labels only), contracts and personnel records |

**Access.** HR Manager / System Manager: every profile of their companies, and
all writes. An employee: only their own file, read-only. This API **never returns
bank numbers**.

## Reading

### Insurance

`GET personnel_file.get_insurance(name)` returns `employee_id`, `company_id`,
`provider_id`, `provider_label`, `insurance_number`, `revision`, `can_edit`,
and `providers` (an array of `{id, label}`). The source is the standard
Employee fields `health_insurance_provider` and `health_insurance_no`, with
provider names from Employee Health Insurance. A worker can see their own
active Employee's insurance. Scoped HR managers with native Employee write
permission can edit. Provider choices are available only for editors.

`POST personnel_file.save_insurance(name, values, revision, request_id)`
accepts partial `provider_id` and `insurance_number`. An explicit null or
empty string clears a value. An omitted key keeps the stored value. The
revision covers Desk changes, and an unchanged retry reuses its request ID.
Insurance is read and written online through these dedicated endpoints.

After the optional Iranian insurance schema is installed, an insurance snapshot
also returns `coverage` with `coverage_type`, `coverage_status`, `coverage_start`
and `coverage_end`. Before installation `coverage` is null, and the standard
provider and number remain editable. Coverage status is `Active`, `Suspended`,
`Ended` or null. ISO coverage dates follow start/end order. The update accepts
these optional keys in the same revision-controlled patch. `coverage_history`
projects the latest 50 matching native Employee Version rows as `date`,
`from_status`, `to_status` without projecting the insurance number.

`workplace.effective` is the recorded company or branch source with its label,
`workshop_code` and `insurance_branch_code`. If the Employee's company-scoped
Branch has a configured code, its two-field setting is used as a unit. Otherwise
the Company setting is used. Neither code is stored on Employee. `workplace.settings`
lists documents an authorized System Manager can edit, with `scope`, `target_id`
and a revision bound to that document. `POST save_insurance_workplace(name, scope,
values, revision, request_id)` takes `scope` of `company` or `branch` plus a partial
object containing the two code keys. Codes are strings and retain leading zeros.
Employee, office and target write permissions are checked again on save. This
endpoint records settings only.

### Standard education and previous work

`GET get_background(name, section)` returns the online snapshot for `education`
or `previous_work`, with `employee_id`, `company_id`, `available`, `can_edit`,
`revision`, `rows`, and `levels` (available native education levels). Each row
has its native child `id`. Education keys are `school`, `qualification`, `level`,
`year_of_passing`, `major`, `grade`. Previous-work keys are `company`,
`designation`, `experience`, `address`, `contact`. Previous salary is outside the
API. Work contact and address are read through this scoped endpoint only.

`POST save_background(name, section, change, revision, request_id)` accepts one
operation per request. Create takes `{operation: "create", values: {...}}`.
Update takes `{operation: "update", id: "<row>", values: {...}}`. Explicit null
clears an optional field. Delete takes `{operation: "delete", id: "<row>"}`.
The row must belong to this Employee and table. Other children and fields are
preserved. The Employee controller saves the edit, and its revision rejects a
competing request with an older snapshot. Successful retries reuse the original
request ID and payload. Employee self-service has read access only.

For employment-derived office access, an approved exit applies after its recorded last working day (inclusive, in the site's timezone). The server uses the date recorded by the completed, non-voided exit execution, not a date edited on `Employee`. This cutoff neither disables the `User` nor authorizes settlement or payment. Independent office grants remain subject to their own permissions.

| Method | HTTP | Purpose |
| --- | --- | --- |
| `get_personnel_file(name)` | GET | file of the selected Employee or ASOUD Party Profile |
| `get_my_personnel_file()` | GET | the session user's own file («اطلاعات من») for the authorized employment |
| `get_attendance(name, from_date?, to_date?, start=0, page_length=50)` | GET | attendance and check-ins per day (below) |
| `get_contract_file(contract)` | GET | `{filename, content_base64}` of a contract's signed copy |
| `get_my_home()` | GET | the employee home screen (below) |
| `list_announcements()` | GET | public, unexpired announcements, newest first |

The HR list uses [personnel.list_personnel](personnel.md#directory-and-identifiers).
Pass an explicit page length (up to 200) and omit `after` on the first request.
Use the returned `next_cursor` for the next page; a null cursor ends the list.
Every page reuses the same company and personnel access checks. The default page
length is 200. The app walks the pages before replacing its offline snapshot.

The file includes the independent identifiers documented in the directory API.
`profile_id` is null for a native-only Employee. The nested
`organization.employee_number` retains its existing fallback from the native number
to the shared person code and then to the display placeholder.

The shared party editor reads name parts from a linked Employee. Optional
`first_name` and `last_name` submitted with `party.save_party` must match the
display name and are written to the native Employee when it is created or edited.
Unlinked legacy parties still have only their display name. Tenure from the
native employment dates is unknown for a closed employment without an end date
or for inverted dates; contracts and transfers do not stand in for employment periods.
Contract preview and new drafts resolve base pay from the submitted assignment
effective on the selected date. A tie on that effective date leaves the amount
unknown. Unmapped benefits remain unknown and existing snapshots are not updated.

Document and portrait files keep using `personnel.get_record(id)` (it returns `file` as base64).
Portrait uploads use the existing `personnel.add_record` call with `kind: "photo"`.
Until an Employee is linked, the private File belongs to the existing Party Profile
and is referenced by the same Personnel Record. Its bytes are only served by the
authorized personnel record API. Linking an Employee does not delete prior portraits.
Detail advertises `can_add_portrait` and `can_remove_portrait` independently of
employment status. `profile.completion_missing` lists missing prerequisites
(`office`, `gender`, `birth_date`, `joining_date`, `employee_link`);
`employee_status` remains the native collaboration status.
The optional `section_states` map reports `forbidden`, `unavailable`, `error`, or
`ready` for documents, attendance and leave. A zero in a ready section is
not the same as a missing or unauthorized section.

`POST asoud_erp.api.v1.personnel.remove_personnel_portrait` takes `name`,
`expected_photo` (the last visible `header.photo_record`) and `request_id`. It
requires HR write access for the profile's company and write access to its Personnel Record.
It returns `{removed: true, profile_id: ...}` and refuses to clear a different
portrait if the photo has changed. Only the current attachment is detached;
the private File and personnel history remain. This action is online-only.

### Daily work compatibility

`get_my_home(company)` resolves the active Employee only in the selected office.
`profile_id` may be a standard Employee ID; legacy Party Profile/admin identities
remain supported by the existing read-only dossier endpoint. `daily_links` includes
`profile`, `attendance`, `attendance_create`, `report`, `requests`, and
`communications`, `report_create`, and `report_write`; these are affordances only
and never replace endpoint checks. Work report reads/writes and check-in capture
(including offline replay) use the existing office-scoped native HR grants.
The existing work-report detail adds `can_write` for the submit control; the
server still checks ownership, office, document permissions and report status.
`pending_requests` is the exact `meta.total` of `list_my_requests` with
`workspace=1,status_group=processing`, including authorized Form Entries and the
existing workflow status/deduplication rules. Failure remains null with `requests`
in `section_errors`, not zero. `attendance_reviews` contains up to 50 of today's existing
check-in receipts (pending_review/approved/rejected), independently of the
confirmed `attendance_today` section; failures use `attendance_reviews` in
`section_errors`. Device queue state is supplied by the existing scoped client
outbox. No unapproved receipt is counted as a confirmed check-in.

The own-admin dossier resolver is shared with daily links and checks the dossier's
own office access, even when another authorized office is selected. It stays read-only.
The personnel-file counter retains owner + requester_employee + office + pending
filters; only the daily-work counter uses the processing workspace total.
`section_denied` lists sections rejected by permissions and must clear cached values.
Other failed sections may retain prior authorized values with a stale label, only
within the same session and office and while the corresponding daily link is allowed.
`hr_self_service.list_my_checkin_reviews` accepts optional `request_ids` (1–100 strings),
with existing pagination and the same authenticated Employee/office checks. This
lets the scoped device queue reconcile older receipts without loading unrelated history.
`day_start` (inclusive) and `day_end` (exclusive) are UTC ISO timestamps for the
office's current calendar day, including timezone transitions. Compare queued
`occurred_at` against these boundaries; never discard older queued records.

### File object

The optional header keys `designation_persian_label` and
`designation_requires_review` distinguish an actual Persian Designation
from an existing title that needs a manager to select the correct Persian
title. The native `designation` ID and historical value are preserved.
`position_label` is the separate chart assignment. The existing detail
profile's `office_label`, `organization_label` and `branch_label` describe
the employing company, authorized parent organization and workplace.

```json
{
  "profile_id": "PARTY-0042", "can_edit": true, "revision": "…",
  "header": {"name": "امیر موفق", "employee_code": "HR-EMP-00042", "designation": "کارشناس فروش",
             "department": "Sales - T", "department_name": "فروش", "company": "Tabaan", "status": "Active",
             "photo_record": "native:File:…", "employment_type": "Full-time", "date_of_joining": "2020-01-01",
             "service_length": {"years": 6, "months": 8, "days": 2459}, "linked": true},
  "personal": {"national_id": "…", "father_name": "…", "birth_date": "1990-01-01", "employee_gender": "Male",
               "marital_status": "Married", "blood_group": "O+", "mobile": "0912…", "phone": "", "email": "…",
               "company_email": "…", "address_line": "…", "province": "…", "city": "…", "postal_code": "…",
               "permanent_address": "…",
               "emergency": {"name": "زهرا", "phone": "0912…", "relation": "همسر"},
               "education": [{"qualification": "کارشناسی", "school": "…", "level": "Graduate",
                              "year_of_passing": 2012, "major": "…"}],
               "previous_work": [{"company": "…", "designation": "…", "experience": "3 سال"}]},
  "organization": {"company": "Tabaan", "department": "Sales - T", "department_name": "فروش",
                   "department_path": ["بازرگانی", "فروش"], "designation": "کارشناس فروش", "branch": "تهران",
                   "employee_number": "…", "direct_reports": 0,
                   "reports_to": {"employee": "HR-EMP-00007", "name": "محمد حسینی", "designation": "مدیر فروش",
                                  "department_name": "فروش",
                                  "photo_record": "native:File:…"}},
  "employment": {"employment_type": "Full-time", "date_of_joining": "2020-01-01", "status": "Active",
                 "service_length": {…}, "scheduled_confirmation_date": "", "final_confirmation_date": "2020-04-01",
                 "contract_end_date": "2026-12-31", "notice_number_of_days": 30, "relieving_date": "",
                 "holiday_list": "…", "default_shift": "…"},
  "contracts": [{"name": "HR-CONT-0015", "start_date": "2026-01-01", "end_date": "2026-12-31", "status": "Active",
                 "is_signed": 1, "signed_on": "…", "docstatus": 1, "state": "active", "days_remaining": 97,
                 "terms": "…", "file": {"id": "…", "filename": "contract.pdf"}}],
  "salary": {"visible": true, "currency": "IRR",
             "current": {"salary_structure": "…", "from_date": "2026-03-21", "base": 30000000, "variable": 0},
             "history": [{…}], "latest_slip": {"start_date": "…", "end_date": "…", "gross_pay": 30000000,
             "total_deduction": 2100000, "net_pay": 27900000,
             "earnings": [{"component": "حقوق پایه", "amount": 30000000}], "deductions": [{…}]},
             "legacy": null},
  "documents": [{"id": "…", "title": "کارت ملی", "category": "Identity", "document_number": "0012345678",
                 "issue_date": "2015-05-01", "expiry_date": "2030-05-01", "status": "valid",
                 "filename": "id.pdf"}],
  "history": [{"kind": "promotion", "title": "ارتقا یا تغییر سمت", "date": "2026-09-25",
               "details": "Designation: کارشناس فروش ← سرپرست فروش", "reference": "HR-EMP-PRO-0001"}],
  "attendance": {"from_date": "2026-09-01", "to_date": "2026-09-25", "present": 18, "absent": 0,
                 "on_leave": 1, "half_day": 0, "late_entries": 2, "early_exits": 0, "by_status": {…},
                 "last_checkin": {"time": "2026-09-25 08:02:00", "log_type": "IN"}},
  "leave": [{"leave_type": "Casual Leave", "total_leaves": 12, "leaves_taken": 3, "leaves_pending_approval": 1,
             "remaining_leaves": 8, "expired_leaves": 0}],
  "activity": [{"date": "2026-09-25 10:41:00", "title": "ویرایش اطلاعات پرسنلی",
                "details": "سمت، مدیر مستقیم", "by": "مدیر منابع انسانی"}]
}
```

Values and their meaning:

- `header.employee_code` is the ERPNext Employee id; `null` while the profile is
  not yet linked to an Employee (show «در انتظار ثبت»; never show a local id).
- `documents[].status`: `valid`, `expiring` (expires within 30 days), `expired`,
  `no_expiry`. `category` ∈ Identity, Education, Employment, Medical, Financial, Other.
- `contracts[].state`: `draft`, `unsigned`, `upcoming`, `active`, `expired`
  (`cancelled` contracts are not listed).
- `history[].kind`: see *History* below; newest first.
- `salary.legacy` holds the old display-only amounts, for HR only, when HRMS has no
  salary assignment yet. Employees see HRMS data only.
- Dates are ISO; show them in Jalali.

### Overview cards — `cards`

Keys: `tenure`, `contract_end`, `attendance`, `leave`, `open_requests`,
`documents_followup`, `activity`. Each has `state` and `reason`:

| state | meaning |
| --- | --- |
| `ok` | there is a value |
| `zero` | the source was read and the value is zero |
| `not_recorded` | nothing has been entered for this person |
| `unavailable` | it cannot be read: `reason` is `not_linked` or `error` |
| `not_permitted` | the account has no access |
| `not_configured` | the module or its master data is not set up |

Values: `tenure.value` `{years,months,days}`; `contract_end` `{end_date, days_remaining,
contract, contract_state, source}` (`source` is `contract` or `employee`, `reason`
`open_ended` or `no_final_contract`); `attendance` (current Jalali month)
`{from_date,to_date,absent,late_entries,early_exits}`, `reason: unprocessed_checkins`
when there are check-ins but no Attendance; `leave.remaining`;
`open_requests.count`; `documents_followup.count`; `activity.count`.
A card with a failed or forbidden source may carry only `state` and `reason`.

`section_states` additionally has `contracts`, and after a read failure `error`
for `salary`, `organization`, `history` (`partial` when contracts are missing from
it), `activity` or `open_requests`.

### Status, tenure, employment

`header.collaboration_status` / `employment.collaboration_status` / `salary.employment_status`
are `{code,label}`: `active`, `inactive`, `suspended`, `left`, `retired`, `ended`
(an approved exit has passed while the Employee is still Active), `unlinked`,
`unknown`. `header.status` keeps the stored Employee value.

`service_length` is the union of the recorded employment periods (`header.periods`):
gaps are excluded and overlaps count once. One Employee record holds one period;
periods of other offices and earlier periods of a rehired record are not stored
anywhere and are not inferred. It is `null` for an unlinked profile, a missing
start date, inverted dates, or ended employment with no end date.

`employment` also has `employment_type_label`, `probation`
`{applicable: true|false|null, status, label, end_date}` (`status`: `in_progress`,
`awaiting_confirmation`, `completed`, `not_applicable`, `not_recorded`), `notice`
`{applicable, state, days}` (`state`: `ok`, `not_recorded`, `not_applicable`),
`last_status_change` `{state, date, from, to}` and `missing_fields`
`[{field,label,section,blocking}]` with `section` in `personal`, `organization`,
`employment`.

### Manager — `organization`

`manager_source` is `chart`, `manual` or `null`; `manager_editable` is `false` for
chart-managed people; `manager_assigned_on` is the date of the recorded change that
installed the current manager, else `null`; `manager_history[]` is
`{date, manager, manager_name, previous, previous_name, source, by, reason}`
(`reason` only for HR).

### Contracts

Each row also has `status_label`, `overlaps[]`, `addenda[]`, `renewals[]`
(contract names) and `modified`. `contract_type` is `null` when none was recorded. In `terms`, IBANs are masked
(`IR********************1234`) unless the caller is the person or holds the financial grant.

### Salary

Additional keys: `state`, `conflict`, `conflict_date`, `conflicts[]`
(`name, salary_structure, from_date`) and `employment_status`. Several submitted
assignments on the latest effective date give `current: null`, `conflict: true`;
those `history` rows carry `conflict: true` and no amount is chosen.

### History

`history` is bounded to 100 events (`history_truncated`). Each event is
`{kind,title,date,details,reference,by,changes:[{field,label,old,new}]}`.
Kinds: `joining`, `internal`, `promotion`, `transfer`, `contract`, `contract_change`,
`salary`, `relieving`, `planned_exit`, `unit`, `position`, `manager`,
`employment_type`, `status`, `period`, `core`, `bank`. Sources: native Version of
Employee, ASOUD Party Profile and Contract, the organization chart's assignment
history, promotions, transfers, contracts and salary assignments. Version-based
events need the Personnel Record read grant; `salary` needs the salary grant;
`bank` needs the personnel financial grant and never carries a number. Contract
kinds are omitted without contract access.

### Attendance — `get_attendance`

The range defaults to the current Jalali month and is at most 366 days;
`page_length` is at most 100. `state`: `ok`, `not_recorded`, `unavailable`
(unlinked), `not_permitted`, `not_configured`. `rows[]` (one per day, newest first):
`{date,status,status_label,late_entry,early_exit,in_time,out_time,working_hours,
checkins:[{time,log_type,log_type_label}]}`; a day with check-ins only has
`status: null`. `summary` covers the whole range. `overtime` reports `{state:"ok"|"partial", value: minutes|null}`. No payable amount is inferred.
Errors (Persian): invalid date, end before start, range over one year.

## Writing (HR managers)

| Method | HTTP | Purpose |
| --- | --- | --- |
| `personnel.update_personnel(name, values, revision, request_id)` | POST | Marital status, blood group and emergency contact fields are writable on the existing Party before employment, without creating an Employee; linked profiles retain the native Employee write path. Employment-only values remain on Employee. New branch assignments require a valid same-company Branch link. |
| `personnel.add_record(name, payload, request_id)` | POST | documents accept `document_category`, `document_number`, `expiry_date` (not before `date`) |
| `save_contract(name, start_date, terms, end_date?, contract?, is_signed=0, file?, filename?, submit=0)` | POST | creates, or edits while draft, an ERPNext Contract; `file` = base64 PDF/PNG/JPEG ≤ 5 MB; submitting a contract with an end date also updates the Employee's *contract end date*; returns the contracts list. A second non-cancelled contract with the same start and end date is rejected; an overlapping one is saved and reported in `meta.warnings[]` `{code:"contract_overlap", message, contracts}` |
| `add_promotion(name, promotion_date, designation?, department?, branch?, remarks?, position_code?, manager_mode?, manager?, employment_type?)` | POST | `remarks` is required. `employment_type` is a native Employment Type link and is recorded separately in Employee Promotion, with previous/next values. Future records remain drafts without a scheduler. A new designation/department pair that the organization chart places elsewhere is rejected. Chart-managed position/manager changes keep their existing path. |

The file includes `open_requests: {state, count?}` for request records explicitly
linked to this Employee and visible under the normal request ACL in the file's
office. States are `ready`, `unavailable`, `forbidden`, and `error`; zero is a
valid count. `document_followup_count` counts registered expiring/expired
documents without assuming a checklist of mandatory documents. Legacy money
values stay readable for authorized profiles; new amounts cannot be written
through `personnel.update_personnel`.

Daily work reports keep their original office and reporter. A direct reviewer
must be the employee's current active manager with an enabled account and
existing company access. Otherwise the existing manager pool handles review.
Only submitted or under-review reports accept a decision; finalized reports
cannot be rewritten through the API or native document saves.

For accounts managed by office access profiles, the office's native grants
limit existing HR rights; a separate office grant cannot supply personnel
write, financial metadata or native payroll/contract reads in this office.
Employee self-service and the existing unmanaged permissions stay unchanged.
For managed accounts, access to another employee's records requires an office grant on `ASOUD Personnel Record`. Attendance and appraisal also require the corresponding native document grant. Separate read, create and write checks apply; an existing live personal read is not a write grant. The permission table does not grant deletion of official HR records. Native Attendance and Full and Final Statement support explicit submit/cancel grants, separate from create; they do not grant approval of ASOUD workflow tasks.
An exit date on an active record is shown as planned. A native settlement
draft is never reported as paid; payment requires a submitted Paid statement.
| `create_announcement(title, content, expire_on?)` | POST | a public Frappe Note shown on every employee's home screen |

## Employee home — `get_my_home()`

It also returns `designation_label` and `leave_state` (a card state):
`counts.leave_remaining` is meaningful only when it is `ok` or `zero`.

```json
{
  "profile_id": "PARTY-0042", "employee": "HR-EMP-00042", "name": "امیر موفق",
  "designation": "کارشناس فروش", "department_name": "فروش", "company": "Tabaan",
  "photo_record": "native:File:…", "date": "2026-09-25",
  "counts": {"open_requests": 2, "open_tasks": 1, "unread_notifications": 3,
             "pending_leave_applications": 0, "leave_remaining": 8},
  "last_checkin": {"time": "2026-09-25 08:02:00", "log_type": "IN"},
  "announcements": [{"name": "…", "title": "جلسه عمومی", "summary": "…", "date": "…", "expires_on": "…"}]
}
```

Home quick actions map to: درخواست‌ها → `workflow_request` / [request cards](../backend-roadmap.md#request-cards--native-documents),
حضور و غیاب → `hr_self_service.create_checkin` / `list_my_attendance`, گزارش کار →
`hr.save_report`, مکاتبات → `hr.list_communications`, اطلاعات من →
`get_my_personnel_file`, مدارک → `get_my_personnel_file().documents`.
## تکمیل پرونده و مراجع پرسنلی

برای `kind=insurance_provider`، درخواست عادی فقط بیمه‌گران فعالِ قابل تخصیص در دفتر را برمی‌گرداند. `get_personnel_catalog(company, kind, search?, start?, manage?)` با `manage=true` وضعیت فعال و مجاز بودن گزینه‌ها و کلیدهای `scope_restricted` و `can_manage_scope` را نیز می‌دهد. پاسخ هر گزینه در این حالت شامل `active`، `allowed` و `can_edit` است. کاربری که مجوز مدیریت دفتر دارد با `save_personnel_catalog` و `action=office_scope`، مقدار `restricted=true` را برای اعمال محدوده و `allowed=true|false` همراه شناسهٔ بیمه‌گر برای عضویت همان دفتر ارسال می‌کند. محدودسازی دفتر پذیرفته‌شده حتی با فهرست خالی پابرجاست. دفاتر قبلی که هنوز محدوده‌ای ثبت نکرده‌اند از مراجع مشترک فعال استفاده می‌کنند. دفتر جدید از فهرست محدود آغاز می‌کند.

`save_personnel_catalog(company, kind, label, name?, native_level?, rank?, active?)` برای ایجاد و ویرایش بیمه‌گر از مرجع بومی Employee Health Insurance استفاده می‌کند. ایجاد از تنظیمات دفتر یک بیمه‌گر خصوصی همان دفتر می‌سازد. ویرایش نام یا وضعیت بیمه‌گر مشترک نیازمند مدیر سیستم سراسری با مجوز نوشتن بومی است. بیمه‌گر غیرفعال یا خارج از محدوده در تخصیص جدید رد می‌شود. در سوابق موجود، پاسخ برچسب و وضعیت مرجع را حفظ می‌کند و ویرایش سایر فیلدها به تخصیص دوباره وابسته نیست. `get_insurance` در صورت دریافت مرجع فعلی، `provider_active` و `provider_assignable` را نیز برمی‌گرداند.

در بخش `education`، `qualification_option` سطح استاندارد را تعیین می‌کند. اگر نسخهٔ قدیمی `qualification` و `level` را هم بفرستد، مقادیر باید با گزینهٔ مرجع یکسان باشند. تغییر مستقیم سطح یا ثبت مقطع جدید ناشناخته پذیرفته نمی‌شود. سطح‌های قدیمی هنگام ویرایش فیلد نامرتبط دست‌نخورده باقی می‌مانند. بالاترین مدرک صرفاً از ردیف‌های دارای وضعیت تکمیل‌شده محاسبه می‌شود و گزینهٔ «سایر» در رتبه‌بندی پیش‌فرض پایین‌تر از دکتری است.

تاریخچهٔ بومی تغییر بیمه‌گر خصوصی، پیوند مجوز دفتر و فیلدهای بیمهٔ Employee در فهرست و خواندن مستقیم `Version` به همان دفتر محدود است.

`get_background` و `save_background` علاوه بر بخش‌های قبلی، کلیدهای `family` و `supplementary_insurance` را برای جداول فرزند Employee می‌پذیرند. همان محدودیت شرکت، مجوز Employee، شناسهٔ ردیف، نسخهٔ پرونده و رسید درخواست برقرار است. اطلاعات خانوادگی در فهرست عمومی پرسنل قرار نمی‌گیرد. `family` تعداد فرزندان و افراد تحت تکفل را از ردیف‌های ثبت‌شده استخراج می‌کند. حذف عضو دارای پیوند پوشش رد می‌شود. در جداول تکمیلی حذف به معنی بایگانی است. شناسهٔ افراد تحت پوشش فقط از اعضای همان Employee پذیرفته می‌شود.

بخش `education` فیلدهای اختیاری `start_year`، `study_status`، `grade_scale` و `document_id` را اضافه می‌کند. سال‌های جدید شمسی هستند و سال‌های قدیمی بدون تبدیل حفظ می‌شوند. گزینهٔ مقطع، `qualification` و `level` استاندارد را بدون تعویض ردیف پر می‌کند. `document_id` فقط سند قابل خواندن همان Employee است و فایل دوباره ذخیره نمی‌شود. بالاترین مدرک از ردیف‌های تکمیل‌شدهٔ قابل رتبه‌بندی مشتق می‌شود.

`get_personnel_catalog` گزینه‌های مراجع مجاز و صفحه‌بندی‌شده را می‌دهد. `save_personnel_catalog` گزینهٔ شرکت را ایجاد یا ویرایش می‌کند. `kind` یکی از `qualification`، `field_of_study`، `institution`، `insurance_type` یا `insurance_provider` است. ایجاد و ویرایش مراجع به مجوز مدیریت شرکت و بیمه‌گر به مجوز بومی DocType Employee Health Insurance نیاز دارند. هیچ قالبی خودکار ثبت نمی‌شود.

`get_insurance` بدنهٔ سازگار را با `provider_access` (یکی از `ok`، `empty` یا `forbidden`)، `supplementary_available` و `coverage.coverage_reason` توسعه می‌دهد. شمارهٔ بیمه همچنان رشته است و اطلاعات کارگاه طبق اولویت شعبه و شرکت خوانده می‌شود. `family_available` آمادگی جدول خانواده را در پاسخ پرونده اعلام می‌کند. خواندن و ویرایش بیمه پایه در نصب‌های قدیمی از فیلدهای استاندارد Employee امکان‌پذیر است.

خواندن مراجع پاسخ `rows`، `next_start`، `can_create`، `can_write`، `state` و `presets` دارد. هر ردیف `id` و `label` دارد و مقطع، `native_level` و `rank` نیز دارد. ویرایش مرجع از طریق درخواست آنلاین POST انجام می‌شود. عنوان تکراری در گروه یک شرکت، شناسه متعلق به شرکت دیگر، سطح نامعتبر و دسترسی ناکافی پذیرفته نمی‌شود.

در بخش خانواده، عملیات `settings` مقادیر `marital_status`، `marriage_date` و `family_background` را می‌پذیرد. پاسخ بیمه تکمیلی، اعضای فعال همین پرونده را در `members` و پوشش‌ها را در `rows` می‌دهد. پوشش به `provider_id`، `policy_number`، `plan`، `status`، `start_date`، `end_date`، `status_reason` و آرایهٔ `family_ids` محدود است.

محاسبهٔ کارکرد ماهانه و روزانه از قرارداد زیر استفاده می‌کند. سیاست پرداخت،
حدمجاز و گردکردن اضافه‌کاری همچنان نیازمند تصمیم و تنظیمات معتبر شرکت است.


### Monthly work report (additive)

`get_attendance(name?, from_date?, to_date?, start=0, page_length=50, query?, company?, department?, review_only=0)`:
- With `name`, the existing authorized dossier remains the only detail API. An explicit `company` must match.
- Without `name`, `company` is required. HR/System management plus Employee, Attendance and Employee Checkin read scope are required. No personal Employee is required for a manager. The existing permission-filtered personnel directory supplies the subjects and private `photo_record` references.
- The management response contains `rows` of personnel directory records with `work_summary`, `departments` (`name`, `department_name`), total, page offset, company and date range. Search accepts name/personnel number; department and review filters precede pagination. Totals cover all matching subjects and all days, independent of page size.
- Detail returns `person`, `can_request` (the subject is the session's own Employee), existing audit/shift fields, and `work_summary`. Daily rows add nullable integer `required_minutes`, `actual_minutes`, `excess_minutes`, `approved_minutes`, `unapproved_minutes`, `deficit_minutes`, `break_minutes`, `needs_review`, Persian `issues`, and related request references. Summary includes `review_days`, `unprocessed_days`, `partial`. A wholly unknown metric is null, never a fabricated zero. Future dates and dates outside a known employment period are excluded.
- Both responses include `today` in the Frappe site's configured timezone, the same timezone used for native HRMS timestamps and accepted check-ins. The app aligns the current Jalali month to this server date; no device timezone is used to regroup native workdays.
- Actual minutes come only from submitted native Attendance with valid processed evidence. Check-ins are grouped by their Attendance date, then `shift_start`, including overnight exits beyond the selected calendar day. Pending/rejected Checkin Review evidence is displayed separately and never adds actual work.
- Effective active assignments/default shift and Shift/Employee/Company Holiday Lists determine duty; approved Leave Application full/half days and native hourly leave ledger intervals reduce it. Native working-hour policy owns breaks. Ambiguous shifts, missing calendars, incomplete employment dates, unsupported mission credit and invalid request snapshots require review.
- Overtime uses completed requests/instances, immutable form execution mappings and completed responses. Intervals are unioned, intersected with verified worked intervals and capped by that day's surplus. Deficits never net against another day's surplus. Cancelled/voided/failed decisions are excluded on every read. No derived ledger/cache is stored.
- No overtime payment multiplier, rounding increment or ceiling is currently configured in this project. This is a time report, not a payroll approval; adding a payment policy is a separate decision. Travel Request does not itself establish payable worked time. Legacy request snapshots that cannot safely resolve the final approved interval remain unknown/reviewable.
- Manual entry retains `create_manual_checkins`, UUID receipt, reason/audit and processed-day guard. Existing self-owned request forms receive the selected date only for a new editable mapped field; saved drafts win. Submitting on behalf of another Employee is not authorized by the current request flow and is not silently impersonated.

No new DocType, field, upload endpoint, workflow or schema migration. Deploy the paired app/backend. Native HRMS contracts checked against version-15 `Shift Type`, `Attendance`, `Travel Request` and `Travel Itinerary` definitions at https://github.com/frappe/hrms/tree/version-15/hrms/hr/doctype .

### Attendance pagination and organization explanation
`get_attendance` adds include_summary=1 (backward-compatible default). With 0 and
without review-only filtering, only the selected page receives work calculations;
total remains the count of eligible people and summary/departments are omitted.
Clients retain page-zero totals while appending rows. Review-only filtering still
uses the full authorized population. Numeric search normalizes Persian/Arabic digits.
Organization adds nullable manager_missing_reason, explaining missing assignment,
parent position or manager occupant. Existing native reports_to and chart ownership
remain authoritative.


### HR final consistency

`get_attendance` adds optional `day_filter=all|excess|deficit|review` for a single person. Filtering precedes pagination; `work_summary` remains the whole period. Each summary adds `partial_metrics` keyed by the six minute metrics. `request_warnings` contains `{name,label}` for historical requests whose date cannot be resolved; these do not invalidate unrelated days. Direct reads require the existing Employee, Attendance and Employee Checkin scope/permissions. `can_request` requires a unique active self-employment in the selected company; no on-behalf authorization is introduced.

Holiday zero requires a Holiday List covering the date and no attendance, check-in or pending review. Night evidence and hourly ledger intervals are assigned through effective native shift windows. Half-day plus hourly overlap without a defined half-day interval is unknown. Approved overtime requires an explicit eligible interval policy; overlapping the whole attendance interval is insufficient. No such company policy, rounding/cap source, paid-break rule or mission-hours rule is currently configured in this extension. Native shift duration remains the base duty; no invented break, cap, rounding, mission credit or payment multiplier is applied.

Completed overtime requests retain the request/entry/revision/instance/snapshot bindings. Reads are scoped to company and selected employees and use keyset batches of 500; the effective work date is resolved from frozen mappings and completed responses before period filtering. Creation dates cannot replace that date because approved responses can correct it. Unknown historical dates are reported separately. Cancellation is reflected by submitted ledger and completed-request predicates on the next read.


### Scoped native Note announcements

`create_announcement` retains title/content/expire_on and adds company, scope
(`Company` or `Global`), department, roles/users (JSON arrays), starts_on,
status (`Draft`, `Published`, `Cancelled`) and important. An omitted company uses
the selected office. Global publishing requires the designated site administrator.
Company creation/editing requires the existing Note create/write grant; publishing
also requires Note share. Recipients need Note read in the selected company and
must match any selected department, office role or user; an empty audience means
all authorized readers of that office.

`update_announcement(name, payload, revision)` edits the same native Note with an
optimistic modified-time check. `list_announcements(company=null,start=0)` returns
at most 50 currently published and effective rows, preserving the existing list
shape and adding scope/company/important/read. Native public legacy Notes remain
explicitly global; no company is inferred or backfilled. Private legacy Notes
remain private. Scoped Notes cannot enable the native global login popup.

Deployment requires `bench migrate` to add optional Note custom fields. This is
presentation and audience metadata on native Note, not a second announcement store.
