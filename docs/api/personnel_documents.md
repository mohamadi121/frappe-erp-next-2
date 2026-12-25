# Personnel documents

The endpoints stay `asoud_erp.api.v1.personnel.{add_record, update_record, get_record}` and
`personnel_file.get_personnel_file` (`documents`). Logic: `services/personnel_documents.py`.

## Record payload (`kind: document`)

Additional keys: `document_type` (free text, 140), `issue_date` (`YYYY-MM-DD`; also used as `date` when `date` is
absent) and category `Training`. Stored keys of the other categories are unchanged. `expiry_date` may not precede
the issue date. On `update_record`, `file` may be omitted; a new File is stored only when the bytes differ.
Omitting `document_type` or `issue_date` keeps the stored value; `document_category`, `document_number`,
`expiry_date` and `notes` behave as before (omitted means cleared).

## Versions

Replaced Files are kept and listed in the record's `versions_json`, not as separate documents. Patch
`v0_21.backfill_document_versions` rebuilds the chain of earlier replacements from the record's `Version` rows.

## Financial documents

The private File download predicate returns `False` when a native linked-record permission check
raises `PermissionError`. Other errors still propagate. This preserves the office boundary and
the boolean download contract; it does not grant access through a shared File alias.

Category `Financial` requires the personnel file's financial grant (the person themself does not have it): they
are left out of `documents` and `detail.records`, and `get_record` (also `native:File:` of any version) refuses
them. A managed account without the grant cannot create one. The same rule applies to the File itself: native
reads, the private download route and `File` lists refuse every version and alias, and `activity` omits the record.

## `documents` rows

`id`, `title`, `category`, `document_type`, `document_number`, `issue_date`, `expiry_date`,
`status` (`valid` | `expiring` | `expired` | `no_expiry`), `expiry_state` (`valid` | `near_expiry` | `expired` |
`none`; near = 30 days), `filename`, `notes`, `uploaded_by`, `uploaded_on`, `created`,
`access_level` (`normal` | `financial`), `versions` (`{id, filename, uploaded_by, uploaded_on, replaced_on,
replaced_by}`, newest first), `source`, `source_label`, `read_only`, `download` (`{method, args}` or `null`).

`get_record` adds `document_type`, `issue_date`, `expiry_state`, `access_level`, `uploaded_by`, `uploaded_on`,
`created`, `versions`.

## References (`read_only: true`, `id: ref:<source>:<name>`)

Nothing is copied. Download through `download`, whose endpoint checks its own permission. Do not send a `ref:` id
to `get_record`.

| `source` | Listed when | `download` |
| --- | --- | --- |
| `contract` | submitted, and the caller may read the person's contracts | `personnel_file.get_contract_file` (null without attachment) |
| `hiring_order`, `employment_certificate`, `introduction_letter` | final, HR System Manager / HR Manager / HR User | the module's print or get endpoint |
| `salary_change_order` | final, view roles and the financial grant | `salary_change_orders.print_salary_change_order` |
| `certificate` | issued by a workflow, `certificate_permission` | `workflow_request.get_certificate` |
| `promotion`, `transfer` | submitted, native read | null |
| `salary_assignment` | submitted, native read and the financial grant | null |
| `salary_slip` | submitted, financial grant and payroll read; newest 36 | `frappe.utils.print_format.download_pdf`, or `hr_self_service.get_my_salary_slip` for one's own |

`source` of the file's own rows: `personnel` (a record) or `attachment` (another private File on the Employee,
read-only, `id: native:File:<name>`).
