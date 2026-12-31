# Form builder

`asoud_erp.api.v1.forms` manages company-scoped, versioned presentation forms. It
does not replace ERPNext documents or validation.

Designers (`System Manager`, `HR Manager`, `Accounts Manager`, or `Purchase
Manager`) use `save_form`, `get_validation`, `get_options`, `get_history`, and
`transition`. Only a System Manager may publish, enable, or disable a form.
Every call takes or resolves the form's company and checks company access.

Management rows for specialized HR document templates carry `template_family`
(`contract`, `hiring`, `certificate`, `introduction`, or `salary`) and
`template_design_blocked` when more than one template uses the same reserved
office/module identity. Their specialized design and issue APIs remain authoritative.
Generic `save_form`, `transition`, and `copy_form` reject specialized targets
with «این قالب تخصصی منابع انسانی است؛ از طراح اختصاصی سند استفاده کنید.»
The two specialty module identifiers are reserved, not public schema targets.
Ordinary HR forms using module `HR` keep the existing schema and lifecycle.

## Request submission workflow selection

An optional `workflow_mode` in a Request schema is retained in `draft_json` and
the immutable published `schema_json`. Submission reads only the published
revision; entry values and the editable draft cannot override this choice.

- `Fixed`: `workflow` must name one active, ready workflow in the same company.
  Conditional source bindings never replace it. Existing request mappings are
  used for unbound definitions; a definition bound to this form/revision uses
  the existing Form Entry runtime path instead.
  Publication and `get_options(company, form=<form id>)` also enforce the real
  start contract. A workflow bound to another source form, a stale source, a
  manual-only start or an unavailable legacy request input is not selectable.
  The source-only restriction is never removed or bypassed.
- `Conditional`: use the existing source routing/condition evaluator, ignoring
  any legacy `workflow` value. Missing routes and ambiguous matches reject the
  submission; there is no fallback to record-only registration.
  Publication stages a candidate revision inside a savepoint and reuses `bind`
  to update all existing eligible source configurations together. Active/ready
  routes and their conditions are validated against that revision before commit.
  Missing/unready routes, inconsistent bindings, protected historical stages or
  running instances abort publication and roll back the candidate revision and
  every binding; the previous operational revision remains usable. No bindings
  are detached and no running execution is rewritten.
- `RecordOnly`: explicit record-only intent. A Request form in this mode is
  creatable and usable **without** a workflow: publication needs no workflow and
  a submission stores a bare `ASOUD Form Entry` with no `reference_doctype`,
  `reference_name` or `workflow_instance`. It is not inferred from module, title
  or fields. A workflow is never forced on it; a user with permission may later
  connect the same form to an existing workflow by publishing a new revision with
  `Fixed` or `Conditional` (the old entry and past runs are unchanged).
  Independently, `assert_reference` refuses a direct start from a Request entry
  whose own saved revision explicitly says `RecordOnly`, even when a historical
  reference lookup exists. This does not change completion of existing runs,
  legacy forms or Document entries.

Absent, null or empty `workflow_mode` retains the exact legacy routing order,
including old conditional forms and empty `workflow`. No data migration or
automatic revision rewrite occurs. Non-Request forms are unchanged. No new
endpoint, runtime, task inbox or DocType is introduced.

`get_options.workflows[].fields` remains the legacy input mapping catalog for
unbound workflows. Source-bound workflows return an empty mapping catalog,
because they consume the original published entry and need no legacy form stage.
The optional `form` argument on `get_options` and `get_validation` identifies
the form being edited and is checked against company/designer permissions. A
new form without an id cannot select another form's exclusive source workflow.
The native Department read permission is still enforced. Request-form designers
(identified by `form`, or `kind=Request` for a new form) lacking it receive
`departments: []` and `department_notice`, without losing their separately
authorized workflow list. Non-request callers retain the previous native
permission behavior. No role or document read permission is granted.

## Built-in HR catalog

The ten existing Flutter HR presets are shipped unchanged as the trusted server
bundle `services/hr_form_presets.json`. `list_forms` includes them for Request
forms with `builtin_key`; a missing company instance is a virtual catalog row
(`builtin_pending: true`, `draft_version: 0`), not a user draft or a copied form.
Names are deterministic per company and key. No database writes occur on listing.

POST `open_builtin(company, key, manage=0)` checks company scope and, when manage
is requested, designer access. It locks the company, creates at most one instance
and immutable initial revision from the trusted bundle (never client schema), then
returns the normal `get_form` envelope. With manage=0 this includes `name`,
`company`, `schema`, `revision`, `version`; manage=1 returns the editable draft.
Normal entry validation, defaults, uploads and submit_form apply unchanged.
Designers edit the draft; only System Manager/Administrator publishes a new
revision. Original published revisions cannot be overwritten.

POST `remove_builtin(company, key)` is restricted to System Manager/Administrator.
It retains a disabled company instance as a tombstone; it never deletes entries,
revisions or attachments. The item is omitted from the catalog on subsequent
loads and will not be recreated by retries. Opening a removed item is denied.
Existing open forms are rejected by submit_form after removal. Unknown keys and
missing company access are rejected. No schema or DocType migration is required;
deploy the matching server before the client. The shipped raw presets create no
approval workflow or native transaction implicitly.

