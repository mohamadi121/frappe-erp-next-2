# HR home — `asoud_erp.api.v1.hr`

`get_dashboard(company?)` is a read endpoint. The explicit accessible company, then the selected office, determines scope; without either, only a unique active employment supplies a company. An authorized office manager does not need an Employee. Ambiguous personal employment is never selected arbitrarily.

The existing success envelope adds `company`, `access` (personnel, organization, attendance, references, leave_requests), `office_roles` and `employment_state` (linked/unlinked/ambiguous). `employee` may be null. Existing `manager_access`, `today_report`, `pending_tasks`, `unread_notifications`, `unread_communications` remain. Counts are server facts; communications/tasks are office-scoped and notifications remain personal. Capabilities reflect existing role, office and native document guards; they do not grant rights. Salary keys matching the authenticated identity contract (`salary.settings.read`, `salary.orders.view`, `salary.orders.issue`, `salary.orders.design`, `salary.orders.apply_financial`) are set to true in `access` only when permitted in this dashboard company; absent keys mean denied.

`get_my_profile()` keeps its signature and selects the unique active employment in the current office, checking company and native Employee read permission. Missing or ambiguous employment is an explicit error. Foreign company access is denied. Organization read/write now uses the same existing office role source as the home page.

Deploy together with the Flutter client. No schema migration or new permission assignment is required.

Correspondence retains its own selected-office boundary: an explicit HR company cannot override it. The unread communication count is zero when that company differs from the correspondence office. An inaccessible HR company raises PermissionError; a manager without employment receives `employee: null`, `today_report: null`, and `employment_state: unlinked`.
