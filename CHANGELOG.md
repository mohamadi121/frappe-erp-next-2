# Changelog

## Unreleased

- Notifications follow-up: resolve source-office formal workflow delivery and office-
  effective role privileges, retry workflow reminders at most five times, target the exact
  overdue task, restart published audience delivery without duplicate logs, and batch
  ordinary PA-055 notification checks. Migrate Task retry fields and workflow target/participant indexes before enabling runtime.
  Specialized source ACLs retain per-record checks; no executable verification performed.

- Notifications: separate source-office creation/transport from selected-office reads,
  resolve managed recipients through effective native roles, record workflow reminder
  success only after insertion, and retain exact task/request destinations. Bound
  calendar retry attempts and preserve failed/ineligible outcomes without false success.
  Add native Note editor capabilities, scheduled idempotent delivery and synchronized
  read state. Reuse native Notification Settings for optional channels; keep mandatory
  tasks and history. Reduce old-read scans and reuse per-request target decisions.
  Deployment: run the normal site migration for announcement_delivery and the three
  Calendar Scope bookkeeping fields before updating the frontend. No CI/core changes.
  Static review only; regression sources added but not executed locally.

- Access: preserve independent native CRUD selection, add reviewed opt-in live profile propagation with personal denies, atomic audit and stale-review protection; separate secretary draft and attachment operations and reject unsupported readless account mutations. Existing snapshots remain unchanged. No new schema migration; static review only, no tests/build/analyzer/CI run.

- Access: unify designated administrator identity, explicit primary ownership and
  protected native grant reconciliation. Show account-specific effective grants,
  real site actions and per-office forms; audit sensitive oversight and retain
  validated workflow/financial transitions. Add the site_admin_ownership migration
  without choosing a live owner. Deploy API/migration before the matching client.
  Static review only; tests, build, analyzer and CI were not run.

- Access: Enforce office-specific access for protected administrators, profile copies, HR, forms, workflow and secretariats. Run bench migrate on deployment to synchronise the protected native role before updating mobile. Review existing assignments explicitly. No ERPNext core changes.

- Directives: separate office reading from actions, align draft/file grants, validate task recipients and recover deferred manager tasks, acknowledge private recovery receipts, preserve cancelled history, and bound recovery pages. No migration; deploy API before frontend. Static review only; tests not executed.

- Directives: add database-bounded authorized list/counts, actor/office receipt lookup, opt-in action grants using existing assignments, reasoned cancellation/deadline extension and system-admin manager recovery. Preserve original issuer and completed reports; migrate the custom communication DocType for Cancelled status. No ERPNext core or CI changes; local tests not run.

- Directives: enforce active office execution grants and issuer-only native raw records, use server task-state deadlines/counts, keep writes online with legacy receipt-only replay, recover/retire private staged attachments, expose executor timestamps and return reasons, and separate mixed cartable results. No ERPNext core or schema changes; paired Flutter deployment required. Tests authored, not executed.

- CI: complete the isolated private-file download fixture with the storage controller's `cint` and `related_file` imports. Existing download assertions are unchanged; no deployment migration or local test run.

- Secretariat: distinguish directive attachments from correspondence storage when binding execution-report files to workflow tasks; retain protection for reserved paths and correspondence aliases. Correct CI import ordering. No local tests were run.

- Secretariat: isolate private correspondence-file storage from identical ordinary uploads, scope privacy moves and deletion to the actual storage URL, and fail fast on reverse Department/Company lock contention. Preserve the existing formal-letter API, native permissions and frontend; no schema or CI changes.
- Parties: native record permissions now precede directory count/paging; exact detail reads, action grants, required edit revisions, organization create receipts, scoped status changes, native contacts/addresses/bank accounts/categories, and bounded workbook preview/import/export are available. Finance fields remain outside general caches and unauthorized responses. Deploy with the paired Flutter change and run `bench --site <site> migrate`: the additive `foreign_identifier` field, company/country/foreign-ID uniqueness, financial permlevels and directory/detail indexes are installed by `v0_22.party_finance_scope`. No historical identity/company backfill. Legacy edits without revisions and keyless disabling now fail explicitly. See [P01–P23 delivery record](docs/parties-delivery-2026-12-29.md) for limitations. No local tests, lint, analysis or build were run; CI configuration was not changed.

- HR navigation: expose only the existing office-scoped HR dashboard entry decision, without personal data or dashboard counts. No new permission, migration or ERPNext core change; deploy with the paired Flutter change. Local tests and CI were not run.

- HR: align effective work-day display with native holiday-list precedence, expose scoped future holiday maintenance and existing-data management reports. No core or schema changes; local tests and CI were not run.

- Secretariat formal letters reuse Internal Communication, native workflow snapshots,
  private File, Comment/Version and request receipts. Add atomic official numbering,
  approval-gated outgoing registration, delivery evidence, void/archive, paged
  search/reports, scoped metrics, inert print and formula-safe CSV. Internal letters
  gain immutable replies/history. Deploy with `bench migrate` for additive letter
  fields and numbering/list indexes, then the paired Flutter branch. No local
  tests, lint, analysis or builds ran; regression cases are authored only. Existing
  integration/HTTP suites contain the additions; CI configuration is unchanged.

- Internal correspondence: add scoped paged mailboxes, revision-checked drafts,
  idempotent confirmed sending, To/CC recipients, personal read state and archive
  using existing native models. Prevent sent-content rewrites, forged read state
  and deletion. Block secretariat/register deactivation while active/running links
  depend on them, and parent deactivation while registers remain active. Batch
  candidate eligibility before paging. No schema migration; tests authored for
  CI, not run locally. Formal registration is covered by the entry above.
- Directives: add structured progress/obstacles/next steps, separate read receipts,
  controlled draft discard and explicit archive, confidential draft editing and
  paged eligible recipient lookup. Native Task/ToDo lists and status changes now
  keep assignees inside their company and enforce active employment/scoped grants.
  Deploy with `bench migrate` for Internal Communication.directive_discarded,
  then deploy the paired Flutter client. Local tests, lint, analysis, builds and
  E2E were not run by explicit user instruction. No CI configuration was changed.

- Directives: require the exact saved revision before issue; retain it in retry receipts.
  Separate executor deadlines from new review/close tasks, create authorized notices
  independently of office selection, and mark reminders only after insertion.
  Enforce native office grants and ended-employment checks, protect raw audit/share
  routes, validate attachment content, and return timezone-qualified reminder times.
  `archived` now means Archived only. Deploy with the paired Flutter change; older
  clients cannot issue without a revision. No schema migration. Local tests were
  not run by user instruction; authored regressions await automatic CI.

- Calendar: enforce selected-office scope and native Holiday List management grants, protect private Event bindings, isolate source failures, project approved leave, filter task deadlines before paging, persist mutation receipts, validate malformed input, and preview official imports with revision-checked removal and audit. New calendar API documentation and regression cases are included. No schema migration; restart workers/clear hook cache when deploying. Local tests/build/analyzers were not run by request. See `docs/reports/calendar-audit-followup-2026-12-29.md` for remaining policy and integration work.

- HR review: align report-list ownership with detail/edit authorization, recheck report ownership after locking, and derive exit action eligibility from the complete office-local set without displaying restricted interviews.

- HR: correct independent exit drafts with optimistic date checks and audited cancellation/restoration; exclude ended employment from shift assignment; scope and page own work reports, return all eligible review statuses, and include hourly leave history without duplicating native daily applications. No schema migration.

- Restore authorized directive reminder text and deliver escalation notices after
  persisting reassignment. Keep dedicated HR review follow-ups visible and actionable
  after approval completes. Align integration fixtures with current office access
  and additive document catalogs; retain denied-recipient and inactive-task checks.
  No schema migration or new permissions.

- Essential HR management: native shift types/assignments/defaults, employee leave balances, check-in review, work report detail/review and non-financial exit drafts. Existing permissions and company scope are enforced; writes are online-only. No schema migration.

- Notifications: extend native Note with scoped audience, lifecycle, optimistic editing and read-state APIs; normal migration required (`v0_22.note_announcements`). Existing public notes retain global scope. CI covers recipient, publication, office and legacy boundaries.

- Notification delivery: recheck current recipient access immediately before native queued email delivery; preserve native preferences/transport and link automatic mail to its existing execution receipt. Add exact form/directive/calendar destinations and hard-deny raw Notification Log share bypasses.

- Unify existing native notification reads and counts across HR and daily work,
  recheck target access on read/replay, and add bounded snapshot-based read-all.
  Scope native-result recipients to their request company, validate notification
  producers, and emit generic notices for sent internal correspondence.
  Existing APIs remain; the new bulk endpoint is online-only. No schema migration.
  Local execution was intentionally omitted; GitHub CI is required.

- Cartable record authorization before paging/counting, shared legacy mutation locks, scoped lightweight directive pages, bounded authorized history cursors and paged notifications. No migration or core changes. Local execution intentionally omitted; GitHub CI required.
- Correct existing accounting report period validation, native/office permissions, full ledger totals and truncation metadata; scope dashboard figures and use the shared actionable-task count in HR. No schema migration or new reports.

- Use current office and workflow access for notification lists, unread totals and replay.
- Isolate calendar reminder failures so other due reminders can still be dispatched.

- HR dashboard returns existing office-scoped salary capability flags; the document privacy integration fixtures now link salary snapshots to genuine employees instead of bypassing employee guards.

- Repair CI regressions after explicit access rollout: keep historical form
  fixtures on their original schema ACL while testing the new read/submit grants
  through real office assignments and the submission API. Require explicit
  site-admin designation in restricted secretariat cases. Fix named admins'
  first-office native Company grant, and allow legacy invitations only for the
  existing eligible linked login without reintroducing retired role mutations.

- Complete native salary settings draft/lifecycle APIs, component catalogue scope,
  private initial details, reasoned Additional Salary writes and atomic all-component
  salary-order application. Preserve decimal/unknown values, reject stale/no-op
  writes, separate history permission and avoid structure copies for base-only edits.
  Add regressions to existing CI; no local tests, analyze or builds were run.
  See docs/api/payroll.md for additive contracts and native limitations.

- Add explicit site-admin designation (no legacy/first-login promotion), guarded
  last-admin changes, system-account display and strict designation audit. Add
  stable read/submit grants for newly created generic forms in existing profiles;
  preserve legacy form ACLs. Block new dormant grants and retire the unused public
  auth.sync_employee_access mutation. Deploy requires bench migrate for Account
  State.site_admin_designated and Form.explicit_access, followed by explicit trusted
  bootstrap of the selected administrator. This working tree is not release-ready;
  see docs/access-management-follow-up.md for outstanding expanded requirements.

- Consolidate access management: profile status/counts, reviewed preset/Excel import,
  company-filtered account pagination, protected existing-account links and system
  account inspection. Add copy provenance, refresh/revoke/base previews, strict
  atomic permission/lifecycle audit, stale revision checks and bounded history.
  Retire parallel legacy public writes while preserving onboarding/workflow services.
  Reject offline access replay, preserve unscoped drafts and block ambiguous reset
  dependencies. Setup completion no longer requires legacy roles. Disabled roles
  and owner-only rights cannot authorize office-wide delegation.
  Deployment: paired Flutter release and **bench migrate** are required for
  `permission_sources_json`, account/profile and Employee directory indexes, and
  conservative retryable legacy-template review. No existing grants are guessed.
  Tests were updated for CI and were not executed at the user's request.

- Preserve the selected correspondence office when counting unread messages on HR home. Align HR integration fixtures with native Company/Employee permissions and the nullable manager dashboard contract. No migration required.

- Align HR home and personal employment with office permissions; localize unknown attendance policy/request data, validate holiday coverage, group night evidence/hourly leave, and expose whole-period day filters and per-metric partial totals. Preserve native records, snapshots and review receipts. Deploy with the paired Flutter app; no migration or new financial policy.
- HR completion: expose existing salary action permissions; load fixed-pay source by effective date, preserve omitted/zero/formula values and reject stale source/date conflicts; preview and audit office-only shared designation replacement without renaming/deleting native titles.
- Clarify Excel 0.4 contract/renewal/addendum shared draft coverage. No editable work-report/notification definition or approved company attendance-policy source exists; both require product decisions. No new defaults or payroll calculations.
- Correct the personnel attendance E2E success actor to the fixture with native HR permissions and retain an explicit denied actor assertion. Other existing main E2E failures (workflow/cleanup, request error text, receipts and Desk Journal Entry) are outside this package.
- Deployment: no DocType/field/site-config change or migration. Pair with frontend `fix/hr-completion`. Local tests/build/analyze were not run by explicit user instruction; validation is delegated to GitHub CI.

- Correct the HR Excel integration test to count actual document/request tables, retaining the check that template imports create no operational records. No migration required.

- Complete native fixed-pay drafts, confirmed legacy designation label review, HR template Excel drafts and attendance page calculations. Require published salary-order templates; preserve company scope, existing IDs and snapshots.

- Add a permission-scoped monthly attendance directory and shared minute report over native HRMS facts, including daily surplus/deficit, matched approved overtime, partial totals and overnight grouping. Preserve manual capture/review and existing request flows. No schema migration; deploy paired backend/app. Overtime payment policy and submission on behalf of another employee remain outside existing authorization.
- Reconcile workflow cartable search and independent card totals with frozen automatic-action metadata. Preserve directive reminders and existing retry guards. Paging adds `data.total` while keeping `meta.total` and legacy list responses; no schema change.

- Preserve new and existing office Designations under the existing setup-row lock, reject non-text titles with validation, and share office-scoped titles across organization, personnel and party forms. Chart options report remaining capacity and inactive or missing units while retaining current assignments. Deploy with the paired Flutter changes; no schema migration or data deletion is required.
- Persist new Persian Designation links in the active company and mark dossiers that still require an authorized Persian title selection, while retaining historical assignments.
- Derive the native education level from the selected qualification and compute the highest degree only from completed records.
- Keep each insurer on Employee Health Insurance and add office eligibility links. Run `bench migrate` to install the insurer status, company ownership and office allowlist schema. Existing insurer references and workshop settings are preserved.
- Stabilize workflow execution: pin background destinations and user actions to the instance graph; bind start/completion/status retries to their payload under transaction locks; share routing with the simulator; process deadlines every minute with locked rechecks. No schema change or data backfill. On deployment run `bench migrate` to synchronize scheduler events; restart workers as usual.

- Reject malformed workflow execution snapshots with a Persian validation error instead of silently running the current design. Preserve the legacy path for instances without snapshots. No schema migration is required.

## 0.18.0

- Fix concurrent personnel-registration replay under repeatable-read isolation and return a boolean denial when native personnel permissions reject a private-file download. Align integration fixtures and assertions with the saved-office, native Employee, scoped-access and partitioned-cursor contracts. No schema migration or data backfill is required.

- Protect personnel bank values in native Desk and REST fields, payroll bank reports, exports, and recording of changes. Keep ERPNext payment processing standard and limit full payment data to authorized accounting roles and offices. Synchronize field permission metadata on install or migrate.

- Add a test-site-only rehearsal for backfilling verified Employee profile links. The operator can inspect counts before applying eligible links. Existing profile, personnel, accounting, contract and attachment identifiers are preserved.

- Preserve vacancies and dated assignment history in the organization chart. Apply confirmed department, designation and reporting changes through native Employee validation.
- Keep offline check-in capture time and server receipt time distinct. Authorized attendance reviewers can approve eligible submissions into native Employee Checkin or reject them. Deployment syncs the empty ASOUD Checkin Review receipt DocType.
- Edit personnel education and employment history using native Employee child tables. Add optional insurance coverage and shared Company and Branch workplace codes through install or migration. No data backfill is required.
- Report bank format validity and the native Employee payout-account state without duplicating banking data. Keep detailed numbers and banking edits outside offline receipts. Record scoped Additional Salary drafts using standard assignments and component definitions, with recent ASOUD draft activity. No schema migration for banking or compensation.

- Add HR-scoped verified person search, optional standard branch/employment type and personnel number in registration, and online editing of native Employee health insurance. Existing registrations and codes stay unchanged. These endpoints require no schema change or data migration.

- Register Employee records without a User and explicitly add employment periods for existing profiles. HR can create or link accounts separately, subject to ERPNext’s active-Employee rule. Self-service follows the single active Employee in the selected office. Deployment requires the optional, indexed Employee.custom_asoud_party_profile fixture and the updated personnel operation schema. Existing rows need no backfill for this release.

- List standard Employees within the caller's company alongside incomplete legacy personnel profiles. Add independent identity, employment, account and revision keys while retaining legacy personnel-number display. Employee Desk changes refresh the existing search mirror, and partial edits preserve omitted standard values. Deployment requires `bench migrate` for the optional Employee reference on ASOUD Personnel Operation. Existing receipts and personnel records require no data backfill.

- Support versioned per-company person code policies on new party registrations. Run bench migrate for ASOUD Company Setup.person_code_policy. Existing codes are unchanged. Restrict native party detail reads to their company.

- Add scoped native branches, code review flags and Employee number display. Run bench migrate only after approval for optional Branch.company. No data backfill.

- Add online-only Excel 0.3 import/export for general request and document definitions. Imports create new drafts in one transaction. Requires the site-specific `asoud_form_excel_origin_key`; no DocType migration and no automatic publication.

- Protect specialized HR templates from generic form editing, publishing, copying and status changes. Management metadata routes them to their existing designers. New introduction-letter releases record their canonical form link; existing versions are not changed. No migration is required.

- General person form and personnel file share one Employee creation/linking service and one validation. `save_party` accepts `revision` and refuses a stale save; for a linked person it no longer writes unit, job title, employment type or joining date; a profile waiting for identity review never gets an Employee. The response lists `ignored_fields`, and a linked person keeps the `Employee` role when it is unticked. Refusals of the personnel endpoints are now Persian. `save_party` checks changed bank numbers, including the account number, with the same rules as the bank form. `update_personnel` creates the Employee when an edit completes gender, birth date and joining date. A rename updates the person's own floating detail title.
- Personnel profile edits secondary phone, website, address details, coordinates (`null` when unset) and additive `operational_roles`; access roles are unchanged. Persian country labels and employment type labels, `party.get_geo_options` (31 provinces and cities, MIT source named in the data file), organisation label for standalone offices, units with positions are selectable.
- Financial documents are refused by `get_record` and left out of `detail.records` without the financial grant; record endpoints accept `document_type`, `issue_date`, category `Training` and metadata edits without a file.
- Deploy: run `bench migrate` (new field `ASOUD Party Profile.operational_roles`; patch `v0_21.seed_genders` seeds Male/Female/Other only when the Gender table is empty). Iranian mobile spellings are stored as `09xxxxxxxxx` when changed.

