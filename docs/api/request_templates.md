# Request templates — `asoud_erp.api.v1.workflow_request`

Purchase (`purchase`), supply (`supply`) and leave (`leave`) requests run on the generic
request engine. A template is described in code (`services/request_templates/`), seeded
into one `ASOUD Workflow Definition` per company, and approved through the usual
workflow stages (form, direct-manager approval, end). Custom request types use the same
endpoints with `template_key = ""`.

Envelope: `{"ok": true, "data": ..., "meta": {"api_version": "v1", ...}}`. Business errors
are `frappe.throw` with a code in `_server_messages[].title` (see the table at the end).

## Endpoints

| Method | HTTP | Offline name rule | Purpose |
| --- | --- | --- | --- |
| `request_options(company)` | GET | read | submittable types with fields, resolved defaults, `settings`, `attachments` limits |
| `request_field_options(company, field_type, txt?, item_code?, scope?, limit_start?, limit_page_length≤50)` | GET | read | choices for a field |
| `create_request(company, template_key? \| workflow_definition?, request_id, subject?, values, priority?, required_by?, project?, department?, attachments?)` | POST | `create_` (repository outbox) | create and submit |
| `update_request(name, subject?, values, attachments?, remove_attachments?)` | POST | `update_` | edit while nobody else has acted, or once after a return for correction (see below) |
| `cancel_request(name, reason?)` | POST | `cancel_` | withdraw while in progress |
| `list_my_requests(company?, template_key?, status_group?, search?, priority?, date_from?, date_to?, limit_start?, limit_page_length≤100)` | GET | read | the caller's own requests |
| `get_request(name)` | GET | read | detail (owner, System/HR Manager or a task assignee); `viewer = {is_requester, open_task: {name, stage_title, stage_type, approve_action, allow_reject, allow_return, comment_required, reject_comment_required, has_form} or null}` is computed from the caller's own Open task only |
| `list_request_comments(name, limit_start?, limit_page_length≤100)` | GET | read | free comments, oldest first; a MASKED viewer gets only their own comments (their own page and total) |
| `add_request_comment(name, content)` | POST | `add_` | add a comment (1–2000 characters, HTML stripped); FULL viewers only — a MASKED previous participant is refused with `COMMENT_ADD_DENIED` |
| `get_attachment_inventory(company, module="request", search="", offset=0, cursor?, include_summary=1, file_type?, owner?, date_from?, date_to?, status?)` | GET | read | Settings metadata for authorized request, communication or owner-bound form files (`module=form`). Returns items, total, logical_bytes and nullable next_offset. Each row has filename, size, created, author, parent, duplicate and pending. No URL, hash or content. |
| `get_attachment(name, thumbnail?, entry_name?)` | GET | read | one file; `thumbnail=1` scales a JPEG or PNG to at most 256 px. An invalid thumbnail returns a validation error. Omit the flag for full downloads |

For `list_my_requests(workspace=1)`, pass the previous `meta.next_cursor` as `cursor` with
the same filters and sort to continue after the last `(creation, name)` pair. A null cursor
means the end of the list. Older clients may still use `limit_start`. `meta.total` is the
full filtered result count; `meta.counts` is independent of list filters.

`get_attachment` also accepts private local files on Form Entries and tasks in their
workflow or a request workflow, subject to the existing file and source permissions.
In `request_attachments`, `filename` is metadata and a non-empty `download_name`
identifies an attachment offered for download; authorization is checked again on download.
If metadata includes `download_entry`, pass it as `entry_name`. A file without a direct parent
requires ownership of the file and proof of its use in that saved request submission.
| `get_certificate(name)` | GET | requester, HR Manager, System Manager | issued employment certificate PDF as base64; others get «شما اجازهٔ دریافت این گواهی را ندارید.»; `get_request.certificate` is `{number, filename, issued_on}` or null (see [form execution](form-execution.md)) |
| `create_native_document(name)` | POST | `create_` | retry a failed native document (System, HR or Purchase Manager) |
| `void_native_document(name, reason)` | POST | `void_` | HR Manager only: void the executed native document (see «Void and reissue» in `form-execution.md`) |
| `reissue_native_document(name)` | POST | `reissue_` | HR Manager only: run the executor again after a void |

