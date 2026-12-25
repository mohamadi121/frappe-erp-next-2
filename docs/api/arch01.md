# ASOUD-ARCH-01 | Architecture and API

## Current
```mermaid
erDiagram
 Company ||--o| CompanySetup : config
 Company ||--o{ PartyProfile : owns
 PersonIdentity o|--o{ PartyProfile : reviewed
 PartyProfile ||--o{ FloatingDetail : linked
 PartyProfile o|--o| Employee : employment
 Employee }o--o| Branch : location
```
## Target
```mermaid
erDiagram
 Company o|--o{ Company : parent_company
 Company ||--o{ Branch : company
 Company ||--o{ Employee : employer
 Branch o|--o{ Employee : location
 Company ||--o{ PartyProfile : scope
 PersonIdentity o|--o{ PartyProfile : approved_link
 PartyProfile ||--o{ FloatingDetail : source
 PartyProfile }o--o| Customer : customer
 PartyProfile }o--o| Supplier : supplier
 PartyProfile }o--o| Employee : employee
 Employee }o--o| User : login
```

## ADR 01
person_code remains the technical key. Only one eligible Floating Detail supplies shared_person_code. Employee.employee_number overrides it for the personnel file only. The site-wide lock, unique constraint and group_code starting value and minimum width remain authoritative. No backfill or new sequence.

## API v1
Existing message.data envelope. Authenticated setup.list_offices() adds is_group, parent_company (authorized parent or null), branches (readable names), can_create_branch and coding_policy per authorized office. Defaults: scope=site, source=floating_detail, start/width=group_code, empty prefix/suffix, personnel_default=shared, allow_override=true, can_change_code=false.
POST setup.create_branch(company, branch) requires System Manager, company access and native Branch create. Returns {company, branch}. Denied access 403. Validation 417: «نام شعبه معتبر نیست.» / «گروه شرکت‌ها نمی‌تواند کارفرمای شعبه باشد.» / «ارتباط شعبه با شرکت پیکربندی نشده است.» / «این نام شعبه قابل استفاده نیست.»
party.list_parties and party.save_party retain existing roles, shared_person_code and identity_verification_status. Boolean code_review_required signals ambiguous/ineligible linked details independently of identity review. Personnel file organization.employee_number remains a string.

setup.get_company_settings and update_company_settings return coding_policy as above with allocation=automatic and customer/supplier=initial_group. The existing generic auto_generate_detail_code switch remains separate. Defaults below can be customized for new people.

## Office policy revision 2
POST asoud_erp.api.v1.setup.save_person_code_policy(company, revision, policy) accepts a JSON object or JSON string. Requires company access, global System Manager and native setup write. Returns the effective coding_policy. A stale revision yields 417 «تنظیمات تغییر کرده است. صفحه را دوباره باز کنید.» Forbidden writes yield 403. The setup document also rejects direct changes outside the service.
setup.list_offices, get_company_settings and party.get_form_options return coding_policy including revision, can_edit, allocation (automatic/manual), prefix/suffix (up to 8 Latin letters or hyphens), width (1–18 or group_code), start (digit string or group_code), allow_override and manual_role (System Manager or Accounts Manager). Only these mutable properties are accepted. Site uniqueness and the original primary group for customer/supplier are invariant.
party.save_party accepts optional manual_person_code (full string) on new individuals only. Manual mode requires the configured role or System Manager, a compatible initial group and an unused compliant number. Failure rolls back the request. «این کد قبلاً استفاده شده و نیازمند بررسی است.» Existing records and internal bootstrap remain unchanged. Dedicated Employee numbers remain editable through native Employee permissions when allowed. Existing overrides are preserved.

The native list and direct document checks for ASOUD Floating Detail restrict Party Profile links to company_access on the owning company. Missing owners are denied to ordinary users. Other detail types retain their existing rules. The policy field is an optional read-only Small Text field on ASOUD Company Setup; missing values use defaults. `bench migrate` is required before enabling the new client. No existing records are renumbered.
