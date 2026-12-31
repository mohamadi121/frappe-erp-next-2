# Office-bound access templates and user accounts

## Protected administrator and office profile contract

All responses use the existing v1 envelope. Every route checks the current
actor and company. No role, profile name, client flag or first login confers
site authority. All changes to the office matrix are online.

- A delegated editor needs the office's existing `ASOUD Role Assigner`
  authority or the explicit `access.manage` action for the current office.
  Neither permits editing one's own account, changing a site administrator,
  administering specialist permissions or exceeding the editor's live native rights.
- `list_profiles(company)` adds `admin_profile`, separate from assignable
  `profiles`. For an authorized site administrator it is a computed object
  with `name="__site_admin__"`, `title="مدیر کل سیستم"`, `description`,
  `company`, `site_admin=true`, `protected=true`, `readonly=true`,
  `enabled=true`, `user_count`, `grants` and `action_permissions`. Otherwise it
  is null. It reflects the current site's supported catalogue, excluding
  inactive features. It cannot be assigned, saved, imported, disabled or
  deleted. The live record, confidentiality and workflow rules still apply.
  Non-grantable site descriptors are included only in the site administrator's
  view of this matrix. They cannot enter ordinary profile or account grants.
- `list_profiles` and `get_account` expose `can_edit_actions`,
  `native_inactive` (Persian titles) and the same combined specialist groups
  in `secretariat_permissions`. For a new right, dependencies in `requires`
  (keys) and `requires_grants` (document → actions) must be satisfied.
  An inactive document has `inactive=true,editable_actions=[]`. Existing
  rights can be preserved but it cannot receive any new grants. For
  delegates, `editable_actions` restricts both additions and removals. When
  absent, the full `actions` list applies subject to the actor's authority.
  Excel `import_rows` may include an `action_permissions` array per template.
  Preview and commit use the same validation, office and revision checks.
- `list_profiles.personnel_count` includes people without a department.
  `list_profiles.departments` lists actual company departments as
  `[{name, title, count}]`. `list_accounts` accepts optional `department`
  (Department name). The office, unit, profile, search and status predicates
  run before pagination. Status `review` returns inconsistent profile links.
  Ordinary profile `user_count` includes only confirmed links. `review_count`
  separates inconsistent links. `list_accounts` includes `profile_mismatch`.
- `get_account` exposes `site_admin`. The site administrator has the protected
  matrix and `token=null`. `profile_mismatch` and Persian `profile_warning`
  flag inconsistencies separately from a merely older copy. Changing a
  profile on `save_account_access` requires `profile_operation`. Use the live
  `get_account` preview, its `token`, `profile_revision`, `proposed_profile`,
  `proposed_grants` and `proposed_actions`. A stale version or a change to the
  profile field alone fails before writing. Copy/revoke preserve personal
  rights. Profile-source history has `document="profile"`,
  `profile_before_title`, `profile_after_title`, `profile_before_revision`
  and `profile_after_revision` even if no individual permission changed.
- When using the username/channels variant of `create_account`, send
  the entire selected profile's `grants`, `profile_revision` and
  `action_permissions` (may be omitted for an empty action set).
  Server and reviewed template must agree. A partial selection fails with
  «مجوزها با نسخهٔ انتخاب‌شدهٔ پروفایل یکسان نیستند.» Use the no-profile
  variant for an independent document matrix. Profile copy uses the same
  operation as existing accounts and rolls back together with creation.
- Linking an existing user does not itself migrate permissions.
  `get_account` includes `can_adopt`, `adoption_token` and `adoption_notice`.
  An eligible legacy account may be explicitly confirmed by a site
  administrator with `POST create_account(company,employee,adoption_token)`.
  Recheck identity, scope, roles and revisions under locks. Only an empty
  office matrix is created. Ambiguous grants, other offices, protected
  identities and stale reviews are refused with a Persian explanation.
  Never infer copied rights from a manual grant or migrate in bulk.

## Copy provenance and reviewed operations

