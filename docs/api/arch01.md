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
Existing message.data envelope. Authenticated setup.list_offices() adds is_group, parent_company (authorized parent or null), branches (readable names), can_create_branch and coding_policy per authorized office. Policy: scope=site, source=floating_detail, start/width=group_code, empty prefix/suffix, personnel_default=shared, allow_override=true, can_change_code=false.
POST setup.create_branch(company, branch) requires System Manager, company access and native Branch create. Returns {company, branch}. Denied access 403. Validation 417: «نام شعبه معتبر نیست.» / «گروه شرکت‌ها نمی‌تواند کارفرمای شعبه باشد.» / «ارتباط شعبه با شرکت پیکربندی نشده است.» / «این نام شعبه قابل استفاده نیست.»
party.list_parties and party.save_party retain existing roles, shared_person_code and identity_verification_status. Boolean code_review_required signals ambiguous/ineligible linked details independently of identity review. Personnel file organization.employee_number remains a string.

setup.get_company_settings and update_company_settings return coding_policy as above with allocation=automatic and customer/supplier=initial_group. The existing generic auto_generate_detail_code switch remains separate. These person-code constraints are read-only.
