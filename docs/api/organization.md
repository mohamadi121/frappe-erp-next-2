# Organization units and import

## reset_chart (explicit test/setup reset)

POST `asoud_erp.api.v1.organization.reset_chart(company, revision)` requires
`System Manager` role (HR Manager is rejected with `PermissionError`), Company read
scope and native chart write permission. Revision is a nonnegative integer, checked under
the Company and chart locks. It clears all chart positions, even occupied rows,
children and assignment history; ordinary position-deletion blockers do not apply
to this explicit whole-chart operation. Before/after structure is retained by
native Version tracking and an `ASOUD Security Audit` row (`organization.chart.reset`)
recording positions, occupants and assignment-history entries removed (rolling back with
the reset if audit recording fails). No Employee, Department, office, role or financial
document is deleted or rewritten. This is chart reset, not a tenant/database wipe.
Response `{rows: [], revision: <next>, reset: true}`; no chart is idempotently empty
at revision 0. A stale revision fails with «ساختار تغییر کرده است؛ دوباره بارگذاری کنید.».
No offline queue/replay: the client reports completion only after server success,
refreshes its owner-scoped cache and supersedes older queued chart drafts.
No migration; deploy backend/client together. First-entry UI is based on actual
chart rows, not pre-existing native Department defaults.

Known standard titles have additive Persian display labels; raw fields and native
identifiers are unchanged. See [localization contract](organization-localization.md).

`asoud_erp.api.v1.organization` manages native ERPNext `Department` units and the
organization chart preview/import. Units are the native `Department` DocType: this
module adds company scoping and Persian messages, and never creates a parallel unit
store. Positions stay in the company's `ASOUD Organization Chart` JSON, which
references units by native `department_id`.