## Workflow-stage forms (kind `Stage`)

A form of kind `Stage` (فرم مرحله گردش کار) is a supplementary approval form bound to a
workflow Approval stage. It is never a request or a document: `list_forms(kind='Request')`
and `list_forms(kind='Document')` never return it, and `submit_form` rejects it with
«فرم مرحله گردش کار به‌صورت درخواست مستقل ثبت نمی‌شود.».

The five trusted defaults are shipped in `services/stage_form_presets.json`
(`stage_request_checklist`, `stage_expert_opinion`, `stage_hr_review`,
`stage_finance_review`, `stage_operations_review`). `list_forms(company, kind='Stage')`
includes them as virtual catalog rows (`builtin_pending: true`, `draft_version: 0`) until
first opened, exactly like the HR defaults; names are deterministic per company and key
(`asoud-builtin-stage:<company>:<key>`). `open_builtin(company, key)` materializes a
`Stage` form with a published v1 and returns the normal `get_form` envelope.

`copy_form(company, name, title=None)` (POST, designers only) copies a published form of
any kind (`Stage`, `Request` or `Document`) into a new company-owned form of the **same
kind** whose draft and published v1 are the source's active revision schema. The default
title is `<source title> - نسخه اختصاصی`. The source form and its revisions are never
changed. A form without an active revision is rejected with a Persian error.

The optional top-level schema key `usage` (a string of at most 40 characters, e.g.
`approval`) is additive and does not change `schema_version`. `module` already exists
(`''` = general). No module filter is applied in any UI.

## Schema and revisions

`save_form(company, schema, name?, expected_version?, client_id?)` saves a draft.
Accepted `schema_version` values are 1 and 2; `save_form` always stores version 2,
while unknown versions are rejected with a validation error.
Section, field, table-column, and select-option identifiers are stable ASCII IDs;
select options are `{id, label}` objects. Formula inputs and rule conditions refer
to field IDs, never labels. Payloads, field counts, rows, attachments, and text
lengths are bounded. A published revision is immutable: changing a draft and
publishing creates a new revision, while re-publishing unchanged JSON only enables
the existing revision. Legacy v1 schemas (plain-string options without IDs) are
migrated on read by `get_form`, `list_forms`, and `get_entry` using deterministic
position-based option IDs while keeping database snapshot revisions immutable.
Formula evaluation normalizes Persian/Arabic numerals and the Persian decimal
separator (`٫`) to ASCII Decimal arithmetic with Half-Up rounding. Supported
formula operations include binary operations (`add`, `subtract`, `multiply`,
`divide`, `percent`), table aggregations (`sum`, `average`, `count`,
`sum_product`, `min`, `max`), scalar functions (`min`, `max`, `round`),
conditional branching (`if` with lazy evaluation avoiding evaluation of inactive
branches), standard comparison operators in conditions (`>`, `<`, `=`, `==`, `>=`, `<=`, `!=`),
operator precedence (`*`, `/`, `%` evaluated before `+`, `-`), negative numbers,
parentheses `()`, and nested expressions (`expression` / `chain`).

Request form submissions normalize nonempty numeric values (`Integer`, `Decimal`,
`Money`, `Rating`, `Formula`) to decimal strings, including table cells. For example,
input `{"qty": 2}` in an Integer column is saved and returned as `{"qty": "2"}`.
Submitted-form workflow snapshots preserve these saved values. Document forms read
values from native ERPNext fields, whose numeric types follow the native DocType.

### Additive presentation and entry-validation keys (schema version 2)

The following optional keys are additive and do not change `schema_version`.
Every field may include `help` (up to 1,000 characters). Sections may include
`description`, `icon`, `color`, and `background_color` (each up to 500 characters),
plus boolean `collapsible` and `collapsed` values. These keys are presentation metadata
and are retained in published revisions.

A `Select` field may set `style` to `dropdown` (the default) or `radio`; other styles
are rejected. A `Date` field may set `after_or_equal` to the key of another Date field
in the same schema. The target cannot refer to itself or participate in a dependency
cycle. When both visible values are supplied, submission rejects an end date before its
referenced date with `after_or_equal_message`, or the default message
`تاریخ پایان نباید قبل از تاریخ شروع باشد.`.

A `Date` field may also set `before_or_equal` (key of another Date field, same rules as
`after_or_equal`; it joins the same acyclic dependency graph) with an optional
`before_or_equal_message`. When both visible values are supplied, submission rejects a date
after the referenced one with that message, or the default `تاریخ نباید بعد از تاریخ پایان باشد.`.
Together the two keys express «inside the range» (for example the half-day date of a leave).
A missing (`null` or empty) value on either side is never compared.

