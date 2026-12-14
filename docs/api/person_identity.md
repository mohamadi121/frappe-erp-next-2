# Shared person code (ASOUD)

In the existing `POST asoud_erp.api.v1.party.save_party`, send a stable
`identity_request_id` (UUID) for an individual creation. Keep the same key
and payload when retrying. It is scoped to the current actor and bound to the
original office; changing the payload or office under the same key is rejected. Role and
office checks still apply. Existing keyless personnel clients can still
register where the organization scope is valid.

The existing Party/personnel response can return `shared_person_code`
(string or null) and `identity_review_required` (boolean). The display code
comes from the single active accounting detail on the individual Party or
an explicitly linked Party in the same valid organization. The cross-office
response contains the code only, not the detail or other Party's metadata.
No detail, multiple linked details (including inactive ones), or a pending
identity conflict leave the display code empty. A legacy Party can show its
existing detail without an identity backfill.

Initial registration uses one accounting group for the initial role. Later
roles reuse that detail; regular edits never allocate a missing legacy code.
Editing an existing individual that has no floating detail yet with a chosen
`detail_group`/`detail_groups` is rejected with a Persian error saying the
person has no floating detail and must be reviewed first; a save without a
chosen group still succeeds.
The existing accounting allocator preserves group starting codes, serializes
site-wide and skips codes already assigned in any group. The existing unique
field and primary key remain unchanged. Multiple ledger accounts can use the
same detail when mapped to its group under the existing accounting rules.

Organization scope follows native Company links to a root group; a registered
standalone office is its own scope unless a textual parent declaration makes
the affiliation unresolved. Verification is independent of the display code.
New Person Identity rows use an opaque technical key. Existing identity,
Employee and accounting IDs do not change.

`party.list_parties` and the saved-person response additionally expose
`identity_verification_status` (Pending, Verified or null) and the server's
`can_review_identity` capability. `POST party.get_identity_review_options`
accepts `company` and `profile`; it returns `can_confirm` and a list of
authorized, matching verified sources (`profile`, `name`, `office`), not
national-ID evidence. The Flutter review action is online-only.

`POST asoud_erp.api.v1.party.review_person_identity` is an explicit, online
action for existing System Managers with write permission to the target and
authorized company access to every involved profile. `profile` confirms the
identity of a new registration or an eligible older personnel profile after
review of its valid national ID.
Optional `source_profile` instead assigns the already verified identity
of an authorized profile in a different office of the same organization,
only when both national ID values agree and the target has no competing code.
`source_profile` does not bypass the explicit matching checks. The review returns
`shared_person_code` and `verification_status`. This is not a bulk or
automatic mapping API. Confirmed national IDs are not editable in the normal
Party/personnel form. An already claimed national ID is kept as restricted
review evidence on a candidate only, without modifying or bypassing the
existing unique index on Party Profile national IDs.

No automatic backfill is included. Before rollout, sync the two DocType
schemas in a test site; inspect the read-only mapping report on an authorized
isolated copy before any separate legacy-data decision.

Dry-run command (local authorized test site only):
`bench --site <test-site> execute asoud_erp.services.person_identity_audit.mapping_report`.
It prints counts and opaque Party record references for manual investigation.
It performs no writes and never proposes a merge on the strength of a name match.

The existing HR onboarding endpoints (`register_personnel` and
`bootstrap_hr_lead`) and `onboarding.save_admin_profile` accept an optional
`identity_request_id`. The updated app sends it on initial registration.
HR candidates needing identity review are saved without automatically opening
an account or creating an Employee or accounting records. Existing account
links are not reassigned. If the administrator registers before the first
office exists, that new registration reserves the request key until the same
administrator creates the first office. A new, unambiguous admin registration
uses the configured Employee detail group without creating Employee or
employment records. Opening the read-only own dossier does not bind an identity.

For new offices, `setup.get_office_organization_options` returns the existing
registered groups the creator may write. `setup.save_office` accepts their
native `parent_company` ID on creation only; cross-office access and the
valid Company hierarchy are checked again. The old literal «ندارد» means no
parent. Other legacy text remains untrusted and is never resolved by name.

Before considering any bulk legacy-data work, run the inventory on an
authorized isolated copy, classify missing/ambiguous links and invalid office
scope, then review only rows with verified evidence and explicit office
ownership. Prepare a dry-run mapping keyed by Party and verified organization,
show old and proposed references, and obtain approval before even a small
pilot. Cross-office links, conflicts, and records missing evidence remain
unmapped. Preserve existing native/financial IDs and historical snapshots.
There is no bulk allocation or merge. An authorized reviewer can confirm an
individual legacy personnel profile through the same review endpoint if the
profile's existing national ID is valid and unambiguous in the registered
organization. This verifies the identity; it does not allocate a missing
legacy detail or rewrite an Employee identifier, account, or accounting detail.

Personnel creation calls without a client identity key also use the existing
allocator when the office has a verified organizational scope. The offline
sync adapter derives an identity key from its existing request key when an old
client did not supply one; replay still uses the original payload fingerprint
and rechecks access before reading the result.