The existing Access Assignment stores `permission_sources_json` (schema 1), guarded
against direct writes. Deploy with `bench migrate`. Missing metadata means all
existing rights are independent; no historical source is guessed. `get_account`
accepts optional `profile_operation` (`apply`, `refresh`, `revoke`, `base`) and
`profile` to preview `proposed_grants`, `proposed_actions`, `profile_revision`.
`save_account_access` accepts the same operation and revision and checks that the
confirmed grants/actions equal the current server preview. Refresh/revoke retain
independent rights, including overlaps. `base` explicitly clears both matrices in
this company only. `permission_sources` and `access_history` expose provenance and
bounded before/after history. Template edits never update snapshot copies. Explicit live links are updated atomically after reviewed confirmation (below).

## Directory and profile revisions

`save_profile` additionally accepts optional `enabled` (0/1). Omitting it preserves
the existing state. Disabling a template prevents new copies; it does not revoke
previously copied snapshot permissions. For live links, disabling removes only the profile contribution and preserves independent grants and personal denies. Profile lists expose `user_count`, counting
distinct linked accounts in the requested company, and exclude technical role
definitions that are not access templates. `list_accounts` accepts optional
`start` (default 0), `page_length` (1–100, default 50), `search`, `status`
(`active`, `pending`, `disabled`, `no_account`, `inactive_personnel`, `review`),
`department` and `profile`.
It still returns an array; filters run before pagination, ordered by employee name
and id. An empty status includes inactive personnel. Profile/account writes and
their strict audit records share a transaction; disabled or companyless templates
cannot be newly applied. Native permission changes require review in the client
in addition to the existing specialized permission confirmation.

## Office-managed account lifecycle

`get_account` exposes the linked HR contact information, personnel code,
native creation/last-login/modification dates and recent office-scoped
account audit entries, without returning secrets. Its four status keys
match the account directory: `no_account`, `pending`, `active`, `disabled`.

`POST access_profiles.change_account_state` accepts `company`, `employee`,
`action` (`disable`, `enable`, or `cancel_invitation`) and a short `reason`.
The server validates the existing active personnel link and requires the
site Administrator for changing a global login; an office permission
delegation alone does not grant this ability. Disable revokes the native
API key, password reset key, outstanding ASOUD account tokens and temporary
password validity. Disable and cancel invitation schedule native session
revocation after the transaction succeeds. Cancellation leaves an
unactivated account in the pending state so a fresh invitation can be
issued. No HR records, assignments or permission templates are rewritten.

## Architecture and migration

Templates extend `ASOUD Role Definition` with optional `company`,
`template_permissions` and unique `template_key`. Native `Role Profile` remains
the technical identity; a new template has no base roles and is never attached
to users as a shared permission role. `ASOUD Access Assignment` adds optional
`company` and `employee`. `managed_role` is optional only for a valid scoped
assignment. Actual rights remain native `Custom DocPerm` on a deterministic
account/office `Role`. No parallel permission engine or core patch is introduced.

Deployment requires **`bench migrate`**, not manual SQL. No deployment is performed
by this change. The provenance patch adds a guarded metadata field and directory indexes. It adopts only
legacy templates with verified company/Employee/account-role dependencies, in place,
without changing grants. Technical/global/ambiguous records remain unchanged and get
an audit plus durable review receipt. A retry skips an unchanged reviewed revision.
Correct ownership through an administrator-reviewed migration before retrying unresolved rows. Existing companyless profiles remain available read-only through
the legacy review endpoint, outside the assignable profile directory.
`user_access.editor` remains available for inspection; the old companyless
`user_access.apply` mutation now rejects new global grants explicitly.

The technical `Administrator` and active designated site administrators
have site-wide office membership.
`System Manager` by itself no longer establishes membership of every office.
Existing explicit Company User Permissions, office role assignments, active
Employee membership and the existing restricted service-identity policy remain.
The native last-named-admin protection is unchanged.

## Common contract

Prefix: `asoud_erp.api.v1.access_profiles.`. All methods are authenticated and
require an existing `company`, office membership and either site administrator authority or
the existing `ASOUD Role Assigner` delegation (global or assigned in that office).
No Employee record is required for the administrator/delegate. Every specific
Employee or profile is checked against the requested office before use.
Read methods accept GET/POST; mutations accept POST only, with native CSRF.
Responses use the normal `message: {ok, data, meta:{api_version:'v1'}}` envelope.
Unauthorized calls return PermissionError (403); invalid inputs or stale data
return the normal Persian validation/conflict error. No offline queued grant writes.