- Personnel documents: document type, issue date, «آموزشی» category, version chain (a replacement keeps the old File out of the main list; a metadata edit needs no new upload), uploader, dates, expiry state and access level; contracts, orders, certificates, letters and payslips appear as read-only references. «مالی» documents are now withheld by the server from callers without the financial grant, including the person themself. Deployment: `bench migrate` (new fields on ASOUD Personnel Record, patch `v0_21.backfill_document_versions`).
- Bank reference and bank details: ERPNext `Bank` is seeded with Iranian banks (public lists, not centrally confirmed) without renaming existing rows; new `personnel_bank` endpoints validate, mask, audit and store a person's bank details. Deployment: `bench migrate` (custom fields on Bank and Employee, patch `v0_21.seed_banks`).

- Personnel file: each overview card has a `state` that separates zero, not recorded, unavailable, not permitted and not configured; a section that fails to load says so. New additive keys: collaboration status, tenure over employment periods, probation/notice/last status change, missing employment fields, manager source/date/history, salary conflicts and employment status, and a bounded change history with old and new values. New read `personnel_file.get_attendance` with a date range. No schema change.
- Personnel file, changed values: `service_length` is `null` for an unlinked profile; unit and job display names are Persian; an unscored appraisal has `score: null`; attendance record titles are Persian; `list_contracts` returns `contract_type: null` instead of inventing one.
- Financial data: IBANs in contract text (every IBAN-shaped value, current or old) are masked for readers without the financial grant other than the person; Files of «مالی» documents are refused on download and left out of File lists; the activity feed omits «مالی» records without the grant.
- Personnel file, new refusals: a second contract with identical dates, and a designation/department pair that the organization chart places elsewhere.

- Creating an office now installs the missing ERPNext setup-wizard base data (Warehouse Type, units of measure, item groups) once, so a site that never ran the setup wizard no longer fails with «Could not find Warehouse Type: Transit».

- An unexpected non-Persian failure of `onboarding.create_first_office` is written to the Error Log and answered with a Persian sentence carrying its log name.

- Expose secretariat summary counts and separate permission to prepare numbering inputs from permission to save an official period.

- Use a stable continuation cursor in My Requests, align standalone tracking labels with saved revisions, and offer authorized private form attachments through the existing download endpoint.

- Validate template text as a presentation-only Display field on generic Request and Document revisions; no DocType migration.

- Allow permitted managers to create one native initial salary-structure draft from a personnel file, without submitting payroll or creating payment documents.

- Preserve the recorded given and family names in the shared personnel editor; do not report an ongoing tenure for a closed Employee with no relieving date.
- Contract preview and new drafts share one date-effective salary lookup and leave payroll amounts unknown when the latest submitted assignments conflict.

- Personnel directory: optional stable cursor pagination with unchanged legacy response and office access checks.
- Personnel: support office-validated first chart assignment, include registered administrators in the existing accounting personnel filter, distinguish unauthorized payroll from missing assignments, and label incomplete contract totals in the assignment currency. Existing standard Branch records without an office link are not offered for new assignments.
- Pending dossiers can record marital status, blood group, and emergency contact on the existing Party. Requires normal schema synchronization of ASOUD Party Profile before use; no data backfill or renumbering.

- First-run administrators can register with their names only. Their office-scoped shared code uses the existing Employee detail group and allocator; no migration is required.

- Office reset and demo-seed reset can delete identified persons (floating detail, profile and shared identity) again; an identity used outside the reset blocks it, and ordinary deletes stay refused.
- Choosing a detail group for an existing person without a floating detail now returns an error instead of being ignored.

- The same start request sent twice at the same moment now creates one run.
- ثبت اولیهٔ پرسنل در دفتر دارای محدودهٔ سازمانی معتبر از تخصیص هویت مشترک استفاده می‌کند. پروندهٔ قدیمی فقط با بررسی صریح و کد ملی معتبر از همان مسیر کد می‌گیرد؛ بدون تخصیص گروهی یا تغییر تفصیلی.

- پروندهٔ پرسنلی: نگهداری خصوصی عکسِ پروندهٔ بدون رکورد استخدامی با همان API، گزارش علت تکمیل‌نشدن و وضعیت دسترسی بخش‌های پرونده؛ بدون نیاز به تغییر ساختار دیتابیس.

- Employees can submit the built-in HR forms again: a unit or other record the server fills from their own file no longer requires read access to it.
- Lock the workflow instance first when withdrawing a request, so a concurrent final approval and withdrawal cannot acquire the instance and task locks in opposite order. No migration.
- Keep Form Entry steps submittable when the draft hides confidential source columns. The server restores their stored values and still validates any supplied read-only values.

- In workflows started from a submitted form, previous participants who acted see masked values and their own history. Holders whose tasks closed before they acted lose access. Legacy steps omit confidential source columns from returned drafts and responses, and non-owner System Managers use the masked form-entry API. No migration.
- A task reassigned to a colleague outside the stage's assignment rule (allowed by the reassignment rule) now appears in the new holder's cartable, "needs my action" and home counter. The counter and the action guard share one transfer rule. Unauthorised reassignment is still refused, and the previous holder loses the task. No migration.
- «کارهای من»، پروندهٔ شخصی و گزارش کار پس از تاریخ مؤثر خاتمه، به انتساب استخدامی پایان‌یافته دسترسی نمی‌دهند؛ مجوز مستقل کاربر حفظ می‌شود.

- The run of a submitted form entry is no longer readable through raw REST by the Accounts Manager, HR Manager or System Manager role alone: its tasks hold the unmasked responses of every stage, including sensitive fields of later stages. The submitter and task holders keep reading; the masked inbox API keeps the manager roles. No migration.
- Workflow runs started from a standard document (for example a Purchase Order) follow the same FULL/MASKED/NONE levels as manual runs: reading the reference document alone no longer opens the run's tasks, attachments or history, and a previous assignee who decided reads masked values. Participants and the office's System Manager keep their access. This narrows the PA-046 rule that a task attachment was readable by anyone who could read the document. No migration.

- Request workflows also mask the confidential fields of later legacy User Task stages for a previous assignee (MASKED): before, `previous_data` masked only the request form fields, so such a stage's confidential value and file reached them unmasked. FULL viewers are unchanged. No migration.

- Private files attached to a submitted form entry, or to a task in its run, can be read only by the submitter and by the assignee of that task; an Accounts Manager of the office who is not part of the run could download them by role alone. The inbox views are unchanged. No migration.
- The raw document/REST layer (`/api/resource`, `get_list`, `get_doc`, File download) no longer gives a System Manager the contents of requests, tasks, instances and activities of runs they are not part of. The System Manager keeps full access through the workflow API, and HR Manager is unchanged. No migration.
- A holder whose own workflow task was Cancelled without a decision (for example after losing a shared claim) now gets a Persian validation error saying why the task is closed when they act on it (complete, claim, draft, upload), instead of a generic access denial. Reads of that task stay denied. No migration.
- Integration test guard: a module that grants a Company permission to a shared fixture user must clean it up, so CI shard order cannot change another module's result.
- Manually started workflows follow the PA-055 confidential-data policy: a previous assignee reads masked values and only their own history, a holder whose task was cancelled without a decision and any unrelated user (including Accounts User/Manager and other offices) are denied, and raw REST reads of workflow tasks, instances and activities are FULL only. No migration.

- Separate managed-office personnel records, attendance, and sensitive attachment reads from dossier access; enforce write operations independently and forbid granting deletion of official HR records. Expose explicit native submission and cancellation controls for attendance and settlement statements.

- Prevent initial HR registration from rewriting a closed employment period or acting as an account reactivation flow. No schema change.

- Stop employment-derived office grants and covered employee self-service on the day after the last working day recorded by a completed, non-voided exit execution. Evaluate the cutoff on access so a delayed scheduler cannot extend these grants. Preserve the User, independent permissions, and settlement data. No schema change.

- Transfer verified, untouched direct-manager tasks in place during effective chart changes, with existing assignment history and destination checks. Preserve closed and explicit assignments. Enforce existing office-profile read boundaries for personnel contract/payroll data, distinguish draft settlement from payment, and avoid moving the current contract-end cache to a future contract. No schema change, migration or scheduler.

- Use scoped request counts in personnel files, record dated employment-type changes in native Employee Promotion, and keep legacy personnel pay amounts read-only. Work report review preserves finalized records, and approved salary orders post at most once against the payroll assignment effective on the order date.

- Issue contract addenda with the existing approval path, selected before/after conditions and effective dates. Prevent conflicting conditions on the same effective date and apply approved changes on read without mutating contracts or payroll records. No schema change.

- Link renewals to their issued native Contract through the existing Form Entry and contract approval flow. Reject unrelated periods and duplicates, show the relationship in the personnel file, and keep future renewals from changing the current contract early. No schema change or legacy backfill.

- Personnel details expose calculated tenure and scoped HRMS salary data; organizational changes require a reason. Contract screens use the shared personnel code separately from the Employee link, and the salary preview resolves the same effective date as draft issuance. No schema or historical document changes.

- Extend keyed identity registration to HR and first-run administrator onboarding; expose scoped review options and allow an authorized native parent Company only during new-office creation. No additional schema or legacy-data changes.

- New individual Party registrations can allocate an organization-scoped shared person code with an idempotency key. Sync the ASOUD Person Identity and ASOUD Party Profile DocType schemas together before release; there is no legacy-data migration or financial renumbering.

- Office account details show HR identity and lifecycle history; the site Administrator can cancel a pending invitation, disable a login or enable it again without deleting personnel or access assignments.

- Mission and overtime form entries show actual execution outcomes without treating a workflow approval as an attendance record or as payment.

- Built-in equipment requests distinguish requested quantities from verified native movements without inferring quantities from workflow approval.

- Built-in training requests distinguish an estimate from budget approval and display only verified native enrolment and result information.

- Built-in settlement requests show actual unit-task progress and distinguish a proposed end date from a permitted, submitted final statement.

- Personnel portraits can be detached by an authorized HR manager without deleting the private file or historical record. The previous photo does not reappear after detaching it.

- Private directive attachment reads now require the selected office, including native Frappe previews and File metadata. The private download hook also enforces a directive's file policy when storage is shared. No change to public files, upload storage, or schema.

- Completed directive retries now require the current office and record access before returning a minimal acknowledgement. Attachment retries also require current private-file access. Completed receipt contents are never rewritten. No migration.

- Directive reminders accept ISO 8601 UTC timestamps ending in `Z` on Python 3.10, in addition to explicit offsets. No schema change or migration.

- گردش‌کار — اصلاح BUG-2: `add_workflow_stage` از این‌به‌بعد مرحلهٔ تازه را در همان ستون مرحلهٔ قبلی و یک ردیف پایین‌تر از نقطهٔ رسم‌شدهٔ آن ذخیره می‌کند (پیش‌تر فقط `position_y = sequence*180` ذخیره می‌شد و `position_x` خالی می‌ماند، به‌همین‌دلیل مرحلهٔ تازه در لبهٔ چپ بوم می‌افتاد). نقطهٔ مؤثر مرحلهٔ قبلی دقیقاً مثل بوم Flutter محاسبه می‌شود: اگر `position_x` یا `position_y` غیرصفر باشد همان نقطه، وگرنه ستون پیش‌فرض `(155, 40 + sequence*175)`؛ مقادیر `None` به‌عنوان ۰. محاسبه در تابع pure `services/workflow_layout.py` (ثابت‌ها `DEFAULT_COLUMN_X`/`DEFAULT_TOP_Y`/`ROW_STEP` بازتاب چیدمان پیش‌فرض بوم). مختصات مرحلهٔ قبلی و سایر مراحل هرگز تغییر نمی‌کند؛ `add_condition_branch` (±180) بدون تغییر. آزمون‌های pure در `asoud_erp/tests/test_workflow_stage_position.py` (شامل آزمون‌های fake-site روی endpoint واقعی). بدون تغییر schema، بدون migration.
- گردش‌کار — سطح محرمانگی روی نظرات درخواست (F-6): سطح تأییدشدهٔ درخواست (FULL/MASKED/NONE) از این‌به‌بعد روی رشتهٔ نظرات آزاد هم اعمال می‌شود: FULL همهٔ نظرات را می‌خواند و نظر می‌افزاید؛ MASKED (تأییدکنندهٔ قبلی که اقدام کرده) فقط نظر خودش را می‌بیند (صفحه و `meta.total` فقط ردیف‌های خودش را می‌شمارند) و نمی‌تواند نظر تازه‌ای بنویسد — مشارکت قبلی رشته را برای او باز نگه نمی‌دارد؛ Claim به‌تنهایی مشارکت نیست (NONE). NONE و دفتر دیگر با همان خطای دسترسی قبلی رد می‌شوند؛ افزودن نظر توسط MASKED با «افزودن نظر به این درخواست برای شما مجاز نیست.» (`COMMENT_ADD_DENIED`) رد شده و یک ردیف `ASOUD Security Audit` (`request.comment_add_denied`) می‌نویسد. `get_request.comment_count` فقط نظرات قابل‌مشاهدهٔ بیننده را می‌شمارد و `rejection_reason`/`return_reason` برای MASKED فقط دلیلی است که خود او ثبت کرده (سابقهٔ اقدام شخصی)؛ دلیل ردِ دیگران خالی می‌ماند. `list_my_requests` بدون تغییر (فقط درخواست‌های خود فراخوان، که همیشه FULL است). سیاست pure در `services/comment_visibility.py`؛ آزمون‌های pure و ماژول یکپارچه‌سازی `test_request_comment_visibility` (فقط CI). بدون تغییر schema، بدون migration.
- شمارندهٔ خانه، فهرست کارتابل و «نیازمند اقدام من» از یک قانون مشترک استفاده می‌کنند و دفتر فعال را دنبال می‌کنند: سرویس تازهٔ `asoud_erp/services/open_tasks.py` WHERE مشترک (`where_clause`) و شمارش (`count`) را می‌سازد و هر دو endpoint از آن استفاده می‌کنند. یک وظیفهٔ باز فقط وقتی شمرده می‌شود که هنوز به کاربر ارجاع شده باشد، هنوز `Open` باشد، در دامنهٔ دسترسی دستور (directive) کارتابل دیده شود و (در دامنهٔ یک دفتر) متعلق به همان دفتر باشد؛ علاوه بر این، اگر کاربر دیگر در فهرست مسئولان مجاز مرحله نباشد (نقش/واحد/دسترسی دفتر را پس از ارجاع از دست داده باشد) آن وظیفه قابل اقدام نیست و شمرده نمی‌شود (D-07). وظایف انجام‌شده، لغوشده و واگذارشده هرگز شمرده نمی‌شوند. شمارندهٔ «نیازمند اقدام» یک شمارندهٔ **وظیفه** است، نه درخواست: یک درخواست با سه وظیفهٔ قابل‌اقدام برای یک کاربر، ۳ شمرده می‌شود. شمارنده‌ها هنگام خواندن از همان پرس‌وجو محاسبه می‌شوند و هرگز کش نمی‌شوند، پس پس از اقدام/واگذاری/لغو/تغییر دفتر به‌روز می‌مانند.
  - `list_my_workflow_tasks` و `get_home_summary` یک دامنهٔ دفتر اختیاری می‌گیرند: `company=<دفتر>` (دفتر وظیفه = شرکت گردش‌کار نمونهٔ آن؛ `task → instance → workflow_definition → company`) که دفتر غیرمجاز با خطای دسترسی موجود رد می‌شود (هرگز بی‌صدا نادیده گرفته نمی‌شود)، `all_offices=1` (همهٔ دفاتر مجاز)، و در نبود هر دو همهٔ دفاتر مجاز (سازگار با عقب؛ کلاینت Flutter دفتر فعال را صریح می‌فرستد). کلیدهای موجود (`my_open_tasks`، `meta.total`) تغییر نکرده‌اند.
  - آزمون‌های pure در `asoud_erp/tests/test_open_tasks.py` (شکل SQL با پارامترهای نام‌دار، زیرپرس‌جوی دفتر، قاعدهٔ دسترسی directive، و فیلتر قابلیت‌اقدام Python شامل مرحلهٔ بدون `assignment_rule` و مرحلهٔ خراب) و ماژول یکپارچه‌سازی `asoud_erp/integration_tests/test_open_tasks_scope.py` (دو شرکت، کاربر با دسترسی به هر دو و به یکی، رد شدن انجام‌شده/لغوشده/واگذارشده/ازدست‌داده‌دسترسی، هم‌خوانی شمارندهٔ خانه با `meta.total` فهرست، کاهش شمارنده پس از تکمیل، «یک درخواست سه وظیفه = ۳»، و رد دفتر غیرمجاز) که فقط در CI اجرا می‌شود. `docs/api/manifest.json` بازتولید شد (دو پارامتر تازه). بدون تغییر schema، بدون migration.