A `Time` field may set `time_after` to the key of another Time field (not itself, no cycle) with an
optional `time_after_message`. When both visible values are supplied, submission requires the
field to be strictly later than the referenced one. The comparison uses the pairs
`(<key>__next_day, time)`, so `22:00` followed by `01:00` with `end_time__next_day = true` is valid
and `17:00` followed by `08:00` without the marker is rejected with the message, or the default
`ساعت باید پس از ساعت مرجع باشد.`. A missing value on either side is not compared.

Visible `Table` fields enforce both `required` and `min_rows` during submission. A
missing required row or too-short table is rejected as `حداقل N ردیف لازم است.`.

`default_source` supports `user`, `company`, `today`, `employee`, `department`,
`designation`, `joining_date`, and `contract_start`. The employee-backed values read the
signed-in active Employee in the form company. `contract_start` returns the start date of
the employee's current native Employment Contract; only when no current contract exists it
falls back to `Employee.date_of_joining`. Dates are returned as ISO (`YYYY-MM-DD`). Missing
Employee data produces no default value. A field using `contract_start` must label the fallback
explicitly, for example `شروع دوره همکاری (در نبود قرارداد: تاریخ شروع به کار)`.

Every field and table column may include the optional boolean key `sensitive`. A sensitive
value is returned only to a **FULL** viewer (see the approved policy below); every other
permitted viewer receives `محرمانه` instead of the stored value. Stored request and task
responses remain unchanged. Omitting the key means `false`, so this addition keeps
`schema_version` at 2 and preserves old forms.

### Approved confidential-data policy (PA-055)

Access to a request is one of three levels, decided by `services/request_access_policy.py`:

- **FULL** — the request owner (P1); the current assignee, i.e. a task still `Open` for the
  user, including an unclaimed shared-claim task while it is Open (P2); and System Manager /
  HR Manager with company access to the request's office (P6). A FULL viewer reads the request
  and its confidential values and files.
- **MASKED** — a previous assignee who **acted** (their task `Completed`, or they are the actor
  of a decision activity on the instance) (P3). A MASKED viewer reads the request and their own
  action history, but confidential values are `محرمانه` and confidential files are hidden and
  denied.
- **NONE** — everyone else, including a user whose shared-claim task was `Cancelled` without
  them acting (P4) and a holder reassigned away who never acted (P5). Reassignment rewrites
  `task.assigned_to` in place, so a reassigned-away holder is a previous assignee: MASKED only
  if they acted, else NONE. Claiming a shared task alone is not a decision.

The raw document read (`/api/resource/ASOUD Workflow Request/<n>`, `frappe.get_doc`, and the
list with `fields=values_json`) is granted **only at FULL**, so a MASKED viewer cannot read the
unmasked `values_json` through REST; they read through the masked whitelisted APIs
(`get_request`, `get_workflow_instance`). Confidential files are downloadable only at FULL.
Denied reads and file downloads are recorded in `ASOUD Security Audit` (`result="denied"`)
without any confidential content (P7). No cross-office access without valid company access (P6).

### Confidential fields in every output

A field is confidential when it has `sensitive: true` in the form schema (field or table
column), in the mapped workflow field, or in a workflow step form. A form field that maps to a
workflow field through `workflow_key` makes that workflow field confidential too, so the flag
set in the form designer is enough. Confidential values (and files that only they point to) are
visible only to FULL viewers (owner, current assignee, System Manager / HR Manager with company
access). MASKED viewers receive `محرمانه` and no confidential files. Nobody else receives them
from any output:

| output | rule |
|---|---|
| `get_request` values, attachments, `attachment_count`, `item_count` | FULL: real values and files; MASKED: `محرمانه`, confidential files omitted; NONE: the request is not readable |
| raw REST read and list (`fields=values_json`) | FULL only; MASKED and NONE are denied (403) and the denial is audited |
| `get_attachment` (request file download) | FULL only for confidential files; MASKED is denied and audited |
| `search_text` and the `search` filter | confidential values are never indexed |
| `update_request` `Resubmitted` activity (`before`/`after`) | `محرمانه` for everyone |
| `get_workflow_task` | only the task assignee reads it (a participant) |
| `Send Notification` message and its activity comment | placeholders of confidential fields render `محرمانه` |
| `Create Document` automatic action and task output | confidential request values are not transferred |
| execution after approval | a confidential text parameter is never copied into a native document, Comment or note: the native text becomes `محرمانه؛ جزئیات در درخواست <شماره> است.` and the real text stays in the request |

The execution rule applies to parameters whose declared type is `Text` or `LongText`; numbers,
dates and links are still passed so the document stays valid. Mark only free text confidential.

## Record sources and derived fields

`get_link_options(company, source, query, form, filter_field, filter_value, exclude_self=0)`
returns `{name, label}` rows. Sources `Attendance`, `Shift Type`, `Leave Type`, `Training Event` and `Asset`
are scoped to the signed-in user and enforced again by `submit_form`
(`«رکورد انتخاب‌شده در محدوده مجاز شما نیست.»`):

