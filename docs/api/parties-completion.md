# Party completion contract

Existing `ASOUD Party Profile`, Person Identity, Floating Detail, Customer,
Supplier, Employee, Contact, Address, Bank Account and native audit records remain
authoritative. No core edits, invented identities or automatic historical merge.

`party.list_parties` retains its list response; optional `start,page_length,status,
kind,review` add bounded paging (default 30, maximum 100). Existing `company,role,
search` inputs remain. `party.get_party_page` returns `company,items,total,
next_start,allowed_actions`; `party.get_party(company,name)` returns one freshly
authorized profile. All filters and native record permissions precede count and
page selection. Search covers names, identifiers, phone and authorized detail
codes. `status` is active/inactive/all; `review` is all/identity/missing_code/incomplete.
Rows include consistent `floating_details,detail_groups,profile_revision,
allowed_actions`. Financial values are omitted without independent finance access.

Saves require a real authorized company. Existing company ownership is immutable;
ambiguous legacy records remain for explicit review. Current clients send a revision
on edits and a stable `identity_request_id` on both person and organization creates.
Retries reauthorize and never bypass native Customer/Supplier permissions. An
unauthorized banking payload is rejected, not silently discarded. Employee bank
and HR master data retain their existing specialized paths.

Signed-in directory pages use online authorization, without merging stale synced
cache rows into successful server pages. Unsent drafts are preserved independently;
permission errors and empty/offline states are distinct. All five banking fields,
credit and opening metadata are excluded from persisted party cache. Sensitive
bank changes remain online-only. Preview keeps the existing demo repository path.

The paired client keeps existing pages/components and adds server-backed filters,
paging, action visibility and identifier-based detail reload. No broad UI redesign.
Further native contacts, bank accounts, status history and import/export contracts
will be recorded here before implementation. Business-policy gaps are recorded in
the P01–P23 delivery report, never silently filled with guessed data or rules.

Validation: code/diff review only. No local test, lint, analysis or build commands;
no CI/workflow/test-configuration edits. Authored regression cases are not evidence
of passing execution until GitHub CI runs them.