- گردش‌کار — وظیفهٔ بررسی منابع انسانی برای درخواست‌های `Needs Review` (B-05): درخواست اضافه‌کار یا اصلاح ترددی که پس از تأیید نهایی به `Needs Review` می‌رسد، دیگر بدون مسئول نمی‌ماند. هنگام `needs_review` برای این دو نوع، دیسپچر تأیید (`request_native_documents.dispatch`) یک وظیفهٔ پیگیری «بررسی منابع انسانی» برای اولین کارمند فعال HR Manager که شرکت درخواست آن را می‌پذیرد (`company_access` مرجع است) می‌سازد — هرگز برای خودِ درخواست‌دهنده — در همان savepoint نوشتن وضعیت (خطا هر دو را بازمی‌گرداند). اگر چنین کاربری نباشد، وظیفهٔ بدون مسئول ساخته نمی‌شود: وضعیت `Needs Review` می‌ماند، پیام فارسی «کارمند منابع انسانی برای این شرکت تعیین نشده است؛ پس از تعیین، دوباره تلاش کنید.» به `native_error` افزوده می‌شود (دلیل اصلی حفظ می‌شود) و اعلان‌ها مثل قبل ارسال می‌شوند؛ endpoint تلاش مجدد (`create_native_document`) پس از تعیین کارمند، وظیفه را می‌سازد و پیام را حذف می‌کند. ثبت نتیجه از طریق endpoint جدید `request_followup.record_hr_review` (نقش HR Manager + محدودهٔ شرکت): وظیفه بسته می‌شود (Completed/Rejected)، ردیف فعالیت روی نمونهٔ گردش‌کار ثبت می‌شود و درخواست همچنان `Needs Review` می‌ماند (تأیید گردش‌کار نتیجهٔ عملیاتی نیست). `get_request.execution.hr_review` سه حالت را جدا می‌کند: خالی (وظیفه‌ای نیست)، `pending` (وظیفه باز) و `reviewed` (وظیفه بسته)؛ ثبت نتیجهٔ بررسی هرگز `Created` نمی‌سازد و وظیفهٔ بسته از شمارندهٔ «نیازمند اقدام» خارج می‌شود. هیچ سند مالی، اضافه‌کار یا Employee Checkin برای موارد `needs_review` ساخته نمی‌شود؛ مواردی که قبلاً خودکار check-in می‌ساختند (missing_entry/missing_exit) بدون تغییرند. آزمون‌های pure در `asoud_erp/tests/test_hr_review_task.py` و ماژول یکپارچه‌سازی `test_hr_review_task` (فقط CI). بدون تغییر schema، بدون migration.
- پوشش رگرسیون فاز C (سناریوی ۷): سه ماژول یکپارچه‌سازی جدید در `asoud_erp/integration_tests/test_phase_c_regression.py` (فقط CI) که سه خلأ پوشش‌دهی را می‌بندند که در ماتریس `c6-be-regression-matrix.md` ثبت شده‌اند: (۱) ناموفق بودن ثبت نتیجهٔ نهایی — وقتی خطای executor فارسی نباشد، `dispatch` پیام جایگزین فارسی «ایجاد سند انجام نشد؛ تنظیمات و اطلاعات فرم را بررسی کنید.» را در `native_error` می‌نویسد و تأیید حفظ می‌شود؛ (۲) جلوگیری از ثبت تکراری — سند بومیِ ناموفق پس از رفع علت، با فراخوانی مستقیم `dispatch` دقیقاً یک‌بار ساخته می‌شود و فراخوانی دوم سند دوم نمی‌سازد؛ (۳) نمایش پیام خطای معتبر — عمل نامعتبر وظیفه و عملِ مجاز‌نشدن برای مرحله با همان متن فارسی (`عمل وظیفهٔ گردش‌کار نامعتبر است` / `این عمل برای این مرحلهٔ گردش‌کار مجاز نیست`) رد می‌شوند و تغییری در وضعیت نمی‌دهند. فقط فایل‌های تست و فهرست CI؛ بدون تغییر کد محصول، بدون تغییر schema، بدون migration.
- فرم‌ها — «فقط ثبت فرم» (`RecordOnly`) از این‌به‌بعد یک روش اتصال معتبر است (F-3): سازندهٔ فرم و سازندهٔ گردش‌کار مستقل‌اند؛ یک فرم درخواست بدون گردش‌کار قابل ساخت و استفاده است و کاربر مجاز می‌تواند بعداً همان فرم را به یک گردش‌کار موجود وصل کند (انتشار نسخهٔ جدید با `Fixed`/`Conditional`)؛ هیچ گردش‌کاری به ده فرم پیش‌فرض HR یا دفاتر تحمیل نمی‌شود و تنظیمات کاربر، اجراها و نسخه‌های قبلی بازنویسی نمی‌شوند. ردّ قبلیِ `require_record_only_policy` (پیام «فقط ثبت فرم هنوز مجاز نیست…») حذف شد؛ همهٔ بقیهٔ اعتبارسنجی‌ها و محافظت `workflow_submission_source` (که شروع گردش‌کار از روی یک ثبت `RecordOnly` را رد می‌کند) حفظ شدند. یک ثبت `RecordOnly` هرگز executor یا سند بومی/حضور/حقوق را اجرا نمی‌کند (نه instance و نه درخواست دارد، پس `dispatch` هرگز فراخوانی نمی‌شود). آزمون‌های pure در `asoud_erp/tests/test_request_workflow_mode.py` و `asoud_erp/tests/test_hr_forms_standalone.py` (هر ده فرم HR به‌صورت مستقل و با `Fixed`/`Conditional` معتبر است و نگاشت پارامترهای executor قابل تنظیم است) و ماژول یکپارچه‌سازی `test_form_standalone_optional_workflow` (فقط CI). بدون تغییر schema، بدون migration.

- دیتای دمو — اتصال `Employee.user_id` در هر اجرای seed: در اجرای seed که همهٔ کاربران دمو از قبل وجود داشتند، حلقهٔ اتصال `Employee.user_id` به ایمیل کاربرها اجرا نمی‌شد (زیرا بلافاصله پس از ساخت کاربران، در صورت ساخت هیچ کاربری، تابع برمی‌گشت)؛ در نتیجه کاربر HR دمو به‌دلیل شکست fallback کارمند در `company_access()` پیام «دسترسی به دفتر تعیین نشده» می‌دید. اکنون اتصال در هر اجرا انجام می‌شود (فقط در صورت نادرست بودن ذخیره می‌شود؛ `create_user_permission = 0` مثل قبل) و رفتار بقیهٔ seed و مقادیر بازگشتی بدون تغییر است. آزمون‌های pure در `asoud_erp/tests/test_demo_seed.py` و یک ادعا در ماژول یکپارچه‌سازی `test_demo_seed` (فقط CI). بدون تغییر schema، بدون migration؛ با اجرای دوبارهٔ seed روی سایت دمو، دسترسی کاربر HR برقرار می‌شود.

- Machine-readable API contract: a new read-only endpoint `api_contract.manifest()` (any signed-in user; it lists methods and their schema, never business data) and a committed `docs/api/manifest.json`, both built by the pure `asoud_erp/services/api_manifest.py` from the `api/v1` source AST plus the classification registry. Each method carries its read/write kind, an `effectful` flag (from `registry.is_impactful`), a `pilot` flag (the 16-method pilot set), HTTP methods and a parameter schema. The 391 entries are generated, not hand-written; guest and the outbox protocol method are excluded. `scripts/gen_api_manifest.py` regenerates the file and a stale-manifest guard test fails (with the regeneration command in the message) when the committed file drifts from a fresh build. No schema change, no migration.

- Structured errors (additive): `responses.failure(code, message, *, retryable=None, field=None, hint=None)` now accepts three optional keys that appear in the `error` object only when given, so the `ok/data/meta/error` envelope and existing callers are unchanged. `retryable` is a caller decision derived only from the status class (429 / 5xx / `REQUEST_IN_PROGRESS`), never from the message text. The two shared guards now set a stable `title` code that reaches the client via `_server_messages[0].title`: `require_roles` → `ROLE_REQUIRED`, `require_company` → `COMPANY_ACCESS_DENIED`. `docs/api/errors.md` documents both channels and the HTTP/`exc_type`/`title` table. No schema change, no migration.

- Method classification registry: a new pure module `asoud_erp/api/v1/registry.py` is now the single place that classifies every whitelisted `api/v1` method as read or write and decides whether the offline outbox (`sync.execute_mutation`) may queue it. `sync._is_mutation` now reads from the registry instead of a separate prefix/exact-name list, so the outbox and the classification cannot drift. A new AST test (`asoud_erp/tests/test_api_registry.py::test_every_whitelisted_method_is_classified`) walks every `api/v1` module and fails CI the moment a new whitelisted method is added with a name that matches no rule and no explicit entry. Behaviour is unchanged except the F-1 fix above; the one known read/write disagreement (`hr.save_report` — a write the Flutter client still treats as read-only) is documented in `docs/api/registry.md` and left for the Flutter side. No schema change, no migration.

- Fix «ابطال سند»/«صدور مجدد» failing on every call (online and offline): the app queues `workflow_request.void_native_document` and `workflow_request.reissue_native_document` through `sync.execute_mutation`, but neither verb carried a write prefix, so the server answered `METHOD_NOT_ALLOWED`. Both names are now accepted by exact name in the sync allow-list. No schema change, no migration.
- گردش‌کار — `request_id` برای شروع غیر-configured (F-7): فعالیت `Workflow Started` از این‌به‌بعد برای شروع غیر-configured هم زمانی که `request_id` داده شود ثبت می‌شود تا جست‌وجوی شروع تکراری کار کند؛ شروع غیر-configured بدون `request_id` همچنان فعالیت نمی‌نویسد (رفتار فراخوان‌های موجود بدون تغییر است). سیاست در `services/workflow_start_policy.should_record_start_activity` (pure)؛ آزمون pure و آزمون integration در `asoud_erp/integration_tests/test_workflow_completion_guard.py` (فقط CI).

- گردش‌کار — ثبت نتیجهٔ نهایی اسناد تخصصی منابع انسانی (F-4): نهایی‌سازی/صدور پنج سند (قرارداد، گواهی اشتغال، معرفی‌نامه، حکم استخدام، حکم تغییر حقوق) هنگام `Completed` شدن گردش‌کار از این‌به‌بعد در یک savepoint اجرا می‌شود؛ در صورت خطا، تغییرات بازمی‌گردند، سند در وضعیت ناموفق ثبت می‌شود (با دلیل فارسی در `failure_reason`)، خطا در Error Log ثبت می‌شود و خود تأیید حفظ می‌گردد. این محافظت با مسیر بومی درخواست‌ها (`dispatch_native_document`) در یک سرویس مشترک (`services/completion_guard.py`) پیاده شده تا مکانیزم دوم ساخته نشود. آزمون‌های pure برای سرویس مشترک و اتصال واقعی `on_instance_update` (با docهای ساختگی) افزوده شد؛ آزمون integration در `asoud_erp/integration_tests/test_workflow_completion_guard.py` (فقط CI).
- E-07 (سمت سرور): endpoint تلاش مجدد `create_native_document` برای `native_status = Failed` از قبل موجود بود؛ در `docs/api/request_templates.md` مستند شد. دکمهٔ اپ (سمت کلاینت) در این کار نیست.
- ممیزی امنیتی: فیلد اختیاری `agent` به DocType `ASOUD Security Audit` افزوده شد و `security_audit.record(..., agent=...)` مقدار آن را می‌گیرد؛ `actor` همچنان حساب عامل (principal) است. بدون `agent` رفتار دقیقاً مثل قبل است (فیلد خالی می‌ماند) و ردیف‌های موجود دست‌نخورده می‌مانند. این تغییر فقط افزودنی است: هیچ کلید، نوع یا معنای HTTP موجودی تغییر نمی‌کند. آزمون pure در `asoud_erp/tests/test_security_audit_agent.py` و ماژول یکپارچه‌سازی `test_security_audit_agent` (فقط در CI) افزوده شد. **تغییر DocType:** فیلد جدید `agent` هنگام استقرار با `bench migrate` اعمال می‌شود (در این تحویل اجرا نشده است).
- دستیار هوشمند (لایهٔ LLM): لایهٔ تازهٔ سمت مدل برای دستیار داخل‌برنامه روی API خصوصی Gemloy (Gemma 4 26B 4-bit، قالب سیم‌بندی Anthropic) ساخته شد — فقط فایل‌های تازه، بدون endpoint و بدون فراخوانی زنده. `asoud_erp/services/ai/gemloy_client.py` یک کلاینت کوچک با کتابخانهٔ استاندارد (`urllib`) است که آدرس و کلید را از کلیدهای تنظیمات سایت `gemloy_base_url` و `gemloy_api_key` می‌خواند (هرگز سخت‌کد، لاگ یا در خطا/ممیزی نیست؛ اگر نباشد خطای فارسی «دستیار هوشمند پیکربندی نشده است» می‌دهد)، فقط روی 429 `rate_limit_error`/529 با `Retry-After` تکرار می‌کند و هرگز روی `quota_exceeded_error`، هدر `request-id` و timeout دارد. `tool_catalog.py` یک کاتالوگ پایلوت از ۱۰ ابزار فقط‌خواندنی (هرکدام یک متد whitelisted واقعی زیر `asoud_erp.api.v1.*` با فیلد `risk: "read"`) است که آزمون آن را با متدهای واقعی و `_is_mutation` در `sync.py` می‌سنجد. `orchestrator.py` حلقهٔ ابزار با سقف‌های سخت (حداکثر ۵ فراخوانی ابزار در هر نوبت، سقف `max_tokens`، بودجهٔ زمان، تکرار همان ابزار با همان آرگومان‌ها = توقف با پیام فارسی)، ماسک پیش‌فرض فیلدهای حساس (هر کلیدی که شامل یکی از ریشه‌های کد ملی، بانک/IBAN، حقوق، حقوق/مزد، موبایل/تلفن، آدرس/کدپستی، تاریخ تولد، پاسپورت، ایمیل، نام پدر، اضطراری، مالیات یا بیمه باشد — پیش‌فرض محافظه‌کارانه و قابل‌تنظیم) و بریدن خروجی ابزار (حداکثر ~۶k توکن) است؛ ابزارها فقط در نشست کاربر اصلی اجرا می‌شوند (بدون ارتقای دسترسی). نوبت پاسخ با `max_tokens` بزرگ‌تر (۲۰۴۸) اجرا می‌شود چون توکن‌های استدلال داخل `max_tokens` می‌شمارند؛ اگر پاسخ روی `max_tokens` بدون متن متوقف شود، پیام فارسی «پاسخ کامل نشد؛ لطفاً دوباره بپرسید.» به‌جای رشتهٔ خالی داده می‌شود. آزمون‌های pure با ترنسپورت و executor جعلی، یک ماژول integration برای سایت واقعی، و `scripts/ai_smoke.py` دستی (فقط وقتی کلید در تنظیمات باشد) افزوده شد. مستندات: `docs/api/ai_assistant.md`. بدون تغییر schema، بدون migration، بدون endpoint.
- جزئیات وظیفهٔ گردش‌کار: سوابق (`history`) پاسخ `get_workflow_task` اکنون دقیقاً مثل سوابق `get_workflow_instance` است؛ هر ردیف به‌صورت افزایشی `actor_name` (نام کامل عامل، در نبود رکورد کاربر همان مقدار خام عامل) و خطوط تغییر `before`/`after`/`labels` (ستون خام `change_json` هرگز برنمی‌گردد) را می‌گیرد. سیاست PA-055 هم اعمال می‌شود: نمایندهٔ MASKED فقط ردیف‌های خودش را می‌بیند و نظر یا خطوط تغییر عامل دیگر را نمی‌بیند. همچنین هر مقدار `document` (بافت سند مرجع و وظیفهٔ تأیید دریافت) به‌صورت افزایشی `fieldtype` (نوع فیلد فرم، مثلاً `Data`/`Attach`/`Attach Image`/`Signature`) را دارد؛ در نبود تعریف فیلد این کلید حذف می‌شود. کلیدهای موجود تغییر نکرده‌اند. بدون تغییر schema و بدون migration.
  - تست‌های خالص جدید در `asoud_erp/tests/test_workflow_task_detail_history.py` (نام عامل، خطوط تغییر، سیاست MASKED، عامل ناشناخته و سقف سوابق) و تست یکپارچهٔ جدید `asoud_erp/integration_tests/test_workflow_task_detail.py` (نمایندهٔ FULL و MASKED و `fieldtype` فیلد Attach) که فقط در CI اجرا می‌شود.

