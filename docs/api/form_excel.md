# Grouped general form definitions (Excel 0.3)

All methods belong to `asoud_erp.api.v1.form_excel`. Existing form designer
roles, the current server-selected Company and office grants apply. Each request
sends the expected `company`, checked against that selection. Never use a Company
or Site from the workbook to authorize work.

| Method | HTTP | Arguments | `data` |
|---|---|---|---|
| get_catalog | GET/POST | company, start=0 | items: [{name,title,kind,draft_version,published}], has_more |
| get_template | GET/POST | company | filename, content (base64 XLSX) |
| export_workbook | POST | company, selections (list of names), basis=draft or published | filename, content (base64 XLSX) |
| preview_workbook | POST | company, content (base64 XLSX) | forms [{title,schema}], errors [{sheet,row,column,message}], confirmation (nullable) |
| commit_workbook | POST | company, content, confirmation | id, forms [{name,title}], replayed |
| list_history | GET/POST | company, start=0 | items [{id,created_at,count}], has_more |

Export and preview perform no document writes. Signed editable workbooks are bound
to the Site and Company, while the separate confirmation is bound to the exact
file, account, session and Company and expires. General `Request` and
`Document` definitions may share one workbook and transaction; the technical
`Forms.kind` value selects the existing general designer. No publication,
scheduling, form submission, issuance or HR specialty template writes. An identical imported schema cannot be recreated
through another file or batch in the same Company; a completed identical batch
replays for its owner. Reusing the technical receipts requires the existing
`ASOUD API Request` DocType; no operational records are migrated.

The pilot writes only schema v2. An older shape can be exported only when all
its keys and values fit the XLSX columns without conversion; importing v1 is
rejected rather than silently updating the definition. Literal sensitive or
Link defaults are rejected. The origin and preview receipts each expire one
hour after issue. The standalone sample files are unsigned reference artifacts.

Version 0.3 uses the same sheets and columns as 0.2. The Manifest pair
`0.3/general_draft_only` allows `Request` and `Document` in the
`Forms.kind` dropdown. `0.2/request_draft_only` remains readable and
request-only; the current API generates 0.3. Short row identifiers continue to
link the child sheets and never become database names. Specialty, renewal,
addendum, work-report and announcement import/export are not enabled.

Existing `forms.list_forms` with `manage=1` and kind `Request` or `Document` returns the additive
`meta.bulk_excel_available` hint when the selected office, role and configuration
permit the feature. Flutter does not show the bulk entry on older/offline servers.

The site must configure its distinct `asoud_form_excel_origin_key` (at least 32
bytes, externally managed). Never expose it to clients. Invalid workbook details
are reported in Persian; permission failures use Frappe's permission error.
