# Secretariat correspondence runtime

Official incoming/outgoing letters extend the existing `ASOUD Internal Communication`
document. `letter_direction` is empty for legacy internal correspondence/directives;
those records are never migrated into formal letters or given official numbers.
Recipients, private File, Comment, Version, Workflow Instance/Task/Activity, native
notifications and API Request receipts remain the existing authoritative records.
No parallel correspondence ledger or workflow engine is introduced.

New fields require `bench migrate`. The idempotent patch reloads the document and
adds office/direction/state and registration uniqueness indexes. Existing data is
preserved. Formal letter writes are service-only; raw REST cannot set registration,
workflow, delivery or void metadata. Read permission requires the selected office,
native communication permission and explicitly assigned Secretariat actions. Active
membership additionally constrains operations; membership alone grants nothing.
The designated site administrator needs no Employee but remains office-scoped.

API prefix: `asoud_erp.api.v1.secretariat_correspondence`. All responses use
`success(data, meta)`, include `company`, and recheck current access on retries.
Lists use `start` and a maximum page size of 30, stable modified/name ordering.

| Method | Inputs besides company | Result |
| --- | --- | --- |
| `list_letters` | direction, state, search, secretariat, register, date_from, date_to, start | items, total, next_start, capabilities |
| `get_letter` | name, optional for_edit=0 | authorized detail, revision, capabilities, attachment metadata |
| `get_options` | direction, secretariat, start, search | authorized registers, parties and workflow choices |
| `save_letter` | payload, request_key | revision-checked draft detail |
| `submit_letter` | name, revision, workflow, request_key | current detail linked to existing workflow |
| `register_letter` | name, revision, request_key | atomically numbered detail |
| `record_delivery` | name, revision, kind, method, occurred_at, note, proof_file, request_key | detail and native Comment event |
| `void_letter` | name, revision, reason, request_key | voided detail; no deletion or number reuse |
| `archive_letter` | name, revision, request_key | archived detail |
| `get_history` | name, start | authorized Comment/Version history |
| `get_metrics` | secretariat | permission-filtered pending registration/referral/send and today's received counts |
| `get_report` | same filters as list_letters | paged report using the same authorized source |

Draft payload contains subject, content, direction, secretariat, register, unit,
party_type/party_name (existing Customer/Supplier/Contact), reference_number,
reference_date, received_on, priority, confidential, due_date and existing To/CC
recipient identities. Edit includes id/revision. References are validated against
native permissions and company scope; raw user-entered names do not create masters.

Incoming letters may register from Draft. Outgoing letters require a completed
approved runtime snapshot, with no self approval; neither a client flag nor a
manually created Completed instance constitutes approval. Draft/snapshot changes
invalidate approval. The existing engine owns actions, return, reject, reassignment,
deadlines and history. Dormant legacy Secretariat stage markers and managerial
recovery are not enabled by this contract.

Number allocation uses the saved current Jalali-period settings and authoritative
office timezone. Lock order is Company, Secretariat, Register, period, letter,
native Series. Number, letter state and receipt commit together. Preview/drafts
consume nothing. The first registration freezes effective register code/type and
period pattern. Older numbers and voided numbers remain immutable.

Read, confidential read, attachment read, incoming/outgoing registration, route,
delivery receive/send, archive, void, history and report permissions are independent
keys in the existing action catalogue. All list/count/export paths use the same
office and confidentiality predicates. Notification subjects remain generic.

Internal replies use native Comment on the existing internal letter, with current
participant authorization; each reply and read-state transition is independently
idempotent. Attachments use private File with independent owner/native-share ACL;
upload does not silently grant a recipient download permission. File types, byte
limits and parent association are validated by the existing attachment policy.

Validation for this change is authored for automatic GitHub CI. Local tests,
analyzer/lint, builds and manual CI dispatch/reruns are intentionally not executed.

History uses a paged union of native Info/Comment events and Version metadata;
historical field values and attachment links are not returned. Raw Comment and
Version routes for communication documents remain unavailable. Dedicated internal
reply `correspondence.reply_correspondence(company,name,text,request_key)` appends
an immutable Comment with a native API Request receipt; history is available at
`correspondence.get_history(company,name,start)` under the current participant ACL.