- Employment contract print/prepare: the clause renderer no longer silently drops missing or unknown `{{group.field}}` tokens. A known field with no value and an unknown (legacy) token now render a neutral placeholder (`—`) instead of an empty string, and the technical key never appears in the rendered text or print. `prepare_contract` additively reports `missing_fields` (Persian titles of known fields with no value) and `unknown_tokens` (raw unknown keys) so the designer sees what is empty or legacy; existing response keys are unchanged. `save_contract_draft` uses the same renderer so the stored snapshot and draft print keep the placeholder rather than a silent gap. Issued documents are read from the stored snapshot (not re-rendered), so already-issued contracts are byte-identical.
  - Fix (F1): `save_contract_draft` now builds the `personnel` and `company` render-context groups from the same pure helpers (`build_personnel_context`/`build_company_context`) as `prepare_contract`, so the stored snapshot — and therefore the issued document — no longer blanks identity fields (father's name, national ID, job title, department, …) that the preview shows. The `contract` group (dates, work location) is unchanged.
  - Fix (F2): any `{{...}}` span that is not a known field — including a malformed spelling that does not match the strict token grammar (a space, Persian digits, or nested braces) — is now reported in `unknown_tokens` (raw span text without braces) and replaced with `—`, instead of leaking verbatim into the rendered text and print. Such a span is never resolved.
  - New pure tests in `asoud_erp/tests/test_contract_token_report.py` (including the shared-context, malformed-spelling, and zero/false-value cases). No schema change, no migration.

- Password reset: codes are no longer rejected when the token picked up a default Company (Frappe fills missing Link fields from the global default, so a `password_reset` token issued for a Guest request carried the site's default Company and the activation-only company/employee binding check in `consume()` refused it). The company binding check now applies to activation tokens only. No schema change, no migration; sites with a global default Company were affected.

- Persian reason for the repeated-automatic-activation stop: re-entering an automatic (schema_version 2) stage with the same trigger now raises `REPEATED_ACTIVATION` («ورود دوباره به یک مرحلهٔ خودکار با همان محرک مجاز نیست؛ پیش از تکرار این اقدام یک وظیفهٔ انسانی در مسیر قرار دهید.») instead of the old English sentence. New pure test `asoud_erp/tests/test_automatic_action_loop.py` drives the real `schedule`/`run`/`_finish`/`_activate_stage` on the in-memory fake site (not MariaDB, no real RQ worker; `perform()` and the service identity are stubbed) and pins the bounded loop, the Persian receipt error, the no-Error-route `Failed` instance and the fresh-trigger re-entry. No schema change, no migration.
- Secretariat phase 5.4: store scoped Jalali period settings, protect shared symbols and record native history without allocating numbers.

- Secretariat phase 5.3: edit register settings with revision checks, native Version verification and scoped history; enable tracking in existing DocType metadata.

- Secretariat phase 5.2: add online-only register creation and suggestions, with canonical per-parent codes and transactional retries; no schema or numbering changes.

- Add the read-only Secretariat register directory with isolated parent scope and no numbering or creation workflow.

- Add current-office Secretariat coverage editing using the existing Department links and verifiable native Frappe Version history.

- Add office-scoped administrative secretariat memberships with transactional registration and status history; membership does not grant roles or correspondence permissions.

- Secretariat phase 4.1: restrict edits to the current office and record, guard against stale changes and track changes in native Version. No new migration.

- Secretariat phase 3: add read-only details with active-office and document checks. No new migration.

- Secretariat phase 2: validate creation against the current office, allocate codes with the native series, and make retries safe without schema changes.

- Secretariat phase 1: add an office-scoped definition and paginated read-only directory. Initial deployment requires `bench migrate`; no seed records or updates to existing correspondence. Version 1.1 requires the requested office to match the account's current office and adds no schema change. Branch coverage still requires a verified Company link.

- Enable audited personnel representation by default for the main Administrator; keep explicit site opt-out and the secure transport requirement. No migration is needed for this setting change.

- Personnel: allow initial Party Profile before native Employee prerequisites are filled; return office chart job options without assigning positions.

- Office access: extensible DocType permission catalog, guarded deletion of unused office templates, and account invitation delivery to the contact saved on Employee.

- Fix «ورود به دفتر کار» showing «اطلاعات واردشده را بررسی کنید»: the app queues `setup.set_default_office`, but the sync allow-list did not accept the `set_` verb and answered `METHOD_NOT_ALLOWED`. The method is now accepted by exact name. No schema change, no migration.

- Workflow designer phase B: a cycle made only of Condition/System Action stages is refused at activation/validation and stopped at run time (the hop limit is the number of automatic stages in the instance's frozen graph; any task, wait or end breaks the chain), with a Persian error instead of a crash. Routes into the Start stage are refused by `connect_workflow_stages`, activation/validation and the Transition DocType (`save_stage_routes` already did). A multi-approver stage notifies the requester «approved» only when the stage is decided; a partial approval gets its own notice. Task history reads stages from the instance's frozen graph and skips a stage that no longer exists. No schema change, no migration; existing designs on the demo site were checked read-only (none had either shape).

- Shared party form: native master options, changed-value IBAN/card checksum checks, Decimal currency validation, immutable profile office and future-birth-date rejection. Existing global identity/detail-code schema and account/Employee links are deliberately frozen; no common-code migration/backfill. Standalone opening-balance edits are refused because the current profile has no authoritative accounting-period/document link; historical amounts remain intact. Existing personnel/accounting role gates are retained. No tests run for this delivery.
- Extend the existing calendar read adapter with office/user-scoped inbox counts, native meetings and existing HR missions, preserving native source IDs, temporal ranges and independent source warnings. No duplicate operational records, schema changes or production deployment for calendar.

- Add office-bound access templates on the existing Role Definition and native per-account Custom DocPerms; separate account creation from grants and preserve legacy global rows read-only. Add direct-link office denials, explicit profile copying and existing activation delivery. **Local work, not deployed:** requires `bench migrate` for optional profile/assignment fields. Specialist API gates, report/field-detail scope and one-login/multiple-active-Employee support remain open; see `docs/api/access-profiles.md`. Existing companyless permission writes now reject rather than guess an office.

- Align office-card listing and selection with the existing login office scope; respect the remembered office in setup status. Add optional separately validated landline; keep mobile and identity checksum rules. Deployment requires `bench migrate` for the optional landline field. No existing offices, profiles or permissions are rewritten.

- Enforce Fixed request workflow start compatibility in selection and publication. Publish explicit conditional form revisions with existing source bindings atomically, validating ready routes and preserving the previous operational revision on failure/running-instance guards. Refuse direct starts from explicit RecordOnly Request entries before reference reuse; existing executions and Document/legacy behavior are unchanged. No schema migration or production deployment.

- Request form workflow intent is read from the published revision: Fixed never yields to source conditions, Conditional reuses existing routing without a record-only fallback, and absent/empty modes preserve legacy behavior. Explicit RecordOnly is blocked pending an authoritative approval-exemption policy; no blanket exemption is inferred. Existing entries, HR presets, document forms and task inbox remain unchanged. No migration or deployment performed.
- Phase A end-to-end acceptance scenarios (pa-accept): new integration module `asoud_erp/integration_tests/test_phase_a_acceptance.py` (added to the CI loop in `.github/integration-modules.txt`) drives the real request flow the app uses — `create_request`/`get_request`/`update_request`, `complete_workflow_task` (including the user-action `Claim`/`Reassign` path), `save_stage_routes`/`save_stage_settings` — with `frappe.set_user` and two offices (tenancy). It covers: submit → Running instance with one Open task and a notification that carries no confidential value; a two-approval definition completing only after both approvals; reject closing the instance with the reason visible to the requester; return → owner edit → resubmit with the corrected values back at the first approval; reassign (new holder FULL, old holder who acted MASKED, claim-only/never-acted NONE); the office access matrix (other-office HR denied, same-office HR full, ordinary user denied, raw REST FULL-only for a MASKED viewer); confidentiality (masked «محرمانه», confidential file denied, `request.attachment_denied` audit row without the secret); duplicate execution (same `request_id` twice → one request/instance, double approve of the same task refused with no extra activity); the design guard (Active definition + Running instance refuses edits, DB unchanged, both approvals still required); the snapshot backfill patch (consistent legacy instance frozen with the `backfill_live_graph` marker, inconsistent one untouched + one Error Log); the Limited Edit legacy-stage rules; and the `IT` module key saving/loading (the «فناوری اطلاعات» label assert runs only once that change is merged). No production code change.

- Close the PA-055 task-API bypass and restore the office boundary. `get_workflow_task` no longer returns unmasked request values to a previous assignee (MASKED) or a user whose task was Cancelled (NONE): `request_values`, `submitted_form` and `previous_data` are masked for MASKED viewers, a NONE holder is denied with one `task.read_denied` audit row, and the raw request `document_context` dump is skipped. The masked whitelisted runtime gate (`workflow_read_allowed`) allows FULL and MASKED so a previous assignee keeps read access to their own task and the instance history, while the raw REST `has_permission` hook stays FULL-only. `request_level` now returns NONE when `company_access` fails, so the office boundary holds for every caller (not only `request_permission`). No new DocType, migration, or permission change.
- Apply the approved confidential-data policy to workflow participants (PA-055). A new pure service `services/request_access_policy.py` classifies a user's access to a request as `FULL` (owner, current assignee with an `Open` task, or System Manager / HR Manager with company access), `MASKED` (a previous assignee who acted — their task `Completed` or they are the actor of a decision activity), or `NONE` (everyone else, including a user whose shared-claim task was `Cancelled` without acting and a holder reassigned away who never acted). `request_access.request_permission` and `request_query` now grant the raw document read and list **only at FULL**, so a MASKED viewer can no longer read the unmasked `values_json` through raw REST; they read through the masked whitelisted APIs. `workflow_request._detail` masks confidential values and hides confidential files for MASKED viewers, and `get_attachment` denies a MASKED viewer a confidential file. Denied request reads and confidential-file downloads are recorded in `ASOUD Security Audit` (`result="denied"`, `commit=True` so the row survives the `PermissionError` rollback) with no confidential content. `docs/api/forms.md` and `docs/api/workflow-submission-source.md` now state the same policy. No new DocType, migration, or permission change.
- Return the PA-066 Limited Edit notice in the design payload so the app can show it. The app's `frappe_client` unwraps only `data` (meta is dropped) and the fixed app reads `notice` from the design payload (`data.notice`), so `save_stage_settings` now also puts the Persian notice as a top-level `notice` key in the returned `data` (keeping `meta.notice` for meta-aware consumers). The key is absent when there is no notice. No new DocType, field, migration, or permission change.
- Finalize the IT module's Persian title as «فناوری اطلاعات» (PA-054 close-out). The owner approved the label; it is now «فناوری اطلاعات» in every backend place (`services/modules.py` `MODULE_LABELS`, `services/document_templates.py`, `docs/api/workflow-templates.md`, `docs/operations/module-keys-rollback.md`). The technical key stays `IT`. No stored data is rewritten (workflow definitions store the key, not the label). No new DocType, field, migration, or permission change.
- Make the PA-066 Limited Edit protection visible on save. App 0.31.0 normalizes a stored «ویرایش محدود» (Limited Edit) to Edit on load and offers only Read Only / Edit, so it cannot express "the user really picked Edit" versus "the user only changed another setting" — both send `Edit` without `document_access_changed`. When the backend therefore keeps a stored Limited Edit against an unflagged Edit, `save_stage_settings` now returns a Persian notice in the response `meta` («تنظیم «ویرایش محدود» این مرحله حفظ شد؛ برای تغییر آن، اپ را به‌روزرسانی کنید.») so the save is not a silent no-op. Read Only is unambiguous and is applied without a notice. The fixed app (which sends `document_access_changed`) is unaffected. No new DocType, field, migration, or permission change.
- Module-key rollback report and runbook (PA-054). New read-only `services/module_rollback.rollback_report()` returns the count of workflow definitions per module key and the names of the `IT` definitions (the ones that block a sub-v0.18 rollback, since `IT` has no legacy key). New `docs/operations/module-keys-rollback.md` documents the non-destructive rollback: backup first, the reverse SQL map (`Finance`→`Accounting`, `Selling`→`Sales`, `Stock`→`Inventory`, `Admin`→`Support`) applied before starting old code, IT detection and the blocked-while-IT-exists rule, and the full-restore alternative (which loses post-upgrade data). The `IT` label difference («فناوری اطلاعات» in app 0.30 vs «IT و تجهیزات» in backend/app 0.31) is recorded as needing owner approval. Integration test `test_module_rollback` seeds a legacy-key definition, opens/edits/saves it through the API to the canonical key, and confirms rerunning the v0.18 patch deletes nothing. No new DocType, field, migration, or permission change.
- Protect the stored «ویرایش محدود» (Limited Edit) stage access and stop offering it as a new choice (PA-066). On `save_stage_settings` (User Task and Approval stages, including v1 user-action configs) the stored `document_access` is resolved against the incoming one: a stored `Limited Edit` is never silently rewritten to `Edit` by a client that re-sends `Edit` without the change flag (app 0.31.0 rewrites it on save even when the user did not touch the option); a stored `Limited Edit` re-sent is kept; `Limited Edit` is rejected as a *new* choice for a stage that does not already have it («گزینهٔ ویرایش محدود دیگر قابل انتخاب نیست؛ «فقط مشاهده» یا «مشاهده و ویرایش» را انتخاب کنید.»); an explicit change to `Read Only`/`Edit` is saved when the client sends `document_access_changed: true` (never stored in `config_json`). New pure `services/workflow_stage_policy.resolve_document_access` + pytest; integration test `test_workflow_document_access` reads `config_json` from the DB before/after. No new DocType, field, migration, or permission change.
- Guard every workflow graph/config mutation against running instances (PA-015): `save_stage_routes`, `save_stage_settings` (all stage types), `connect_workflow_stages`, `insert_workflow_stage`, `add_workflow_stage`, `add_condition_branch`, `save_start_settings` (legacy path) and the `workflow_paths` removals now call `assert_editable` **under the definition row lock**, so a request started between the check and the write cannot slip through. A design change is refused (existing Persian message) while the workflow is `Active` or has a `Running` instance, and the database is left unchanged. Pure layout (`update_stage_positions`) and presentation text (`update_request_type_info`) stay unguarded because they never affect execution.
- Refuse to start a structurally broken design (PA-015): `start_workflow_instance` re-checks the stored graph under the definition lock and throws `این گردش‌کار معتبر نیست و تا اصلاح طراحی قابل اجرا نیست.` when the new pure `services/workflow_contract.structural_issues` reports breakage. The check mirrors what the runtime (`workflow_runtime._next_stage` and `start_workflow_instance`) can actually follow: one Start + at least one End; the Start stage has an outgoing route (the runtime throws «گردش‌کار مرحلهٔ قابل‌اجرا ندارد.» when it does not); at least one End is reachable from Start (following every route kind the runtime follows — Approve/Reject/Return/Complete/Success/Error and the unlabeled default), so a definition whose transitions can no longer lead from Start to any End (e.g. `save_stage_routes` deleted the route into End) is refused; no route to a stage outside the definition; and every route's `condition_json` parses to a dict. It does NOT require every stage to be reachable from Start, to reach an End, or to have an outgoing route: the runtime only navigates from the current stage (its outgoing routes) or back to a previously-completed stage (Return, which walks the instance's completed tasks, not the transitions), so a stage with no incoming transition (e.g. a User Task that is only a Return target) and a stage reached via an Error route are valid designs. This covers `create_request`, form submission and purchase requests. Saving `Inactive` drafts is unaffected (the check runs only at start, for an `Active` workflow). The check is **runtime-only**: it does not apply the designer's activation rules (`_validate_saved_stage` Start trigger/initiator, or `_validate_saved_routes` route-shape rules), so the system request types (leave/purchase/supply, started through `create_request` with a Start that has no `trigger_type`/`initiator_roles`) and user-edited workflows whose stages use a single unlabeled default route (e.g. a System Action or Approval whose only exit is an unlabeled `Continue` route) still start.
- Backfill graph snapshots for old Running instances (PA-015): new patch `v0_19.backfill_graph_snapshots` freezes the live graph for Running instances with an empty `graph_snapshot_json`, but only when the live graph is still consistent with what the instance already executed (`current_stage` reachable from Start, every touched stage still present). Consistent instances get the snapshot tagged `snapshot_source: "backfill_live_graph"` (readers ignore the extra key); inconsistent ones are left untouched and logged once (`PA-015 snapshot backfill needs review`). Idempotent. **Deployment:** `bench migrate` runs the patch.

- The Calculate Value automatic action can now aggregate one column of a `Table` field of the target record (PA-068). The operation carries `table: {table, column}` and an empty `inputs`; the `method` is the aggregation (`sum`, `average`, `min`, `max` or `count`). At save the table field must exist on the target record and be a `Table`, the column must exist in it, and be numeric for `sum`/`average`/`min`/`max` (Persian errors otherwise). The runtime reuses the form builder's Decimal table aggregation, so the result matches a form formula over that column. The scalar `inputs` shape is unchanged; a `Table` aggregation and scalar inputs are mutually exclusive and a `Table` aggregation cannot use the `formula` method. No new DocType, migration, or permission change.
- Multi-approver decision mode for Approval stages (PA-067): a stage config now accepts `approval_mode` of `Any` (one approver, the legacy default), `All` (every approver) or `Majority` (more than half). The runtime counts Approve decisions per activation round and advances the stage only when the mode is met; a Reject or Return still cancels the whole stage. A missing or unknown value keeps the old `All` behaviour, so existing configs are unchanged. New pure service `services/workflow_approval_quorum.py`; `save_stage_settings` rejects other values with a Persian error. No new DocType, migration, or permission change.
- Freeze a workflow's stage graph at instance start (PA-015): a new `graph_snapshot_json` field on `ASOUD Workflow Instance` captures every stage and transition of the definition when the instance is created. The runtime now reads routes and stage config from that snapshot when present, falling back to the live rows for old instances that predate the field, so a designer editing a stage's form or deleting a stage/route no longer breaks a running instance (an open task keeps validating against the form it started with, and a route to a since-deleted stage still resolves). New `services/workflow_graph_snapshot.py`. **Deployment:** `bench migrate` to add the `graph_snapshot_json` column; instances started before the migration keep working via the live-row fallback.
- A request form bound to a workflow can now map its `File`, `Image` and `Signature` fields to a request `Attachment` field (PA-049). At submission the file the user uploaded is transferred to the request through the standard attachment path (the request owns a private copy) and the request field references it, instead of the previous hard rejection. A form file field must map to an `Attachment` request field; a `Table` column of a file type still cannot be mapped to a workflow. No new DocType, migration, or permission change.
- `copy_form` now copies a published form of any kind (`Stage`, `Request` or `Document`) into a new company-owned form of the same kind, instead of only `Stage` forms (PA-070). The source form and its revisions are never changed; a form without an active revision is still rejected. No new DocType, migration, or permission change.
- The Calculate Value automatic action now supports `min`, `max`, `average` and `count` in addition to `sum` and `formula` (PA-068). `min`/`max` are scalar over the mapped numeric inputs; `average` and `count` reuse the form builder's single-column table aggregation (the form engine has no scalar form of those two). `normalize_action` accepts the new methods and the runtime routes each through the shared Decimal evaluator. No new DocType, migration, or permission change.
- Add the standard payroll/attendance documents to the HR workflow module (PA-050): `MODULE_DOCTYPES["HR"]` now also targets Employee Advance, Asset Movement, Shift Request, Salary Slip and Attendance (alongside Leave Application and Job Applicant), so a workflow can be created on these native HRMS records. `MODULE_DOCTYPES` is centralized in `services/modules.py` (the single module vocabulary). No new DocType or migration.
- Widen the automatic-action engine to the standard commercial documents (PA-048): the `DOCUMENTS` allowlist in `services/automatic_action_metadata.py` is now derived from `TARGET_FIELDS` (the single source of truth), so a workflow targeting Sales Order, Purchase Order, Stock Entry or Issue is no longer blocked from automatic execution. No new DocType or migration.
- Fill the empty document-template modules with standard ERPNext documents (PA-069): `Selling` → Sales Order, `Stock` → Stock Entry, `Admin` → Issue, `Purchase` → Purchase Order (now enabled), and `HR`/`IT` list Salary Slip, Attendance, Employee Advance and Asset Movement as "coming soon" (`enabled: false`). New `TARGET_FIELDS` + `build_document` branches for the enabled documents; Sales Order / Purchase Order / Stock Entry are priced and typed by ERPNext's own controller on insert (mirroring the in-repo `selling`/`buying`/`stock` creation functions). `Customer`/`Supplier` added to the link-options endpoint. No new DocType or migration.
- Unify the module vocabulary (PA-054): one canonical set of module keys (`Finance`, `Purchase`, `Selling`, `Stock`, `HR`, `Admin`, `IT`) in a new `services/modules.py`, shared by workflow definitions and document templates. `create_workflow_draft`/`update_request_type_info` accept the legacy workflow keys (`Accounting`/`Sales`/`Inventory`/`Support`) and normalize them; the read path maps stored legacy keys to canonical so old workflows still load. `ASOUD Workflow Definition.module_key` Select options updated to the canonical set. **Deployment:** `bench migrate` (new patch `v0_18.normalize_module_keys` rewrites stored legacy keys).
- Restore native document issuance for a request whose workflow has no approval stage and completes during submission (PA-027 kept the call only for that case), and show a Persian error for a damaged PDF workflow attachment.
- Persian workflow error messages (PA-047): every hardcoded user-facing `frappe.throw` in `api/v1/workflow.py`, `workflow_request.py` and `workflow_runtime.py` is now a Persian sentence stating the reason (e.g. `عنوان گردش‌کار باید دست‌کم ۳ نویسه باشد` instead of `Workflow title must contain at least 3 characters`). Exception types are unchanged. Notification titles and activity labels that the app matches on by exact English text (`New workflow task:`, `Workflow request approved`, …) are intentionally left unchanged; see the report. No new DocType, migration, or permission change.
- Align the User Task stage title with the app (PA-063): `STAGE_TITLES["User Task"]` in `api/v1/workflow.py` is now `بررسی یا ویرایش سند`, matching the app's `workflowStageVisual` canvas label, so a freshly inserted stage shows the same name as the designer canvas. No new DocType, migration, or permission change.
- A Conditional start route now requires a Condition gate immediately after Start when saved on an already-Active workflow. Drafts may still be saved before the gate exists (activation is guarded by `require_activation_ready`), but `save_start_settings`/`validate_selection` no longer let an Active workflow be switched to Conditional without a gate, which previously made every submission fail at runtime with a 500. New read-only `workflow_submission_source.conditional_gate` helper. No new DocType, migration or permission change.
- Start-settings edits are no longer fully blocked while a workflow instance is Running. Only structural changes (trigger type, bound form, or routing mode) are refused until running instances finish; metadata-only changes (initiator roles, manager-restart flag) now update the Start config without rebinding the source, so an admin can add a role for new staff on a live workflow. No new DocType, migration or permission change.
- Remove the premature `dispatch_native_document` call from `forms._submit_form`: native document issuance now happens only through the `ASOUD Workflow Instance` `on_update` hook when the instance transitions to `Completed` (plus the existing manual retry endpoint). The first submission no longer runs useless dispatch queries or logs misleading errors while the instance is still Running. No new DocType, migration or permission change.
- Form submission no longer blocks when a form has only `Available` workflow bindings and no default: `choose_route` now returns `None` (the form is saved as an ordinary record, no workflow instance) instead of raising a routing error, matching the documented contract that Available designs do not compete with the default. A non-matching Conditional is still reported as a Persian routing error. No new DocType, migration or permission change.
- Workflow form routing no longer takes `FOR UPDATE` locks on every bound definition and up to 40k stage rows on each form submission. `route()` reads the bound definitions and their stage configs without row locks; the correctness the locks protected (a concurrent design change racing a submission) is still enforced because design changes are serialized by `bind()` and instance creation by `start_workflow_instance`. No new DocType, migration or permission change.
- Stop timeline growth from draft saves (PA-060): `save_workflow_task_draft` keeps one `Draft Saved` activity per task and refreshes its time and actor on later saves instead of inserting a row per click. No new DocType or migration.
- Keep the previous answer when a user action is returned (PA-023): a re-activated version-1 user-action stage now opens with the newest earlier answer of the same stage as its draft (`workflow_history.carried_draft`), limited to fields of the current schema; sensitive fields and attachments are not copied. First visits still start empty. No new DocType or migration.
- Raise the shared-queue assignee cap (PA-031): `workflow_user_action.users_for` no longer rejects a role with more than 200 raw holders; the cap (default 1000, site config `asoud_workflow_max_assignees`) now applies to the final company/form/reference-authorised list. Form-department lookup and escalation candidates are no longer truncated at 201 rows. No new DocType or migration; new optional site config key `asoud_workflow_max_assignees`.
- Make overdue reassignment deterministic (PA-030): `_users_for_roles` returns users sorted by name, so `reassign_on_overdue` always picks the same first escalation user instead of the last-modified one. No new DocType or migration.
- Fix cross-company task leak (PA-013): legacy Role/escalation assignment (`_users_for_stage`, `process_workflow_deadlines`) now keeps only role holders that `company_access` accepts for the workflow company; no company means no assignee. The Has Role read is only a prefilter. No new DocType or migration.
- Fix Approval self-approval deadlock (PA-008): an Approval stage whose only candidate is the request initiator now falls back to the escalation roles (never the initiator); if nobody independent exists the stage fails with a Persian error and the transition rolls back, instead of leaving an Open task nobody can complete. Logic in `services/workflow_task_assignment.py`. No new DocType or migration.
- Fix workflow Return to the previous stage (PA-003): `select_return_stage` now also accepts an Approval stage that collected a supplementary form, so a second consecutive approval can return to the first instead of failing with "no previous editable user task". No new DocType or migration.
- New batch endpoint `get_workflow_instance_summaries(names)` for the cartable (PA-032): accepts a list (or JSON string) of at most 100 instance names, checks each with the same per-instance access rule as `get_workflow_instance`, and returns only the accessible summaries (inaccessible or unknown instances are omitted). This replaces the client's per-instance `get_workflow_instance` loop. No new DocType, migration, or permission change.
- Task attachments on a workflow that references a standard ERPNext document (e.g. Purchase Order) are now readable by anyone who has native read permission on that document, instead of always being denied. `workflow_record_permission` delegates to `frappe.has_permission(reference_doctype, 'read', reference_name)` for standard reference DocTypes (a missing `reference_name` is denied). No new DocType, migration, or permission change.
- A user who already acted on a workflow instance (an `ASOUD Workflow Activity` row with their actor) keeps read access to its detail and history even after a task was reassigned away from them, instead of being locked out with a permission error. `_assert_instance_access` now also grants access on prior participation. No new DocType, migration, or permission change.
- `upload_workflow_attachment` now verifies the file's actual bytes (magic numbers) against its extension before storing it, so a payload cannot be smuggled in behind a harmless name (e.g. a PNG saved as `.pdf`). A mismatch is refused with a Persian error. No new DocType, migration, or permission change.
- The cartable list endpoints (`list_my_workflow_tasks`, `list_my_workflow_instances`, `list_my_workflow_notifications`) now reject a guest (no signed-in account) at the controller entry with a Persian permission error, instead of relying only on the SQL `for_user`/`assigned_to` filter. A signed-in user is unaffected. No new DocType, migration, or permission change.
- Workflow history reads are now bounded: `get_workflow_task` and `get_workflow_instance` read at most the newest 200 `ASOUD Workflow Activity` rows (newest-first, returned oldest-first for the timeline) instead of every row of a long-running process, so a long history no longer loads unbounded rows into memory. No new DocType, migration, or permission change.
- The hourly `process_workflow_deadlines` job no longer loads every open task into memory: due tasks are now walked in bounded keyset pages (500 per page, ordered by name) instead of one unbounded `limit_page_length=0` read, so a single run never pulls the whole task table while processing the same set of tasks with the same per-task savepoint behaviour. No new DocType, migration, or permission change.
- Workflow task completion is now idempotent over a network retry: `complete_workflow_task` accepts an optional `request_id` (validated like the start endpoint's). The id is stored on the completion activity's `change_json`; if the client re-sends the same `request_id` after the decision was already applied, the server returns the stored result instead of throwing "task already completed". A different or missing `request_id` on a completed task is still rejected. No new DocType, migration, or permission change.
- Docs: `docs/api/workflow-submission-source.md` no longer contradicts `forms.md` on the confidential-field policy. It now states that an assigned task user (a participant of the instance) sees sensitive values and attachment URLs in the read-only snapshot, matching the code (`workflow_request._detail`) and its tests. No code change.

- Workflow draft title: `create_workflow_draft` now names the auto-created Start stage `شروع فرایند` (Persian) instead of the English `Start`, matching the other stage titles. No new DocType, migration, or permission change.

- Workflow deletion audit: `delete_workflow` now writes an `ASOUD Security Audit` row (`workflow.definition.deleted`, actor, target, company, workflow code/title) inside the same savepoint as the deletion, so a failed audit rolls the deletion back. No new DocType, migration, or permission change.

- Workflow metadata scope: `update_request_type_info` now enforces company scope (`require_company`) and native definition write permission before saving presentation metadata. The integration test proves the cross-office edit (the DocType has no User Permission on Company, so the global write role alone previously let a foreign manager edit the definition). No new DocType, migration, or permission change.

- Workflow canvas scope: `update_stage_positions` now enforces company scope (`require_company`) and native definition write permission before persisting coordinates, so a manager of another company can no longer move the canvas of a foreign definition. No new DocType, migration, or permission change.

- Workflow designer guard: `add_workflow_stage` and `connect_workflow_stages` now call the central `assert_editable` guard, so a stage cannot be added and a route cannot be drawn while the definition is Active or has a Running instance, for every stage type (previously only Condition sources were guarded). No new DocType, migration, or permission change.
- Wait past-date policy: a past due date under the `Error` policy is a business condition, not a technical failure, and is handled by recoverability. A `Recalculate` wait (the only kind that can recover) parks in a new non-terminal `Past` state: the instance stays `Running`, the owner is notified in-app, and the wait keeps its past due so the dispatcher re-checks it and resumes once the source date is corrected. Any other wait (Duration, Date, or a `Keep` FormDate) has nothing that would wake it, so it fails the instance with a Persian business reason (the date is in the past and cannot be corrected automatically) and notifies the requester, instead of leaving it `Running` forever. A missing/invalid source date (a technical error) still fails the instance as before. No schema migration or new DocType.

- Automatic-action error route: a failed automatic action may now route to an `End` stage (terminating the process as failed) in addition to a `User Task` (for correction), instead of raising "Invalid automatic action route". Both the runtime `_finish` and the designer save accept an Error route to an `End` stage: the save check in `api/v1/automatic_actions.py` and the matching duplicate in `workflow.save_stage_routes` now allow `User Task` or `End` (any other destination is still refused, with a Persian message). No schema migration or new DocType.

- Automatic-action Update Fields on a submitted `ASOUD Form Entry` is now refused with a Persian reason (entries are immutable) instead of silently dropping the mapped fields (PA-035).

- Automatic-action final failure: when an automatic action fails with no Error route, the requester (`instance.started_by`) is now notified in-app alongside System Managers, with a Persian message explaining the request stopped and to contact the administrator. Previously only System Managers were told, leaving the owner of a stuck request unaware. No schema migration or new DocType.

- Request cancellation: `cancel_request` now also cancels the instance's queued automatic actions (`ASOUD Action Execution` in `Pending` / `Retry Pending`) via a new `automatic_action_runtime.cancel`, so a withdrawn request no longer fires a background action. A receipt already `Running` is left to the worker's own instance-status check. No schema migration or new DocType.

- Workflow route selection: the Persian-to-English route-action translation in `workflow_runtime._next_stage` now applies to every source stage type (User Task, System Action, Approval, ...) instead of only Approval. A route labelled «ادامه» on a multi-route human or system stage now matches the `Complete` action, so the workflow no longer stalls with "no next stage". No schema migration or new DocType.

- Condition date values: a date string whose year falls in the plausible Jalali band (1300–1500) is now converted to Gregorian with the shared Jalali engine instead of being read as a Gregorian year by `date.fromisoformat`. This stops a custom form field storing a Jalali date such as `1403-08-20` from being compared as the year 1403 AD. Native Gregorian dates (year outside the band) are unchanged. No schema migration or new DocType.

- Fix Document form submission idempotency: `forms._submit_form` renamed inner mapping loop variable to `native_key` to avoid shadowing outer sha256 request idempotency hash `key`, resolving UniqueValidationError on repeated or multiple Document form submissions. Add regression tests for multi-submission unique keys and replay idempotency. No new DocType, migration, or permission change.

- Fix shared form submission routing for Document forms: `forms.submit_form` now correctly passes the values dictionary (`source_values(entry)[1]`) instead of the tuple `(schema, result)` to `route()`, resolving AttributeError / HTTP 500 on conditional document form routing. Add integration test coverage for conditional document routing and missing default workflow error handling. No new DocType, migration, or permission change.
- Workflow End outcome visibility: add `end_outcome` (`Completed|Rejected|Cancelled|Stopped` or null) to request detail (`execution` block and top-level detail), request list (`list_my_requests`), and workflow instance detail (`get_workflow_instance`, `list_my_workflow_instances`) payloads read from the terminal `پایان عملیات` activity, allowing clients to distinguish a deliberate `Stopped` end from a technical failure or wait error. No schema migration or new DocType field.

- Wait dispatch polling: `workflow_wait.dispatch` now selects only rows that require work (`wait_due_utc <= now` or `date_change_policy == 'Recalculate'`), preventing premature queue congestion and row locks for far-future waits while keeping keyset paging and index usage intact.

- Align the introduction-letter integration fixture with the existing End contract: valid `Stopped` persists as `Failed` without issuing a letter. Add a separate real-database regression proving that an invalid End outcome rejects submission and rolls back the request/instance while preserving the draft and revision. No runtime change or additional migration.

- End-stage audit: preserve the approved three-field UI and four outcomes. Record an idempotent terminal activity with result message and decision context; map Stopped to existing Failed instead of Cancelled. Lock the instance before legacy human completion and reject late replies/nonterminal activation after completion. Validate real incoming/no outgoing edges and protect active/running End settings. No new DocType, status enum, business write or notification is added. Existing native module lifecycle mappings remain intact; no data rewrite/migration for this End-only change. Restart web/workers together; pair with Flutter's invalid-result and save-error handling. Old histories are unchanged.

- Wait & Scheduling v1: complete the existing Wait stage using Frappe's minute scheduler and existing workflow instance. Add indexed `wait_due_utc` and a pinned wait snapshot (migration required), with duration/calendar-day, local date-time and real form-date sources. Preserve legacy waits until explicit conversion; reject invalid dates, disabled scheduling and missing outputs. Lock and resume once, audit planned/actual times, re-evaluate changed form dates by policy and keep cancelled waits inert. Paired Flutter client required; deploy backend, run `bench --site <site> migrate`, restart web/workers/scheduler, then client. No automatic-action or human-deadline policy change.

- Automatic-action audit: read published source revisions without the legacy first-form requirement; preserve native permission delegation for idempotent request reads; use the existing Decimal formula evaluator; save settings/routes atomically. Published requests reuse the existing form submission/primary-route service. Notification metadata adds scoped real recipient groups and optional titles. Native integration tests cover all seven operations (including a genuine native status transition), published-form idempotency and save rollback. Execution still requires a restricted configured service account.
- Draft path controls: add guarded preview/delete and actor-bound cancellation on existing stages/transitions. Protect shared nodes, concurrent route changes, active definitions and execution history. No new table or engine. Paired client removes the old node chain and sheet by explicit request; native APIs remain backward compatible. See docs/api/workflow-paths.md for interruption limitations.

- Approval output destinations: validate missing nodes and successful End outcomes, preserve decision separation at runtime, and terminate a direct Reject-to-End as Rejected without rewriting the shared End. History-based correction now recognizes modern action-result forms. Existing APIs and stage IDs are retained; no migration or historical rewrite.

- Condition settings: preserve native Select ids/labels, legacy request fields and reference metadata; reuse scoped native master lookups through the existing field catalog. Add comparable Boolean, MultiSelect, DateTime and Time values to the same evaluator; exact number/range behavior and legacy rules remain intact. Sample tests distinguish errors from False and stay side-effect-free. Requester-unit resolution is now restricted to the workflow company and active Employee. No schema migration or canvas changes; deploy with the paired client.

- Approval settings: reuse one destination-sheet contract, reject non-preceding correction destinations and backward approvals before changing any route. Runtime mandatory reasons for Reject/Return and legacy `comment_required` remain unchanged; no schema migration or historical rewrite. Real-site and HTTP regression coverage verifies save/reload and comment policy.

- Shared submitted forms: multiple independent definitions may reference one published form without copying it. One explicit/legacy default and existing v2 entry-condition gates select one primary route; ambiguous matches roll back the submit. Existing draft/template APIs optionally save Start atomically; preflight validates published-source access before creation. Pending placeholder Manual is not a chosen mode in the paired client. No native ERPNext Workflow rule changes, schema migration or history rewrite; deploy backend before client. Existing registered source/start integration and HTTP modules cover the additive contract.

- Workflow route guard: `workflow.save_stage_routes` now refuses a `Return` route whose target is an `End` or `Wait` stage (a return is for correction, not termination), matching the app's route editor. `Reject` -> `End` (the "end as rejected" path) stays allowed. No new DocType, migration or permission change.

- Workflow start traceability: when a start is bound to a record (`reference_name` set), the 'Workflow Started' activity's `change_json` now stores `reference_modified` (the referenced record's `modified` timestamp at start time), so the start event is traceable to the exact version of the submitted request/document. Additive only; no new DocType, field, migration or permission change.

- Workflow user-action result form: a User Task's `result_form` now refuses a form of kind `Stage`. A Stage form is the supplementary-stage concept (bound via `supplementary_form` on Approval stages) and must not be reused as a task result form, which would conflate the two. The refusal is enforced in the result-form loader (`workflow_user_action.form_schema`) at design time and at task completion. No new DocType, migration or permission change.

- Workflow validity check and side-effect-free simulation: new read-only `workflow.validate_workflow` (GET) and `workflow.simulate_workflow` (POST) endpoints. The check reuses the existing readiness engine and adds graph-shape issues (self-loops, no-exit loops, disabled-decision routes, deleted form references); the simulation walks the stored graph with the runtime's route selection (Condition stages take a caller-chosen True/False, never evaluated against data) and writes nothing — it runs in a savepoint that is always rolled back. No new DocType, migration or permission change.

- Approval stages can now be bound to a published ASOUD Form of kind `Stage` (a pinned revision) as a supplementary form: `save_stage_settings` validates the binding (kind, company, not disabled, revision ownership) and stores it with a server-filled title; `get_workflow_task` returns the pinned schema and saved values; `complete_workflow_task`/`save_workflow_task_draft` accept `supplementary_values`, enforce required fields only on Approve, and store them under the reserved `_supplementary` response key per approver. The legacy inline approval form is unchanged. No new DocType, migration or permission change.
- Workflow-stage forms: new ASOUD Form kind `Stage` (فرم مرحله گردش کار) with five trusted defaults (`stage_request_checklist`, `stage_expert_opinion`, `stage_hr_review`, `stage_finance_review`, `stage_operations_review`) shipped in `services/stage_form_presets.json`. `list_forms(kind='Stage')` lists the defaults as virtual rows until `open_builtin` materializes them; `copy_form` (designers only) copies a published stage form without touching the source; `submit_form` rejects stage forms. Optional schema key `usage` (≤40 chars) is additive. `ASOUD Form.kind` gains the `Stage` option — run `bench migrate`.
- Workflow condition runtime: a failing v2 condition now writes its Error Log row with the workflow instance as reference and a deferred insert, so the row survives the request rollback and the admin can see why the condition failed. No migration.

- Condition v2 Text comparisons now normalize Persian text on both sides (unify ي/ى/ك, ZWNJ to space, collapse whitespace, casefold Latin) so Equals/Not Equals/Contains/Not Contains match across spelling and spacing variants; whitespace-only Text values are rejected at save. Number/Date/Select and legacy single-condition configs are unchanged. No migration.

- Condition fields: «اطلاعات سیستم» adds the requester's organisational unit (the requester Employee's department; an undeterminable unit is an evaluation error, never a guess), and catalog entries carry optional `value_source` (user/employee/department), `link_doctype` and `currency` (company default for form-builder Money fields only) so the app can store stable ids. The instance status is not offered (always Running during evaluation). No migration.

- Workflow condition test: new read-only `test_workflow_condition` endpoint evaluates a v2 condition with caller-supplied sample values (same `normalize_group`/`validate_bindings`/`evaluate_group` as save and runtime, per-row plus final result, no writes, savepoint rolled back as a guard); the runtime Condition Activity comment now records the chosen route for both versions and no longer writes the compared field value, so a condition on a sensitive field (e.g. salary) never leaks it. A blank (missing, null or whitespace-only) sample for a row whose operator is not `Is Empty`/`Is Set` is now a row error with a `null` final result instead of being evaluated as an empty value, and a non-object config reports the Persian «تنظیمات شرط معتبر نیست.» No new DocType, migration or permission change.

- Role catalog (`role_management.catalog`) now returns a per-role `completion` state and a `summary` (`roles`, `categories`, `incomplete`, `uncategorized`) for the «مشاهده و تکمیل نقش‌ها» page. A non-system role is incomplete only when it has no base roles and no role-wide read grant; no new DocType, migration or permission change.

- Condition v2 extends the existing workflow JSON and evaluator with typed exact-decimal/date predicates, inclusive ranges and All/Any groups, stable condition IDs, authoritative field bindings and guaranteed prior-action sources. Existing single-condition configs are unchanged. The existing Canvas connection API updates/removes boolean exits without recreating stages; activation rechecks both exits and bindings. No migration or new tables. Deploy backend before the matching client; live instances block condition rewrites. Real-site integration/HTTP tests are registered but require the disposable Frappe bench.

- Backend integration review: demo `force` bypasses developer mode only and never the test/demo site guard; valid language/time zone and unrelated app setup flags are preserved. Workflow API/native deletion share the locked never-run guard, atomically remove owned edit Versions, and retain form/native/execution blockers. Reset batches floating-detail ledger checks, retains native links until deletion, and invalidates older preview tokens (policy v3). Correct invalid reset fixtures and enable real Version creation in deletion regressions. No schema/index/config additions; restart backend/long workers and request fresh reset previews. Bench/HTTP validation remains required.

- Integration CI now runs every API module sequentially and reports all failed modules before failing the job. Correct workflow history/v1-stage fixtures, verify stage/transition edit-history deletion behavior, and isolate hiring-order HR accounts from contract tests. Organization reset tests use a scoped HR manager and enable native Version creation for the history assertion; deadline tests verify notifications, deterministic reassignment, per-item rollback and continued processing. Test/CI changes only; no migration or site configuration changes.
- Setup reset v15 fiscal year compatibility, floating detail cleanup & actionable access blockers: removed deprecated `Global Defaults.current_fiscal_year` read on Fiscal Year reset, included party-derived `ASOUD Floating Detail` records (with no GL entries) in reset scope and deleted them through native link checks before their party profiles, and added `blocking_roles` and `blocking_users` (`access_blockers`) lists to `setup_reset.preview` payload to identify blocking users and custom roles. No schema migration required; deploy backend and restart workers.
- First-office HR lead password feedback: `first_office_setup.create_hr_lead` returns specific Persian feedback from Frappe's native zxcvbn password policy (translated warning and recommendations) instead of a generic message when a temporary password is rejected. Password policy settings remain unchanged. No migration required; restart backend workers.

- Demo seed desk defaults and bootstrap flags: `asoud_erp.demo.seed` sets `desktop:home_page` (`workspace`), missing `System Settings.language` (`fa`) and `time_zone` (`Asia/Tehran`), `setup_complete` (`1`), and marks `is_setup_complete = 1` only for this site’s installed Frappe/ERPNext/HRMS/ASOUD child rows of `Installed Applications` so Desk opens cleanly without a setup-wizard redirect loop. Idempotent across re-runs. No migration required.
- Workflow definition deletion restriction (#47): `delete_workflow` permits deletion only if a workflow definition has never run (no ASOUD Workflow Instance, Task, or Activity referencing it). Unused definitions are deleted along with their stages, transitions, and associated Frappe Version rows inside an atomic transaction savepoint. Running definitions are refused with a Persian ValidationError. TODO soft delete (archive) planned. No migration required; deploy backend.
- Correct workflow integration fixtures: run deadline escalation as the scheduler actor, submit source-bound requests/documents as eligible employee/accountant users, and verify numeric table snapshots against normalized stored strings. Preserve recipient counts, tenant denial and single-native-draft assertions. Clarify the existing form numeric representation; no runtime, migration or site configuration changes.

- Integration CI now runs every API module sequentially and reports all failed modules before failing the job. Correct workflow history/v1-stage fixtures, exercise stage/transition history deletion guards, and isolate hiring-order HR accounts from contract tests. Organization reset tests use a scoped HR manager and enable native Version creation for the history assertion; deadline tests verify notifications, deterministic reassignment, per-item rollback and continued processing. Test/CI changes only; no migration or site configuration changes.

- Organization reset security & workflow start authorization lock: `reset_chart` is restricted to `System Manager` only (`HR Manager` is rejected with `PermissionError`) and writes an atomic `ASOUD Security Audit` row recording positions, occupants and assignment-history entries removed (rolling back with the reset if failed). Workflow `start_workflow_instance` moves definition locking (`for_update=True`) after authorization and permission checks so unauthorized users are rejected without acquiring database locks. No schema migration required; deploy backend and restart workers.

- Organizational structure: explicit company/revision-scoped `reset_chart` waives chart assignment/history deletion blockers only after an authorized request, preserves the previous JSON in native Version history, and leaves native employees, Departments, offices and roles intact. Ordinary deletion protections are unchanged. Matching client clears its scoped drafts/queued chart saves and returns to empty setup. Deploy backend before client; no migration. Native integration and HTTP boundary regressions added to existing registered modules; no production reset performed.

- User actions add report-only completion while preserving old outcome schemas/history, four independent optional capabilities, and manual transfer on the existing task API. Recipient scopes reuse the existing native resolver; instance/task locks, active/company/form checks and native Activity records protect transfer, drafts and files. Original task snapshots/links are omitted when access is disabled; enabling edit does not unlock immutable submitted entries or grant write permissions. Deploy matching client/backend and restart workers; no migration. Regression cases added to the already-registered pure/integration/HTTP modules; not executed at the user's request.

- Additive User Task action v1 on existing APIs: pinned result forms reuse the form renderer/schema validator, formulas/tables/private Files; simple Done/Follow Up/Blocked outcomes persist on native tasks without a second business document. Instance-first locking protects first-claim shared queues and native overdue reassignment; native role/company/form permissions filter recipients, and Activities retain assignment/claim/outcome history. Completed action schemas/configs are preserved; redesign uses independent Pending copies. Existing template catalog optionally includes user designs in the same company. Backend/client deploy together and restart workers; no new DocType or migration. Tests authored/registered but explicitly not executed at the owner's request; static checks only.

- Workflow instance detail adds read-only `can_restart` eligibility for configured native-manager exceptions; runtime rechecks company, original reference authority and duplicate-running protection. No ownership/read permission changes or migration. Paired client exposes explicit restart with a fresh reason and preserves prior execution history.

- Additive v1 Start settings on the existing save_start_settings API: Manual role/reason gates, published-form submission routing owned by Start, explicit legacy source-metadata transfer, and running-instance edit protection. Existing runtime records reason/actor/time, preserves idempotent record replays, and permits explicit closed-record restart only with configured native-manager authority. Legacy execution paths remain unchanged until an explicit v1 save. No schema migration beyond existing source-link fields; deploy backend/client together and restart workers. Bench/HTTP verification required before production use.

- Full setup reset correction: the verified reset worker can delete only its freshly previewed offices' seeded workflow definitions/edit history without weakening ordinary workflow deletion. Execution history and native links still block and roll back all changes. Durable completion includes actor/office scope for safe client cache cleanup; preserves login credentials and other owners' data. No new schema/endpoint; deploy backend and client together, restart long workers, explicitly enable the temporary flag only on a backed-up site. No production reset performed.

- Read-only workflow details: existing design response adds a saved-graph `details_summary` using the same activation checks, grouped into independent stage/exit readiness and Persian issues. No workflow status, permissions, history, schema or activation-rule changes; no migration. Deploy with the matching details-dialog client.

- Workflow card operations: existing status API now validates the saved ASOUD graph instead of requiring an unrelated native Workflow link; native write/company checks and serialized start/delete locks protect status transitions. Existing native deletion rejects system definitions, execution/request history, form/stage references and ordinary native dependencies; only unused owned graph rows and their edit Versions are cleaned atomically. No new endpoint/schema/migration. Deploy/restart backend before matching Flutter. Pure tests pass; real-site/API regressions registered but not run locally (no Frappe/bench).

- Correct office digit-normalization test fixtures to use a valid Persian-digit mobile number under the existing office mobile validation contract; retain ASCII persistence assertions and party landline coverage. No runtime or deployment changes.

- Submitted-form workflow routing replaces the superseded task-form draft: published Request/Document identities are pinned to a workflow, original entries/native documents enter the existing runtime once, and assignees view sanitized read-only data without re-entering forms. Native permission/company checks, revision changes and duplicate routes are guarded. Deployment: `bench migrate` (definition source links/index), restart workers, then matching Flutter.
- Temporary server setup reset: authenticated system administrator, explicit site flag, fresh password/rate limit, owned-office preview, typed confirmation and backup acknowledgment. Password-free tracked background job with transactional durable receipt, write barrier, rollback/native dependency guards, and current administrator credentials preserved. No live reset or tests executed. Enable `asoud_allow_setup_reset` only deliberately on the target site; long queue required, disable after use.

- Workflow template catalog and independent draft copies: native company/permission checks, source revision check, fresh graph identities, inactive unpublished copies and unchanged source history. Deploy/restart this backend before the matching Flutter release; no schema migration. Tests added/registered but not run at the owner's request. Task form embedding remains superseded; submitted-record routing and guarded reset are documented in the newer entries above.

- System request seeding adopts orphan stages/transitions when a deterministic SYS definition is missing, preserving row identities, edited forms/routes and extra tasks; only missing default rows are added. Conflicting ownership or duplicate Starts roll back the repair. CI runs the real-site seed regressions. Deployment: run `bench --site <site> migrate`; no new fields or DocTypes, and no stage deletion or reset.

- FLOW-01: HR User/HR Manager grants are reserved for the system administrator, including composite/global/office role definitions and personnel registration. The permission editor remains System Manager-only. Real-site coverage checks refusal before personnel/account writes and all three administrator grant paths. Deployment: restart workers; no migration.

- Added a single real-site lifecycle matrix for five HR documents and five role/scope cases, including approval, existing numbering, frozen print and replay. Shared role/company/task denials now use Persian PermissionErrors without field details. CI includes the matrix. Deployment: restart workers; no migration.

- First-office HR status and provisioning share a company transaction lock with a three-second wait; busy status raises a Persian pending error instead of a false empty lead. Repeated creation explicitly returns `idempotent_replay: true` and the original username without changing credentials. Deployment: restart workers; no migration.

- All five HR final prints flag missing historical letterhead metadata and render legacy finals without a header; they never load the current header. Hiring finalization now freezes letterhead metadata. Deployment: restart workers; no migration or legacy rewrite.

- Hiring payroll preserves native HRMS effective-date formula previews and adds explicit missing-assignment/component reason codes to immutable payroll rows. Deployment: restart workers; no migration.

- Administrator login hints now require the essential profile before office creation and setup; disabled accounts and temporary passwords retain priority. Existing integration assertions now complete the fiscal/bootstrap prerequisites before expecting home. Deployment: restart workers; no migration.

- First HR lead provisioning returns Persian errors naming missing/duplicate fields and weak temporary passwords, checks native password strength before writes, and accepts omitted optional HTTP arguments for validation. Added real-site coverage to CI. Deployment: restart workers; no schema migration.

- Employment certificate workflow routing: templates support workflow binding; certificate finalization submits to the configured request workflow, tracks real workflow lifecycle events, and allocates official certificate numbering only upon final approval. In the absence of a configured workflow, the direct HR operational issuance policy applies immediately with Jalali date and letterhead snapshotting. No schema migration required; restart backend workers.
- Employment contract workflow finalization, atomic Jalali numbering, introduction letter replay/snapshot lock, Playwright API specs for all five HR documents, and malformed/oversized input validation matrix across document save endpoints. Deployment: restart workers; no migration.

- HR document privacy: hiring/salary-order detail and print mask payroll for HR-only users; certificate reads and retries strip nested payroll values when unauthorized or salary is disabled. HR Manager alone no longer grants certificate payroll access. HTTP privacy coverage is included in the API script (duplicate script key removed). Deployment: restart workers; no migration.

- Certificate updates lock their entry, reject absent/stale revisions and refuse changes to finalized documents or another company’s entry. Deployment: restart workers; no migration.

- Certificate and introduction-letter print rendering escapes literal clause text and certificate metadata. Deployment: restart workers; existing frozen HTML requires a separate explicit migration.

- First-office input validation imports without a Frappe installation; runtime hooks load Frappe only when called. Deployment: restart workers; no migration.

- Employment Contracts template builder and issuance API: versioned contract articles/clauses stored via ASOUD Form/Revision, insert-field drawer catalog from real data sources (personnel, company, contract, payroll gated by payroll permission), repeating salary items calculation with explicit missing state («اطلاعات موجود نیست»), contracts list with server-side Persian/Arabic/digit search, draft saving, finalization with Jalali-year series numbering (CNT-1405-#####), immutable revision snapshots, and A4 RTL print payload with draft banner («پیش‌نویس ـ فاقد اعتبار نهایی»). See `docs/api/employment_contracts.md`. No schema migration required; restart backend workers.
- گواهی اشتغال مستقل: پیاده‌سازی کامل API قالب نسخه‌دار و صدور/فهرست/چاپ گواهی‌های اشتغال به کار با آزمون‌های یکپارچگی افزوده شد. استقرار نهایی به restart نیاز دارد.
- اقلام حقوق حکم استخدام، شامل مزایا و کسورات فرمولی، از پیش‌نمایش بومی HRMS در تاریخ اجرا محاسبه می‌شوند؛ فیشی ذخیره نمی‌شود و منبع ناموجود همچنان «اطلاعات موجود نیست» است. بدون migration.

- حکم استخدام از گردش‌کار آمادهٔ متصل به نسخهٔ قالب ارسال می‌شود؛ فقط تکمیل واقعی گردش‌کار حکم را شماره‌دار و نهایی می‌کند. بدون گردش‌کار، سیاست صدور مستقیم منابع انسانی اعمال می‌شود. ارسال با قفل و شناسهٔ یکتا تکرارپذیر است؛ قالب و مبالغ ثبت‌شده حفظ می‌شوند. بدون migration.

- احکام استخدام: کاتالوگ واقعی اقلام حقوق با دسترسی حقوق، کنترل منبع قالب و snapshot سروری ردیف‌های نسخهٔ منتشرشده در تاریخ اجرا؛ مبالغ مشتری نادیده گرفته می‌شوند. تاریخ میلادی چاپ به شمسی تبدیل می‌شود. بدون migration.

- احکام استخدام: چرخه کامل قالب (ذخیره و انتشار پیش‌نویس تغییرناپذیر)، صدور حکم، ثبت پیش‌نویس، بررسی، دریافت و چاپ A4 با نوار پیش‌نویس و سربرگ سازمان افزوده شد. شماره‌گذاری رسمی، نرمال‌سازی جست‌وجو و کنترل مجوز شرکت پیاده‌سازی شدند. استقرار: فقط restart، بدون تغییر schema یا migration.

- منابع دادهٔ حکم استخدام: endpointهای صفحه‌بندی‌شدهٔ انتخاب پرسنل و snapshot حقوق در تاریخ اجرا افزوده شد. مقدار حقوق ناموجود صریحاً «اطلاعات موجود نیست» است و هرگز صفر نمی‌شود. استقرار: فقط restart؛ ثبت، نسخه‌بندی و نهایی‌سازی حکم در این تغییر افزوده نشده است.
- Introduction-letter workflow submission sends only fields declared by the selected workflow form and retains required-field validation. Request references use the existing company/owner permission policy so operational HR users can submit their own requests without an Employee role.

- Introduction-letter issuance uses the existing request workflow and completion/rejection events when a workflow is configured; without a workflow it follows the current HR direct-issuance policy. Official numbers use the shared Jalali request-numbering pattern. Sent/final snapshots cannot be overwritten, and final print payloads remain frozen. Restart workers to load the lifecycle hook; no schema migration. New workflow code and tests were not run, as requested by the owner.

- Introduction letters use Employee.employee_number for personnel codes in options, snapshots and search, with an empty value when no code exists.

- Personnel introduction letters (`docs/api/personnel_introduction_letters.md`): versioned template builder and HR issuance API (`personnel_introduction_letters.get_template`, `save_template_draft`, `publish_template`, `get_employee_options`, `list_letters`, `get_letter`, `save_draft`, `finalize_letter`) with stable placeholder tags, server-side normalized search, idempotent draft and finalize handling, official document numbering (`INTRO-.YYYY.-.#####`), and immutable snapshotting.
- احکام افزایش یا تغییر حقوق و مزایا (`docs/api/salary_change_orders.md`): چرخه کامل قالب ۶ ماده‌ای با فرم‌ساز موجود و شناسه‌های پایدار، جدول مقایسه اقلام حقوق قبلی و جدید با محاسبه خالص اختلاف و درصد تغییر، عدم تغییر حقوق زنده در زمان پیش‌نویس، کنترل دسترسی تفکیک‌شده (طراح قالب / صادرکننده HR / مجری حقوق)، تأیید دومرحله‌ای و اعمال مجزا بر احکام ساختار حقوقی (`Salary Structure Assignment`) با شناسه عملیات تکرارپذیر (idempotency) و ثبت ردپا (audit trail)، وضعیت تفکیک‌شده تأیید و اعمال حقوقی، و فرمت چاپ A4 با نوار پیش‌نویس.

- First-office setup can complete without provisioning an HR account. Saved office, administrator/company access and active fiscal year remain required. No existing accounts or permissions change; deploy matching Flutter flow and restart backend workers. No schema migration required. Tests not run at user request.

- Native organizational unit descriptions: optional validated `save_unit.description` and `list_units.description`, persisted as `Department.asoud_description`; omitted updates preserve text. Deployment: `bench migrate` (idempotent patch `v0_18.add_department_description`, install/migrate Custom Field), restart, then release matching inline forms. No unit/position IDs or hierarchy are rewritten; permissions and revisions are unchanged.

- Organization localization: read/preview responses include Persian display names for known standard Department and position titles. Native IDs, raw titles, links and revisions are unchanged; unknown/custom titles are preserved. No new schema or migration for this change. Deploy with the matching Flutter display/fallback dictionary; see `docs/api/organization-localization.md`.

- Account-only first HR lead and final bootstrap confirmation (`docs/api/first-office-bootstrap.md`): native User/HR Manager/Company User Permission, optional email, native username login, 8–128-character temporary password with forced first-login change; no Employee or Party Profile. Internal non-deliverable identities are excluded from email recovery and outgoing mail. Deployment: `bench migrate` (new `first_hr_user` and `bootstrap_completed`, patch `v0_18.add_first_office_bootstrap`), restart workers, then release Flutter. Username login is enabled at provisioning. Marked first offices resume until final confirmation. No tests/site execution performed at user request.

- Login resumes `setup-first-office` for a system administrator whose marked first office has no enabled linked Fiscal Year. Uses existing bootstrap marker and native fiscal records; no schema migration. Matching Flutter fiscal setup screen must be released with this route.

- Office save validates optional personal/legal identity checksums, 09 mobile numbers and ten-digit postal codes before Company writes; Persian digits are supported, bare website domains gain HTTPS. No schema migration or rewrite of existing records; deploy alongside the matching office form validation.

- اصلاح: `sync.execute_mutation` اقدام‌های دستور (`issue`، `start`، `report`، `review`، `transfer`، `close`) را با «METHOD_NOT_ALLOWED» رد می‌کرد و دستور صادرشده از اپ پیش‌نویس می‌ماند؛ این نام‌ها اکنون مجازند. بدون مهاجرت؛ فقط restart.

- اصلاح: `hr_onboarding.register_personnel` برای مدیر کل سیستم (بدون نقش مدیر منابع انسانی) با «No permission for Employee» رد می‌شد؛ نوشتن‌های پرسنلی پس از کنترل نقش برای مدیر کل با دسترسی سیستمی انجام می‌شود. در `create_first_office` شکست rollback دیگر خطای اصلی را با «SAVEPOINT does not exist» جایگزین نمی‌کند. بدون مهاجرت؛ فقط restart.

- اصلاح: ورود (`POST /api/method/login`) حساب دارای رمز موقت با کد ۴۰۳ رد می‌شد و تغییر اجباری رمز هرگز شروع نمی‌شد؛ `login` به فهرست مجاز نگهبان نشست افزوده شد. بدون مهاجرت؛ فقط restart.

- Organization management: added read-only `preview_delete_position` with company, role, document and revision checks; chart saves now block cascading removal of reporting children as well as occupants/history. Deploy backend before the matching Flutter inline editor; restart workers, no new schema or migration.

- ورود، راه‌اندازی اولیه، مدیر کل سیستم، نقش‌ها و ثبت پرسنل (جزئیات: `docs/api/login-onboarding.md`، ممیزی: `docs/login-onboarding-audit.md`): `session.login_state/logout/select_office`؛ سرویس یگانهٔ `account_security.change_password` با سیاست رمز، محدودیت تلاش، ابطال نشست‌های دیگر و الزام تغییر رمز موقت در سمت سرور (`before_request`)؛ بازیابی رمز با کد یک‌بارمصرف هش‌شده (فقط وقتی ایمیل خروجی تنظیم است)؛ `onboarding.create_first_office` (یک‌بار، با قفل) و `save_admin_profile`؛ مدیر کل سیستم با نقش `System Manager` شناخته می‌شود، بدون پرونده پرسنلی می‌تواند دستور بدهد و گزارش کار بفرستد و آخرین مدیر کل قابل حذف/غیرفعال‌سازی نیست؛ مجوز ساخت دفتر مستقل از مدیریت دفتر (نقش `ASOUD Office Creator`)؛ نقش‌های دفتری (`ASOUD Office Role Assignment`) و `role_access.assign_role/unassign_role` با جلوگیری از ارتقای دسترسی (`ASOUD Role Assigner`)؛ کاتالوگ مجوز با ماژول کامل منابع انسانی و سه سطح ساده/متوسط/پیشرفته با اقدامات واقعی (`advanced_grants`)؛ `hr_onboarding.register_personnel/bootstrap_hr_lead/issue_temporary_password`؛ دفتر ممیزی افزایشی `ASOUD Security Audit`. Deployment: `bench --site <site> migrate` (DocTypeهای تازه `ASOUD Security Audit`، `ASOUD Account State`، `ASOUD Account Token`، `ASOUD Office Role Assignment`؛ فیلدهای تازه در `ASOUD Settings`، `ASOUD Company Setup`، `ASOUD Role Definition`، `ASOUD Party Profile`، `ASOUD Work Report`؛ پچ `v0_18.ensure_security_roles_and_backfill`)، سپس restart برای بارگذاری هوک‌های تازه (`doc_events` کاربر، `before_request`، `on_login`). رمز با الگوریتم بومی فریپه ذخیره می‌شود (Argon2id پیاده نشده)؛ تأیید موبایل/ایمیل پیاده نشده است.

- ده قالب خام موجود منابع انسانی به فهرست فرم‌های هر شرکت اضافه می‌شود. `open_builtin` فقط یک نمونه ثابت برای هر قالب و شرکت ایجاد می‌کند؛ `remove_builtin` مخصوص مدیر سیستم است و نسخه‌ها و ثبت‌های قبلی را حفظ می‌کند. هیچ گردش‌کار یا سند بومی به‌صورت ضمنی ایجاد نمی‌شود. استقرار: کد و بسته JSON را قبل از اپ جدید به‌روز و سرویس را restart کنید؛ این تغییر به مهاجرت تازه نیاز ندارد.

## 0.17.0 - 2026-10-24

Deployment: run `bench --site <site> migrate` (new `native_status` options `Needs Review` and `Voided`, patch `v0_15_3.normalize_native_review_status`), then restart so the new `doc_events` in `hooks.py` load. The certificate needs WeasyPrint on the server and a default Letter Head on the company.

- ابطال و صدور مجدد سند اجراشده: مدیر منابع انسانی (فقط `HR Manager`) با نوشتن دلیل، سند ساخته‌شدهٔ درخواست را ابطال می‌کند (`void_native_document`) و سپس می‌تواند با `reissue_native_document` سند تازه بسازد. سند ثبت‌شده با Cancel ابطال می‌شود، پیش‌نویس و تردد هرگز حذف نمی‌شوند (توضیح روی سند و ثبت در درخواست)، رویداد آموزشی هرگز لغو نمی‌شود. وضعیت `native_status = Voided`، نوار اجرا «سند ابطال شد»، فعالیت‌های `Voided`/`Reissued` با دلیل، کاربر و زمان. کلیدهای افزوده در `execution`: `can_void`، `can_reissue`، `void`. ابطال تسویه حساب تاریخ پایان همکاری قبلی را برمی‌گرداند و بیانیهٔ نهایی را مثل مصاحبه ابطال می‌کند؛ ابطال ثبت‌نام آموزشی ردیف شرکت‌کنندهٔ دورهٔ پیش‌نویس را برمی‌دارد. هرجا اثر قبلی صادقانه برگشت‌پذیر نیست (تردد، پیش‌نویس شیفت، مصاحبهٔ خروج پیش‌نویس، دورهٔ ثبت‌شده) `can_reissue` نادرست است و `execution.void.reissue_blocked` دلیل فارسی را می‌دهد. Deployment: `bench --site <site> migrate` (گزینهٔ تازهٔ `Voided` در `native_status`).

- اصلاح اقدام خودکار قدیمی (تغییر وضعیت و ایجاد سند): وقتی `asoud_workflow_service_user` در تنظیمات سایت نیست، اقدام قدیمی مانند قبل اجرا می‌شود و درخواست به‌جای «ناموفق» تکمیل می‌شود (این رفتار در ادغام ۲۰ مهر از دست رفته بود). اقدام نسخهٔ ۲ همچنان به کاربر سرویس نیاز دارد. بدون نیاز به مهاجرت یا تنظیم جدید.

- اجرای مرخصی، مأموریت و اضافه‌کار پس از تأیید: `leave_application` پس از تأیید نهایی Leave Application را با مانده واقعی HRMS (`get_leave_details`) ثبت و submit می‌کند (کمبود مانده، نبود تخصیص، هم‌پوشانی و تأییدکننده تنظیم‌نشده با پیام فارسی رد می‌شوند)؛ `mission` یک Attendance Request با دلیل `On Duty` (بدون احتساب تعطیلات) ثبت و submit می‌کند و فقط اگر روز اول یا آخر تعطیل باشد یا روزی کاری حضور، مرخصی یا درخواست حضور داشته باشد هیچ سندی نمی‌سازد (تعطیلی‌های میانی از حضور کنار گذاشته می‌شوند) و نتیجه «نیازمند بررسی» است؛ `overtime` فقط نتیجه «نیازمند بررسی» با تاریخ و مدت تأییدشده می‌دهد و سندی نمی‌سازد. منبع جدید لینک `Leave Type` (بدون مرخصی اختیاری) به فرم‌ساز افزوده شد و ساعت‌های «روز بعد» اکنون با کلید همراه `<execution_key>__next_day` به اجراکننده می‌رسند (پیش‌تر حذف می‌شدند). کلید افزودنی `before_or_equal` (+ `before_or_equal_message`) برای فیلد تاریخ، مثلاً «نیم‌روز داخل بازه» (در ارسال و در اپ یکسان)، و `time_after` (+ `time_after_message`) برای فیلد ساعت با احتساب «روز بعد»؛ مقایسهٔ تاریخ‌های `after_or_equal` با مقدار خالی دیگر خطا نمی‌دهد. بدون نیاز به مهاجرت یا تنظیم جدید.

- محرمانگی فیلدهای فرم: علامت `sensitive` فرم‌ساز اکنون به فیلد گردش‌کار نگاشت‌شده منتقل می‌شود (جزئیات درخواست، فهرست جست‌وجو و تغییرات ارسال مجدد). متن اعلان و توضیح فعالیت در اقدام «ارسال اعلان» و سند ساخته‌شده با «ایجاد سند» مقدار محرمانه را نشان نمی‌دهد (`محرمانه`). در اجرای پس از تأیید، پارامتر متنی که از فیلد محرمانه می‌آید به‌جای متن واقعی با جملهٔ «محرمانه؛ جزئیات در درخواست … است.» در سند بومی و Comment ثبت می‌شود. بدون نیاز به مهاجرت یا تنظیم جدید.

- گواهی اشتغال به کار (`certificate_issue`): پس از تأیید نهایی، گواهی با شمارهٔ ترتیبی `CERT-سال-#####` و سربرگ شرکت (Letter Head پیش‌فرض Company) به‌صورت PDF خصوصی به درخواست پیوست می‌شود. اطلاعات فقط از Employee، Company و در صورت درخواست فرم از آخرین Salary Structure Assignment ثبت‌شده (submit) گرفته می‌شود؛ کارمند غیرفعال یا خارج‌شده، نبود رکورد حقوق، زبان انگلیسی و نبود سربرگ به نتیجهٔ «نیازمند بررسی» با دلیل فارسی ختم می‌شود و شماره‌ای مصرف نمی‌شود. اجرای مجدد گواهی دوم نمی‌سازد. دریافت با `workflow_request.get_certificate` فقط برای درخواست‌دهنده، HR Manager و System Manager همان شرکت است (مجوز File و `get_attachment` هم همین قاعده را دارند)؛ `get_request` کلید `certificate` دارد. بدون مهاجرت؛ WeasyPrint باید روی سرور بارگذاری شود و شرکت به Letter Head پیش‌فرض نیاز دارد.
- تأیید دریافت تجهیز (N6): پس از ثبت پیش‌نویس تحویل تجهیز (`asset_movement`، جهت تحویل)، برای درخواست‌دهنده وظیفهٔ «تأیید دریافت تجهیز» در کارتابل ساخته می‌شود. نقطهٔ توسعهٔ عمومی `NativeResult.followup` در همان savepoint سند اجرا می‌شود. `request_followup.confirm_receipt` حرکت دارایی را ثبت نهایی می‌کند (ERPNext متصدی را تعیین می‌کند) و `request_followup.reject_receipt` با «علت عدم دریافت» پیش‌نویس را نگه می‌دارد و به مدیران منابع انسانی و انبار شرکت اعلان می‌دهد. فقط خود درخواست‌دهنده؛ تأیید دوباره، لغو حرکت دارایی و وظیفهٔ بسته با پیام فارسی رد می‌شوند و لغو یا حذف حرکت، وظیفهٔ باز را لغو می‌کند. `complete_workflow_task` و ذخیرهٔ پیش‌نویس این وظیفه را رد می‌کنند. جزئیات: `docs/api/form-execution.md`. بدون DocType یا فیلد جدید؛ نیازی به `bench migrate` نیست، فقط راه‌اندازی مجدد برای خواندن `doc_events` تازه در `hooks.py`.

- اجرای ثبت‌نام آموزشی (`training_enrollment`): پس از تأیید، درخواست‌دهنده به فهرست شرکت‌کنندگان دوره‌ای که هنوز پیش‌نویس است افزوده می‌شود؛ دورهٔ ثبت‌شده هرگز تغییر نمی‌کند و نتیجه «نیازمند بررسی» با اعلان به منابع انسانی است. ثبت‌نام تکراری، دورهٔ لغوشده/برگزارشده و دورهٔ شرکت دیگر با پیام فارسی رد می‌شود و ردیف دوره هنگام اجرا قفل می‌شود. بدون نیاز به مهاجرت یا تنظیم جدید.

- اجرای تسویه حساب (`exit`): پس از تأیید، پیش‌نویس Exit Interview و Full and Final Statement و تاریخ پایان همکاری کارمند به‌صورت اتمی ثبت می‌شود؛ ثبت تسویه دوم برای همان کارمند هنگام ارسال و اجرا رد می‌شود (هوک اختیاری `validate_submit` در رجیستری). بدون نیاز به مهاجرت یا تنظیم جدید.

- اجرای تغییر شیفت: ساخت اتمی پیش‌نویس‌های بومی تغییر و جابه‌جایی شیفت با اعتبارسنجی HRMS؛ بدون نیاز به مهاجرت یا تنظیم جدید.
- Approved form results requiring HR action now persist terminal `Needs Review`, show «نیازمند بررسی» with the reason restricted to privileged viewers, and notify the requester and HR/System Managers once. Asset direction Select ids `issue`/`receipt` map to native purposes. Run `bench migrate` to add the status option and normalize previously stored `needs_review` values; no new site configuration.
- Fix employee advance execution to resolve the requester from the workflow request owner, retaining active employee and company checks. No migration or site configuration is required.
- Create draft HRMS employee advances from approved form parameters with company currency, validated receivable account and Persian prerequisite errors. No migration or site configuration is required.


- A request returned for correction can be edited once by its owner: `get_request` returns `return_reason`, `can_edit` is true while it is returned, and `update_request` records a `Resubmitted` activity with the changed fields and restarts the review from the first stage after the form. No migration is required.

- Workflow decisions now always require a Persian reason for rejection or return, block self-approval, and mask form fields marked `sensitive` outside the owner, workflow participants, and System/HR managers. No migration is required.

Deployment: run `bench --site <site> migrate` (adds a search index on `ASOUD Workflow Activity.workflow_instance`; new `reminder_at` field on `ASOUD Internal Communication`; new `In Progress` option on the recipient `directive_state`).
Deployment: run `bench --site <site> migrate` (adds Form Entry reference indexes for approval execution; adds a search index on `ASOUD Workflow Activity.workflow_instance`; new `reminder_at` field on `ASOUD Internal Communication`; new `In Progress` option on the recipient `directive_state`).

Fixed:

- Paged workflow task/instance lists filter directive access in SQL (no per-row `get_doc`), keep `meta.total`, and compute the cursor after filtering.
- `dispatch_reminders` isolates each task; `reminder_at` with an offset or `Z` is converted to the site timezone. Reminders need the scheduler enabled (see `docs/directives-implementation.md`).

Added:

- `get_request` returns `execution` (state, Persian label, privileged-only error, reference) kept apart from `status_key`, computed in `services/request_execution.py`; workflow activity rows carry optional `before`/`after`. Needs `bench migrate` (new `ASOUD Workflow Activity.change_json`). See `docs/api/request_templates.md`.
- Employee schedule form capability: `forms.employee_schedule` reads HRMS Shift Assignment,
  Employee default shift and Holiday List for a bounded 62-day range; schema version 2 gains
  the additive read-only `Schedule` field, and shift-change tables are revalidated on submit.
  No migration is required.
  A colleague's schedule is readable only through a form with an `exclude_self` Employee link
  (`form`/`field` arguments) or by HR / System managers; others get a Persian permission error.
- Approval execution for versioned request forms: executor catalog, form and stage parameter validation, completed-step overrides, and native draft dispatch after final approval with isolated rollback and retry. Reuses the existing native result fields. Executor registration is separate; no example executor is installed in production. Run migrate for the Form Entry reference indexes; no native fields are added.

- Attendance correction form executor: missing entry/exit creates one native Employee Checkin; existing-time corrections and other cases return `needs_review` with a Persian explanation. Existing Checkins are preserved. A stored requester Employee must match the request owner, company and active status; an invalid selection is never replaced with another Employee. No migration; requires the form execution framework to dispatch approved forms. HR review notifications await a shared helper.
- Approved form requests can create draft equipment Issue/Receipt movements with requester custody checks. No migration. See `docs/api/form-execution.md`.

- Request-bound workflow step validation for approved amounts and per-row quantities, enforced during task completion. No migration. See `docs/api/forms.md`.
- `get_request` returns `viewer` (is the caller the requester, and their own open task with the stage's decision flags) for an in-page decision card.
- `get_request` returns `stages` (real workflow steps with status, assignees and times) and instance activity rows carry `actor_name` (`services/request_timeline.py`, `integration_tests/test_request_stages.py`).
- Form schema support for read-only time comparison boxes, next-day Time companions for
  overnight attendance, current native Contract start defaults (with joining-date fallback),
  and real HRMS Training Event course, trainer, location and attendee-count attributes. No migration.
- Form builder record sources: Link sources `Attendance`, `Shift Type`, `Training Event`, `Asset` scoped to the signed-in Employee on both `get_link_options` and submission (`meta.reason = 'no_employee'`), row `extra` attributes, `exclude_self`, `fetch_from` (recomputed server side), `not_equal`, unique table columns, and `default_source` `employee_number` / `default_shift`. No migration. See `docs/api/forms.md`.
- Form schema support for Select display styles, section presentation/collapse metadata,
  field help text, Date `after_or_equal` validation, and Employee designation and joining-date defaults.
- Submission enforcement for visible required repeatable tables and their minimum row count.
- Directive `start` action: the assigned recipient moves from Pending to In Progress without completing the execution task. Only the recipient can start, and only once.
- Directive progress reports: `report` accepts `report_type` (`final`, the default, or `progress`). A progress report is stored as a completed Workflow Task, keeps the execution task open, notifies the issuer and never requests approval.
- Directive reminders: the issuer can set `reminder_at` on a draft. At issue time it must be in the future and before the due date. A minute scheduler job (`dispatch_reminders`) notifies the assignee once per open report task.
- Paginated directive `reports` and `history` (50 rows per page, `next_cursor`), with access scoping applied in the database before pagination. `reports` accepts an `author` filter: the issuer may filter by any executor, an executor only by self.
- Workflow task and instance list endpoints accept `start` and `paged=1` and return `{items, next_cursor}`. The default list response is unchanged.
- Integration tests for start, progress reports, report type validation, reminders, and pagination (`integration_tests/test_directives.py`), plus a pure test for the directive status summary (`tests/test_directive_state.py`).

Changed:

- A directive whose executors are all Pending reads as `Issued`; it previously read as `In Progress`.

Changed:

- One Employee may occupy at most one position across the whole organization chart, including v2 `occupants` rows. Chart saves and import previews/applies that would place the same Employee in two positions are refused with a Persian message naming the Employee. Charts that already contain such duplicates must be corrected before they can be saved again.

Fixed:

- Plain Department saves no longer take a company-wide lock. Deleting, disabling, moving a unit with positions, or deleting a unit that positions reference still locks the company and is refused.
- Renaming a unit's title is refused while legacy chart positions (no `department_id`) reference it by title, so those positions are not orphaned. Link them to the unit in the chart first.

Tests and documentation:

- Pure tests for the Department guard and cross-position occupant rule; integration tests for the cross-position refusal and title rename behaviour; `test_organization` added to the integration module loop.
- API reference for organization units and import in `docs/api/organization.md`.

Performance and contract:

- `directives.reports` reads the review tasks of a page in one query instead of one lookup per report. Response shape and statuses are unchanged; when a report has more than one review row, the earliest one is used.
- `directives.history` applies access scope and the page limit inside each UNION branch, and orders each branch by the indexed `created_on`, so the query reads at most one page per branch.
- `list_my_workflow_tasks` and `list_my_workflow_instances` with `paged=1` document that a page can be short or empty while `next_cursor` is set. The cursor is computed from the raw database page, so clients keep paging until `next_cursor` is null (see `docs/workflow-runtime-v1.md`).

## 0.16.0 - 2026-10-18

Deployment: run `bench --site <site> migrate` (new DocTypes: `ASOUD Form`, `ASOUD Form Revision`, `ASOUD Form Entry`, `ASOUD Calendar Scope`, `ASOUD Calendar Holiday`; directive receipts). Pairs with app 0.28.0.

Added:

- Advanced formula functions `IF` (with lazy branch evaluation), `ROUND`, `MAX`, and `MIN` across scalar values and repeatable table columns.
- Comparison operators (`>`, `<`, `=`, `==`, `>=`, `<=`, `!=`) for conditional formula evaluation.
- Arithmetic operator precedence (`*`, `/`, `%` before `+`, `-`), negative numbers, parentheses `()`, and nested expressions in formula calculation.
- Extended shared formula vectors fixture to 55 test cases with parity verification against Flutter engine.
- Multi-step `chain` formula operator in form schema validation and Decimal evaluation matching Flutter engine parity, with left-to-right calculation, precision rounding, divide-by-zero protection, and dependency cycle validation.
- Shared formula evaluation vectors test suite ensuring backend/Flutter engine parity across operations, precision, rounding, and Persian numerals.
- Versioned form schema validation supporting `schema_version` 1 and 2, enforcing version 2 on `save_form`, and rejecting unsupported versions.
- Pure `migrate_schema` and `migrate_record` functions upgrading legacy v1 schemas to v2 with deterministic option IDs and value/rule mapping on read across `get_form`, `list_forms`, and `get_entry` while preserving immutable database revisions.
- Fixture test pair `form_schema_legacy_v1.json` and `form_schema_legacy_v2.json` for cross-engine migration parity.
- Versioned form-builder API coverage and documentation, including stable schema IDs,
  immutable published revisions, entry revision checks, and company-scoped calendar coverage.
- Integration tests for directives lifecycle (`test_directives.py`: draft, issue, transfer,
  report submission, change request, review approval, close, and cross-company tenant isolation).
- Dedicated integration tests for calendar scope and organization holidays (`test_calendar.py`).

Fixed:

- Restore active employee consumption on form-builder and calendar personal endpoints (plain
  employees can list published forms, submit request forms, read own entries, and manage personal
  reminders; designer endpoints and holiday management remain manager-gated, and document forms
  rely on native ERPNext DocType permissions).
- Persist new `ASOUD Form`, `ASOUD Calendar Scope`, and `ASOUD Calendar Holiday` records via `insert`
  to support deterministic identifiers before insert.

## 0.15.3 - 2026-10-11

Deployment: the release contains a patch (`v0_15_3.normalize_persian_digits`): run `bench --site <site> migrate`. No new DocTypes.

Security:

- `party.save_party` calls `require_company` on the loaded profile's own company, so a role scoped to another company can no longer move a foreign party into its own tenant and read its PII (F-P1).
- `account.delete_account`/`update_account` resolve the floating detail's linked record and `require_company` it, so a detail of another company can no longer be deleted, renamed or disabled through a shared detail group (F-P2).
- `floating_detail.disable_floating_detail` requires the loaded detail's linked company before disabling (F-P3).
- `account.list_accounts` filters expanded floating details by the linked record's tenant, matching `floating_detail.list_floating_details` (F-P4).
- `projects.update_task_status` requires the task's project company when the caller is not the assignee, so a manager can no longer move tasks of a foreign company (F-P5).

Fixed:

- Persian (۰-۹) and Arabic-Indic (٠-٩) digits are normalised to ASCII at the write boundaries of `party.save_party`, `setup.save_office` and `personnel.update_personnel` (plus the Employee mirrors), so identifier and number columns (national/economic/registration/postal codes, phone/mobile/fax, account/card/IBAN numbers, fiscal year and code digit counts) never store non-ASCII digits.
- Migration patch `v0_15_3.normalize_persian_digits` converts existing values in those columns of `ASOUD Party Profile`, `ASOUD Company Setup`, `ASOUD Personnel Record` and `Employee`; it only rewrites rows that contain a Persian/Arabic-Indic digit and is safe to re-run.

## 0.15.2 - 2026-10-10

Security:

- `party.save_party` redacts `bank_name`, `iban`, `account_number`, `card_number` and `account_holder` from its response for roles without bank access (and ignores such `bank_*` inputs), matching `party.list_parties` (F5).
- `hr.organization_tree` calls `require_company(company)` before reading the department tree, closing a cross-company read (F7).
- `floating_detail.list_floating_details` returns only details whose linked record belongs to a company the caller may access; rows with no linked record stay visible to `System Manager`/`Accounts Manager` only (F8).

## 0.15.1 - 2026-10-10

Fixed:

- Seed `ASOUD Company Setup` row for demo company with office_saved, accounting_saved, roles_saved all 1 and enabled_roles_json `["System Manager"]` so setup status resolves as complete.
- Return management-only dashboard payload with `manager_access: true` for System Manager and HR Manager users without a linked Employee in `hr.get_dashboard`.
- Accept str, JSON list string and list for `item_code` normalization in `stock_balance` report filters and API.
- Document and pin with regression tests the current behaviour of `request_query` (list) vs `request_permission` (read) for privileged roles in `docs/access-control-v1.md`.

## 0.15.0 - 2026-10-09

Deployment: run `bench migrate` (new DocTypes ASOUD Action Execution, ASOUD Access Assignment). Workflows with System Action stages need `asoud_workflow_service_user` and `asoud_workflow_service_companies` in the site config.

Added:

- HR Manager read access to manager screens (writes and financial reports stay closed).
- Playwright e2e suites for HR access, automatic actions and sync request keys.
- Guarded automatic workflow actions and execution audit (`docs/automatic-actions-v2.md`).
- Preserved validated supplementary approval form fields.
- Workflow task outputs and terminal outcomes (`services/user_task_output.py`).
- Native role and personal access assignments (`api/v1/user_access.py`).

Fixed:

- Allowed `HR Manager` to access read-only manager endpoints required to open the office and settings dashboards (`setup.get_setup_status`, `role_management.catalog`, `role_management.permission_preview`, `workflow.list_workflows`, `workflow.get_workflow_design`, `workflow.workflow_form_options`, `workflow.workflow_condition_fields`) while preserving company isolation and preventing privilege escalation on definitions and writes (`docs/access-control-v1.md`).

## 0.14.0

Added:

- Request engine for the purchase, supply and leave templates (`docs/api/request_templates.md`).
  - `ASOUD Workflow Request` gains `template_key`, `template_version`, `requester_employee`,
    `status_key`, `search_text` and the `native_*` fields; `ASOUD Workflow Definition` gains
    `template_key`, `template_version` and `is_system_template`. Custom Fields:
    `Company.asoud_daily_working_hours`, `Company.asoud_request_cost_center_required`,
    `Leave Type.asoud_leave_category` and `asoud_request` on Material Request and Leave Application.
  - Template registry (`services/request_templates`), idempotent seeding per company on migrate
    and on company creation, and a locked form stage for system templates.
  - Request numbers `PR|SP|LV-<Jalali year>-####`; custom types keep `REQ-#####` without a gap.
  - New form field types `Time`, `System Select` and `Auto`, `visible_when`, `option_labels`,
    item-row notes and files, and the lookup sources behind `request_field_options`.
  - Stored `status_key` mirrored from the workflow instance, and a query-based
    `list_my_requests` with status tabs, `meta.counts`, search, filters and pagination.
  - Richer `get_request` (status, `can_edit`, `can_cancel`, attachments with scope, row files,
    comment count, native document), `list_request_comments`, `add_request_comment`,
    `get_attachment(thumbnail=1)`, and `create_native_document` to retry a failed native document.
  - `create_request` accepts `template_key`; uploads take a `ref` so duplicate file names work;
    `update_request` adds and removes files; `.xls` and `.doc` are allowed.
  - Error codes travel in `_server_messages[].title` (for example `REQUESTER_MISMATCH`).
  - Patches `v0_14`: backfill `status_key`/`search_text`, map Leave Type categories.
- Leave requests (`docs/api/leave_request.md`): `leave_request.get_leave_balance` and
  `leave_request.preview_leave_request` (read-only, business errors come back as data), daily and hourly
  leave with exact half-up hour/day maths, overlap, balance and HRMS dry-run rules, and error code
  `LEAVE_RULE_VIOLATION` for HRMS validations without a contract code.
  After final approval a daily request becomes an approved Leave Application and an hourly request a
  Leave Ledger Entry; purchase and supply requests become Material Requests. A failure is stored as
  `native_status = Failed` and can be retried with `create_native_document`.
- The demo seed creates the three system templates and six requests with template keys; reset keeps the
  shared native Workflow while a definition links it (`docs/demo-seed.md`).

Changed:

- `workflow_request.list_my_requests` no longer returns `values` and `attachments` per row
  (use `get_request`) and returns at most 100 rows per page.
- `workflow_request.create_request` takes `request_id` as before but its other arguments are
  keyword-friendly (`workflow_definition` or `template_key`); invalid JSON arguments now raise
  a validation error instead of a server error.

## 0.13.1

Security:

- `party.list_parties` now restores the accounting role gate before company-scope checks, so an Employee-only user cannot list party profiles for their own company.

Fixed:

- Demo seed fiscal-year handling now reuses a global Fiscal Year without adding a company row, avoiding accidental restriction of a shared year. Demo reset only deletes a seed-shaped Fiscal Year owned solely by the demo company and otherwise removes just the demo company row.

## 0.13.0

Fixed:

- `sync.execute_mutation` now binds an idempotency key to both the target method
  and payload fingerprint. Retrying the same write still returns the stored
  envelope, but reusing that key for different work returns
  `REQUEST_KEY_CONFLICT` instead of a successful response from the first write.
- `financial_reports.run_financial_report(..., report="stock_balance")` accepts a
  single `item_code` string and passes it to ERPNext's Stock Balance report in
  the list form the report expects.
- Workflow request list permission now matches direct-read permission for
  System Manager and HR Manager users within companies they can access, including
  request-related instances, tasks and activities.

Security:

- Replaced `frappe.only_for` with `erp_documents.require_roles` across all `api/v1`
  modules (`account`, `detail_group`, `floating_detail`, `party`, `purchase_request`,
  `role_management`, `setup`, `voucher`, `workflow`, `workflow_runtime`).
  `frappe.only_for` was bypassed in test mode (`in_test=True`), leaving role gates
  unprotected against regressions; `require_roles` enforces role requirements under tests.
- `projects.create_timesheet` now validates foreign and unknown projects on time
  logs without a task. Such logs now require a project belonging to the caller's
  company and read permission, preventing employees from logging time to projects
  of other companies.
- Every `voucher.*` endpoint (`list_vouchers`, `save_voucher`, `submit_for_approval`,
  `approve_voucher`, `reject_voucher`) now checks company access with
  `request_access.require_company`. `list_vouchers` and `save_voucher` require
  access to the specified company, and voucher state transitions verify access to
  the company owning the voucher.
- `party.save_party` and `party.disable_party` now check the company of the profile
  they act on. `save_party` also keeps the profile's company when the argument is
  omitted instead of clearing it, which could move a party out of its tenant.
- `detail_group.list_account_mappings` and `detail_group.save_account_mapping` now
  check `company` with `request_access.require_company`. `ASOUD Account Mapping`
  carries a company, and the read was built with `frappe.get_all`, so it returned
  another company's account-to-detail-group mapping. The detail group catalogue
  itself (`ASOUD Detail Group`) has no company and stays site-wide.
- `floating_detail.create_floating_detail` and `floating_detail.link_floating_detail`
  now check the company of the record a detail is attached to. `ASOUD Floating
  Detail` has no company column, so a Company User Permission never applied to it:
  an Accounts User of Company A could attach a detail to a Company B party, and
  that write altered the other company's party.
- Every `account.*` endpoint now checks `company` with
  `request_access.require_company`. The module gated on roles only and read with
  `frappe.get_all`, so a Company User Permission did not limit the chart of
  accounts at all.
- `purchase_request.purchase_request_options`, `create_purchase_request` and
  `list_my_purchase_requests` now check `company` with
  `request_access.require_company`. The option lists are built with
  `frappe.get_all`, which skips User Permissions, so an Accounts Manager restricted
  to one company received another company's warehouse list.
- `party.save_party` now refuses a profile with the `Employee` role unless the
  caller is `System Manager` or `HR Manager`. An accountant could otherwise
  rewrite Employee master data (gender, birth date, date of joining, designation)
  with permission checks disabled, and set the employee's bank details, bypassing
  the `PERSONAL_FIELDS` allow-list of `personnel.update_personnel`. The Employee
  write now goes through Frappe's own permission check, and only allow-listed
  fields are mirrored onto it.
- `party.list_parties` requires `company` and checks it with
  `request_access.require_company`. Without it the endpoint answered for every
  company and returned the bank name, IBAN and account numbers of parties the
  caller could not see. Bank fields are now returned only to `System Manager` and
  `Accounts Manager`, the roles that own the party master; an `Accounts User` gets
  the profile without them. See `docs/api/party.md`.
- `report.trial_balance` and `report.general_ledger` are now company scoped
  (`request_access.require_company`) instead of only role scoped, so a User
  Permission on `Company` really limits the ledger. `report.general_ledger` also
  works again on ERPNext v15 (it called `frappe.get_descendants_of`, removed in
  v15, and raised `AttributeError` for every request). See `docs/api/report.md`.

- Demo seed command for real test sites: `bench --site <site> execute
  asoud_erp.demo.seed.run` (and `reset=True` to remove exactly the marked
  records). Creates «شرکت نمونه آسود» (IRR, Iran) with fiscal year,
  departments, designations, 12 employees with a reporting chain, 4 users,
  leave/payroll/attendance, customers/suppliers/items with stock,
  submitted sales/purchase invoices, and workflow request types with
  requests in several statuses — all through standard ERPNext/HRMS
  documents and the asoud APIs. Refuses without developer_mode (or off
  test/demo sites) unless forced.   Demo parties carry the company currency
  and IRR price lists so every invoice is created without conversion;
  `asoud_erp.demo.seed.check` reports remaining demo-marked records.
  `selling.create_sales_invoice` and `buying.create_purchase_order` accept
  optional `currency` and price-list overrides (a new document otherwise
  inherits both from the default price list).
  See `docs/demo-seed.md`.

## 0.12.0

- Account operations of the personnel file (`auth`): enable/disable a login with
  `set_account_enabled` (idempotent per request id, and it clears the open
  sessions of a disabled account), `get_account_status` with roles, allowed
  modules and data scope, and `get_login_history` from the native Activity Log
  and sessions without exposing session ids.
- «ارسال مجدد دعوت» is refused once the account has a recorded login, with a
  Persian message pointing at the password reset instead.
- `get_employee_access` also returns `access_level`, `modules` and `data_scope`,
  and `sync_employee_access` keeps the Company and Department User Permissions of
  the login in step with the Employee.
- The direct manager's photo is part of the organization section of the personnel
  file (the private Employee file first, the personnel photo record as fallback).
- Document templates (`document_templates`): map request, user, company and system values onto an
  ERPNext Journal Entry or Material Request; ready-made presets; account and warehouse checks.
- Workflow System Action stages now run: create a document from a template, change the request's
  display status, or send an in-app notification. Failures roll back and follow the Error route
  (or stop the instance as Failed and notify System Managers).
- `workflow.save_stage_routes` sets a stage's exits per decision (approve, reject, return,
  success, error).
- Submitting a generic request completes the requester's own form stage, so it reaches the next
  stage at once; the requester can edit it until it is reviewed (`update_request`) or cancel it
  (`cancel_request`).
- New assignees: the initiator's department and direct manager. Stage settings: description,
  rejection reason required, and for user tasks drafts on/off and all fields required.

Fixes:

- A rejection without its own route no longer continues along the stage's default route.
- A stage assignee who is not the requester (for example the direct manager) can open the generic
  request they act on; before, completing such a task failed with a permission error.

## 0.11.0

- Personnel file API (`personnel_file`): one aggregated file per employee from Employee, ERPNext
  Contract, HRMS promotions, transfers, salary assignments and slips, attendance, leave, private
  files and change history; the employee's own file and home screen; public announcements.
- HR writes: contracts with signed copies, promotions applied by HRMS, announcements.
- Personnel documents keep category, number and expiry; Employee fields for marital status, blood
  group, emergency contact, company email, branch, direct manager, probation and contract dates are
  editable through `personnel.update_personnel`. Bank details stay out of this API.

## 0.10.0

API modules on ERPNext/HRMS, each documented in `docs/api/` and covered by
integration tests on a real site (see `docs/backend-roadmap.md`):

- Dashboard: home figures (today's receipts and sales, bank and cash balances, open
  documents) and system status for the settings screen.
- Selling, sales pipeline and payments: sales invoices and returns, quotations,
  sales orders, delivery notes, payment entries with allocation.
- Stock and buying: items, stock balances, stock entries, purchase orders,
  receipts and supplier invoices.
- HR self-service: leave (balance, apply, approve), check-in, missions, salary
  advances, expense claims, payslips, attendance and holidays.
- Payroll (structure assignments, payroll runs), projects and timesheets, POS
  sessions and invoices, ERPNext financial and stock reports, IT issues and assets.
- Request types: short title, category and visibility settings; Multi Choice, User,
  Department and Item Table form fields validated against ERPNext masters; default
  values and help text on fields.

Security:

- Request creation enforces the request type's initiator roles and user-submission
  setting (both were stored but not checked).
- `sync.execute_mutation` binds a request key to its user; another user's key no
  longer replays that user's response.