Every method below checks the company first (`Company` read permission plus the
roles listed). Frappe errors follow the [API conventions](README.md#errors):
`PermissionError` is 403, `ValidationError` and its subclasses (including
`TimestampMismatchError`) are 417, and a missing record is 404.

## Roles

| Role group | Methods |
| --- | --- |
| Read: `System Manager`, `HR Manager`, `HR User` | `list_units`, `employee_photo` |
| Write: `System Manager`, `HR Manager` | `save_unit`, `delete_unit`, `preview_delete_unit`, `preview_delete_position`, `preview_import`, `apply_import` |
| Reset: `System Manager` only | `reset_chart` |

Each write also needs the matching native `Department` or `Employee` permission
for the user. Users without the roles get `PermissionError` with message
`Not permitted`.

## list_units

`GET` or `POST` `asoud_erp.api.v1.organization.list_units(company)`

Returns the company's units ordered by tree position, and whether the caller may
manage them.

```json
{"ok": true, "data": {"units": [
  {"name": "...", "department_name": "...", "parent_department": null,
   "is_group": 1, "disabled": 0, "modified": "2026-10-20 10:00:00"}
], "can_manage": true}}
```

`can_manage` is true only for `System Manager` or `HR Manager` with
`Department` write permission.

## save_unit

`POST` `save_unit(company, payload)`

`payload` is an object or a JSON string:

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | no | Existing unit. Omit to create. |
| `modified` | yes when `name` is set | Last `modified` value from `list_units`. |
| `title` | yes | Display title (`department_name`), trimmed. |
| `parent` | no | Parent unit `name` of the same company. |
| `is_group` | no | `1` lets the unit have sub-units. |
| `description` | no | Optional plain text up to 2000 characters, stored on the native Department's `asoud_description` Custom Field. Omission preserves the existing value; empty string clears it. Non-string values are rejected. |

`list_units` adds `description` (string, empty if not set). Run `bench migrate`
before using description writes: install/migrate hooks and the idempotent
`v0_18.add_department_description` patch create the native Custom Field without
rewriting any titles, IDs, hierarchy or existing records. Until migration, older
reads remain compatible; a description write fails clearly in Persian rather
than silently discarding text. Access and revision checks are unchanged.

Returns `{"name": "...", "modified": "..."}`.

Errors:

- `اطلاعات واحد معتبر نیست.`: payload is not an object.
- `TimestampMismatchError` (417): `modified` is stale; reload the units.
- `عنوان واحد الزامی است.`: empty title.
- Parent checks: circular hierarchy, parent missing, disabled, or in another company.
- `ابتدا گزینه پذیرش زیرواحد را در واحد بالادستی فعال کنید.`: parent is not a group.
- `واحد دارای زیرواحد باید پذیرش زیرواحد داشته باشد.`: unit has children but is not a group.
- Title change while legacy chart rows match this unit by title only
  (`واحد با جایگاه‌های قدیمی بدون شناسه مرتبط است…`). Connect those positions to the
  unit in the organization chart first, then rename.

A title change of a unit that positions reference by `department_id` is allowed;
those positions show the new title on the next read.

## delete_unit

`POST` `delete_unit(company, name, modified)`

Deletes a native `Department`. Requires `Department` delete permission and a
matching `modified` value.

Returns `{"deleted": "<name>"}`. Errors:

- `TimestampMismatchError` (417): unit changed since it was loaded.
- `واحد دارای جایگاه سازمانی است؛ حذف مجاز نیست.`: a position (by `department_id`
  or by legacy title) references the unit, including historical records.
- `واحد دارای زیرواحد است؛ حذف مجاز نیست.`: sub-units exist.

A Frappe-level refusal (for example a native link) is returned unchanged.

## preview_delete_position

`GET` or `POST` `preview_delete_position(company, code, revision)` is read-only.
Requires `System Manager` or `HR Manager`, Company read permission, and write
permission on the existing `ASOUD Organization Chart`. It checks the current
server revision and exact position code. Missing positions fail with
`جایگاه موردنظر در ساختار فعلی وجود ندارد.`; stale revisions fail with
`ساختار تغییر کرده است؛ دوباره بارگذاری کنید.` (TimestampMismatchError).

Returns `{"can_delete": false, "blockers": ["..."], "counts":
{"occupants": 1, "subordinates": 0, "history": 1}, "revision": 7}`.
Counts cover active occupants (including legacy employee), direct reporting
positions and server-owned assignment history. These are the position references
supported by the existing chart model; native workflow documents do not link to
individual JSON position codes. This endpoint does not delete or cascade.
Deletion still uses `save_chart`, under the company lock and revision check;
the controller rechecks the same blockers against the previous server chart.
Move/reparent children in a separate saved operation before deleting their parent.

## preview_delete_unit

`GET` or `POST` `preview_delete_unit(company, name, modified)` requires the write
role group and native Department delete permission. Returns
`{"can_delete": false, "blockers": ["..."], "modified": "..."}`.
Checks child units, position references and native static/dynamic document links.
Stale modified values fail; `delete_unit` repeats checks under the company lock.

## employee_photo

`GET` `employee_photo(company, employee)`

`employee` is `employee:<Employee name>` or the bare name. Returns a JPEG thumbnail
no larger than 160 px, base64-encoded, from the Employee's private `File`:

```json
{"ok": true, "data": {"content": "/9j/4AAQ..."}}
```

`content` is `null` when the Employee has no image, the file is not readable, or
the image cannot be decoded. Errors: the Employee must belong to `company`
(`پرسنل متعلق به این شرکت نیست.`, 403) and the caller needs read permission on the
Employee and its `File`. Remote image URLs are never fetched.

## preview_import

`POST` `preview_import(company, payload)`

Dry run of an XLSX-derived import. Nothing is written. `payload` contains
`units` (rows with `code`, `title`, `parent`, optional `name` to match an existing
native unit) and `rows` (positions with `code`, `title`, `department_id` or a unit
alias from `units`, `capacity`, `occupants`, `duties`). Optional `template` is
accepted only for an empty company chart.

Returns `{"units": [...], "rows": [...], "additions": [...], "revision": <int>}`.
Keep `revision`: `apply_import` requires it. Errors include:

- `ساختار فایل ورود معتبر نیست.`: `units` is not a list.
- `ساختار موجود است؛ قالب جدید روی آن اعمال نمی‌شود.`: a template was sent to a
  non-empty chart.
- `واحد تکراری است…`: a title matches an existing unit without an explicit `name`.
- `واحد جایگاه غیرفعال است.`: a position references a disabled unit.
- `پرسنل … در بیش از یک جایگاه منتصب شده است.`: one Employee in two positions
  (see [organization assignment rules](../organization-v2-audit.md)).

## apply_import

`POST` `apply_import(company, payload, revision)`

Creates the units and then saves the chart in one transaction. `revision` must equal
the value returned by `preview_import`; otherwise nothing is written and the call
fails with `ساختار پس از پیش‌نمایش تغییر کرده است.` (`TimestampMismatchError`, 417).
The company is locked for the whole call. Any failure, including a rejected chart
save, rolls back the new units and the chart write.

Returns the same envelope as a chart save, with `data` set to `{"rows": [...], "revision": <int>, "warnings": [...]}`.
Unit names created by the import must equal the names shown in the preview; otherwise
the import stops with `نام‌گذاری سفارشی واحد با پیش‌نمایش متفاوت است؛ ورود متوقف شد.`
# Reporting managers and stable position links

The existing chart row `code` is the position identity. Optional
`designation_id` is a native Designation ID (list it with
`organization.list_designations(company)`); `title` is the position's
display title and may be the same on several rows. Legacy titles without a
Designation link are not matched automatically.

`POST asoud_erp.api.v1.organization.save_designation(company, title)` adds the
returned native `name` to the authorized company's choices. The company
manager can enter a Persian title or select one of the returned Persian
templates. `list_designations(company)` and the personnel form's
`profile_options.job_title` include the new choice immediately. Foreign
office registrations and historical English titles are excluded from those
choices. The original links and historical values remain available to the
records that already use them.

`save_designation(company, title)` (POST, existing System Manager/HR Manager
organization write access and native Designation create permission) returns
`{name, designation_name}`. It normalizes Persian/Arabic letter variants, reuses
an existing native title, and merges its ID into the locked office setup row
before saving. Repeated calls preserve earlier choices; other offices are not
modified. Invalid or non-text titles return a Persian validation error.
`list_designations(company)` returns `{designations, can_add, templates}`;
its office source is shared with personnel and general-party form options.
`personnel.get_profile_options` and `party.get_form_options` retain full chart
positions in `chart_jobs`, with additive `available_capacity` and
`department_disabled` fields for new-assignment filtering.

On chart save, optional row `reporting_changes` contains
`employee`, `mode` (automatic/manual), `manager` for manual, `reason`,
and ISO `effective_date`. The server validates current office, active
Employee, role/access, assignment, cycle and date. Server-owned
`assignment_history` records policy and before/after events. Automatic mode
uses the one active occupant of the immediately superior position; an empty
or ambiguous parent resolves to no manager. A pre-existing native manager of
unknown provenance is not assumed to be automatic. Future changes are
recorded as plans only and do not apply on the effective date automatically.
Explicit manager changes use the online transport and are not replayed by
the generic offline queue; ordinary chart drafts are unaffected. No roles,
workflow instances or snapshots are rewritten. A verified, untouched open
direct-manager task is transferred on the same row, with the old/new
assignee in the existing activity log. The transfer requires a valid same-
office account and the existing source/result-form permissions. Legacy
instances without verifiable history, manager rules based on form-selected
employees, shared/protected stages and tasks with drafts or prior routing
remain blocked for managerial resolution rather than being reassigned by guess.

An assignment move updates the source and destination occupants in the same revision.
An optional row `assignment_changes` entry records `employee`, `kind`
(`assign`, `end`, `transfer` or `promotion`), ISO `effective_date`
and `reason`. The row is the destination for a move and the source for an end.
An effective date must be within the employee's employment and cannot be in the future
or before an already recorded assignment boundary. The original server-recorded start
and end timestamps remain independent of the effective dates. Missing legacy dates remain
unknown. Explicit assignment events are online only.

Chart updates that mirror Department, Designation or the reporting manager to
Employee require native Employee write permission and use the standard Document save.
The chart preserves the employee's company and branch. Use authorized native HRMS
Employee Transfer for a change of legal employer and native Employee Promotion for
an independently approved HRMS transaction. Chart placement applies only within
the current employer. The existing direct-manager task handling runs in the same
transaction after Employee validation.

### Review legacy designation labels
`list_designations` adds `legacy` [{name,designation_name,can_correct,reason}] for
managers. `save_designation(company,changes,confirmed=1)` accepts up to 50
{name,previous,title} corrections. Titles must be Persian; stale labels fail.
Native Designation IDs, Employee links and chart links remain unchanged. Any
Designation used by another Company's Employees, setup or chart is blocked.
Normal `save_designation(company,title)` and office-specific choices are unchanged.
The bulk change requires existing HR/System management and native write permission
and records the confirmed old/new labels in the security audit.

Organization role checks use existing office-native roles for managed accounts, matching HR home. Existing Company read permission and company access remain required; no assignments or permissions are added.

Shared legacy titles support office-only replacement through existing `save_designation`: changes with `replace: true` and a Persian title first use `preview=1`, then `confirmed=1, expected_preview=<returned token>`. Preview reports Employee/chart counts and detects concurrent changes. Existing Persian titles are reused through the existing add helper. Only current office Employee/chart/setup links move; source Designation and historical links remain. Audit is atomic with the changes. Existing unshared label corrections remain supported.
