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
