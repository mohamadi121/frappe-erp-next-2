# Mobile access inventory

The scan covers 524 Dart files in lib, 19 feature directories and 538 whitelisted API functions across 67 modules. 533 functions appear in the generated application manifest.

Feature directories include accounting, auth, base_setup, calendar, dashboard, directives, employee, form_builder, hr, office_setup, parties, purchase, reports, request_templates, request_types, roles, secretariats, vouchers, workflows.

The technical endpoints outside the application manifest are account_security.activate_account, account_security.confirm_password_reset, account_security.recovery_status, account_security.request_password_reset, sync.execute_mutation.

A literal is a fully qualified name in mobile source. A name match only finds the method token, which may be ambiguous. Dynamic dispatch, technical calls and personal operations do not justify new profile switches. Neither count proves authorization or live reachability.

| API module | Methods | Full literal | Name match including literals | Decision point |
| --- | ---: | ---: | ---: | --- |
| access_profiles | 12 | 0 | 10 | Office profiles, bounded delegation and protected administrator |
| account | 8 | 7 | 7 | Company, chart action and Account permission |
| account_security | 5 | 0 | 5 | Identity, recovery, current office, API metadata or transport |
| api_contract | 1 | 0 | 0 | Identity, recovery, current office, API metadata or transport |
| auth | 9 | 2 | 4 | Identity, recovery, current office, API metadata or transport |
| automatic_actions | 2 | 2 | 2 | Workflow design, native definition and linked stages |
| buying | 10 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| calendar | 7 | 0 | 6 | Personal event, work calendar or office holiday authority |
| correspondence | 8 | 3 | 8 | Internal communication, sender, recipient and record rules |
| dashboard | 2 | 0 | 2 | Dashboard projection and underlying record access |
| detail_group | 6 | 4 | 4 | Shared masters and linked document restrictions |
| directives | 25 | 4 | 25 | Directive actions and named participants |
| document_templates | 6 | 0 | 6 | Company document designer and target document restrictions |
| employment_certificates | 8 | 0 | 8 | HR template, issuance and employee scope |
| employment_contracts | 11 | 10 | 10 | HR template, issuance and employee scope |
| financial_reports | 2 | 0 | 1 | Report source, office and permitted records |
| first_office_setup | 3 | 1 | 3 | Office owner, site administration and setup restrictions |
| floating_detail | 5 | 4 | 4 | Shared masters and linked document restrictions |
| form_excel | 6 | 0 | 6 | Form design, publication, lifecycle, specialty or explicit per-form rights |
| forms | 17 | 0 | 17 | Form design, publication, lifecycle, specialty or explicit per-form rights |
| hiring_orders | 11 | 0 | 11 | HR template, issuance and employee scope |
| hr | 11 | 4 | 11 | Company, employee record and personnel actions |
| hr_onboarding | 5 | 4 | 4 | Company, employee record and personnel actions |
| hr_operations | 15 | 1 | 15 | Native HR operations, employee scope and check-in review |
| hr_self_service | 24 | 2 | 6 | Self-service, owner or assigned approver |
| leave_request | 2 | 0 | 2 | Self-service, owner or assigned approver |
| onboarding | 3 | 1 | 3 | Identity, recovery, current office, API metadata or transport |
| organization | 14 | 0 | 14 | Organization tree and chart permissions |
| party | 14 | 14 | 14 | Party action, company record and financial field restrictions |
| payments | 7 | 0 | 0 | Existing financial document, role and approval gates |
| payroll | 13 | 3 | 8 | Payroll and salary document authority with separate decisions |
| personnel | 9 | 4 | 9 | Company, employee record and personnel actions |
| personnel_bank | 4 | 1 | 4 | Employee, native records, field and attachment rules |
| personnel_file | 20 | 7 | 20 | Employee, native records, field and attachment rules |
| personnel_introduction_letters | 9 | 0 | 8 | HR template, issuance and employee scope |
| pos | 7 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| projects | 10 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| purchase_request | 3 | 3 | 3 | Existing native or legacy gates, no new mobile profile switch |
| report | 2 | 2 | 2 | Report source, office and permitted records |
| request_followup | 3 | 0 | 2 | Request, participant, current task and record rules |
| role_access | 3 | 0 | 0 | Legacy role administration and privileged account operations |
| role_management | 6 | 0 | 2 | Legacy role administration and privileged account operations |
| salary_change_orders | 13 | 0 | 13 | Payroll and salary document authority with separate decisions |
| sales_orders | 9 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| secretariat_correspondence | 16 | 0 | 16 | Official correspondence, action, membership, state and confidentiality |
| secretariat_coverage | 3 | 0 | 3 | Secretariat management, native records and membership |
| secretariat_members | 7 | 0 | 6 | Secretariat management, native records and membership |
| secretariat_registers | 11 | 0 | 10 | Secretariat management, native records and membership |
| secretariat_workflows | 5 | 0 | 5 | Secretariat management, native records and membership |
| secretariats | 8 | 2 | 8 | Secretariat management, native records and membership |
| selling | 8 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| session | 4 | 4 | 4 | Identity, recovery, current office, API metadata or transport |
| setup | 17 | 12 | 12 | Office owner, site administration and setup restrictions |
| setup_reset | 3 | 0 | 3 | Office owner, site administration and setup restrictions |
| stock | 10 | 0 | 1 | Existing native or legacy gates, no new mobile profile switch |
| support | 7 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| sync | 1 | 1 | 1 | Identity, recovery, current office, API metadata or transport |
| user_access | 4 | 0 | 3 | Legacy role administration and privileged account operations |
| voucher | 5 | 5 | 5 | Existing financial document, role and approval gates |
| workflow | 19 | 19 | 19 | Workflow design, native definition and linked stages |
| workflow_operations | 1 | 1 | 1 | Workflow design, native definition and linked stages |
| workflow_paths | 3 | 0 | 3 | Workflow design, native definition and linked stages |
| workflow_request | 14 | 4 | 14 | Request, participant, current task and record rules |
| workflow_runtime | 15 | 12 | 15 | Request, participant, current task and record rules |
| workflow_templates | 2 | 2 | 2 | Workflow design, native definition and linked stages |
| workflow_versions | 3 | 0 | 3 | Workflow design, native definition and linked stages |
| workflow_wait | 2 | 0 | 2 | Workflow design, native definition and linked stages |

