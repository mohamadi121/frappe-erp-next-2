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

## Residual audit completion (2026-12-29)

- **Authorization:** new recipients must have current office native `read` and `write` in addition to active employment, enabled account and direct-report scope. Both candidate paths and the final allocation recheck this; the issuer cannot transfer through a former employment link. Existing record mutations preauthorize before the actor lock and recheck under the directive lock. The central capability catalogue names the native gates; it does not auto-assign granular action grants.
- **Native privacy:** the full native communication document and raw child-list projection are issuer-only for directives, subject to current native scope. The dedicated detail, report and history APIs still expose the recipient's authorized projection. Mixed cartable requests with an explicit `view` exclude directive adapters from generic workflow task/instance lists; standalone lists with `view=None` retain the tasks. Generic instance summaries hide other assignees from directive recipients.
- **Delivery:** every directive write is online-only and keeps its existing dedicated request key. Legacy generic sync may replay a previously completed, authorized receipt but cannot start a new directive mutation. Deploy the paired client and server; older clients must update. New unknown outcomes are retried with the same in-session key; recovery after process termination still requires checking the server cartable (no persistent payload queue).
- **Private staging:** `file_policy.max_count` honors the DocType configuration or defaults to 20 files, including a separate cap of 20 pending files per actor/directive when no configured cap exists. Existing 10 MiB content policy applies per file. New staged uploads have independent private locators. `get_directive.staged_attachments` lists only the current actor's usable staging records. `discard_staged_attachment(company,directive,attachment,request_key)` is POST-only, requires current write grant and draft/report action, and retires only an owned pending file. Retired files are excluded from active listing, attachment binding and dedicated downloads; their native owner-only ACL remains for legacy shared-storage aliases. Bound file removal still returns the file to private staging, not physical deletion. No retention period or automatic blob deletion is introduced. Existing bound files are never discarded through this API.
- **Actions and deadlines:** card/action metrics and the standalone home task counter share the lifecycle predicate plus office write grant. Overdue uses actual open task `due_on` and server time; the issuer also sees overdue execution they own. Reminder/overdue jobs recheck lifecycle and deadline under the document-first lock. Unknown review values are rejected and return/transfer reasons are validated. Manager review/close remain without an invented SLA; existing dates are respected.
- **Detail and filters:** executor projection includes `started_at` (explicit start event only), `last_report_at`, and `review_note` when returned; aggregate progress uses active executors only. `issuer_available=false` identifies a blocked original manager without auto-delegation. `list_directives.directive_state` optionally filters `Draft`, `Pending`, `In Progress`, `Awaiting Review`, `Returned`, `Approved`, `Closed`, or `Archived` before pagination; the issuer matches any relevant executor, others only their own. Dashboard totals remain independent of page/filter.

### Audit boundaries

D01–D26 were reconciled against the original audit. D05, D08, D10, D16, D19 and much of D11/D20–D23 were already implemented in the base revision. D02–D04, D06–D07, D09, D11–D12, D14, D18, D24 and D26 received targeted residual corrections above. D01 remains native read/create/write plus domain action guards; independent per-action grants are not activated because an explicit migration/allocation policy for existing accounts has not been agreed. D13 manager SLA and extension, D14 replacement/recovery, D15 cancellation/subtask delegation, and D25 broader project task configuration remain policy-dependent; native Task/ToDo is retained. D17 filters participant rows before projection and batches open tasks, but still does not claim index/keyset SQL pagination of the full mixed source or eliminated per-file checks. No schema change for this follow-up; previous prerequisite migrations still apply. The UI was not run and no local test, analysis, lint, build, or CI check was executed. Regression cases were updated, and the API manifest was generated from source; runtime verification remains pending.


## Follow-up — targeted policy and residual fixes

- `list_directives`: authorization, participant visibility, view/status/box/date/priority/search filters, independent cartable counts and page selection now run in SQL. Only the bounded page is hydrated. The cursor is still `after:<name>`; a missing or no longer eligible anchor requires refresh. Generic workflow lists and their mixed-source merge are unchanged.
- `receipt_status(company,request_key)`: read-only actor/selected-office lookup. Returns `completed` and the currently readable directive ID; otherwise `unknown` or `unavailable`. It never returns stored payload, result attachment, or content, and never executes a mutation.
- Existing office action profiles gain optional `directives.restrict` and individual mutation grants. Existing accounts keep native ACL unless explicitly opted in. The control flag alone denies all directive mutations; removing the flag with other directive grants is invalid. No automatic account grants. Native record read, membership and file privacy remain mandatory. Issuance requires draft, issue, review and close permissions; recipients require report permission.
- `cancel_directive(company,directive,version,reason,request_key)` and `extend_directive(company,directive,version,due_date,reason,request_key)`: only the current authorized manager of an open directive, fresh version, mandatory reason. Cancel closes all open adapter tasks as Cancelled and preserves completed history. Cancelled directives remain in the archive view. Extension requires a strictly later, non-past date, updates only open execution-task due dates, resets their escalation marker and sends a notice. No automatic manager review SLA.
- `list_recovery_directives`, `list_recovery_managers`, `recover_directive`: only the current selected-office authorized system administrator, no representative session. Lists expose metadata rather than confidential content. A blocked current manager can be replaced explicitly by an eligible active manager who is neither the administrator making the change nor a current/past executor. Existing open Review/Close tasks move; original issuer stays on the immutable instance started_by, completed reports and decisions remain untouched. Reason, revision, request receipt and audit are mandatory. No automatic approval/delegation.
- Deployment: migrate the custom ASOUD app to install the additional Cancelled option, and deploy the paired client. No new permission schema or ERPNext core modification. The full mixed-workflow merge, native Task/ToDo, manager SLA and retention policy remain intentionally unchanged. No test, analyzer, build or CI operation executed locally; runtime verification remains pending.


### Completion corrections (December 2026)

- Detail/history/reports may be read from another authorized office. Mutations still require the selected office; the app asks to switch and reloads all action flags.
- `options.allowed_actions`: creating a draft requires native create, issuing additionally requires write and Review/Close actions. Record `allowed_actions` includes `upload` and `discard_attachment` independently when draft/report editing is allowed.
- `recover_directive` and exact replay return `{completed: true}`. `receipt_status` returns `state: completed` without `id` for an authorized recovery administrator unable to read the directive. Receipts remain actor and office scoped; unknown/unavailable are not retried automatically.
- Every new task checks current account, employee/company and action eligibility. Missing manager tasks are deferred, never auto-approved; recovery or the restored manager recreates missing tasks under the directive lock. Returned work can be transferred even when no eligible report task could be created.
- Recovery pages scan at most 50 directive headers with grouped recipients/tasks and memoized sender checks. An empty page may have `next_cursor`; clients must continue explicitly.
- Cancelled directives project cancelled report status without changing historic report or executor rows.

No schema migration is required. Deploy backend before the matching frontend. Regression cases were extended but **not executed**, as requested; no build, analyze or CI validation is claimed.
