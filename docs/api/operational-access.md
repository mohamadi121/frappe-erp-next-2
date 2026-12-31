# Office permissions used by the app

## Independent accounting entry

`accounting.chart.create` no longer implies `accounting.chart.read`.
It still requires its own native Account permission. Without chart read, the
existing create endpoint accepts a blank Group under a server-selected company
root; it does not accept a guessed parent or expose the chart. The existing
update/delete endpoints reject such callers: this document has no active,
operation-specific referral path. Ownership or an identifier is insufficient.
Native document, company and accounting integrity checks remain. Generic lists remain read-only
permission surfaces. The mobile create-only entry reuses AccountFormPage without
loading the account list or shared detail catalogue. No endpoint or grant store
is duplicated.

The read-only `auth.current_user` call keeps its existing arguments and envelope. Its
`permissions` array contains `business.scope_checked` for current servers and
`permission_company` in the same data object identifies the office whose navigation
was evaluated. No session or no verified office means no office action is advertised.
`site.admin` describes only an active explicitly designated manager or the recovery
account. A role label alone is insufficient. Opening a feature does not approve any
record, change a workflow stage or remove a confidentiality check.

The [profile contract](access-profiles.md) supplies groups in the existing action
collection. A permission may include `requires` (other action keys) and
`requires_grants` (native document and required operations). Revocation and new grants
are checked separately. No new role, profile or DocType is generated per form.
New form identifiers remain stable across revisions. Legacy grants without explicit
provenance must be reviewed in the same office.

- Management of a form, publication and changing its state have separate gates.
  A user who can manage access does not thereby gain permission to remove forms.
- Organizational chart reading and editing are separate. Reset and privileged
  operations retain their existing additional checks.
- Contract, employment certificate, introduction letter and hiring order issuance
  are separate from template editing and payroll access.
- Native document grants are checked alongside the applicable company, employee,
  document, field, actor, publication and workflow rules. Technical, recovery,
  personal and not-yet-active actions are not assignable as ordinary office powers.
- `secretariat.open` permits operation navigation. `secretariat.settings.open` controls
  the settings entry. Each correspondence action has separate server authorization.
- Changing office or a saved assignment requires a fresh context. Operation pages
  must not rely on cached rights when a context read fails.

Installation and updates use the existing Frappe app migration. A technical role
supplements the native operational permissions of explicitly designated active site
managers only. No account is elected by first login or by migration. A designation
requires a trusted existing administrator, a reason and a native System Manager
account. Do not copy technical roles into human profiles. Existing User Permissions,
workflow eligibility, document state and record restrictions remain authoritative.

### Check before release

1. Deploy the backend to a test site, migrate, then use the matching client. Verify
   `auth.current_user` reports the correct office and `site.admin` for the designated
   account. A named manager must be explicitly designated. The existing recovery
   identity can use the trusted designation process. Never elect the first login.
2. Confirm the administrator profile lists live native and application actions,
   is checked and locked, and cannot be copied, imported over, deleted or demoted
   in either mobile editor. A raw role name must not create that view. Site operations
   are explanatory rows and are excluded from the ordinary assignment allowlist.
3. Create two matched test employees. Create the first account with a profile and
   apply it to the second account. Verify document and action sets match, then
   add an independent right, refresh and revoke the template. The separate right
   must survive. Check a stale token, a removed membership and a different office.
4. Use an operator with registration read only. Test content, attachments, download,
   registration and export separately, including a direct request after revocation.
   Keep the member, active register, recipient, confidentiality and frozen workflow
   rules. Dormant task recovery is excluded from active grants.
5. For managed accounts, chart lookups do not expose global floating-detail setup.
   Creation, editing and deletion are separate checks. Document-template delegation
   permits accounting drafts only. Test every specialty designer without publication,
   including Excel. Check that a user cannot dispatch a form merely by designing it.

See the [source inventory](access-surface.md) for all application modules and
technical exceptions. Its name matches are a review aid and cannot replace
a Frappe integration run or device acceptance tests.


## Final site-administrator contract

The sole identity authority is `services/system_admin.py`: an explicitly designated,
active internal account, independent of personnel employment/office membership, or
the technical recovery identity. A native role alone never designates an owner.
There is no first-login election or guessed migration. Primary ownership must be
explicitly established/transferred by trusted site authority, with a reason, audit
and a shared transaction lock. Direct changes cannot remove the primary owner or
last active named administrator. Bootstrap/migration implements the mechanism but
does not select or mutate an actual production account during development.

