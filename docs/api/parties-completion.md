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
Native contacts, bank accounts, status history and import/export follow the contracts
below. Business-policy gaps are recorded in
the P01–P23 delivery report, never silently filled with guessed data or rules.

Validation: code/diff review only. No local test, lint, analysis or build commands;
no CI/workflow/test-configuration edits. Authored regression cases are not evidence
of passing execution until GitHub CI runs them.

## Native related records and lifecycle

`party.get_party_related(company, name, section, start=0, page_length=30)` accepts
`contacts`, `addresses`, `banks`, `categories`, or `history`. The response contains `items`,
`next_start`, and native `allowed_actions`. All reads first authorize the Party.
Contact and Address use exact Dynamic Links to that Party; bank accounts use its
authorized Customer/Supplier link and always require independent banking rights.
Employee bank accounts remain exclusively in the HR banking flow. History exposes
actor/time/change-field labels, never old/new sensitive values.

`party.save_party_related(company, name, section, values, record=None, revision=None, request_id=None)`
is online-only. `values` contains allowlisted native fields. Existing records must
already belong to the exact Party and pass native write permission and revision.
New native records require create permission. No fallback elevation is allowed.
New Contact/Address submissions from the paired client carry a stable UUID
`request_id`. The existing technical ASOUD API Request receipt stores only the
payload digest and resulting native name, under the locked Party; retries recheck
current permissions. Banking values never enter this receipt.
Related selections include `options` and independent `warnings`. Contact fields:
`first_name,last_name,designation,department,is_primary_contact,email_id,phone,mobile_no`.
Address fields: `address_title,address_type,address_line1,address_line2,city,state,
country,pincode,email_id,phone,is_primary_address,is_shipping_address,disabled`.
Bank fields: `account_name,bank,iban,bank_account_no,is_default,disabled,party_type`.
`party_type` is an explicit existing Customer/Supplier link, immutable on edits.
Contact phone/email edits retain nonprimary native child rows; omitted primary
phone channels are preserved. Native primary-record side effects require write
permission on the affected previous primary rows as well. Related create/update
audit entries contain field names, never bank values. History returns actor names,
creation times and safe change labels; raw Version JSON is never returned.

The role gate for directory/save/import/export is System Manager, Accounts Manager
or Accounts User; related records additionally allow HR Manager subject to native
Party and related-record grants. Status needs System Manager or Accounts Manager.
Banking additionally requires Bank Account grants and never exposes Employee banks.
Examples of validation failures: «نسخه پرونده ارسال نشده است؛ فرم را دوباره باز کنید.»,
«رکورد تغییر کرده است؛ آن را دوباره باز کنید.» and «مجوز تغییر اطلاعات بانکی را ندارید.»

`party.set_party_status(company, name, disabled, reason, revision)` is online-only,
requires native write permission plus the existing manager role gate, locks the
Party, rejects stale revisions, checks active HR/financial dependencies, and writes
a native Comment and Version. It never disables linked Customer/Supplier/Employee.
Legacy `disable_party` now requires reason/revision too; keyless disabling is refused.

Native field metadata protects credit/opening amounts on raw REST/Desk/report/print
alongside the existing party banking fields. Only the authorized API can change the
credit ceiling; opening balances remain owned by accounting documents.

## Foreign identity and workbook scope

Party `nationality` and `residence_country` reuse existing Country links. A new
optional `foreign_identifier` stores a foreign registration/passport reference,
never a fabricated Iranian national ID. Country plus identifier plus company is
unique. Existing verified domestic identities cannot silently change country.
Blank country on legacy records continues to mean the existing domestic contract.
Foreign identity evidence remains pending until explicitly reviewed; the client
must not label it verified merely because the form saved.

Spreadsheet import uses the existing XLSX/file-picker infrastructure. Import rows
are explicitly limited to basic identity/contact fields and one role, 100 rows per
request; banking and financial columns are refused. Each row has a stable request
UUID. Preview performs read-only input/permission validation and does not promise
that native constraints will remain unchanged before commit. Commit
rechecks authorization and reports real row success/failure, keeping successful
receipts for retries. Export is permission-checked and limited to the currently
requested authorized page and safe basic columns; it does not claim whole-database
export or expose bank/financial values.

## Detail completion and native categories

An existing reviewed Individual without a shared detail can send
`manual_person_code` plus an explicit group to `save_party`, with its current
revision. The same office policy and manual-assignment grant apply as on create;
existing codes cannot be replaced. The form remains the completion entry point.
`floating_detail.list_floating_details` additionally accepts `unlinked_only=1`;
that predicate is applied before pagination, with `start` and `page_length` (max
100). Each detail includes both `linked_doctype` and `linked_document`.

Related section `categories` projects the existing Customer/Supplier group as
`party_type,group,name,modified` plus native group options. It allows only editing
an existing authorized linked master with revision; it does not create another
classification table. All existing Party links of that master must be authorized.

Native controller references (no core changes):
[Contact](https://raw.githubusercontent.com/frappe/frappe/version-15/frappe/contacts/doctype/contact/contact.py),
[Address](https://raw.githubusercontent.com/frappe/frappe/version-15/frappe/contacts/doctype/address/address.py).