`create_native_document` is the retry for a request whose instance is `Completed` but whose
`native_status` is `Failed` (the approval is kept, only the native document failed); any other
state is refused with `NATIVE_NOT_RETRYABLE`. It re-runs the same guarded dispatch, so a second
failure is recorded again rather than lost. The app currently has no button for it (E-07); the
endpoint is available for a manager to call directly.

`create_request` takes `workflow_definition` or `template_key`; the key wins and resolves
the company's active definition (`TEMPLATE_NOT_AVAILABLE` otherwise). `request_id` is the
idempotency key (8–100 characters): a repeat with the same payload returns the same
request, a different payload fails with `REQUEST_ID_CONFLICT`. For a system template the
priority, required-by date, project, department and (for generated subjects) the subject
come from the template; client values for them are ignored. The positional argument order
is `company, workflow_definition, subject, request_id, ...` (unchanged); clients call by
name.

### Execution lane (`get_request.execution`)

`execution = {state, label, error, executed_on, executed_by_name, reference}` is computed by the
pure `services/request_execution.py` from the workflow instance status and the stored
`native_status`/`native_error`; no field is stored for it. It is separate from `status_key`:
an approval is never reported as done.

| state | when | label |
|---|---|---|
| `not_applicable` | no instance, rejected, cancelled, or a template without execution and no native result | empty |
| `not_started` | template with execution; instance Completed and no native result | «تأیید شده، اجرا انجام نشده» |
| `not_started` | same, instance still Running | «اجرا پس از تأیید نهایی انجام می‌شود» |
| `pending` | Completed, `native_status = Pending` | «در انتظار اجرا» |
| `succeeded` | Completed, `native_status = Created` | «اجرا انجام شد» |
| `failed` | Completed, `native_status = Failed` (the approval stays) | «اجرا ناموفق بود؛ درخواست تأیید شده است» |
| `needs_review` | instance `Failed`, or Completed with `native_status = Needs Review` | «نیازمند بررسی» |
| `not_connected` | Completed, `native_status = Skipped` | «اجرای خودکار برای این نوع درخواست متصل نیست» |
| `voided` | Completed, `native_status = Voided` | «سند ابطال شد» |

Additive keys: `can_void` (HR Manager and `native_status = Created`), `can_reissue` (HR Manager,
`native_status = Voided` and a form request), `end_outcome` (`Completed|Rejected|Cancelled|Stopped`
when the instance ended through an End stage, else `null`, allowing clients to distinguish deliberate
`Stopped` end outcomes from technical failures), and, only in the `voided` state and only for System/HR
Managers, `void = {reason, by_name, on, reference}` (the voided document).

`error` is returned only to System/HR Managers (same rule as `native.error`) and only when the state
is `failed` or `needs_review`. `reference`, `executed_on` and `executed_by_name` are filled only for `succeeded`
(the native document, its creation time, its creator). Only `succeeded` says «انجام شد».

Activity rows of `get_workflow_instance` carry `before`, `after` and `labels` (objects, `{}` when
absent), read from the new optional `ASOUD Workflow Activity.change_json`
(`{"before": {...}, "after": {...}, "labels": {key: field label}}`); `labels` lets a client without
the form (task page, print) show the field label.
The migration only adds that column; existing rows return `{}`.

`get_workflow_task`'s `history` rows are additive-equal to the instance activity rows: they carry
the same `actor_name` (the actor's full name, falling back to the raw actor value when the User row
is missing) and the same parsed `before`/`after`/`labels` (the raw `change_json` column is never
returned). A MASKED previous assignee sees only their own rows in both endpoints (PA-055 close-out):
another actor's comment or change lines are not part of their authorized history.

### Confidentiality level on comments (PA-055, F-6)

The request's approved level (FULL / MASKED / NONE, `services/request_access_policy.py`)
applies to the free-comment thread the same way it applies to the activity history:

- **FULL** (owner, privileged manager with company access, current assignee) reads every
  comment and may add one.
