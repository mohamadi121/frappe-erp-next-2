# Form execution after approval

## Employee advance (`employee_advance`)

Internal executor: `services/form_execution/employee_advance.py`. The approval dispatcher
owns the savepoint, failure recording and retry; this module does not implement a hook.
It returns the existing `NativeResult(doctype, name, status, reason)` shape using named fields.
Successful execution returns `Created`, `Employee Advance`, the inserted name and an empty reason.
Invalid input or missing prerequisites raise `ValueError` with a Persian reason for the dispatcher.

| Parameter | Allowed field types | Required | Native mapping |
| --- | --- | --- | --- |
| `amount` | Integer, Decimal, Money | yes | `advance_amount`, positive finite number |
| `purpose` | Text, LongText | yes | trimmed `purpose` |
| `posting_date` | Date | no | ISO `posting_date`; missing, null or empty uses `ctx.today` |
| `repay_from_salary` | Boolean, Checkbox | no | `repay_unclaimed_amount_from_salary`; missing, null or empty is 0; accepts booleans and 0/1 |

`build(params, ctx)` is pure and uses the E2 context: company, employee, user,
request_name and today. Company and employee must be present. It produces a draft
(`docstatus = 0`), with `exchange_rate = 1`. `apply` resolves the requester's active
Employee with `user_id = request.owner` in the request company. When
`requester_employee` is provided, the lookup also requires that employee name; the
resolved employee must belong to the owner and company.
Currency is `Company.default_currency`, and advance account is
`Company.default_employee_advance_account`. The account must exist, belong to the
company, be enabled, be a leaf and have type Receivable. No holiday list, approver,
asset custodian, bank account or salary structure is required for a draft advance.
Insertion uses the existing `as_administrator` scope; nothing is submitted or paid.

The installed HRMS Employee Advance JSON/controller impose no maximum requested
advance amount. Its maximum rules concern later payment (paid <= requested) and
return (returned <= unclaimed paid); these remain owned by HRMS. This executor
creates no payment or return and invents no salary-based ceiling.

Persian validation errors:

- «مبلغ مساعده باید عددی مثبت و متناهی باشد.»
- «شرح درخواست مساعده الزامی است.»
- «تاریخ ثبت مساعده معتبر نیست.»
- «گزینه بازپرداخت از حقوق باید بله یا خیر باشد.»
- «شرکت درخواست مشخص نشده است.»
- «پرونده پرسنلی درخواست‌دهنده ثبت نشده است.»
- «شرکت درخواست یافت نشد.»
- «واحد پول شرکت مشخص نشده است.»
- «حساب پیش‌فرض مساعده کارکنان در شرکت تنظیم نشده است.»
- «حساب مساعده کارکنان باید حساب دریافتنی فعال و غیرگروهی همین شرکت باشد.»

No new endpoint, DocType, migration or site configuration is introduced here.

## Attendance correction (`attendance_correction`)

قرارداد داخلی E2/E5؛ `kind=attendance_correction`، عنوان «اصلاح تردد».
این ماژول endpoint مستقل ندارد. فراخوانی `apply(request, params)` فقط پس از
تأیید نهایی از چارچوب اجرای درخواست است؛ نقش و دسترسی درخواست در آن مسیر
کنترل می‌شود. این تغییر چارچوب یا hook جدیدی ایجاد نمی‌کند.

### پارامترها

| پارامتر | عنوان | نوع | الزامی | نگاشت |
| --- | --- | --- | --- | --- |
| `date` | تاریخ تردد | `Date` | بله | روز کاری، میلادی `YYYY-MM-DD` در سرور |
| `kind` | نوع اصلاح | `Select` | بله | چهار مقدار جدول بعد |
| `in_time` | ساعت ورود پیشنهادی | `Time` | فقط برای `missing_entry` | ساعت `Employee Checkin.time` |
| `out_time` | ساعت خروج پیشنهادی | `Time` | فقط برای `missing_exit` | ساعت `Employee Checkin.time` |
| `reason` | دلیل اصلاح تردد | `LongText` | خیر | در درخواست اصلی محفوظ است؛ Checkin فیلد دلیل ندارد |

ساعت `HH:MM` یا `HH:MM:SS` است. کلید همراه `in_time__next_day` یا
`out_time__next_day` یک مقدار بولی است؛ `true` یعنی ساعت در `date + 1 day`.
کلید همراه پارامتر مستقل نیست. مقدار غایب، `null` یا خالی برای همراه روز بعد
به‌معنی همان روز است. ساعت مربوط به نوع دیگر نادیده گرفته می‌شود، حتی اگر
خالی باشد. دلیل غایب، `null` یا خالی مجاز است؛ دلیل غیرمتنی رد می‌شود.

`build(params, ctx)` خالص است؛ `ctx` شامل `company`, `employee`, `user`,
`request_name`, `today` است. شرکت و کارمند باید غیرخالی باشند. خروجی برای
رخداد مفقود دیکشنری قابل استفاده در `frappe.get_doc` است. برای دو نوع نیازمند
بررسی، `build` مقدار `{"needs_review": REVIEW_REASONS[kind]}` برمی‌گرداند؛
`apply` کلید `needs_review` را به نتیجه متناظر تبدیل می‌کند. استثنا فقط برای
ورودی نامعتبر است و متن خطا برای تشخیص نتیجه بررسی مقایسه نمی‌شود.

### نگاشت بومی و نتیجه

| `kind` | رفتار | نتیجه |
| --- | --- | --- |
| `missing_entry` | افزودن یک `Employee Checkin`، `employee=ctx.employee`, `log_type=IN`, `time=date + in_time` با لحاظ روز بعد | `Created`, `doctype=Employee Checkin`, `name=<new name>`, `reason=''` |
| `missing_exit` | همان مسیر با `log_type=OUT`, `out_time` | همان نتیجه |
| `correct_recorded_time` | هیچ رخداد قبلی تغییر یا حذف نمی‌شود و رخداد جایگزین ساخته نمی‌شود | `needs_review`, `doctype=null`, `name=null`, `reason=نیاز به اقدام HR؛ اصلاح ساعت ثبت‌شده باید با بررسی رکورد اصلی انجام شود.` |
| `other` | شرح آزاد به مأموریت یا حضور تمام‌روز تبدیل نمی‌شود | `needs_review`, `doctype=null`, `name=null`, `reason=نیاز به اقدام HR؛ نوع عملیات برای سایر موارد مشخص نشده است.` |

