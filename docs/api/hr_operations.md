# Essential HR operations (native records)
All methods are under `asoud_erp.api.v1.hr_operations`, require an explicit company and native document grants in that office. Writes are online-only POST. No new business DocType, financial document or workflow is introduced. Existing HR workflow/cancellation routes remain authoritative.

| Method | Arguments besides company | Result and permission |
| --- | --- | --- |
| list_people | section (shift/leave), query?, start=0, length=20 | Employee name, employee_name, default_shift; Employee and section grants |
| list_shift_types | start=0, length=20, query? | Native Shift Type name/start_time/end_time; read |
| save_shift_type | name,start_time,end_time,edit=0 | name; designated site admin plus create/write; shared across offices; HH:mm, unequal times, overnight allowed |
| list_shift_assignments | employee,start=0,length=20 | Active submitted native Shift Assignments; Employee and assignment read |
| create_shift_assignment | employee,shift_type,start_date,end_date? | name; Employee read, Shift Type read, Shift Assignment create + submit; lock Employee, reject overlapping active ranges, open end supported |
| update_shift_end | employee,assignment,end_date | name,end_date; native assignment write, employee/company lock, no overlaps; end an open-ended schedule without deletion |
| update_default_shift | employee,shift_type | default_shift; Employee write and Shift Type read |
| get_leave_details | employee,as_of?,status?,start=0,length=20 | balances (existing leave_balance including hourly and in-flight), applications (native records); Leave Type/Allocation/Application read and Employee read |
| list_report_reviews | status?,start=0,length=20 | name, report_date, status, total_minutes, manager_comment, employee_name; report read/write plus eligible manager pool or direct manager, never self |
| get_report_detail | report | activities, total, status, manager_comment, own, can_review; owner or eligible reviewer, company check |
| get_exit_state | employee | employee_name,status,relieving_date,interviews,can_write; Employee and Exit Interview read |
| save_exit | employee,last_day,reason,finish=0 | name,status,relieving_date; Employee write, Exit Interview read/create, no self; drafts use native Exit Interview, set Employee relieving date, finish only after last working day with existing interview; no payroll/financial settlement, no User or assignment write |

The existing `hr.get_dashboard` returns the additive access keys hr.shifts, hr.leave_balances, hr.checkin_reviews, hr.report_reviews, hr.shift_type_create, hr.shift_type_write, hr.shift_assign, hr.shift_default, hr.shift_edit, hr.checkin_approve. Personnel detail returns can_manage_exit. All are presentation hints; every action is authorized again on the server. Existing `hr.review_report` accepts optional company and keeps the existing state machine; return requires a reason. Check-in review remains on hr_self_service and requires the Employee Checkin write right (approval also requires create); pending review rows include employee_name and exclude the actor's own reviews. Denials and invalid date/status/overlap/duplicate errors are Persian. The list limit is at most 100. Native Shift Type is global; only designated site administrators may change it. End-of-employment never directly changes User or independent office access assignments. Verify native HRMS behavior in a site before enabling.