- **MASKED** (a previous assignee who acted) reads only their own comments — the page and
  `meta.total` count their own rows — and may not add a new comment: earlier participation
  does not keep the thread open for them. A Claim alone is not participation (NONE).
- **NONE** is denied the read and the write with the existing permission error
  («مشاهدهٔ این درخواست برای شما مجاز نیست.»); a MASKED add is refused with
  «افزودن نظر به این درخواست برای شما مجاز نیست.» (`COMMENT_ADD_DENIED`) and one
  `ASOUD Security Audit` row (`request.comment_add_denied`).

`get_request.comment_count` counts the comments the viewer may see (their own only when
MASKED), and `get_request.rejection_reason` / `return_reason` (the actor's comment on the
task) are empty for a MASKED viewer. `list_my_requests` is unchanged: it lists only the
caller's own requests, whose level is always FULL.

### Companies and scoping

Every endpoint that takes `company` calls `request_access.require_company`; name-based
endpoints check `request_permission` on the request. `list_my_requests` returns only the
caller's own requests. `native.error` of a request is shown to System and HR Managers
only. No endpoint returns another company's data.

## Form fields

Besides the scalar types: `Time` (`HH:MM`, 24 hour), `System Select` (needs `source`),
`Auto` (server computed, never sent by a client, never stored except the leave
`duration`). Field attributes: `visible_when` (`{"field", "equals"}` or `{"field", "in"}`;
a hidden field is stored as `null` and not required), `option_labels` and `widget` for
`Choice`, `default_source` (`session_user`, `employee_department`, `employee_branch`,
`today`), `editable`, `min_date` (`"today"`), `max_length`, `required_by_setting`
(`request_cost_center_required`) and, for `Item Table`, `row_options`
(`item_scope`, `note`, `attachment`, `min_rows`, `max_rows`).

`request_options` replaces `default_source` with `default_value`/`default_label` for the
caller and resolves `required_by_setting` from the Company. The requester field
(`editable: false`, `default_source: session_user`) is filled with the session user; any
other value fails with `REQUESTER_MISMATCH`.

System Select sources (`request_field_options.field_type`): `cost_center` (Cost Center),
`project` (Project), `warehouse` (Warehouse), `branch` (Branch), `supplier` (Supplier),
`leave_type` (Leave Type, categorised only), `delivery_location` (`<kind>:<name>` with
kind `warehouse`, `branch` or `department`). Values are validated against the record,
the company (where scoped) and the disabled flag.

Item rows: input `item_code`, `qty`, `uom`, `description` (≤ 1000), `note` (≤ 500) and
`attachment`; derived `item_name`, `stock_uom`, `conversion_factor`, `stock_qty`,
`is_stock_item`. `item_scope: "purchase"` limits rows to purchase items. The detail adds
`attachment_ref` to a row with a file; it is not stored and is ignored if sent back.

## Attachments

Files travel inline: `attachments: [{"filename", "content_base64", "ref"?}]`. A form value
refers to an upload as `attachment:<ref>` (or `attachment:<filename>` without `ref`).
With `ref`, duplicate file names are fine. Limits: 10 files, 10 MB each, 25 MB in total,
extensions `pdf png jpg jpeg xls xlsx doc docx` (a template may narrow them with its
`attachments.extensions`). Stored entries are
`{name, filename, file_url, size, content_type, is_image, scope}` with `scope` `general`,
`field:<key>` or `row:<field_key>:<index>`. `update_request` adds files, removes files by
File name (values pointing at them are cleared; a required attachment field cannot lose
its file) and keeps an attachment key that is missing from `values`. Re-sending the same
new file after a replay reuses the stored one.

### Return for correction and resubmit