نتیجه همان `services.request_templates.base.NativeResult` است.
Checkin قابل ارسال نیست و با `docstatus=0` درج می‌شود؛ درج به‌تنهایی تضمین
محاسبه مجدد Attendance نیست. شرکت در Employee تعیین می‌شود، نه در Checkin.
هیچ Checkin قبلی در هیچ مسیری ویرایش یا حذف نمی‌شود.

`apply` در صورت وجود `requester_employee` همان کارمند را با فیلتر هم‌زمان
نام، مالک درخواست (`user_id`)، شرکت و وضعیت `Active` پیدا می‌کند؛ در صورت
نبود این فیلد، جست‌وجو با مالک، شرکت و وضعیت `Active` انجام می‌شود. کارمند
منتخب نامعتبر با کارمند دیگری جایگزین نمی‌شود. رخداد یکسان کارمند/زمان/نوع با خطای فارسی رد می‌شود، نه با موفقیت
ساختگی. درج فقط در `as_administrator` با `ignore_permissions=True` انجام
می‌شود؛ اعتبارسنجی استاندارد HRMS فعال می‌ماند. savepoint و rollback متعلق
به dispatcher موجود است. این ماژول چارچوب اجرای مجدد یا receipt موازی ندارد.

در این شاخه helper اعلان مخصوص `needs_review` یا T6 وجود ندارد. helper نظر
درخواست به مالک و مسئول مرحله اعلان می‌دهد و helper شکست وضعیت را Failed
می‌کند؛ هیچ‌کدام برای این نتیجه مناسب نیست. طبق تصمیم مدیر، فعلاً فقط
`needs_review` برگردانده می‌شود؛ ارسال اعلان HR هنوز اتصال ندارد.

### خطاهای فارسی

| وضعیت | پیام |
| --- | --- |
| ورودی غیر دیکشنری | اطلاعات اصلاح تردد معتبر نیست. |
| شرکت خالی | شرکت درخواست مشخص نشده است. |
| کارمند غایب | پرونده پرسنلی درخواست‌دهنده ثبت نشده است. |
| کارمند غیرفعال | پرونده پرسنلی درخواست‌دهنده فعال نیست. |
| تاریخ غایب یا نامعتبر | تاریخ تردد معتبر نیست. |
| نوع غایب یا ناشناخته | نوع اصلاح تردد معتبر نیست. |
| ساعت ورود غایب یا نامعتبر | ساعت ورود پیشنهادی معتبر نیست. |
| ساعت خروج غایب یا نامعتبر | ساعت خروج پیشنهادی معتبر نیست. |
| همراه روز بعد غیر بولی | گزینه روز بعد معتبر نیست. |
| دلیل غیرمتنی | دلیل اصلاح تردد باید متن باشد. |
| رخداد تکراری | برای این کارمند تردد با همین زمان و نوع قبلاً ثبت شده است. |
| تنظیم موقعیت اجباری | ثبت تردد به موقعیت مکانی نیاز دارد؛ درخواست باید توسط منابع انسانی بررسی شود. |
| سایر خطاهای اعتبارسنجی HRMS هنگام درج | ثبت تردد انجام نشد؛ تنظیمات شیفت و الزامات تردد را بررسی کنید. |

### فیلدها و کنترلرهای بررسی‌شده

- `hrms/hr/doctype/employee_checkin/employee_checkin.json`: `employee`, `time`
  الزامی؛ `log_type` خالی/`IN`/`OUT`؛ `shift`, `attendance`, `device_id` اختیاری.
  `employee_checkin.py` کارمند فعال، تکرار، تغییر ساعت مرتبط با Attendance،
  شیفت و موقعیت مکانی را کنترل می‌کند؛ نبود شیفت، `shift=None`, `offshift=1`
  است و مانع ثبت نیست. حساب، فهرست تعطیلات و متولی دارایی پیش‌نیاز Checkin نیستند.
- `attendance_request.json`: `employee`, `company`, `from_date`, `to_date`,
  `reason` الزامی؛ `reason` فقط `Work From Home` یا `On Duty` است.
  `explanation`, `shift`, `half_day_date` اختیاری‌اند. `on_submit` رکورد Attendance
  می‌سازد یا وضعیت آن را تغییر می‌دهد؛ پیش‌نویس چنین اثری ندارد. هیچ‌یک از
  چهار نوع T1 مأموریت یا حضور تمام‌روز نیست، پس این اجراکننده آن را نمی‌سازد.
- ERPNext `employee.json`: `first_name`, `company`, `status`, `gender`,
  `date_of_birth`, `date_of_joining` الزامی؛ `user_id`, `holiday_list` اختیاری.
  `company.json`: `company_name`, `abbr`, `default_currency`, `country` الزامی.

تصمیم مالک محصول در قرارداد E5 (۲۰۲۶-۱۰-۲۳) شناسه‌های `missing_entry` و
`missing_exit` و مجاز بودن دلیل خالی را تعیین کرده است؛ قرارداد پیشین T1
با شناسه‌های `missing_check_in`/`missing_check_out` مبنای این اجراکننده نیست.

## Asset movement (`asset_movement`)

Internal E2 executor: `asoud_erp.services.form_execution.asset_movement`.
The approved-request dispatcher owns access checks, active requester resolution,
retry, savepoint and failure recording. This module adds no HTTP endpoint.
`apply(request, params)` returns the existing `NativeResult` with `status=Created`,
`doctype=Asset Movement`, the inserted name and an empty reason. Validation raises
with a Persian reason for the dispatcher to record as Failed.

### asset_movement — جابه‌جایی تجهیزات

