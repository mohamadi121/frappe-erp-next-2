# Access management delivery notes

**Expanded request status: incomplete. The user subsequently explicitly requested publication to GitHub main; publication does not certify implementation completeness or passing CI.**

The working tree consolidates the existing profile/account services and UI. Deploy
both repositories together after CI review and run `bench migrate` for the guarded
provenance field, indexes and conservative legacy review patch. No production data
or native ERPNext/Frappe/HRMS code was modified during this work.

Legacy mutations reject; internal technical assignment/onboarding/workflow code is
preserved. Existing profile matrices, specialized action enforcement, account invitation,
activation, disable/cancel, representation and shared DocTypes were already present
and remain in their original services. Linking an existing global account preserves
its grants; it does not silently convert them into a company-specific account.

Migration keeps identities and permissions intact. Ambiguous company ownership,
technical roles and unresolved links get review receipts/audit instead of guessed
conversion. A data administrator must resolve those records on the installed site.
Unscoped device drafts are retained and can be exported from the existing import
screen. The executable view describes managed DocType grants with scope warnings;
record-level access remains the server's decision on each actual operation.

## Intentional test migration (not executed)

- Migrated the ten legacy role/category/tree/summary test entry files to the
  unified access-profile scenarios. Their registrations share the current profile
  fixture module; extracted assertions remain intact and execute once per entry.
  The retired UI is not restored. RTL, invitations, representation and matrix
  coverage remains in the existing profile/HR suites.
- Replaced old automatic grant queue success/replay tests with no-queue and
  pre-transport rejection cases in `role_offline_queue_test.dart`.
- Moved unauthorized/HR/System Manager, server-scope override and narrow-screen
  denial assertions to `user_access_states_test.dart`; retained navigation tests.
- Historical backend fixtures now seed native documents directly. Existing internal
  technical delegation, self-assignment, company isolation and escalation assertions
  still exercise `role_assignment_service`. Public retirement has explicit deny tests.
- Added provenance overlap/refresh/legacy/corruption cases and integration cases for
  import duplicates, inactive accounts, links, history revisions, migration retry and
  audit rollback. The existing CI module list includes `test_office_permission_profiles`.
- Expanded the existing HR HTTP spec (already in `test:api`) with allowed scoped
  delegate without Employee, denied ordinary user, wrong-company and import preview/
  confirmation/delete cases. No credential from an actual server was used.

## Verification and release limits

Static Dart analysis of lib/test reported no code issues; its telemetry write outside
the sandbox failed after analysis. Ruff and Python AST/JSON parsing are checked
separately. Tests, application build, bench migration, runtime/emulator inspection,
deployment, commit and push had not been executed at the initial implementation review. In particular these static checks
are not evidence that CI or a real-site migration passes.

The committed dependency graph was consulted. Graphify CLI and Python package are
not installed, so its derived graph artifacts could not be refreshed here.

## Expanded-request changes and remaining work

Implemented in the continued working tree: explicit trusted site designation and
last-admin protection; no first-login election or legacy System Manager promotion;
new-form read/submit grants in the existing action store and catalogue; rejection
of new dormant grants; protected administrator directory display; additional
fail-closed frontend paths; retirement of auth.sync_employee_access. Added/updated
pure, integration and widget cases without executing tests.

Still unresolved (not implied complete by metadata or static analysis):

- A complete business-permission mapping of all current API methods, frontend
  routes/buttons, custom/native DocTypes and reports. The current manifest counts
  466 non-guest, non-protocol methods after the upstream main merge; that count is not permission coverage.
- Site designation grants company scope and ASOUD role gates, but does not yet
  provision every necessary native document permission. Therefore universal
  operational access for a named site administrator is not proven or complete.
- Consistent effective capability/scoped action handling across every module,
  including supervision/unit scopes, sensitive outputs and native/custom-role
  combinations. Existing record/field/business denials were retained.
- Reviewed migration of existing forms to explicit dynamic grants. Existing forms
  intentionally retain their original schema rules; new generic forms get the
  explicit lifecycle. All workflow-dependent readiness combinations and existing
  form integration fixtures need a full compatibility review.
- Full CI permission-contract/consumer-drift enforcement and HTTP boundary coverage
  for the new designation and dynamic-form rules. No test files remain deleted;
  compatibility of the updated scenarios still requires the authorized GitHub CI run.

No test, bench migration or runtime deployment was executed. The source was committed
and synchronized with upstream main for the subsequent explicit publication request. Static
checks do not establish that the full integration suite passes. The source changes
must not be deployed as a completed implementation of the expanded request.

## Publication preparation

The user explicitly requested direct publication to main in both repositories.
Upstream main was fetched and merged without force: eight frontend commits and
seventeen backend commits were preserved. The frontend changelog conflict was
resolved by retaining both histories. Backend Ruff passed, and the API manifest
was regenerated from the merged source (466 methods). Tests remain unexecuted.
Temporary worker files and the unrelated local backend .gitignore change are not
part of this publication. Outstanding implementation requirements above remain.