Formal attachments: `upload_attachment(company,name,filename,content_base64,request_key)`
accepts validated private PDF/PNG/JPEG/DOCX/XLSX bytes on an editable draft only.
`download_attachment(company,name,attachment)` rechecks both the parent and the
independent File permission, returning company/filename/content_base64. Uploading
does not grant every recipient file access. Receipt retries return the same File.
All formal mutations are online-only. Offset-qualified receive/delivery timestamps
are converted to site time before storage; dates remain date-only.

List/report inputs are `filters={direction,state,view,search,secretariat,register,
date_from,date_to}` plus `start`. Supported views: pending_registration,
pending_referral, pending_send, awaiting_response, pending_action and delivery.
Views constrain the authorized SQL source before counting and paging. Awaiting
response means a registered letter with a deadline and no registered linked reply;
pending action means a Running native workflow. Metrics additionally return an
independent `capabilities` action map. Detail returns display labels separately
from master identifiers and offset-qualified datetime values.

Upload accepts optional `purpose` (`attachment`, default, or `delivery`). Delivery
evidence can be added to a Registered letter by its authorized receive/send actor;
it never replaces an original attachment. Files remain immutable. Delivery events
retain the private File identifier in native Comment metadata; the public history
projection never returns that identifier. Independent attachment permission still
applies. Replies can link a new outgoing draft to an accessible incoming letter
with `reply_to`; the original is not rewritten.

`get_print_html(company,name)` returns `company,html` after fresh content,
confidentiality and report authorization. It renders inert, escaped text with
official number and draft/void/archive marking; no file links or history payloads.
`get_export_page(company,filters,start)` returns `company,csv,next_start,total` for
the same 30-row authorized report page. CSV cells are formula-neutralized. The app
exports the displayed page, never an implicitly unlimited ledger dump.
### حفاظت مسیر ذخیره پیوست

- بارگذاری خصوصی نامه با محتوای واقعی و مسیر مستقل File انجام می‌شود؛ هش واقعی و نام نمایشی برای فایل بومی حفظ می‌شوند. فایل عادی با محتوای یکسان مسیر نامه را به ارث نمی‌برد. مجوزهای قبلی کماکان لازم‌اند.
- تغییر محرمانگی فایل فقط روی نام‌های مستعار همان URL اعمال می‌شود، نه همه فایل‌های دارای هش یکسان. مسیر حفاظت‌شده مکاتبه قابل جابه‌جایی یا استفاده به‌عنوان نام مستعار عمومی نیست.
- حذف نسخه محلی بر اساس نبود رکورد دیگر برای همان URL است. فایل جداگانه با هش یکسان سالم می‌ماند. گارد مجوز پیوست قبل از حذف فیزیکی اجرا می‌شود.
- هنگام تغییر بومی Department، قفل Company در گارد بدون انتظار گرفته می‌شود تا ترتیب معکوس قفل‌ها باعث انتظار حلقوی نشود؛ در صورت تداخل پیام تلاش مجدد داده می‌شود.


## تفکیک مجوزهای عملیاتی

تمام کلیدها زیر پیشوند `secretariat.` ثبت می‌شوند. فعال بودن دفتر و وضعیت سند و مجوز مشاهده بومی
مکاتبه همچنان الزامی است. مجوز عضویت به تنهایی اجازه عملیات نمی‌دهد.

- `registration.read` فقط فهرست ثبتی را باز می‌کند. بدون `correspondence.read` عنوان، فرستنده، طرف
  مکاتبه، جزئیات و جست‌وجو در محتوای نامه مجاز نیست. `capabilities['correspondence.read']` در فهرست
  مجاز بودن باز کردن جزئیات را مشخص می‌کند. نامه محرمانه مجوز مستقل لازم دارد.
- فهرست گیرندگان ثبت وارده و صادره از دسترسی پرسنل تبعیت می‌کند. برای انتخاب طرف نامه نیز
  دسترسی بومی همان مشتری، تأمین‌کننده یا مخاطب لازم است. انتخاب مجوز ثبت دسترسی عمومی به این
  اسناد نمی‌دهد.
- در عملیات، عضویت فعال و صلاحیت همان دبیرخانه مجدداً بررسی می‌شود. `delivery.receive` و
  `delivery.send` مستقل‌اند. `get_metrics` و `list_letters` علاوه بر مجوزهای شخص، دامنه دبیرخانه انتخابی
  را برای نمایش گزینه‌های عملیاتی بررسی می‌کنند.