| Method | Arguments | `data` |
| --- | --- | --- |
| `list_profiles` | company | profiles, catalog, examples, admin_profile, departments, personnel_count, can_edit_actions, native_inactive, secretariat_permissions |
| `get_profile` | company; optional name, preview, grants, action_permissions, enabled, title, description, preview_user, history_start | profile; preview and bounded history |
| `save_profile` | company, title, grants; optional description, name, modified, enabled, action_permissions, action_request_key, preview_confirmation | saved profile |
| `delete_profile` | company, name, modified | deleted template name |
| `list_accounts` | company, optional start, page_length, search, status, profile, kind, department | paginated Employee rows, including personnel_status, department, account_status, profile_mismatch and contact_methods (not contact values) |
| `get_account` | company, employee | employee, title, designation, company, user, legacy, profile, token, grants, catalog |
| `create_account` | company and employee, plus contact or username/channels with optional profile, grants, action_permissions and profile_revision, or existing_user, or adoption_token | account and optional activation |
| `save_account_access` | company, employee, grants, token, optional profile, profile_operation, profile_revision, action_permissions and action_request_key | account |
| `invite_account` | company, employee; optional registered=1 or delivery=manual_code | activation-service response |
| `get_legacy_report` | company | assignments, profiles, notice |

Profile shape: `name,title,description,company,modified,readonly,enabled,grants`;
list entries additionally include `user_count`.
`grants` is a map of actual DocType to arrays of supported actions.
These include `read/create/write/delete`, `submit` for eligible Attendance,
Full and Final Statement, Shift Assignment and employee-linked Contract,
`cancel` on Attendance and Full and Final Statement, and GL Entry `report`
when the site's native permissions support them.
A manual save replaces this account/office matrix. Missing actions remove the
corresponding stored rights; use `profile_operation=revoke` to remove copied sources
while retaining independent rights. No rights in another company are removed.
Native action selection is independent: create/write/delete do not add read. Native document invariants, specialist prerequisites and record authorization remain mandatory. Account create-only opens a blank Group form; readless edits/deletions are rejected because no active operation-specific referral exists for this document. Other operations expose operation_conditions; a native tick alone does not grant an ASOUD specialist route. Unsupported keys/actions reject,
never silently disappear. Submit/cancel/amend and other advanced actions are not
granted by create/write. A non-root delegate cannot grant rights beyond his own
real permissions in that office.

Duplicate titles are rejected within one office (case insensitive). Different
offices may reuse a title. Updates require the returned `modified` token;
account updates require the assignment `token`. Company and User row locks
serialize competing changes. Native unique role/template keys prevent duplicates.

Deletion is restricted to an unused template in the same office. Legacy/global
profiles and templates referenced by accounts cannot be deleted. Revoking a
template removes its copy while retaining independently granted overlaps.

### Adding modules and documents

Register real DocTypes in `services/permission_catalog.py:MODULES`, or use the
app-side hook `asoud_office_permission_catalog = ["my_app.permissions.catalog_rows"]`.
A provider returns rows with `module`, `doctype`, `title`, optional `group` and
`actions` (a subset of read/create/write/delete). It cannot override existing rows.
Flutter reads this catalog; catalog-only additions need no Flutter code change.

Before adding a document or request, verify office ownership and enforcement in
lists, direct reads, writes and custom APIs. Only installed, company-bound DocTypes
with supported native operations are offered. Forms sharing one DocType don't
automatically gain separate privileges. Child-table and field-detail permissions
are not offered until the server can enforce them consistently.

## Account and application behavior

Account creation locks and links an existing active Employee; it never creates an
Employee or a Party Profile. The account initially has the native Employee role
plus an empty scoped grant role. No HR/accounting role is inferred from Designation.
The Company User Permission is created explicitly. No permanent Employee or
Department User Permission is introduced that would prevent a later legitimate
HR grant. Native personal access is still checked.

Omitting `contact` makes the server use the Employee's saved contact. With
`invite=1`, email delivers the login and one-time activation code; SMS delivers
the login and expiring temporary password (not returned to the client). SMS needs
an HTTPS POST gateway and email needs outgoing mail. Registered re-invites verify
that the current Employee contact still matches the login. Gateway acceptance does
not prove handset delivery. Existing explicit-contact clients remain compatible.