| Parameter | Field types | Required | Mapping |
|---|---|---|---|
| asset | Link | yes | assets[0].asset |
| direction | Select | yes | Issue or Receipt → purpose |
| date | Date | no | transaction_date at midnight; empty uses ctx.today |
| note | Text, LongText | no | Persian Comment on the draft; no invented native field |

`build(params, ctx)` is pure. Standard context keys are company, employee, user,
request_name and today. `apply` adds asset_location and asset_custodian read from
Asset. For Issue, to_employee is the requester; for Receipt, from_employee is the
requester and to_employee is empty. Both use the asset's current location as
source_location and target_location. Receipt requires custodian=requester.
Issue uses the current custodian as from_employee when present (empty is valid).
Company, docstatus=0 and reference_doctype/reference_name link the native draft to
the approved request. No submit occurs and the asset's custodian is unchanged.

Prerequisites: existing submitted Asset in the request company, existing Location,
and active requester Employee in that company. Asset Movement does not use accounts
or a holiday list; these are deliberately not prerequisites. The ERPNext controller
also forbids a date before the latest submitted movement; this check is localized.
No new DocType, field or migration is needed.

Persian validation messages:

- «تجهیز را انتخاب کنید.»
- «جهت جابه‌جایی باید تحویل یا بازگشت باشد.»
- «تاریخ جابه‌جایی معتبر نیست.»
- «توضیحات جابه‌جایی معتبر نیست.»
- «پرونده پرسنلی درخواست‌دهنده ثبت نشده است.»
- «تجهیز انتخاب‌شده وجود ندارد.»
- «تجهیز انتخاب‌شده متعلق به شرکت درخواست نیست.»
- «تجهیز انتخاب‌شده باید تأیید شده باشد.»
- «مکان تجهیز ثبت نشده یا معتبر نیست.»
- «تجهیز در اختیار درخواست‌دهنده نیست و قابل بازگشت نیست.»
- «تاریخ جابه‌جایی نمی‌تواند پیش از آخرین جابه‌جایی تجهیز باشد.»

Asset movement Select option ids use the form schema's lowercase names `issue`
and `receipt`. The executor maps them to native `Issue` and `Receipt`; existing
server callers using the native names remain compatible.

## Follow-up tasks and receipt confirmation (N6, `asset_movement` Issue)

Product decision N6: after an equipment **delivery** (Asset Movement purpose Issue) is created as a draft,
the requester gets one task «تأیید دریافت تجهیز». Confirming submits the movement (ERPNext then sets the
Asset custodian and location); rejecting needs a reason and leaves the movement a draft. Return
(Receipt) movements create no task.

### Generic hook: `NativeResult.followup`

`services.request_templates.base.NativeResult` gets an optional last field `followup: dict | None = None`.
An executor may return `followup={"kind": "confirm_receipt", "doctype": "Asset Movement", "name": "<draft>",
"subject": "<asset name>", "assignee": "<request.owner>"}`. The approval dispatcher
(`request_native_documents.dispatch`) calls `services/request_followup.create(request, followup)` inside the
same savepoint as the native document, so a failure to create the task rolls the document back and the
request is `Failed` and can be retried (all or nothing). `kind` must be a key of
`request_followup.KINDS` (today only `confirm_receipt`); `assignee` must be the request owner.
Calling it twice for the same document creates one task.

### Task storage (no new DocType, no migration)

The task is an ordinary `ASOUD Workflow Task` of the request's own `ASOUD Workflow Instance`, assigned to
the requester, `status=Open`, title «تأیید دریافت تجهیز: <نام تجهیز>», stage = the definition's `End`
stage (last stage if none). The marker is `draft_json = {"followup": {kind, doctype, name, subject}}`;
it is written only by the server. Consequences:

- `list_my_workflow_tasks` lists it in «کارتابل من»; every row gets the additive key `followup`: the kind
  (`"confirm_receipt"`) for a follow-up task and `null` for every other task. The app shows such a task by its
  `task_title` (which carries the asset name) instead of the request subject.