Regenerate with `python3 scripts/audit_access_surface.py --mobile ../flutter-asoud-erp/lib`. Review changes in both repositories together. Exercise granted, revoked, cross-office and protected-account cases in a test site before release.
# Notification self-service additions

`workflow_runtime.get_notification_preferences` and
`workflow_runtime.save_notification_preferences` are authenticated personal technical
exceptions: only the enabled session user's native Notification Settings record is
addressed. They grant no office or other-account access. Existing Note catalog
create/write/share grants govern announcement management and publication; editor
capabilities are derived from those same checks. See [notifications](notifications.md).



## بازبینی ایستای شاخه اصلاحی — ۲۰۲۶/۱۲/۳۱

اعداد اسکن بالای این سند تاریخی‌اند، نه اثبات پوشش کامل. مبناهای این بازبینی
فرانت `bc7cdc87` و بک‌اند `ddc7398c` هستند. «سالم» در جدول صرفاً شاهد کد در
مسیر ذکرشده است و موفقیت اجرا/CI را اعلام نمی‌کند. مسیرهای فرانت نسبت به `lib/`
و مسیرهای بک‌اند نسبت به `asoud_erp/` هستند.

| قابلیت فعال / وضعیت | شاهد مسیر واقعی فرانت | کلید و کنترل واقعی بک‌اند / محدودیت |
| --- | --- | --- |
| دفتر، سازمان و تنظیمات — سالم با اصلاح تازه‌سازی | `features/dashboard/presentation/pages/settings_dashboard_content.dart`, `features/hr/presentation/pages/organization_page.dart` | `setup.structure`, `organization.read/manage` در `services/business_permissions.py` و APIهای setup/organization؛ دفتر جاری و مجوز بومی |
| کارتابل دسترسی — ناقص بود، اصلاح شد | `features/roles/presentation/access_profiles_page.dart`, `access_permission_navigation.dart` | `api/v1/access_profiles.py` و `services/office_permission_profiles.py`: چهار انتخاب مستقل، ترکیب امن، نسخه، پیش‌نمایش و ذخیره آنلاین؛ چیدمان اعطای مجوز نیست |
| ایجاد/ویرایش حساب و اتصال زنده — ناقص بود، اصلاح شد | `office_account_create.dart`, `office_users_page.dart` | `create_account(profile_operation)` و `save_account_access`؛ سهم منشأ موجود، منع شخصی، قفل و حساب محافظت‌شده؛ کپی قدیمی فقط با تأیید تبدیل می‌شود |
| مدیر کل — خواندن دارای اثر جانبی بود، اصلاح شد | همان کارتابل و حساب محافظت‌شده | `_administrator` فقط اندازه‌گیری؛ `system_admin.py` مالک رسمی؛ ترمیم فقط `sync_system_admin_permissions`؛ شکاف واقعی پنهان نیست |
| حسابداری — ثبت مستقل اصلاح شد؛ ویرایش/حذف بدون مشاهده غیرقابل‌اعمال | `features/accounting/presentation/pages/chart_setup_page.dart`, `account_form_page.dart` | `accounting.chart.*`, `api/v1/account.py`, `office_permission_scope.permission`؛ فرم خالی Group، والد سرور، native insert؛ بدون ارجاع فعال edit/delete بسته |
| پرونده پرسنلی و ثبت همکاری — سالم با پیش‌نیاز صریح؛ ثبت/ویرایش بدون مشاهده غیرقابل‌اعمال | `features/hr/presentation/pages/personnel_page.dart`, `personnel_create.dart` | `hr.personnel.create/edit`, `services/hr_onboarding.py`, `api/v1/personnel.py`؛ اتصال Employee/هویت و قواعد بومی حفظ شده؛ وابستگی پنهان اضافه نمی‌شود |
| قرارداد، حکم، حقوق و اطلاعات حساس — کنترل موجود حفظ شد | `features/hr/presentation/pages/contracts`, `salary_change_orders_page.dart` | `services/business_permissions.py`, `salary_change_orders.py`, `api/v1/personnel_file.py`; عملیات صدور/اعمال مالی و مشاهده جدا، وضعیت و تأیید بومی برقرار |
| بانک، مدارک و پیوست — کنترل موجود حفظ شد | `features/hr/data/personnel_file_repository.dart`, `features/form_builder/form_runtime` | `services/personnel_bank.py`, `native_bank_access.py`, `request_access.py`؛ سطح بانکی، والد File، شرکت و record permission؛ تغییر این مرحله هیچ داده‌ای نمی‌خواند |
| حضور، کارکرد، تقویم و خدمات شخصی — کنترل موجود حفظ شد | `features/employee`, `features/calendar`, `features/hr/presentation/pages/hr_essential_operations_page.dart` | `hr.checkin.review`, `calendar.holidays`, APIهای hr_self_service/calendar؛ کارمند/دفتر/بررسی واقعی؛ حذف اسناد حفاظت‌شده بسته |
| فرم‌ساز و درخواست پویا — سالم با محدودیت واقعی | `features/form_builder/form_repository.dart`, `features/workflows/presentation/pages/request_flow_pages.dart` | `form.<stable-id>.read/submit`, `services/action_permissions.py`, `api/v1/forms.py`; شناسه فرم، نسخه، schema، شرکت و شروع گردش؛ submit بدون پیش‌نیاز لازم فعال نمی‌شود |
| گردش کار، کارتابل و دستورات — کنترل موجود حفظ شد | `features/workflows/presentation/pages/workflow_task_detail_page.dart`, `features/directives/presentation` | `services/request_access.py`, `directive_access.py`, workflow runtime؛ وظیفه فعال، مسئول مرحله، سند و محرمانگی؛ شناسه به‌تنهایی مجوز نیست |
| اعلان، داشبورد و مسیر مستقیم — تازه‌سازی اصلاح شد | `features/workflows/presentation/pages/workflow_notifications_page.dart`, `features/dashboard/presentation/pages` | resolve/خواندن مقصد از سرویس موجود و کنترل مجدد سند؛ فرانت روی تغییر دسترسی پاسخ/کارت قدیمی را بی‌اعتبار می‌کند |
| اشخاص، گزارش دفترکل و تراز — کنترل موجود حفظ شد | `features/parties/presentation/pages/party_management_page.dart`, `features/reports/presentation/pages` | `party.read/manage`, `reports.read`, `api/v1/party.py`, `api/v1/report.py`; دفتر، native report و فیلد مالی مجاز |
| دبیرخانه — تفکیک و محدوده ناقص بود، اصلاح شد | `features/secretariats/presentation/secretariat_home_page.dart`, `letter_pages.dart` | `secretariat.draft.*`, ثبت/تحویل/فایل جدا؛ `secretariat_letter_access.py`, reads/letters/files؛ شرکت، واحد، عضویت، محرمانگی و وضعیت پیش از شمارش |
| ارجاع عملیاتی بدون مشاهده برای Account/پیش‌نویس — فاقد پیاده‌سازی؛ ترکیب بسته | ماتریس دلیل کوتاه نشان می‌دهد | مالکیت یا شناسه جای ارجاع فعال نیست؛ هیچ سیستم ارجاع موازی ساخته نشد |
| شعبه مستقل نامه، پیش‌نمایش درون‌برنامه‌ای فایل — فاقد پیاده‌سازی | پیام `letter_scope_issue` برای پوشش صرفاً شعبه‌ای | نامه فقط Department معتبر دارد؛ branch قدیمی تفسیر حدسی نمی‌شود. UI فقط metadata/download دارد؛ مجوز preview صوری اضافه نشد |
| فروش/انبارِ آماده‌نشده و واگذاری مجدد غیرفعال دبیرخانه — غیرقابل‌اعمال | اعلان آمادگی قبلی حفظ شد | `catalog.inactive`, `secretariat.task.reassign` غیرفعال؛ تیک، قابلیت آینده را عملیاتی نمی‌کند |

بررسی نهایی شامل Diff، پارس AST پایتون/JSON، پارامترهای manifest/API، مسیر
فراخوانی و واردکردن فایل‌های نسبی Dart است. سناریوهای تست تکمیل شده‌اند ولی هیچ
تست، Build، Analyze، lint، CI، مهاجرت یا استقراری اجرا نشده است. پوشش کامل اجرایی
تمام مسیرهای سایت و نقش‌های سفارشی اثبات نشده؛ پیش‌نمایش سهم دفتر جای تصمیم رکورد
واقعی را نمی‌گیرد. فهرست کاربران متأثر فعلاً ۱۰۰ ردیف با تعداد کامل/اعلام محدودیت دارد.