Manual delivery (`delivery=manual_code`) keeps the existing login identifier
but requires neither outgoing mail nor an SMS gateway. The response shows the
identifier and a 72-hour code exactly once; `get_account` exposes only the
`activation_pending` status, never the code. Reissuing voids older activation
codes. The existing activation endpoint accepts a manual code only for the
pending account with a current active Employee and Access Assignment in the
recorded company, and requires choosing a new password. Deploy with
`bench migrate` to add the optional company link on existing token records;
legacy email invitations and password resets retain their previous scope.

An existing login is not silently linked to a second Employee. Native HRMS v15
forbids a single login on two active Employees. The employer explicitly requires
**one shared login**, not independent accounts. That acceptance criterion is **open**:
the existing Party Profile also has one Company/Employee link and a globally unique
national identity. A reviewed extension of the existing identity/office links and
all affected personnel resolvers is required; neither invariant is bypassed here.

Invitations use existing activation services: configured outgoing email or an
existing one-time temporary-password response for mobile logins. Temporary passwords
are displayed once, never persisted by Flutter, and must be changed before normal
API use. No SMS delivery is invented. Without outgoing email, invite returns the
existing explanatory error. Creating without immediately inviting remains supported.

Home/settings opens `AccessProfilesPage(company)`. User management remains a
separate tile opening `OfficeUsersPage(company)`. Select a template during
creation or in the access tab. The latter previews a union with current
personal rights. Only explicit confirmation writes it. Editing a template
does not change any user grant.

## Server office boundary and supported matrix

Native wildcard permission/query hooks add a denial-only office boundary over
Frappe permissions for company-owned documents and employee-linked records.
Foreign document reads (including `frappe.client.get`) are denied. List filters,
personal records and same-office writes are scoped as well; changing company via
ordinary document editing is rejected for managed accounts. Existing workflow
record gates remain authoritative inside the office.

Only installed catalogue documents with an actual Company owner and native
supported operations are exposed as selectable template rows. Unavailable actions
are `—`, supported but ungranted actions are unchecked. Expand/collapse has no
grant side effect and parent rows never cascade rights.

### Explicitly not claimed as complete

- Shared masters with no office ownership, query reports, and field/child-table
  detail permissions are not exposed as fake selectable controls. Native field
  readers currently combine roles globally; office-scoped field controls need
  full reader coverage before exposure.
- Application actions use the relevant specialist gate as well as native
  prerequisites. A document grant alone does not authorize an independent
  specialist operation. Existing unconverted accounts retain their native roles.
- The accountant example is an optional, unsaved preview limited to installed,
  genuinely supported catalogue rights. It never overwrites an existing accountant
  profile and never assigns rights to users automatically. Reports not enforceable
  by the current office-scoped paths are omitted, not represented by fake grants.
- The legacy report is read-only. Resolving/migrating old global grants is an
  explicit manager-reviewed future action, not an automatic conversion.
- One shared login across two offices is required but not implemented. Tests with
  independent accounts prove only office-grant isolation, not this shared-login
  acceptance criterion. Do not deploy this partial feature as complete.

These limitations mean the entire requested specialist-permission experience must
not be advertised as fully finished or deployed yet.

## ویرایش کاتالوگ مشترک

- مسیر: «پروفایل‌های دسترسی ← ساخت یا ویرایش پروفایل ← مدیریت کاتالوگ مشترک».
- فقط حساب `Administrator` می‌تواند ساختار سه‌سطحی را ذخیره کند. این ساختار بین دفترها مشترک است، ولی مجوزهای هر پروفایل و حساب همچنان دفترمحور هستند.
- `list_profiles` و `get_account` ساختار نمایشی را در `catalog_layout` برمی‌گردانند. `save_catalog_layout` از طریق POST، درخت `modules` و نسخهٔ `version` را می‌گیرد تا ذخیرهٔ هم‌زمان روی تغییرات دیگری ننویسد.
- تغییر نام یا حذف از کاتالوگ، اسناد واقعی و مجوزهای قبلی را تغییر نمی‌دهد. «بازیابی سند موجود» ردیف ارائه‌شده توسط سرور را دوباره نمایش می‌دهد. ردیف دستی تا زمان پیاده‌سازی کنترل واقعی سرور هیچ مجوزی نمی‌دهد.
- در زمان انتشار بک‌اند، به‌روزرسانی معمول DocTypeها باید فیلد نمایشی `access_catalog_layout` را در تنظیمات آسود همگام کند. این تغییر به بازنویسی داده‌های قبلی نیاز ندارد.

