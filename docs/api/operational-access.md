# Office permissions used by the app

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
`effective_actions`, `permission_gaps`, `action_gaps`, `access_consistent` and
`all_offices`. Native supported document actions, advanced actions, field levels,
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