- `get_workflow_task` returns for it `stage_type = "User Task"`, `config = {"activity_type":
  "ConfirmReceipt", "allow_reject": true, "allow_return": false, "comment_required": false, "form_fields": []}`,
  `document = {"doctype": "Asset Movement", "name": "<movement>", "values": [{key, label, value, read_only, fieldtype?}...]}`
  with the keys `asset` (تجهیز), `transaction_date` (تاریخ تحویل), `target_location` (مکان تحویل) and
  `movement_status` (وضعیت: «پیش‌نویس», «تأییدشده», «لغوشده»), and `draft = {}`. Each value carries the
  additive `fieldtype` (the form field's type, e.g. `Link`, `Datetime`) where the field definition is
  known; `movement_status` is the standard docstatus, not a form field, so it has no `fieldtype`.
- `complete_workflow_task`, `save_workflow_task_draft` and `upload_workflow_attachment` refuse it with
  «این وظیفه فقط با تأیید یا عدم دریافت تجهیز قابل اقدام است.» (PermissionError); only the endpoints below act on it.
- Cancelling (or deleting) the Asset Movement marks the open task `Cancelled` (doc event `on_cancel`/`on_trash`).

### `asoud_erp.api.v1.request_followup.confirm_receipt` (POST)

Arguments: `task` (task name). Roles: none beyond being the requester: the signed-in user must be the task
assignee **and** the owner of the request, with an active Employee in the request company
(Administrator, managers and users without an Employee cannot confirm). Locks the task row and the
movement row (`FOR UPDATE`), re-checks status, then submits the movement as the system (ERPNext validation
runs in full). Response `data`: `{"task": "<name>", "status": "Completed", "movement": {"doctype":
"Asset Movement", "name": "<name>", "docstatus": 1}}`.

### `asoud_erp.api.v1.request_followup.reject_receipt` (POST)

Arguments: `task`, `reason` (required, trimmed, at most 500 characters). Same gates. The movement stays a
draft and gets a Comment with the reason; the task becomes `Rejected` (`comment` = reason); an in-app
notification goes to the HR Manager and Stock Manager users who have access to the request company
(requester excluded). Response `data`: `{"task", "status": "Rejected", "movement": {..., "docstatus": 0}}`.
HR then decides: void and reissue (N6) or fix the equipment.

### Errors (Persian, `frappe.throw`)

| Case | Message | Type |
|---|---|---|
| unknown / empty task | «وظیفه تأیید دریافت یافت نشد.» | 417 |
| task is not a receipt task | «این وظیفه تأیید دریافت تجهیز نیست.» | 417 |
| other user, other company, no Employee, Administrator | «فقط درخواست‌دهنده می‌تواند دریافت تجهیز را تأیید کند.» | 403 |
| task already `Completed` | «دریافت این تجهیز قبلاً تأیید شده است.» | 417 |
| task already `Rejected` | «عدم دریافت این تجهیز قبلاً ثبت شده است.» | 417 |
| task `Cancelled` or movement docstatus 2 / deleted | «جابه‌جایی این تجهیز لغو شده است و دریافت آن قابل تأیید نیست.» | 417 |
| movement already submitted (task still open) | «این جابه‌جایی قبلاً تأیید شده است.» | 417 |
| movement is not of this request | «جابه‌جایی تجهیز به این درخواست مربوط نیست.» | 417 |
| empty reason | «علت عدم دریافت را بنویسید.» | 417 |
| reason longer than 500 | «علت عدم دریافت نباید بیشتر از ۵۰۰ نویسه باشد.» | 417 |
| ERPNext refuses the submit (custodian or date changed meanwhile) | «تأیید دریافت انجام نشد؛ وضعیت تجهیز پس از ثبت درخواست تغییر کرده است. موضوع را به منابع انسانی اطلاع دهید.» | 417 |

Deployment: no DocType change, so no `bench migrate`; the new hook entries are read from `hooks.py` on restart.

## HR review task for Needs Review overtime / attendance-correction (B-05)

An approved **overtime** or **attendance-correction** request that ends `Needs Review` must not
stay without an owner. When the executor returns `needs_review` for one of these two kinds, the
approval dispatcher (`request_native_documents.dispatch`) creates **one** follow-up task for an
authorised HR user, in the same savepoint as the `Needs Review` status write (a failure rolls
both back and the request is `Failed`). No new DocType, no workflow stage, no overtime DocType.

### Task storage (no new DocType, no migration)

The task is an ordinary `ASOUD Workflow Task` of the request's own `ASOUD Workflow Instance`,
`status=Open`, stage = the definition's `End` stage (last stage if none), title
«بررسی منابع انسانی: <موضوع درخواست>». The marker is
`draft_json = {"followup": {"kind": "hr_review", "request": "<request name>", "subject": "<subject>"}}`,
written only by the server. `list_my_workflow_tasks` lists it in «کارتابل من» with the additive
`followup` key `"hr_review"`.

### Responsible user (never hard-coded)

The assignee is the first enabled **HR Manager** that the request's company accepts
(`company_access` is the authority, the same helper the workflow runtime uses), **excluding the
requester** (a user is never assigned their own review). If no such user exists, **no
assignee-less task is created**: the request keeps `native_status = "Needs Review"`, its
`native_error` gains the Persian note «کارمند منابع انسانی برای این شرکت تعیین نشده است؛ پس از
تعیین، دوباره تلاش کنید.» (the original reason is kept), and the requester + managers are
notified as today. The retry endpoint (`create_native_document`) then creates the task once an
officer exists and drops the note.

### `asoud_erp.api.v1.request_followup.record_hr_review` (POST)

Arguments: `task` (task name), `outcome` (`"completed"` or `"rejected"`), `reason` (required,
trimmed, at most 500 characters). Roles: **HR Manager** of the request's company (role gate via
`require_roles`, then company scope via `company_access`). Locks the task row, re-checks status,
then closes the task (`Completed`/`Rejected`) with the result text, writes an activity row
(«ثبت نتیجهٔ بررسی منابع انسانی») on the instance, and returns
`{"task", "status", "request"}`. The request **stays `Needs Review`** (the approval is not an
operational result); the outcome is visible on the request through its workflow history
(`get_workflow_instance` activities) and the request's stage list.

### Errors (Persian, `frappe.throw`)

| Case | Message | Type |
|---|---|---|
| unknown / empty task | «وظیفهٔ بررسی منابع انسانی یافت نشد.» | 417 |
| task is not an HR review task | «این وظیفهٔ بررسی منابع انسانی نیست.» | 403 |
| not an HR Manager of the company | «فقط کارمند منابع انسانی این شرکت می‌تواند نتیجهٔ بررسی را ثبت کند.» | 403 |
| task already closed | «نتیجهٔ بررسی منابع انسانی قبلاً ثبت شده است.» | 417 |
| task `Cancelled` | «این وظیفه لغو شده است و نتیجهٔ بررسی قابل ثبت نیست.» | 417 |
| empty reason | «نتیجهٔ بررسی را بنویسید.» | 417 |
| reason longer than 500 | «نتیجهٔ بررسی نباید بیشتر از ۵۰۰ نویسه باشد.» | 417 |
| invalid outcome | «نتیجهٔ بررسی معتبر نیست.» | 417 |

Deployment: no DocType change, so no `bench migrate`.

## Shift request (`shift_request`)

Internal executor, through the existing approval dispatcher and retry endpoint; no new
HTTP endpoint or role gate. Parameters: `kind` (Select, required: `self_change` or
`swap_with_colleague`), `from_date` (Date, required), `to_date` (Date, optional,
empty means open end as HRMS permits), `shift_type` (Link, required: proposed shift
for requester), `colleague` (Employee Link, required for swap),
`colleague_shift_type` (Shift Type Link, required for swap: proposed shift for colleague),
`reason` (Text/LongText, optional). Parameter mapping uses execution_key, never preset keys.
T4 uses change_type, change_date/start_date, end_date, exchange_colleague; its two
proposed shifts must be explicitly mapped by the designer.