## Imported templates, existing accounts and executable scope

`POST save_profile` has an alternative import contract: `company`, `import_rows`
(array, 1–200 entries with `title`, `description`, `enabled`, `grants`), optional
`import_confirmation`. Without confirmation it returns `rows`, `duplicates`,
`confirmation`, `created: []`; with the matching current preview it atomically
returns `created` profiles. Duplicate names are rejected and no account receives
any grant. The Excel screen uses this same endpoint and the installed catalog.
Examples reuse existing presets, excluding owner-only/field-level grants and
technical/system delegation. They are previews, never workflow responsibilities.

`POST create_account(company, employee, existing_user)` links an existing enabled
System User only for a site administrator, when the account already belongs to that
company and has no active Employee link. Self, service, Administrator, Guest and
protected manager accounts are rejected. Roles and User Permissions remain
unchanged. This is an identity link, not an automatic conversion of global grants;
a linked legacy account remains inspectable with `legacy=true`.

`list_accounts` adds `kind=personnel|system` (default personnel). System mode lists
only explicitly company-related accounts without an Employee in that company,
with `system_account=1`, `user_id`, name, status; no artificial Employee is created.
It supports search and active/disabled filtering before pagination. Personnel-only
filters return no matches in system mode. This directory is read-only for system
accounts; protected account controls remain in the native security services.

`get_account` adds `can_link_account`, `permission_sources`, `effective_grants`,
`effective_actions`, `scope_notice`, `user_restrictions` (document type and count,
never foreign-company record values), and `access_history`. Optional `history_start`
paginates 30 rows in descending time/id order. History includes actor, timestamp,
operation and native/specialized before/after details. `token=null` disables editing
when the account, employment or scoped native role is invalid. Stored grants remain
visible for inspection. Effective grants describe the managed office matrix at
DocType level, subject to native permissions; individual record/owner/User Permission
and workflow rules are still evaluated on every operation. They are not a promise
of access to every record. Legacy global grants are explicitly identified as requiring
native administrator review rather than silently attributed to an office.

`get_legacy_report` is site-administrator-only because legacy ownership is unknown.
`auth.current_user` returns `permissions` with `access.scope_checked` and, when
authorized for the selected company, `access.manage`. Menus refresh on company
change, return from management and application resume; the server remains authoritative.

## Retired management and local work

Public mutations `role_management.create_category/save_role/apply_templates`,
`role_access.assign_role/unassign_role` and `user_access.update_user` now reject
with a Persian PermissionError; `user_access.apply` remains retired. Historical
read contracts remain available to their authorized callers. Shared native-role
hooks and locks moved to `services.role_assignment`; onboarding, workflow actions
and the internal technical assignment service retain their identifiers and behavior.
No Frappe/ERPNext/HRMS core file or shared DocType was removed.

All access mutation prefixes are excluded from offline replay on client and server.
Queue rows stay available for explicit review/discard; reset never deletes unscoped
role drafts. The existing Excel import screen can export the current actor/site's
saved drafts for review, without replay or deletion. Reset selects only owned,
company-bound templates and exact account/company adapter roles; foreign or ambiguous
links block the preview instead of deleting access in another company.

## Explicit site administration and form actions

Site administration now requires `ASOUD Account State.site_admin_designated=1`,
an enabled System User and the native System Manager role. Existing managers are
not promoted by migration or login. Technical Administrator remains available.
The non-whitelisted service `asoud_erp.services.system_admin.bootstrap(user, reason)`
must be called from a trusted Administrator bench session for an explicitly chosen
existing account. `set_designation(user, enabled, reason)` is restricted to that
site authority, serializes changes, records a strict audit and protects the last
named administrator. Direct designation writes/deletion are rejected. No Employee
is created by either operation. The designation has not been applied to any live
account as part of this source change.

`auth.current_user` adds `is_system_admin`, `site.admin` and `office.create` to its
existing effective context. `list_accounts` adds `site_admin`; designated accounts
without Employee appear in the system-account list in every authorized office.
These flags describe site authority, not a bypass of native document/field rules.
The obsolete `auth.sync_employee_access` mutation now returns PermissionError;
the maintained internal provisioning helper is unchanged.