- `attachments.read` امکان مشاهده مشخصات پیوست مجاز را می‌دهد. دریافت محتوا از هر مسیر علاوه بر آن
  `attachments.download` و مالکیت یا اشتراک اختصاصی فایل را می‌خواهد. نشانگر دانلود در جزئیات اعلام می‌شود.
- چاپ به `correspondence.print` وابسته است. خروجی صفحه گزارش علاوه بر `correspondence.report`
  به `correspondence.export` نیاز دارد. مجوزهای جدید برای کاربران عادی خودکار افزوده نمی‌شوند.
  بازبینی پروفایل‌های قبلی و اعمال آگاهانه نسخه جدید لازم است. مجوز ارسال فرم، مکاتبه داخلی یا
  دستورات مدیران، مجوز نامه رسمی ایجاد نمی‌کند. هیچ تغییری در میزهای اطلاعاتی لازم نیست.

## مکاتبات داخلی

مسیر `api.v1.correspondence` همچنان به دفتر انتخابی، مجوز بومی و فرستنده یا گیرنده همان رکورد
محدود است. خواندن پیام و ثبت زمان مطالعه برای گیرنده از ضوابط قبلی پیروی می‌کنند. نامه رسمی
از مسیر عادی قابل ویرایش یا پاسخ‌دهی نیست.

حساب‌های مدیریت‌شده برای ایجاد و ویرایش پیش‌نویس به `correspondence.compose` نیاز دارند. برای
ارسال، `correspondence.send` هم لازم است. سرور در فهرست و در پیش‌نویس `can_send` را برمی‌گرداند.
`correspondence.reply` و `correspondence.archive` به ترتیب پاسخ و بایگانی را کنترل می‌کنند.
بایگانی فقط برای فرستنده و در وضعیت مجاز است. کنترل ارسال در اعتبارسنجی خود سند هم انجام
می‌شود تا نسخه قدیمی ثبت پیام و API مستقیم همان محدودیت را داشته باشند. حسابی که هنوز به
مدیریت دسترسی دفتر منتقل نشده تابع همان کنترل‌های بومی قبلی است.

## Draft-only operations (2026-12-31)

`secretariat.draft.create`, `secretariat.draft.update` and
`secretariat.attachments.upload` describe actual existing operations. Creating a
draft does not grant registration or general read. `list_secretariats` supports a
bounded active-member draft picker and returns `can_create_letter_drafts` and
`letter_capabilities`; clients without correspondence read open the existing blank
incoming/outgoing editor and do not fetch letter lists or metrics.

`get_letter(for_edit=1)` is a bounded edit projection for one's own Draft (or the
protected administrator), with current office, active membership, native read/write,
correspondence-read and confidentiality checks. Readless update is unsupported: no
active operation-specific draft referral exists. Native record User Permissions are
checked before projection, mutation and receipt. A guessed identifier alone is insufficient. The existing
Flutter detail route consumes it in edit mode; read failures do not fall back to it.
Create-only save returns only `{company,id,revision,letter_state,capabilities}` with
`correspondence.read=false`; clients treat this as a receipt, not full letter detail.
General lists/details/search/reports require participant relation or active member
scope in addition to action/native rights. Attachment metadata, content view,
download and upload are independently checked; File byte paths retain native ACL.


`upload_attachment` accepts optional `delivery_kind` for a delivery proof. Missing
legacy values derive from the letter direction (`Incoming` → `Received`, `Outgoing`
→ `Sent`), never from whichever permission the caller happens to hold. Upload and
delivery revalidate that direction/event pair under lock.

The shared coverage predicate gates queries before count/pagination and also gates
detail and operation: active same-office secretary with Company coverage, or an exact
active same-office Department covered independently of a legacy Branch row. Letters
have no authoritative Branch reference. A branch-only legacy Selected configuration
therefore returns Persian `letter_scope_issue` and disables draft actions; selected
queries report that limitation. Mixed coverage retains valid independent Department
rows. No Branch is inferred from a sender's current employment and no data is migrated.

The existing UI has metadata listing and file download, not a separate inline file
preview. No fictitious preview permission is introduced. Existing byte routes retain
the native File, confidentiality, parent and download controls.