Pure build returns the first Shift Request payload plus `additional_requests` for
the colleague. Both are Draft/docstatus 0. No assignment is submitted or schedule
changed. apply returns Created/Shift Request/first name; the second draft is linked
by a Persian Comment on the first. Reason is preserved as a Comment (no native field).
Both drafts are atomic, including comments; failure rolls back both and dispatcher
records Failed, preserving approval and allowing retry.

Active requester/colleague must belong to the request company and differ. Dates
must be ISO and ordered. Shift Types must exist; installed HRMS has no disabled
field (enable_auto_attendance controls attendance processing, not shift eligibility).
Each employee needs an enabled native shift_request_approver user, falling back
to an enabled department shift approver in row order. HRMS validates
request overlap/default shift; a transient Shift Assignment validates active submitted
assignment overlap without inserting it. Native validation failures become
«ثبت درخواست شیفت انجام نشد؛ هم‌پوشانی برنامه، شیفت پیش‌فرض و تأییدکننده را بررسی کنید.».
Missing dates, shift, colleague, company, employee or approver fail with a Persian
reason identifying the missing prerequisite. No migration or configuration is added.

| خطای ورودی/پیش‌نیاز | پیام |
|---|---|
| ورودی نامعتبر | اطلاعات تغییر شیفت معتبر نیست. |
| شرکت خالی | شرکت درخواست مشخص نشده است. |
| کارمند غایب | پرونده پرسنلی درخواست‌دهنده ثبت نشده است. |
| نوع ناشناخته | نوع تغییر شیفت معتبر نیست. |
| تاریخ نامعتبر | تاریخ تغییر شیفت معتبر نیست. |
| بازه معکوس | تاریخ پایان نمی‌تواند پیش از شروع باشد. |
| دلیل غیرمتنی | دلیل تغییر شیفت باید متن باشد. |
| شیفت خالی | شیفت پیشنهادی را انتخاب کنید. |
| همکار خالی | همکار جایگزین را انتخاب کنید. |
| همکار خود شخص | همکار جایگزین باید با درخواست‌دهنده متفاوت باشد. |
| شیفت همکار خالی | شیفت پیشنهادی همکار را انتخاب کنید. |
| همکار ناموجود، غیرفعال یا شرکت دیگر | همکار انتخاب‌شده باید فعال و متعلق به شرکت درخواست باشد. |
| شیفت ناموجود | شیفت انتخاب‌شده وجود ندارد. |
| تأییدکننده غایب/غیرفعال | تأییدکننده فعال شیفت برای کارکنان تنظیم نشده است. |

## Registry hook `validate_submit` (E2 note)

An executor module may define `validate_submit(params, ctx)`. `forms.submit_form` calls it
after value validation and before the request is stored, with `params` collected from the
`execution_key` mappings and `ctx = {company, employee, user}`. It raises `ValueError` with a
Persian reason, which the endpoint returns as a validation error. Executors without the hook
are unaffected; the framework never keys on a form name.

## Settlement (`exit`)

Internal executor through the approval dispatcher and retry endpoint; no new endpoint.
Parameters: `last_working_day` (Date, required), `reason` (Select/Text/LongText, optional),
`notes` (Text/LongText, optional). The reason is validated but never copied to a native field
(it stays in the masked request). Notes become a Comment on the Exit Interview.

After approval one savepoint sets `Employee.relieving_date` to the last working day and inserts
an `Exit Interview` (status Pending) and a `Full and Final Statement` (draft; HRMS fills payables,
receivables and assets itself). HR completes and submits them. If any write fails nothing remains
and the result is Failed with «ثبت تسویه حساب انجام نشد؛ تاریخ پایان همکاری و اطلاعات پرونده کارمند را بررسی کنید.».

Duplicate prevention (on submit via `validate_submit`, and again in `apply`, under an Employee row
lock): another request of the same employee whose form executes as `exit` and is not Rejected or
Cancelled, or a Full and Final Statement of the employee that is not cancelled, gives
«برای این کارمند یک تسویه حساب باز یا ثبت‌شده وجود دارد؛ ابتدا آن را رد یا ابطال کنید.».
No migration or configuration.

## Training enrolment (`training_enrollment`)

Internal executor through the approval dispatcher and retry endpoint; no new endpoint. It appears
in `forms.execution_kinds` with label «ثبت‌نام در دوره آموزشی».
Parameters: `training_event` (Link to Training Event, required), `notes` (Text/LongText, optional;
stored as an escaped Comment on the event).

After final approval the Training Event row is locked (`for update`) and read:

| Event state | Result |
|---|---|
| draft (docstatus 0), scheduled | requester is appended to `Training Event.employees` (`status` Open, `is_mandatory` 0, name and department from Employee); result `Created`, `native_name` = the event |
| submitted (docstatus 1) | never amended; result `Needs Review` with «نیاز به اقدام HR؛ دوره آموزشی نهایی شده است و افزودن شرکت‌کننده باید توسط منابع انسانی انجام شود.»; the requester and HR/System Managers are notified once |
| requester already a participant (draft or submitted) | **Failed** (not Skipped, so HR sees it and the request is retryable after the list is fixed): «درخواست‌دهنده قبلاً در فهرست شرکت‌کنندگان این دوره ثبت شده است.» |
| cancelled (docstatus 2 or `event_status` Cancelled) | Failed: «دوره آموزشی لغو شده است و ثبت‌نام در آن ممکن نیست.» |
| `event_status` Completed | Failed: «دوره آموزشی برگزار شده است و ثبت‌نام در آن ممکن نیست.» |
| `company` set and different from the request company | Failed: «دوره آموزشی انتخاب‌شده متعلق به شرکت درخواست نیست.» (an event without company is accepted, HRMS does not require it) |
| unknown event | Failed: «دوره آموزشی انتخاب‌شده وجود ندارد.» |

