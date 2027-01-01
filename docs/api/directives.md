# Directives — revision and delivery contract

The existing Internal Communication / Workflow Task adapter remains authoritative.
All methods use `asoud_erp.api.v1.directives` and the existing success envelope.
Company access, active employment (or the designated site administrator), native
office document grants and sender/recipient eligibility remain cumulative.

## Issuing a draft

`issue(company, directive, request_key, version)` is POST-only. `version` is the
integer returned by `save_draft` or `get_directive`. It is mandatory: a missing,
invalid or stale version fails before creating a workflow or tasks with
«پیش‌نویس تغییر کرده است؛ دوباره دریافت کنید.» A repeated request key with the
same version replays the receipt, subject to current access. Deploy the backend
and matching client together; old clients must refresh before issuing.

## Reminders and deadlines

Only executor Report tasks inherit the execution deadline. Review and Close
tasks do not inherit it: no manager review deadline policy has been defined.
Existing manager task dates are not silently rewritten.

Notification creation checks the recipient's actual directive/office permission,
independently of their currently selected office. Reading or opening the notice
still checks the selected office. The reminder/escalation marker is written only
after a native Notification Log row was inserted successfully, in the same
transaction. Existing task locks prevent duplicate notices.

`get_directive.reminder_at` includes the server timezone offset. The client
preserves an unedited value instead of interpreting server wall time as device
wall time. `archived` is true only for Archived, never merely Closed.

## File validation

Uploads retain the existing private File store, extension/size/count policy and
request receipts. Bytes must match the existing workflow attachment content
validator. Malformed base64, wrong input types and mismatched content fail with
a Persian validation message before creating a File.

No local tests, analyzer, lint, build or E2E are run for this change, at the user's
request. Regression cases are authored for the existing GitHub jobs; no passing
CI result is asserted here. The lifecycle additions below require `bench migrate`.

## Record, file and history boundaries

The existing office catalogue entry `ASOUD Internal Communication` supplies
`read` for viewing, `create` plus `read` for a new draft, and `write` plus `read`
for mutations. Actor eligibility and sender/recipient checks are additional;
permission never makes an unrelated user a participant. Mutation requests must
match the selected office (the existing single-office legacy resolution remains).
Completed employment revokes eligibility even if Employee.status was not updated.
Options and action buttons reflect the same native grants. This does not introduce
separate granular action permissions or auto-grant anything to existing accounts.

Raw Comment and Version payloads linked to directives or their workflow records
are denied; Desk docinfo removes those payloads. Participants use the existing
filtered `history` and `reports` endpoints instead. Native document sharing cannot
add participants or override the directive's record policy. Private File sharing
continues to require the existing file/parent authorization.

## Completion contract

Candidate selection: `options(company, include_people=true)` retains the legacy
response by default. New clients pass false and use
`list_directive_people(company, query='', start=0, page_length=50, directive=None)`.
It returns `{items, next_cursor}`; filtering includes enabled accounts, active and
not-ended employment, the issuer's reporting line and exclusion of self/previous
recipients for transfer. Eligibility is applied before filling the requested page.
The cursor is an opaque source offset; clients must use it without calculating it.
`get_directive(..., paged_choices=true)` omits the legacy full transfer-choice list.
Read grants and actor eligibility are checked before candidate reads; transfers
also require the existing directive's transfer action. Submit revalidates choices.

- `report.payload` accepts optional `percentage` (integer 0–100), `obstacles` and
  `next_steps` (strings up to 4000 characters each). They are stored in the existing
  immutable report task response, alongside body/date/version. Missing values on
  legacy reports stay unknown. Progress never closes the executor task or approves
  a report. A correction is a new final report version.
- Detail/report responses include these fields. Executor progress is the latest
  recorded percentage; Approved is 100, a never-started Pending assignment is 0,
  and legacy in-progress work without a percentage is unknown. Overall progress
  is the unweighted mean of active executors only when every value is known;
  otherwise it is null. Only the issuer receives the all-executor aggregate.
- `save_draft.payload.confidential` is an optional strict boolean. Omission retains
  the previous value. It is editable only before issue. Confidential notices are
  generic and never contain the subject. Normal participant/file/report restrictions
  remain mandatory, including for office managers.
- POST `mark_directive_read(company,directive,request_key)` records the current
  recipient's first `read_at` using server time. It requires read access, does not
  start work, and does not change notification read state.
- POST `archive_directive(company,directive,version,request_key)` permits only the
  issuer with write access to archive a Closed directive with no open tasks.
- POST `discard_directive_draft(company,directive,version,request_key)` removes an
  issuer-owned unissued Draft from active lists by setting `directive_discarded=1`
  and status Archived. This is a logical deletion: audit, receipts and private
  attachments remain retained, inaccessible to recipients. No retention period or
  physical file deletion is invented. Existing records default to not discarded.
- Both terminal actions require the displayed revision, retain idempotency, append
  history, and increment the revision. No action may restore or edit a discarded
  draft. Details remain readable by its issuer for audit purposes.

Deployment: `bench migrate` adds the optional read-only Check field
`ASOUD Internal Communication.directive_discarded`; the patch only reloads that
DocType and does not modify existing letter states or numbers.

The three lifecycle POSTs use direct online requests, retain their own request
receipts, and are excluded from the generic offline outbox. `mark_directive_read`
requires read plus recipient eligibility; archive/discard require write plus
issuer eligibility. All return `{id}`. Stale revisions fail with 417 and lack of
scope/actor eligibility with 403. The central capability catalogue names these
gates; it does not replace native office grants or record authorization.

## Remaining scope and verification

The shared mixed-workflow cartable still assembles its eligible lightweight
records before its final merged pagination. Counts remain server-derived, but
full SQL pagination of that mixed source is not claimed. Report attachment
permission checks still run per file. Immediate remote revocation is enforced on
server requests; a live revocation push channel is not introduced. Native Task
and ToDo remain the independent task source; the existing Projects API now checks
company scope for assignees as well as managers (see [projects.md](projects.md)).
Cancellation, extension and substitute approval remain disabled without an
approved business policy. No staged-file cleanup policy is invented.
The exact D01–D26 mapping requires the original audit file, which was not accessible
through the supplied account-private Library link during this revision.

### Explicitly release pending-upload capacity

`upload_attachment(company, directive, request_key, discard_file=<File.name>)`
uses the existing online-only directive mutation and receipt contract. Omit
`filename` and `content_base64` for this operation. `data.id` acknowledges
the unchanged directive. Only the current actor's private unreferenced
`directive_pending` file may be discarded, under the same current-office
and draft/report authorization and document/file locks. Return of
`pending_attachments[].can_discard=true` permits displaying the control;
the server rechecks it at mutation time. File bytes and record remain, with
an audited tombstone; saved or historical files cannot be discarded here.