The existing protected `admin_profile` becomes account-specific effective data,
not an assumed matrix. Additive fields include `user`, `effective_grants`,
`effective_actions`, `permission_gaps`, `action_gaps` and `access_consistent`.
The directory response supplies `all_offices` and a separate `admin_catalog`. Native supported document actions, advanced actions, field levels,
shared documents and published form actions are measured against the designated
account. Only actually available powers are selected; the view remains locked.
Native-role reconciliation repairs missing supported rights without granting any
new capability to ordinary accounts. Protected administrator profiles are never
ordinary assignable/copyable/importable templates.

`site_groups` maps office.create, setup.structure, setup.accounting,
setup.first_hr, admin.accounts and admin.actions to existing live service gates
and native prerequisites. These site-only powers are not office profile grants.
Office views retain an explicit destination company; a global administrator may
inspect each office's actual forms/documents without mixing records or reusing
stale session authority. Backend and Flutter consume the same effective payload.

Designated administrator oversight includes confidential corporate correspondence
and personnel financial data through the existing record/file services with an
access audit. This does not assign a task, approve one's own request, delete a
posted financial record, erase security history or weaken native lifecycle rules.
Private technical tokens/receipts and personal impersonation remain separately
protected. Native DocPerm grants and supported per-field User Permission behavior
are synchronized in the addon; no core edit, general bypass or identity spoofing.

All verification for this correction is static. Tests, build, analyzer, lint and
CI are not run; CI configuration remains unchanged. Deploy backend/migrations and
explicitly establish the primary owner before deploying the matching client.


### Implementation and rollout (2026-12-30)

- Identity: `is_system_admin` requires an enabled internal designated User;
  System Manager alone and first login never elect an administrator. Login no
  longer treats a personal Party Profile as a prerequisite for site authority.
- Ownership: `access_profiles.get_system_administration`, `set_system_admin` and
  `transfer_system_owner` use the existing management surface. Transfer accepts
  `expected_owner`, validates the active target and records the reason atomically.
  The stable role/account lock protects concurrent transfers and last-admin changes.
- Native rights: the reserved operational role is an exact projection of the
  supported central catalog, including advanced and field-level rights. Management
  repair (`sync_system_admin_permissions`) and migration reconcile drift. Native
  User Permissions are preserved in protected Account State provenance, suspended
  through native controllers and restored on revocation. A missing referenced
  record or changed restore scope aborts revocation instead of guessing.
- Native entry points: protected Role/Custom DocPerm/User Permission document hooks
  and narrow permission-manager RPC overrides protect the reserved projection.
  Ordinary targets still delegate to the original Frappe handlers. No session
  impersonation, core edits or global permission bypass was added.
- Effective presentation: `get_account(company, user=...)` identifies the actual
  designated account, even without Employee. Ordinary account/profile flows keep
  their existing parameters. Protected templates cannot be copied, assigned,
  imported or edited. Published form actions use actual schema/native/workflow
  eligibility; unavailable actions remain unselected with gaps, not fake grants.
- Site actions: the six site keys are emitted from their actual native gates in
  `auth.current_user` and are enforced in setup/account-management services.
  Salary financial application uses the existing business action contract and
  retains final-approval, assignment, native submit and idempotency checks.
- Confidential oversight: request/form/directive/correspondence/file and personnel
  reads use existing services and scope rules. Sensitive access records only
  identifiers/category in append-only audit. Successful GET audits use the native
  Frappe transaction commit flag; no midway commit is introduced. Native workflow
  execution writes are denied; validated engine services retain their action rules.
- Office/session behavior: directory enumerates all offices; selecting one reloads
  its catalog and forms. Responses from a previous user/office/permission generation
  are rejected; protected routes discard displayed content when authority changes.

Deploy the backend and run the site's normal `bench --site <site> migrate` before
updating the client. The additive `v0_22.site_admin_ownership` patch adds protected
owner/provenance fields and reconciles **already designated** accounts. It does
not choose a primary owner. An authorized site operator must explicitly designate
an eligible named account if needed, then select that designated account as the
primary owner through the existing management panel, supplying a reason. No live
account was designated or ownership transferred during this source-only work.

Dormant modules/stages remain inactive; workflow eligibility, record ownership for
mutations, no-self-approval, submitted financial lifecycle and immutable histories
remain authoritative. A native role does not grant these business exceptions.
The protected projection can honestly show unavailable form/workflow actions when
its prerequisites are not ready. Existing plain users receive no new assignment.

Validation here consists of source/diff review, Python AST/JSON parsing, generated
API manifest and graph refresh. No tests, builds, analyzer, lint, migration or CI
run was performed; deployment and device/runtime results are not certified.