The row lock makes two simultaneous approvals for the same event serialise: the second one sees the
first participant and is refused as a duplicate. `validate_submit` also refuses, at submit time, an
event in which the requester is already a participant. Validation errors raised by HRMS while saving
the event (for example an invalid period) give «ثبت‌نام در دوره آموزشی انجام نشد؛ اطلاعات دوره را بررسی کنید.».
No migration or configuration.

## Leave, mission and overtime (`leave_application`, `mission`, `overtime`)

Owner decisions of 1405/08/01 (`lmo-spec.md` section 8) are binding: leave and mission are
**submitted automatically** after final approval (all or nothing, one savepoint owned by the
dispatcher), daily and half-day only, overtime ends as **Needs Review**, leave descriptions and
mission notes are confidential (owner and HR), nobody files for somebody else. The three
executors are internal (no endpoint); they appear in `forms.execution_kinds`. The presets of the
app carry **no** `execution`/`execution_key`; the administrator maps them in the editor. For every
kind the requester is the active Employee of `request.owner` in `request.company`; with none the
result is Failed «پرونده پرسنلی درخواست‌دهنده ثبت نشده است.» and with an inactive one «پرونده پرسنلی درخواست‌دهنده فعال نیست.».
The Employee row is locked (`for update`) so two approvals for one person serialise.

Confidential text parameters (`description`, `notes`) are replaced by the pointer
«محرمانه؛ جزئیات در درخواست <شماره> است.» by the framework before they reach a native document.

### Companion keys of Time fields

A Time field with `next_day_allowed` stores `<key>__next_day` next to its value. `collect_parameters`
now also hands it to the executor as `<execution_key>__next_day` (the executor reads
`start_time__next_day` / `end_time__next_day`; `attendance_correction` reads `in_time__next_day` /
`out_time__next_day`). Before this change the companion was dropped and a next-day punch landed on the wrong day.

### Leave (`leave_application`, «درخواست مرخصی»)

| Parameter | Allowed field types | Required | Native mapping |
| --- | --- | --- | --- |
| `leave_type` | Link (source `Leave Type`) | yes | `Leave Application.leave_type` |
| `from_date`, `to_date` | Date | yes | `from_date`, `to_date`; end >= start |
| `half_day` | Boolean, Checkbox | no | `half_day`; empty is 0 |
| `half_day_date` | Date | when `half_day` and the range has more than one day | `half_day_date`; one-day range uses that day; full day is `None` |
| `description` | Text, LongText | no | `description`, at most 2000 characters |

Native values: `employee`/`company` from the request, `posting_date` = today, `leave_approver` =
HRMS `get_leave_approver(employee)` (Employee.leave_approver, else the first Department
leave approver), `status = Approved`, then insert and **submit** as Administrator (HRMS
`validate` and `on_submit` run in full: overlap, block days, maximum days, attendance, ledger).
The submit makes the Leave Ledger Entry and the `On Leave`/`Half Day` Attendance rows. The
approval user is never invented: when HR Settings makes the approver mandatory and none exists the
result is Failed «تأییدکننده مرخصی برای این پرسنل تنظیم نشده است.».

Balance: before writing, `hrms...leave_application.get_leave_details(employee, from_date)` is read
(as Administrator) and `leave_allocation[leave_type].remaining_leaves` is compared with
`get_number_of_leave_days(...)`. Leave Types that are LWP or `allow_negative` skip the comparison
(HRMS decides). HRMS validation runs again at insert, so a balance that fell between request and
approval fails the execution. The user supplied duration is never used.

Failed results (Persian, the approval is kept, retry through `create_native_document`):

| Cause | Message |
| --- | --- |
| end before start | «تاریخ پایان نباید پیش از تاریخ شروع باشد.» |
| half day outside the range / missing | «تاریخ نیم‌روز باید در بازه درخواست باشد.» / «تاریخ نیم‌روز را مشخص کنید.» |
| unknown Leave Type | «نوع مرخصی انتخاب‌شده وجود ندارد.» |
| no allocation on the start date | «برای این نوع مرخصی در تاریخ شروع تخصیص معتبر ثبت نشده است.» |
| remaining balance below the days | «مانده قابل مصرف برای این مرخصی کافی نیست.» (also for HRMS `InsufficientLeaveBalanceError`) |
| only holidays requested | «روزهای درخواستی تعطیل است و نیازی به مرخصی نیست.» |
| overlapping leave | «برای این بازه مرخصی هم‌پوشان ثبت شده است.» |
| attendance already present, block date, maximum days, salary processed, any other HRMS refusal | «ثبت مرخصی انجام نشد؛ حضور ثبت‌شده، روزهای مسدود و محدودیت‌های مرخصی را بررسی کنید.» |

Nothing remains after a failure (the dispatcher rolls back the savepoint, so no Leave Application,
Ledger Entry or Attendance is left). No `asoud_request` is stored on the document, so a voided
leave can be re-issued (that field is unique); the dispatcher never repeats a `Created` result.
A Comment with the request number is added to the Leave Application.

### Mission (`mission`, «درخواست مأموریت»)

| Parameter | Allowed field types | Required | Native mapping |
| --- | --- | --- | --- |
| `from_date`, `to_date` | Date | yes | `Attendance Request.from_date/to_date` |
| `half_day` | Boolean, Checkbox | no | `half_day`; empty is 0 |
| `half_day_date` | Date | when `half_day` over more than one day | `half_day_date`; one day uses the start |
| `shift` | Link (source `Shift Type`) | no | `shift` |
| `destination` | Text | yes | `explanation` line «مقصد: …» (max 250) |
| `purpose` | Text, LongText | yes | `explanation` line «هدف: …» (max 2000) |
| `notes` | Text, LongText | no | `explanation` line «توضیحات: …» (max 2000) |

`reason = On Duty` and `include_holidays = 0` are fixed by the server (decision 3: holidays are not
selectable). Attendance Request has no destination field, so the three texts form the
`explanation`. `shift`, when given, must be an active Shift Assignment of the person that covers
the whole range (open ended assignments count) or the Employee default shift: «شیفت انتخاب‌شده برای این پرسنل در بازه مأموریت مجاز نیست.».