When a reviewer returns a request, `get_request` reports `status_key = "returned"` and
`return_reason` (the reviewer's reason; empty in every other state). For the owner,
`can_edit` is true only in that state (or while nobody else has acted). `update_request`
on a returned request:

* is refused (`REQUEST_NOT_EDITABLE`) when the caller has no open form task, so a second
  resubmit, a request already approved, rejected or cancelled, and any non-owner (403) fail;
* writes a `Resubmitted` activity whose `before`/`after` (activity `change_json`, see the
  execution section) hold only the changed field keys and their old and new values
  (sensitive fields show `محرمانه`, tables show the row count, text is cut at 200 characters);
* completes the owner's form task, so the flow restarts at the first stage after the form
  stage. Earlier tasks and activities (including the return) stay in the history.

## Status model

`status_key` is stored on the request and mirrored by the `ASOUD Workflow Instance`
`on_update` hook (`request_templates.lifecycle`) from the pure
`services/request_status.py`:

| `status_key` | Label | Tab | When |
| --- | --- | --- | --- |
| `submitted` | ارسال شده | `pending` | Running, no non-form task acted yet |
| `in_review` | در حال بررسی | `pending` | Running, a non-form task was completed or rejected |
| `returned` | برگشت برای اصلاح | `pending` | Running and back at the form stage after it was submitted |
| `failed` | نیازمند بررسی | `pending` | instance `Failed` |
| `approved` | تأیید شده | `approved` | instance `Completed` |
| `rejected` | رد شده | `rejected` | instance `Rejected` |
| `cancelled` | لغو شده | — | instance `Cancelled` |
| `draft` | پیش‌نویس | — | legacy `Draft` without an instance |

`status_label` is the custom `display_status` while the instance runs. `list_my_requests`
filters `status_group` on the stored key; `meta.counts` (`all`, `pending`, `approved`,
`rejected`) ignores `status_group` but respects the other filters. `date_from` and
`date_to` bound the request date (creation). `search` is a `LIKE` on `search_text`
(number, subject, requester, department, project, item codes and names).
Each list row also carries `summary` (template specific, with `rejection_reason`),
`item_count`, `attachment_count` and `native_status`; `values` and `attachments` come from
`get_request`.

`get_request` also returns `stages`: one row per real human stage (User Task, Approval) in sequence order with
`name, title, status (pending|active|done|rejected|returned), assignee_names, assigned_on, completed_on, result, comment`.
A stage with no task yet is `pending`. `workflow_runtime.get_workflow_instance` activity rows carry `actor_name` (full name).

## Numbering

`PREFIX-<Jalali year>-<4 digits>` from `tabSeries` (keys `PR-1405-`, `SP-1405-`, `LV-1405-`),
global across companies, new series each Nowruz. Custom types keep `REQ-#####` on the same
`REQ-` series as before. Existing numbers are never renamed.

## Seeding

`seed.ensure_system_templates(company?)` runs after every migrate and when a Company is
inserted. For each spec and company it creates the definition `SYS-<KEY>-<ABBR>` with the
stages Start → Form (requester) → Approval (direct manager) → End, linked to the shared
inactive workflow `ASOUD-SYSTEM-REQUEST-NATIVE`. A second run changes nothing. When a
spec's `version` is higher, only the form fields and `template_version` are rewritten.
`save_stage_settings` refuses the form stage of a system template.

If a `SYS-<KEY>-<ABBR>` definition is missing, seeding adopts its existing stages
and transitions instead of inserting another Start. Existing row identities,
configuration, titles and edited routes (including extra user tasks) are preserved.
Only missing default stages and missing routes without an existing outgoing route
are created. A repeated run at the same template version changes nothing.
Conflicting ownership or multiple existing Start stages fail with a Persian error;
the repair is rolled back rather than guessing which records belong together.
Deployment: run `bench --site <site> migrate`; no new fields or DocTypes.

## Post-approval native documents

When a template request's instance becomes `Completed`, the hook calls
`request_native_documents.dispatch(request)`, which creates the native document
(Material Request, Leave Application or Leave Ledger Entry) and stores
`native_doctype`, `native_name`, `native_status` and `native_error`. A failure leaves the
request `approved` with `native_status = "Failed"`; `create_native_document` retries it.
Anything `dispatch` does not handle itself is caught by the hook, rolled back to a
savepoint and recorded as `Failed`.

## Error codes

`TEMPLATE_NOT_AVAILABLE`, `REQUEST_ID_CONFLICT`, `REQUEST_NOT_EDITABLE`,
`REQUESTER_MISMATCH`, `EMPLOYEE_NOT_FOUND`, `COST_CENTER_REQUIRED`, `DATE_IN_PAST`,
`INVALID_DATE_RANGE`, `INVALID_TIME_RANGE`, `LEAVE_ALL_HOLIDAYS`, `HOURLY_ON_HOLIDAY`,
`HOURLY_EXCEEDS_DAY`, `LEAVE_OVERLAP`, `INSUFFICIENT_LEAVE_BALANCE`,
`DELIVERY_NOT_WAREHOUSE`, `ITEM_NOT_STOCKABLE`, `ATTACHMENT_INVALID`, `EMPTY_COMMENT`,
`NATIVE_NOT_RETRYABLE`, `DEFAULT_WAREHOUSE_REQUIRED`. The engine raises the first seven that
concern forms, plus the attachment, comment and retry codes; the template specs raise the rest.
`DEFAULT_WAREHOUSE_REQUIRED` is raised while creating the Material Request of an approved
purchase request: it lands in `native_error` (as `CODE: message`) with `native_status = "Failed"`. Messages are
Persian.

## For template authors

`services/request_templates/base.py` defines `TemplateSpec`, `NativeResult`,
`ValidationContext`, `register`, `get`, `all_specs`, `throw_error(code)` and
`validate_form_stage_response`. A spec module either calls `register(SPEC)` or exposes a
module-level `SPEC`. `workflow_request.effective_values(name)` returns the request values
overlaid with the completed form task responses. The engine passes `request_row` to
`summarize` with `rejection_reason` and `_labels` (`department`, `project`, `branch` name
→ label maps built in one query each).

Approved form results with native status `Needs Review` appear as execution state
`needs_review` («نیازمند بررسی»). The Persian reason is visible only to privileged
viewers. The requester and enabled HR/System Managers receive an in-app alert;
repeated dispatch does not repeat execution or alerts. Requires `bench migrate`.

## Attachment retention and upload validation (2026-12-29)

`workflow_request.update_request` accepts optional `restore_attachments: str | list = "[]"`
containing native File names. This uses the existing request-edit permission contract:
the requester, an authorized company, and an editable running request. A file cannot be
removed and restored in the same call. Restoration checks the original request/company,
physical content, structural type validation and the current count/byte limits. Retries
of an already restored active file are idempotent.

`remove_attachments` now removes the relationship from the active request payload and
soft-deletes the native File. It does not erase the blob. Original parent, field/scope,
company and monotonically increasing sensitivity are retained in a hidden native File
custom field. Clearing a value or restoring a file does not clear confidentiality.
`get_request.data.deleted_attachments` contains only restorable entries for the authorized
editor, each with `allowed_actions: ["restore"]`. Other readers receive an empty list.
No purge operation is introduced. Existing personnel versioning is unchanged.

`get_attachment(name, thumbnail=0, entry_name=None)` retains its response shape. A deleted
file or an inaccessible alias is denied. MASKED viewers retain the existing API access
to ordinary attachments, while confidential attachments stay denied even if the original
field reference was removed. Native REST/Desk access remains subject to its stricter raw
record permission. Physical reads are limited before allocation and remain within the
site's private/files directory. Malformed images produce a validation error, not their
original bytes as a purported thumbnail.

Exact retries of existing request uploads are recognized using byte equality before
capacity checks under the request lock. New private uploads use independent native
Frappe locators; global content-hash reuse cannot silently join two security scopes.

Uploads validate images with a 25-million-pixel ceiling, PDF structure and active script /
launch / embedded-file actions, OOXML XML/container structure, and legacy DOC/XLS compound
streams. ZIP expansion is bounded to 50 MiB and 2048 members. This is format validation,
not an antivirus service. Existing extension allowlists and module byte limits remain.

Deployment: install the declared `olefile` dependency and run `bench --site <site> migrate`
before using these changes. The idempotent patch creates `File.asoud_attachment_policy`
and `File.asoud_attachment_deleted`. No legacy files are bulk converted or deleted.
No tests, build, analyzer or CI were executed for this change at the user's request.

### Private file operations

The inventory is read-only and requires the explicit `attachments.inventory.read` action
in the selected company. The designated site administrator uses the existing central
admin policy; ordinary accounts require an explicit assignment. No role-name fallback is used.
It applies File list restrictions and then native document/download and alias permissions
before counts, bytes and pagination. No rows are merged and hashes are not proof of duplicates.
Logical bytes can be null when a size is unavailable. They include repeated files.

The non-whitelisted administrator helper `asoud_erp.services.request_attachments.storage_dry_run(min_free_bytes=None)`
reports site-wide private File metadata and the free space on the local private
files volume. Supply an approved byte threshold to evaluate the warning. This
does not measure remote quotas, inode allocation or the physical size of blobs.
An unbound file may still be referenced in form values, drafts, historical
versions or personnel records. No orphan classification or purge is performed.

Inventory accepts optional `file_type`, `owner` (display-name search), `date_from`,
`date_to` (ISO dates, inclusive) and `status` (`all`, `pending`, `attached`, `deleted`,
`review`). Flutter uses the existing Jalali picker and sends ISO Gregorian dates.
Modules: `request`, `form`, `communication`, `directive`, `personnel` (Employee),
`contract` (native Employee Contract), `task`, `temporary` (own proven form uploads).
Filters apply before counts and pagination. Each row retains `parent` for compatibility and
adds `parent_title`; `author` is the display name. `physical_bytes` measures readable local
private blobs once per resolved inode; it is null if any authorized blob cannot be measured.
`known_physical_bytes` is the measurable subtotal and `physical_complete` distinguishes it
from a complete measurement. Logical size may also be null; `quota_bytes` remains null.
These are filtered, authorized bytes, not total disk allocation or server-wide usage.
The central account-permission UI
exposes the action through the existing specialized-actions list; current_user
returns the action only when the current office authorizes it.

Form inventory includes bound Form Entry files and submitted unbound files whose
server-maintained origin names that entry, always restricted to the entry owner.
Rows expose `name`, display-name aliases `author_label` / `parent_label`, content type,
image flag and `allowed_actions`. Request/form download actions reuse get_attachment
and its entry_name guard; request navigation opens the existing detail. No storage
URL, content hash or bytes are included in inventory responses. Native personnel/contract
downloads also require parent read permission and office access. `formal_letter` chooses
the existing secretariat detail instead of ordinary correspondence. `state` is `attached`,
`pending`, `deleted` or `review`. Authorized request trash rows expose `restore_in_record`
and `open_request`; restoration uses the existing request update and its revision checks.
Other modules do not advertise unsupported delete/restore actions.

Removed aliases retain their parent/confidentiality restrictions but their deletion flag
does not tombstone an otherwise authorized live alias. The selected deleted File still
cannot be downloaded. Restore rechecks original field, URL, company, parent, content and
capacity under the existing request lock and a File lock.

The existing daily scheduler calls `attachment_retention.expire_temporary`. It is disabled
unless site config `asoud_attachment_temporary_days` is explicitly set to an integer 7–365.
Only proven, private, unbound form uploads older than that period are quarantined. Form then
File locks follow upload/submit order. Referenced or aliased files are retained unchanged;
old files without proven provenance are skipped. Quarantine sets the existing deletion flag,
keeps bytes, removes the upload from the active temporary budget and records `attachment.expire`.
The uploader can see it under `temporary` / `review`; it cannot be submitted or downloaded.
There is no physical purge or automatic recovery into another form. Original local files may
be selected again. No new migration: the branch's existing File custom-field patch is required.

Attachment recovery through `update_request(name, restore_attachments=[...])`
does not change subject, values, workflow stage or task history. A deliberate
form edit/resubmission with restored files must send `apply_edits=1`; mixed
attachment additions/removals are not accepted in recovery-only mode.
Removal and restoration are online-only. Inventory reports `available_modules`,
`allowed_actions`, `next_cursor`, and `summary_complete`; changing any filter
requires a new cursor. `workflow_request.get_attachment_usage(company)` (GET)
returns authorized-only module totals, nullable logical/physical sizes and
quota (not enforced) using the existing inventory permission. Salary
assignments are not salary orders; a salary-order destination is returned
only for the uniquely proven applied assignment with current order access.