| source | rows |
|---|---|
| `Attendance` | submitted records of the user's active Employee in the company; `link_filter {field: 'attendance_date', value_field}` allowed |
| `Shift Type` | all Shift Types (v15 has no `disabled` field) |
| `Leave Type` | Leave Types that are not optional-holiday leave (`is_optional_leave = 0`); HRMS Leave Type has no company and no `disabled` field. Whether the person has a usable allocation is decided by the leave execution, not by the list |
| `Training Event` | company events with `event_status = Scheduled`, `start_time >= now`, not cancelled |
| `Asset` | submitted company Assets whose `custodian` is the user's Employee |

Without an active Employee, `Attendance` and `Asset` return `[]` with `meta.reason = 'no_employee'`
(submission fails with `«پرونده پرسنلی شما ثبت نشده است.»`). These five sources are read with the
scope filter as the only authorization (Employees have no native read permission on Training Event
and Asset). Labels are Persian with Jalali dates and Persian digits:
Attendance `«۱۴۰۵/۰۷/۲۸ · حاضر · ورود ۰۸:۰۱ · خروج ۱۶:۳۰»` (statuses حاضر, غایب, مرخصی, نیم‌روز,
دورکاری; missing parts are omitted), Shift Type `«<name> · ۰۸:۰۰ تا ۱۶:۰۰»`, Training Event
`«<event_name> · <Jalali start date>»`, Asset `«<asset_name> (<name>)»`.

Sources with fetchable attributes return `extra` on every row: Attendance `in_time, out_time,
attendance_date, status, shift`; Shift Type `start_time, end_time`; Training Event `start_time,
end_time, type, level, training_program, course, location, trainer_name, employee_count`; Asset `asset_name, item_code, location`; Employee
`department, designation, employee_number`. The `extra` values stay raw ISO (the app formats them): datetimes `YYYY-MM-DDTHH:MM:SS`, times `HH:MM:SS`.

Field keys (all validated by `save_form`):

- `exclude_self: true` — Employee Link only. `get_link_options(..., exclude_self=1)` omits the
  user's own Employee (non-designers get a Persian error unless the form really has an Employee Link with `exclude_self`); submission rejects it (`نمی‌توانید خودتان را انتخاب کنید.`).
- `fetch_from: '<link key>.<attribute>'` — the key must be a Link field in the same container with an
  allowed attribute. Submission recomputes the value from the database (Date/Time fields take the
  date/time part) and ignores the client value.
- `not_equal: '<key>'` (+ `not_equal_message`) — Text/Integer/Decimal/Money/Date/Time/Select; checked
  when both values are visible and non-empty. Default message
  `مقدار جدید نباید با مقدار فعلی یکسان باشد.`
- Table column `unique: true` — duplicate non-empty values are rejected: `ردیف تکراری: <label>`.
- `default_source` also accepts `employee_number` (falls back to the Employee name) and `default_shift`.
- A read-only `Display` field may set `compare: {current: '<field key>', proposed: '<field key>'}`.
  Both referenced fields must be in the same container. The runtime renders
  `ساعت ثبت‌شده <current> ← پیشنهادی <proposed>` and uses `ثبت نشده` for either empty side.
  Comparison fields are presentation-only and are not stored as submitted values.
- A `Time` field may set `next_day_allowed: true`. The runtime then shows a `روز بعد` toggle and
  submits its boolean value as `<field key>__next_day`. This companion key is accepted only for
  such a Time field. Server validation combines the Time with the request's attendance Date;
  when selected, one day is added before chronological comparisons, so a shift crossing midnight
  is not treated as an earlier same-day time.

### Employee schedule and `Schedule` fields