Before any write the range is checked. The request is created with `include_holidays = 0`, so a
holiday inside the range is simply skipped by HRMS (a week over a weekend gets Attendance on the
working days only). The result is **Needs Review** (nothing written; the requester and HR are
notified) only when the first or last day is itself a holiday of the employee, or a **working** day
already has a non-cancelled Attendance or a leave (Open or Approved), or the range overlaps another
Attendance Request (HRMS refuses that): «نیاز به اقدام HR؛ بازه مأموریت با تعطیلی، مرخصی یا حضور ثبت‌شده تعارض دارد (<تاریخ‌های شمسی>).».
An existing Attendance is never overwritten. Otherwise the Attendance Request is inserted and
**submitted** (HRMS creates one `Present`/`Half Day` Attendance per day, linked by
`attendance_request`); if the number of created Attendance rows differs from the number of working days the
execution fails and rolls back («ثبت حضور مأموریت کامل نشد؛ بازه و شیفت را بررسی کنید.»), so a partial
result is never kept. Other HRMS refusals (for example several shifts without a choice) give
«ثبت مأموریت انجام نشد؛ بازه، شیفت و حضور ثبت‌شده را بررسی کنید.». Messages for input errors:
«مقصد و هدف مأموریت را وارد کنید.», «تاریخ پایان نباید پیش از تاریخ شروع باشد.», «تاریخ نیم‌روز باید در بازه درخواست باشد.».
No Expense Claim, payment or Checkin is created.

### Overtime (`overtime`, «درخواست اضافه‌کار»)

HRMS v15 has no overtime document, so nothing native is created. Parameters: `work_date` (Date,
required), `start_time` and `end_time` (Time, required; `__next_day` companions), `purpose` (Text,
LongText, required, never copied), `notes` (optional, never copied). The result is always
**Needs Review** (requester and HR notified): «نیاز به اقدام HR؛ اضافه‌کار تأییدشده در تاریخ <شمسی> از ساعت <شروع> تا ساعت <پایان> [روز بعد] به مدت <h> ساعت و <m> دقیقه است؛ ثبت کارکرد و محاسبه مالی باید توسط منابع انسانی انجام شود.».
The date/time values are the ones a stage form last wrote (the approved ones), so HR sees the
approved period. Errors: «ساعت پایان باید پس از ساعت شروع باشد.», «مدت اضافه‌کار باید بیش از صفر و حداکثر ۲۴ ساعت باشد.», «تاریخ اضافه‌کار معتبر نیست.».
No ceiling, step, rate or overlap policy exists in this phase (decision 5); HR handles them manually.

## Void and reissue (decision N6)

Both endpoints are in `api/v1/workflow_request.py` (thin; the rules are in `services/request_void.py`),
POST, role **HR Manager only** (Administrator passes; System Manager does not), and scoped with
`require_company(request.company)`. A user of another company, a plain employee and a user without
an Employee record get `403`. Nothing is ever deleted.

### `void_native_document(name, reason)`

Requires the request to be approved (instance `Completed`) with `native_status = Created`.
`reason` is required (1–500 characters after trimming). Result: the same detail as `get_request`.

| Native document | What voiding does |
|---|---|
| submitted (docstatus 1) of Employee Advance, Asset Movement, Shift Request, Exit Interview, Leave Application, Material Request | ERPNext/HRMS **Cancel** (docstatus 2), in a savepoint |
| already cancelled | nothing to cancel; the void is recorded |
| draft (docstatus 0) | **Frappe cannot cancel a draft and we never delete it.** The draft stays for HR; it gets an escaped Comment «ابطال‌شده از درخواست …: دلیل» and the request records the void |
| Employee Checkin (not submittable) | same as a draft, plus `skip_auto_attendance = 1` when it has no Attendance yet, so the auto-attendance job ignores it |
| Training Event (shared by all participants) | **never cancelled**, only a Comment on the event; HR removes the participant |
| any other doctype (for example the hourly Leave Ledger Entry) | refused |

Then `native_status = Voided` (new option; `native_doctype`/`native_name` keep the voided document),
`native_error` stays empty, and an `ASOUD Workflow Activity` row is written: `action = Voided`
(app label «ابطال سند»), `comment = reason`, `actor`, `created_on`, `reference_doctype/name` = the
voided document. The requester and the HR/System Managers get a notification. The execution lane
shows «سند ابطال شد». Side effects of the executor outside the document (for example
`Employee.relieving_date` and the Full and Final Statement of `exit`) are not reverted; HR handles them.

Errors (Persian, HTTP 417 unless stated): «دلیل ابطال سند را بنویسید.» (`VOID_REASON_REQUIRED`),
«دلیل ابطال حداکثر ۵۰۰ نویسه است.», «برای این درخواست سند اجراشده‌ای وجود ندارد که ابطال شود.»
(`NATIVE_NOT_VOIDABLE`; includes an already voided request), «ابطال این نوع سند از این مسیر ممکن نیست.»,
«ابطال سند انجام نشد؛ اسناد وابسته به آن را بررسی کنید.» (`NATIVE_VOID_FAILED`; ERPNext refused the cancel, nothing changed).

### `reissue_native_document(name)`

Only for form requests (not template requests such as leave or purchase, whose idempotency keys
would find the old document) with `native_status = Voided`. It writes an activity `action =
Reissued` (label «صدور مجدد سند», `reference` = the old document), clears the `native_*` fields and
runs the same dispatcher as the approval, so the executor creates a **fresh** document (or
`Needs Review` / `Failed` with its reason, then retryable with `create_native_document`).
Idempotent: a repeat when the latest of Voided/Reissued is `Reissued` and the status is `Created`
returns the current detail and creates nothing. Other states give «صدور مجدد فقط پس از ابطال سند ممکن است.»
(`NATIVE_NOT_REISSUABLE`); a template request gives «صدور مجدد برای این نوع درخواست ممکن نیست.».
A void leaves nothing effective behind, or says why it cannot (`execution.void.reissue_blocked`, a Persian
reason; then `can_reissue` is false and `reissue_native_document` refuses with the same reason):