New generic forms (manual, Excel import or copy) store `explicit_access=1`.
Their existing profile action store accepts `form.<32-character-form-id>.read`
and `.submit`. No Role or separate grant store is created. The catalogue's existing
`secretariat_permissions` collection additionally contains form groups with
`module`, `group`, `scope`, readiness and edit/revoke flags. Read and submit are
separate. New grants require an active published form in the same company;
versions preserve keys. Disabling a form immediately makes stored grants
ineffective, without deleting their history. Native document, schema access,
workflow actor and confidentiality checks still run.

Dormant secretariat actions remain parseable historical data but cannot be newly
allocated or reported as effective. Previously selected inactive rights may be
revoked. Old custom forms retain their original schema ACL (`explicit_access=0`);
this change does not guess an equivalent migration of their historical access.

## Explicit live links and preview (2026-12-31)

The existing schema-1 `permission_sources_json` accepts additive `link_mode`
(`snapshot` by default, or `live`), `denied` and `denied_actions`. Missing metadata
remains independent. No equality-based inference, database change or migration is
performed. Existing account review/save accepts `profile_operation=link` to opt in
and `freeze` to return to a reviewed snapshot. Both use the existing account token,
profile revision, proposed native/actions and confirmation UI. `apply/refresh/revoke/base`
remain compatible. An explicit personal removal from a live contribution becomes a
deny; it survives later profile edits. Independent overlapping rights are preserved.

`get_profile(preview=1, ...)` validates the proposed unsaved matrix and returns
`preview`: `confirmation`, `affected_users`, `affected_count`, `users_truncated`,
`snapshot_count`, `dependency_changes`, `can_save`, `added_count`, `removed_count`,
`effective_grants`, `effective_actions`, `account_eligible`, `navigation`, `scope_notice`.
Each affected row contains user/employee/title, link mode, added/removed counts,
personal-deny preservation and dependency blocking. At most 100 affected rows are
returned; total/truncation remain explicit. `preview_user` may select only an actual
live-linked user. Preview is a projection of that office contribution after personal
exceptions, using existing dependency rules; record state, native restrictions,
membership, confidentiality and workflow actor remain runtime conditions. It never
switches sessions, executes an operation or loads sensitive record contents.

Saving a profile with live links requires `preview_confirmation`, tied to the whole
proposal, profile revision, current assignments/provenance and native matrices.
The company/profile/account locks, native permission updates, source revisions and
strict audit share one transaction. Failure rolls back all linked updates and clears
tentative permission caches. Revocation is enforced by subsequent server requests.
Removing a dependency required by a retained independent specialist grant blocks the
whole save; preview identifies affected users rather than deleting their grant.

Lists expose `live_user_count` and `snapshot_count` in addition to the compatible
`user_count`; deletion remains blocked while assignments are attached. `get_profile`
returns `history` (30 entries) and `history_next`; `history_start` pages the same audit.
Native catalogue rows include `independent_actions`, `requires_read_actions` and Persian `operation_conditions`.
No live data or migration was executed. Deploy paired API/client; existing baseline
schema/ownership migrations are prerequisites, with no new schema migration here.


### Final review corrections

All profile/account reads, including `_administrator`, are side-effect-free with
respect to roles/grants. Missing protected administrator rights remain measured gaps;
only the existing authorized/audited `sync_system_admin_permissions` mutation repairs
them. No read, preview or catalogue opening performs repair.

`create_account` additionally accepts optional `profile_operation=apply|link` with a
profile, revision and complete reviewed matrix. The existing default is `apply`
(snapshot); explicit `link` invokes the same live-link operation as account editing.
It never copies users when creating a profile from a template.

Four selections never toggle each other. Unsupported combinations without read are
disabled with reasons and rejected by normalize/import/save. Current safe create-only
exceptions are `Account.create` (blank Group) and `ASOUD Internal Communication.create`
(bounded secretary draft). No active operation-specific referral exists for readless
chart edit/delete or draft update, so those combinations are not enabled. Existing
native values are not automatically expanded or migrated; incompatible historical
matrices require explicit review. Specialist prerequisite selection never silently
adds a native CRUD tick; the manager selects native prerequisites separately.

Preview also returns `decisions: [{key,title,status,reason,sources}]`; selected rights
are `conditional`, absent/ineligible rights `denied`. No record-independent claim of
unconditional authority is made. The same native combination rules filter the projection.