`employee_schedule(company, from_date, to_date, employee=None, form=None, field=None)` returns the effective
work schedule for one inclusive date page. `from_date` and `to_date` are ISO dates and
the page may contain at most 62 days. Omitting `employee` selects the signed-in active
Employee. Another Employee's schedule is readable only when (a) the caller has the HR Manager or
System Manager role, or (b) `form` names a published, enabled form of the same company that
the caller may fill and that contains an Employee `Link` with `exclude_self: true` (when
`field` is sent it must be that field's key). Everyone else gets 403 with a Persian
`PermissionError`. Schedule rows only; no other Employee data is exposed.

The response `data` is a list with one row for every date in the requested page:

```json
{
  "date": "2026-10-23",
  "date_label": "۱۴۰۵/۰۸/۰۱",
  "shift_type": "شیفت صبح",
  "start_time": "08:00:00",
  "end_time": "16:00:00",
  "source": "assignment",
  "source_label": "تخصیص شیفت"
}
```

`source` is one of `assignment`, `attendance`, `default`, `holiday`, `ambiguous`, or `none`.
The server also returns `calendar_known`, `holiday`, `scheduled_minutes`, `ambiguous`, and `within_employment`.
`shift_type`, `start_time`, and `end_time` are `null` for a holiday or a day without a
schedule. The recorded native attendance shift (historical), assigned shift and default shift
resolve the plan; holiday precedence is shift Holiday List, employee Holiday List, company default Holiday List.
A covered holiday overrides the planned shift; unknown coverage and ambiguous shifts have null scheduled minutes. Time values
remain raw `HH:MM:SS`; all display labels use the shared Jalali and Persian-digit
services. `meta` contains `from_date`, `to_date`, `days`, and `max_days: 62`.

The additive read-only field type `Schedule` renders these rows and is never submitted
as an entry value. It requires:

- `schedule_of`: `self`, or the key of an Employee `Link` field in the same schema.
- `from_field`: the key of a `Date` field in the same schema.
- `to_field`: the key of a `Date` field in the same schema; it may equal `from_field`
  for a single-day schedule.

The server validates that referenced fields exist and have the required types. The
runtime reloads the schedule when the employee or either date changes, shows the current
shift for one day and a per-day list for a range, and does not persist client-supplied
schedule data.

## Workflow step validation against request values

Fields in a `User Task` or `Approval` stage form may validate the handler's response
against the original request values. These keys are optional and do not change
`schema_version: 2`:

| Key | Allowed on | Meaning |
|---|---|---|
| `max_from_request` | `Integer`, `Decimal`, `Money` | Request field key whose numeric value is the inclusive upper bound. |
| `min_value_exclusive` | `Integer`, `Decimal`, `Money` | Numeric exclusive lower bound. For example, `0` requires a positive value. |
| `reason_required_if_less_than` | `Integer`, `Decimal`, `Money` | Request field key used as the comparison value. When the response is lower, the field named by `reason_field` must contain non-whitespace text. |
| `reason_field` | A field using `reason_required_if_less_than` | Key of a `Text` or `LongText` field in the same step form. |
| `rows_from_request` | top-level `Table` | Request table key. The runtime projects those request rows into this step table and keeps request columns read-only. |
| `max_from_row` | numeric column inside a table using `rows_from_request` | Column key in the corresponding request row whose numeric value is the inclusive upper bound. |

Request references must name fields in the request form schema. A
`rows_from_request` reference must name a request `Table`; its request columns must be
present in the step table with the same keys and compatible types. The step may add
editable response columns. Request-derived rows cannot be added, removed, reordered,
or have their request columns changed. A response row therefore corresponds to the
request row at the same index; the server compares the complete row count and every
projected request value when the task is completed.

The client applies these rules for immediate feedback, but the server repeats every
check in `complete_workflow_task`. Missing or non-numeric referenced values, modified
request rows, a value at or below an exclusive minimum, a value above its request
limit, and a missing reduction reason reject task completion with a Persian validation
message. The stored task response remains independent from the request values and from
responses of other workflow stages.

### Salary advance step example (T2)

The raw request preset contains only request data. A workflow designer may attach this
stage form to the authorized approval stage:

```json
{
  "form_fields": [
    {
      "key": "approved_amount",
      "label": "مبلغ مورد تأیید",
      "type": "Money",
      "required": true,
      "max_from_request": "requested_amount",
      "min_value_exclusive": 0,
      "reason_required_if_less_than": "requested_amount",
      "reason_field": "reduction_reason"
    },
    {
      "key": "reduction_reason",
      "label": "علت کاهش مبلغ",
      "type": "LongText"
    }
  ]
}
```

This records a stage decision only; it does not create a payment, payroll deduction,
or final approval outside the configured workflow.

### Equipment row approval step example (T7)

For a request table `equipment_items` with `item`, `quantity`, and `item_notes`, a
workflow stage can show the submitted rows and collect an approved quantity:

```json
{
  "form_fields": [
    {
      "key": "approved_items",
      "label": "بررسی اقلام تجهیزات",
      "type": "Table",
      "rows_from_request": "equipment_items",
      "columns": [
        {"key": "item", "label": "کالا یا تجهیز", "type": "Short Text", "readonly": true},
        {"key": "quantity", "label": "تعداد درخواستی", "type": "Integer", "readonly": true},
        {"key": "item_notes", "label": "مشخصات تکمیلی", "type": "LongText", "readonly": true},
        {"key": "approved_quantity", "label": "تعداد مورد تأیید", "type": "Integer", "required": true, "min": 0, "max_from_row": "quantity"}
      ]
    }
  ]
}
```

This example constrains each approved quantity to its submitted row. Whether all-zero
approval is allowed and whether a per-row reduction reason is mandatory are workflow
policies and must be configured separately when that policy capability is available;
the example does not perform stock delivery, return, or inventory movement.

## Consumption

`list_forms(company, kind='Request', manage=0)` returns the authorized published
request catalog in the existing v1 `data` array with Boolean
`meta.registration_allowed`. For requests the flag reflects whether the
versioned catalog contains a registerable form; it is not an office-wide role
decision. A successful empty catalog is `data: []` with
`registration_allowed: false`. Classic request types remain a separate
authorized list from `workflow_request.request_options`. The client does not
infer permission when the flag is missing. In particular older builds can
return a v1 list without it; those builds do not implement this contract.
The same publication and access checks apply again when opening and submitting
the form. The management and Stage list contracts are unchanged.

Any active employee of the company consumes forms: `list_forms(company)`, `get_form(name)`,
`get_link_options(company, source, ...)`, `upload_file(form, filename, content)`,
`submit_form(name, revision_name, subject, values, request_key)`, `list_my_entries(company)`,
and `get_entry(name)`. The built-in traffic correction, salary advance, employment certificate and shift change entries
also return their `builtin_key`, `number`,
known `applicant_name`, and the linked `workflow_instance` only if the existing runtime ACL permits
reading it. A known link that cannot be read is marked `workflow_tracking_unavailable`; no workflow
status or history is inferred from that flag. For salary advance, `get_form` and the entry details report
the company's configured `currency` without conversion. `stage_approved_amount` appears only when a permitted
workflow contains an actual approval with the configured `approved_amount` field. It is not a final or paid amount.
An employment certificate entry includes `certificate` metadata only when its linked request has
an issued PDF and the existing certificate download policy permits that caller. File bytes are
still served by `workflow_request.get_certificate`; reading the form does not issue a document.
Shift details show the submitted proposals and current schedules only where the existing
`employee_schedule` policy allows them. Waiting for the colleague means an actual open task at
the current stage belongs to that active colleague. The assigned colleague's original-form view
does not expose the applicant's reason. A draft native Shift Request does not certify that the
work schedule changed. Approval and task assignment remain configured by the existing workflow.
Plain employees without an application role can list published forms,
submit request forms (which run through the active ASOUD workflow), read their own entries,
and use the personal calendar API. Users who are not active employees of the company are
refused access.

Designer and lifecycle operations (`save_form`, `transition`, `get_history`, `get_validation`,
`get_options`) remain gated by `DESIGNERS` and `System Manager`. Submission accepts only the
active revision of an enabled, company-scoped form. Entries retain their revision and cannot be
redirected to a draft or foreign revision.

### Direct entry access (`get_entry`) and raw document reads

`get_entry(name)` works independently of the workflow runtime:

- The owner and `Administrator` are unchanged: full values, `hr_entry_metadata` with the
  applicant identity, and the existing native-reference read.
- A `System Manager` who is not the owner may read the entry only inside the same office
  (`company_access` is checked first). Their response has the same shape, but the schema and
  values pass through the existing masked serialization (`workflow_submission_source.sanitized`,
  applied after the stored or native values are resolved): `sensitive`, `File`, `Image` and
  `Signature` fields are dropped, as are field defaults. `applicant_name` is empty and no
  owner-only derived view (mission/overtime outcome, equipment movement, training outcome,
  settlement units/statement, shift comparison owner form) is computed for them. Non-sensitive
  values are returned unchanged.
- Any other caller gets a Persian `PermissionError`.

The raw `ASOUD Form Entry` document/REST layer follows the same rule, without changing the
DocType JSON or its permissions:

- `has_permission` hook (`request_access.form_entry_permission`): read/select is granted to
  the entry's owner inside an allowed office, and to `Administrator` only; every other read
  is a hard denial (a `DocShare` cannot widen it). Non-read checks are untouched; an allowed
  owner is delegated to the native grants (the hook returns `None` for allow).
- `permission_query_conditions` hook (`request_access.form_entry_query`): a raw list is
  limited to the user's own entries in the allowed companies. A `DocShare` on a row outside
  that scope fails closed (`_deny_shared_protected_list`).
- A workflow Instance, Task or Activity of a Form Entry run keeps the existing raw
  permission predicate, but a denied read/select is a hard throw there too, and its raw list
  denies a `DocShare` on a linked row outside the existing raw scope. Other references are
  unchanged; no read rights are added.
- A private file of a submitted entry stays readable by its submitter; a non-owner now needs
  their current `Open` task in that run, matching the raw task rule.

Document forms create an ERPNext draft with native permissions and controllers; employees without
native permission on the target document type are refused by ERPNext. Request forms use the
selected active ASOUD workflow. Neither path auto-submits a native document.

A request form bound to a workflow maps its fields to request fields with `workflow_key`. A
`File`, `Image` or `Signature` field maps to a request `Attachment` field: at submission the
file the user uploaded is transferred to the request through the standard attachment path (the
request owns a private copy) and the request field references it. A form file field cannot map
to a non-`Attachment` request field, and a `Table` column of type `File`/`Image`/`Signature`
cannot be mapped to a workflow (it is rejected with a Persian error).

## Execution after approval — contract

## E1 Schema keys (form level and field level, additive, schema_version stays 2)
- Form level, `kind == 'Request'` only: `execution: {"kind": "<executor kind>"}`.
- Field level, both on request-form fields and on workflow step-form fields (`form_fields` in
  stage config): `execution_key: "<parameter name>"`.
- The validator (`save_form` / stage settings) rejects an unknown kind, an `execution_key` that is not a
  parameter of that kind, a required parameter of that kind that no field maps, and two fields with the
  same `execution_key` in the same form.

## E2 Registry (backend)
- Package `asoud_erp/services/form_execution/`.
- `__init__.py` holds `EXECUTORS: dict[str, Executor]`.
- Each executor lives in its own module `form_execution/<kind>.py`, which defines:
  - `KIND = "<kind>"`;
  - `LABEL = "<Persian label for the editor>"`;
  - `PARAMETERS = {"<name>": {"label": "<Persian>", "types": [<allowed field types>], "required": bool}}`;
  - `build(params: dict, ctx: dict) -> dict`: **pure**, no frappe import. It returns the `frappe.get_doc` dict, or raises `ValueError("<Persian reason>")`;
  - `apply(request, params: dict) -> Result`: does the lookups (accounts, approver, defaults), inserts the document, and returns `Result(doctype, name, status, reason)`, the same shape the existing template specs return.
- `ctx` = `{company, employee, user, request_name, today}`. The requester's active Employee in the company is resolved by the framework. If there is none, the result is `Failed` with «پرونده پرسنلی درخواست‌دهنده ثبت نشده است.».
- Registration is one line per executor in `__init__.py` (merge conflicts there are trivial).

## E3 Parameter values
`params` = the request-form values by `execution_key`. They are then overlaid by the values of every
**completed** step task whose stage form has fields with an `execution_key`, in completion order. The
last decision wins (for example, the amount the manager or HR approved overrides the requested amount).
Sensitive masking does not apply here (server side).

## E4 When and how it runs
- The same hook as today: `lifecycle.on_instance_update` → `request_native_documents.dispatch(request)`
  when the instance becomes Completed (approved). For a request without `template_key`, dispatch finds the
  form entry that references the request (`reference_type = 'ASOUD Workflow Request'`,
  `reference_name = request.name`), reads its revision schema, and runs `EXECUTORS[execution.kind]`.
- A `RecordOnly` (standalone) entry never runs an executor: it has no workflow instance and no
  `ASOUD Workflow Request`, so `dispatch` is never reached and no native document, Employee Checkin or
  pay record is created — even when the form declares an `execution` block. The executor only runs after
  a real, approved workflow instance completes.
- Same rules as the existing dispatcher:
  - a savepoint;
  - on failure, roll back only the native document and set `native_status = Failed` with a Persian `native_error`; the approval is never undone;
  - `Created`/`Skipped` are never redone;
  - the retry endpoint `workflow_request.create_native_document` works for these requests too.
- Documents are inserted as **drafts (docstatus 0)** unless the HRMS flow requires a submitted document
  to have any effect, and the executor documents why. A rejected or cancelled request never runs.
- `ignore_permissions` only inside `as_administrator` for the insert. The requester's permission is
  already proven by the approved request.


### Editor catalog contract

`asoud_erp.api.v1.forms.execution_kinds()` is a read-only designer endpoint.
It uses the same designer roles as `save_form`; no Employee record is required.
Its response is `success([{kind, label, parameters}], meta)`, where `parameters`
is an object keyed by parameter name and each value has `label`, `types`, and
`required`. An empty registry returns `data: []`. Unauthorized callers receive
403. Catalog labels and validation errors are Persian.

Execution metadata is optional and additive; existing forms retain their behavior.
Invalid mapping errors identify an unknown execution kind, an unknown or duplicate
parameter, a missing required parameter, or an incompatible field type.

E4's reference type is stored in the existing `reference_doctype` field of Form Entry;
no field rename or migration is needed.

### Pure registry and E3 collector

`services.form_execution` defines the structural `Executor` protocol and
`EXECUTORS` registry. `Result` is an alias of the existing template
`NativeResult`, so status, doctype, name and reason keep their existing meanings.
No example executor is registered in production.

`services.form_execution.parameters.collect_parameters(request_fields,
request_values, tasks)` collects unmasked values by `execution_key`. The caller
supplies each task's decoded `values`, stage `fields`, `status`, `completed_on`,
and `name`. Only `Completed` tasks are applied, sorted by completion timestamp
and name as the deterministic tie breaker. Repeated tasks from the same stage
remain separate decisions. A missing value preserves the earlier value; an
explicit null, false, zero or empty string replaces it. Missing or malformed
completion timestamps are rejected with a Persian validation reason. Inputs
are not mutated. This helper performs no database access or document creation.

### Workflow parameter overrides

Step forms use the workflow field vocabulary (`Currency`, `Short Text`,
`Long Text`, `Choice`, `Checkbox`, `Number`) alongside the form-builder names
(`Money`, `Text`, `LongText`, `Select`, `Checkbox`/`Boolean`, `Decimal`).
Equivalent types are matched when presenting and validating parameter choices;
executor metadata may use `Check` for a boolean parameter. Request forms must
map every required parameter. A step may override a subset, since the required
inputs already come from the request form. Duplicate or incompatible mappings
are rejected. When a workflow is attached to an execution form, its steps are
validated against that kind; subsequent stage edits validate against both draft
and active revision forms attached to the workflow.

The dispatcher locks the request and reads `reference_doctype` / `reference_name`
from Form Entry, then reads its immutable revision. Later draft changes do not
change submitted requests. Corrected request values are translated using
`workflow_key` before completed-step responses are overlaid. The requester must
still have an active Employee in the request company. A workflow that completes
during submission is dispatched once more after Form Entry has been saved.
Created and Skipped results are idempotent; rejection and cancellation cannot
execute. Failures preserve approval, roll back native writes to a savepoint,
and record a Persian reason. The existing role- and company-checked retry endpoint
`workflow_request.create_native_document(name)` handles failed form requests.

No schema version change, native field migration or preset update is needed.
Run `bench --site <site> migrate` to add search indexes on Form Entry
`reference_doctype` and `reference_name` for approval lookups.
The registry intentionally has no production example executor.

### Results requiring HR review

An approved form executor may return `needs_review`. Dispatch persists
`native_status = "Needs Review"` and the Persian reason in `native_error`,
without creating a native document. The requester and enabled HR/System Managers
receive an in-app alert. This is terminal: repeated dispatch does not execute
or notify again. `workflow_request.get_request` returns execution state
`needs_review`, label «نیازمند بررسی», and exposes the reason only to privileged
viewers. Approval remains completed; the failed-execution retry is unavailable.
Deployment requires `bench migrate` to add the native status option.

The execution catalog includes `employee_advance`, `attendance_correction`, and
`asset_movement`. Parameter `types` use the form-builder schema type names;
workflow stage aliases are accepted separately by mapping validation.

### Settlement request tracking

`forms.get_entry` identifies the built-in `settlement` form. After entry and
workflow access checks, the owner can see `settlement_units`: units with real
tasks explicitly routed to them in the frozen workflow. The list excludes
cancelled tasks and does not imply asset or financial clearance. No units are
inferred from a sample, live chart or a future workflow stage. A legacy stage
with multiple possible departments is not attributed to an individual unit.

The existing task endpoint adds a settlement view only after existing
task/original-document access checks. The unit view omits supplementary
notes. The final statement identifier is shown only when the linked native
record is submitted and the viewer has native read permission. No workflow,
permission, or execution policy is changed.

### Training request tracking

The built-in `training` entry keeps the original schema and course picker
scope. `training_outcome` reports only an enrolment linked to the request
and verified against the participant in the same company's native event.
A draft participant is not a confirmed enrolment. A submitted Training
Result for that participant can be indicated without exposing grades or
comments. Task readers follow existing original-access and native read
rules. This adds no budget state, payment, or course-creation action.

### Equipment request tracking

The `equipment` view keeps the existing Item picker for receipt and the
employee-scoped Asset picker for return. `equipment_movement` projects only
the correctly linked native Asset Movement for the request and its employee.
A draft has no moved quantity. A submitted single asset is attributed only
to a uniquely identifiable request row; grouped assets and duplicate item
rows are not allocated. Workflow approval is not turned into a quantity.

### Mission and overtime tracking

The `mission` and `overtime` forms expose `period_result` after existing entry
or original-task access checks. Mission distinguishes a draft Attendance
Request from a submitted one belonging to the request employee. Overtime
uses the existing HR review outcome; no payment is implied. A visible
overnight time in a task snapshot keeps its next-day flag.

## Explicit access for newly created generic forms

Manual creation, Excel import and copies use the same permission lifecycle.
The stable form identity owns `.read` and `.submit` action keys in the existing
access-profile catalogue; publication/revision changes never create native roles.
Published `get_form` schema responses add `explicit_access` and `can_submit`.
The client disables submission when an explicit-access form lacks `can_submit`.
The server independently checks reads, ordinary link options, schedule access,
attachment upload, preflight, submission and idempotent submission retries.
Task-context link options retain their independently checked workflow task ACL.
Own historical entries retain the existing record and confidentiality controls.

`explicit_access=0` on existing forms preserves the original schema ACL. New
forms with `explicit_access=1` require an explicit account action grant; a designer
may inspect/edit a design but that role alone does not grant ordinary submission.
An explicit site administrator may use a ready form without a fake Employee, while
business flows that require a real applicant still enforce that requirement.
Disabled/unpublished forms cannot receive new operational grants. Stored rights
are preserved for audit and become ineffective while the form is unavailable.

### Private upload origin (2026-12-29)

`upload_file(form, filename, content)` keeps its arguments and `{name, label}` response.
It now validates actual content and saves the authorized company, form, active revision
and owner in the existing File's hidden origin metadata. A per-form lock serializes the
30-file / 25-MiB temporary budget, with exact-byte retries returned before the limit check.
A submitted file is retained and marked as referenced, so completed submissions do not
consume the temporary budget. Cancelled or abandoned uploads are not automatically purged.

Submission checks upload origin against the current company, form, revision and owner.
Legacy unscoped files remain downloadable through a proven existing entry, but cannot be
reused for a new submission; the Persian validation message asks for a fresh upload.
The existing `entry_name` parameter remains required for unbound RecordOnly downloads,
including thumbnails. No new request-to-document or form-to-workflow integration is added.

### Temporary private attachments

- `forms.list_temporary_attachments(form)` (read): current owner, company,
  active revision and submit permission; returns a list of name/label/size.
- `forms.remove_temporary_attachment(company, name)` (POST, online only):
  tombstones an owned unused upload with no live or historical dependency.
- `forms.restore_temporary_attachment(company, name)` (POST, online only):
  rechecks the same origin, permissions, content and temporary capacity.
  Returns name/label; repeated operations do not duplicate the file.