| Kind | Void undoes | Reissue |
|---|---|---|
| `employee_advance`, `asset_movement` | cancel (submitted) or comment (draft) | possible |
| `exit` | executor records `Execution Effects` (previous `Employee.relieving_date`, statement name) when it runs; a void restores the date (only if it still holds the value the execution set), voids the Full and Final Statement like the interview (the statement's duplicate rule ignores statements left by a void) | possible when the interview was submitted and is cancelled; a draft interview stays and HRMS refuses a second one: blocked with a reason. Without the recorded effects: blocked, «سابقهٔ تاریخ پایان همکاری…» |
| `training_enrollment` | the participant row is removed from a draft event (child row, listed in the `Voided` activity `change_json.voided`); a submitted event is never amended | possible for a draft event; blocked for a submitted one |
| `shift_request` | cancel (submitted); a draft stays | possible after cancel; a draft overlaps any new request: blocked |
| `attendance_correction` | checkin stays, `skip_auto_attendance = 1` | blocked (the same punch cannot be recorded twice) |

The `Voided` activity `change_json` also carries `voided` (`[doctype, name]` left behind) and `reissue_blocked`.
A failed reissue keeps the old link in the history and is retryable with `create_native_document`.

## Employment certificate (`certificate_issue`)

Product decision T3: after the final approval the certificate is issued automatically as a numbered
PDF with the company letterhead and attached to the request. Appears in `forms.execution_kinds` with
label «صدور گواهی اشتغال به کار». No second PDF engine: the body is a text template rendered with
`services/document_templates.render_placeholders` (values are HTML-escaped first) and converted by
Frappe's own WeasyPrint integration (`frappe.utils.weasyprint.import_weasyprint`). The letterhead is
the Frappe `Letter Head` named in `Company.default_letter_head`. The numbered text templates are
constants of the executor: the existing document-template module only maps ERPNext documents and has
no letterhead or PDF output, so there is nothing else to reuse.

| Parameter | Allowed field types | Required | Meaning |
|---|---|---|---|
| `recipient` | Text, LongText | yes | addressee printed on the certificate (max 250 characters) |
| `purpose` | Select, Text | yes | `bank`, `embassy`, `organization` or `other` |
| `purpose_details` | Text, LongText | when `purpose = other` | printed only for `other`; ignored for the others |
| `language` | Select, Text | no (default `persian`) | `persian` or `english` |
| `include_compensation` | Select, Boolean, Checkbox | no (default no) | `yes`/`no` (or a boolean); salary is printed only when it is yes |

Content comes from real rows only: Employee (`employee_name`, `designation`, `date_of_joining`,
`status`, `relieving_date`), Company (`company_name`, `default_letter_head`) and, when salary was
asked for, the latest **submitted** HRMS `Salary Structure Assignment` of the employee in the company
with `from_date <= today` (`base`, `currency`). `designation` is optional and its phrase is left out
when empty. Dates are printed Jalali with Persian digits. The certificate says it was issued by the
system and carries no signature or stamp.

Result (`Result`/`NativeResult`):

| Case | Result |
|---|---|
| issued | `Created`, `native_doctype = File`, `native_name` = the private File (`attached_to_doctype = ASOUD Workflow Request`, `attached_to_name` = request, `attached_to_field = certificate`, `file_name = CERT-YYYY-NNNNN.pdf`) |
| issued before (retry or re-dispatch) | `Created` with the existing File; no new number is taken |
| employee not `Active` or `relieving_date` reached | `needs_review`: «نیاز به اقدام HR؛ کارمند در حال حاضر شاغل نیست و گواهی اشتغال خودکار صادر نمی‌شود.» |
| `include_compensation` yes and no submitted assignment, or `base` empty or not positive | `needs_review`: «نیاز به اقدام HR؛ برای درج حقوق، تخصیص ساختار حقوق ثبت‌شده و معتبر برای کارمند وجود ندارد.» |
| `language = english` | `needs_review`: «نیاز به اقدام HR؛ قالب انگلیسی تأییدشده برای گواهی اشتغال تعریف نشده است.» |
| company has no enabled Letter Head | `needs_review`: «نیاز به اقدام HR؛ سربرگ شرکت برای صدور گواهی تعریف نشده است.» |

On every `needs_review` no number is taken and no file is written. The requester's Employee is found
without the `Active` filter for this executor (`ALLOW_INACTIVE`), otherwise a relieved employee would
fail instead of reaching HR.
Numbers come from the Frappe naming series `CERT-.YYYY.-.#####` (row-locked, concurrency safe). A
number lost to a rolled-back failure is not reused.
Invalid input raises Persian `ValueError`: «مرجع دریافت‌کننده گواهی الزامی است.», «هدف از دریافت گواهی معتبر نیست.»,
«شرح هدف برای گزینه سایر موارد الزامی است.», «زبان گواهی معتبر نیست.», «گزینه درج حقوق و مزایا معتبر نیست.»,
«ساخت فایل PDF گواهی انجام نشد؛ تنظیمات چاپ سرور را بررسی کنید.».

### Download — `asoud_erp.api.v1.workflow_request.get_certificate`

`GET`, argument `name` (request). Allowed: the requester (request owner) with company access, and users
with `HR Manager` or `System Manager` with access to the request's company. Everyone else, including a
manager of another company, a stage approver, another employee and a user without an Employee, gets the
permission error «شما اجازهٔ دریافت این گواهی را ندارید.» (HTTP 403). The generic
`get_attachment` and Frappe's file URL (`File` permission hook) apply the same rule to certificate files.

Response `data`: `{number, filename, content_type: "application/pdf", size, issued_on, content_base64}`.
Without an issued certificate: «گواهی برای این درخواست صادر نشده است.» (417).

`get_request` gains `certificate`: `null`, or `{number, filename, issued_on}` for a viewer allowed to
download (never for approvers or other readers). No file content is returned there.

Deployment: no migration. WeasyPrint (a Frappe v15 dependency) must import on the server. The company
needs a default Letter Head. No new site configuration.
