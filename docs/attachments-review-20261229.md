# گزارش پیوست‌ها — ۲۰۲۶/۱۲/۳۰

این شاخه هنوز تکمیل نهایی همهٔ ۲۲ محور نیست. نتیجه زیر بر اساس بازبینی کد است؛ تست، Build، Analyzer و CI اجرا نشده‌اند.

شاخهٔ موجود `fix/erp-attachments-20261229` با commitهای فرانت `53033b9` و بک‌اند `2e2d417`
دریافت و ادغام شد. بررسی اولیه اشتباه بود: refspec محلی فقط main را دریافت می‌کرد؛ با fetch صریح،
مرکز فایل و پیش‌نمایش‌های قبلی پیدا شدند و حفظ شدند. مبنای main فرانت `c418b3dc` و بک‌اند `6f0efff` است.
تغییرات تقویم checkoutهای اصلی دست‌نخورده‌اند. دو Patch تکمیلی در Downloads پیدا و هر ۱۹ فایل بررسی شد. بخش‌های سازگار تطبیق داده شدند؛
بازیابی با scope عمومی و بازپخش فایل خصوصی بدون بررسی فرم، عیناً اعمال نشدند.

| محور | وضعیت | نتیجه / باقی‌مانده |
|---|---|---|
| F01 | کامل در مسیرهای اصلاح‌شده | اعتبارسنجی ساختاری PDF، تصویر، OOXML و OLE؛ سقف پیکسل، ZIP، نام و حجم. این اسکن بدافزار نیست و اجرای واقعی تأیید نشده است. |
| F02 | ناقص | کنترل پیش از decode، بودجه درخواست/فرم و بازیابی؛ همسان‌سازی نهایی سیاست همه مسیرهای قدیمی باقی است. |
| F03 | ناقص | کنترل alias و تغییر مالک/parent/visibility؛ موجودی دفتر مجوز صریح مرکزی دارد. پوشش جامع همه مسیرهای بومی هنوز تأیید نشده است. |
| F04 | کامل در مسیرهای اصلاح‌شده | منشأ شرکت/فرم/نسخه و اتصال به مرحله کنترل می‌شود؛ فایل قدیمی بی‌منشأ برای اتصال تازه پذیرفته نیست، فایل موجود همان رکورد همچنان قابل خواندن است؛ marker به‌تنهایی مجوز اتصال تازه نیست. |
| F05 | ناقص | API، دانلود بومی، REST/Desk، DocShare و فایل حذف‌شده محدود شدند؛ بررسی جامع همه thumbnailهای بومی باقی است. |
| F06 | ناقص | صف عمومی و درخواست‌ها فایل خصوصی جدید ذخیره نمی‌کنند؛ قدیمی‌ها بدون حذف، متوقف می‌شوند. تمام ذخیره‌سازهای اختصاصی برنامه بررسی نشده‌اند. |
| F07 | کامل در مسیر درخواست/فرم | تشخیص ارسال تکراری پیش از ظرفیت، مقایسه بایت، قفل و شناسه موجود؛ بدون اتکای صرف به MD5. |
| F08 | ناقص | حذف منطقی و بازیابی درخواست با اصل فایل و محرمانگی؛ تعمیم حذف منطقی به همه ماژول‌ها انجام نشده است. |
| F09 | ناقص | منشأ و بودجه موقت فرم، حفظ فایل‌های pending و dry-run؛ تعیین تکلیف جامع فایل‌های قدیمی/پیش‌نویس‌ها باقی است. |
| F10 | ناقص | کامپوننت مشترک، نام/نوع خوانا و نام بارگذار/تاریخ/عنوان رکورد در موجودی؛ تکمیل تمام ماژول‌ها باقی است. |
| F11 | ناقص | پیش‌نمایش PDF/تصویر قبلی حفظ و به scope متصل شد؛ خروج از scope صفحه را می‌بندد. یکپارچه‌سازی تمام viewerهای ماژول‌ها باقی است. |
| F12 | ناقص | فرم‌ها وضعیت هر فایل، تعداد موفق، توقف فایل‌های بعدی و retry حافظه‌ای دارند؛ درخواست اتمیک هنوز درصد انتقال مستقل هر فایل ندارد. |
| F13 | کامل | thumbnail فرم entry_name دارد؛ با فایل، entry و repository تازه می‌شود و پاسخ scope قبلی نمایش داده نمی‌شود. |
| F14 | ناقص | کش قدیمی thumbnail همان کاربر پاک و تصاویر resize‌شده کامپوننت evict می‌شوند؛ پوشش همه کش‌های خصوصی باقی است. |
| F15 | بدون نیاز به بازنویسی | نسخه‌بندی مدارک پرسنلی حفظ شد؛ بازنویسی مستقیم فایل خصوصی مسدود است. |
| F16 | ناقص | audit بارگذاری، دریافت، preview، اتصال، حذف و بازیابی در مسیرهای اصلاح‌شده؛ پوشش تمام عملیات/تغییر مجوزها باقی است. |
| F17 | ناقص | خواندن محدود، انتخاب stream، پاسخ Base64 محدود و موجودی ۲۵تایی؛ تمام N+1ها و تاریخچه‌های حجیم بررسی نشده‌اند. |
| F18 | ناقص | ellipsis، متن wrap، کنترل busy و فیلترهای موجود؛ نمایش واقعی عرض‌های ۳۲۰/۳۹۰/۴۳۰ بررسی نشد. |
| F19 | ناقص | مرکز قبلی حفظ شد؛ مجوز مرکزی، فیلتر نوع/مالک/تاریخ/وضعیت، فایل‌های فرمِ متعلق به خود کاربر و عملیات درخواست/فرم اضافه شد. عملیات همه ماژول‌ها از خود فهرست کامل نیست. |
| F20 | ناقص | اصل خصوصی و نسخه قبلی درخواست حفظ می‌شود، purge خودکار ندارد؛ سیاست نگهداری سراسری نیازمند تعیین تکلیف است. |
| F21 | ناقص | حجم منطقی مجاز، فایل‌های pending، نشانه هش مشابه و dry-run موجود حفظ شدند؛ حجم فیزیکی/سهمیه حدس زده نمی‌شود و پایش عملی سرور انجام نشده است. |
| F22 | وابسته به سرور | Backup/Restore، رمزگذاری دیسک و Antivirus واقعی اجرا یا فعال نشده‌اند. |

## استقرار و مجوز

- وابستگی `olefile` نصب و سپس `bench --site <site> migrate` اجرا شود؛ دو Custom Field روی File ساخته می‌شود. هیچ migration یا deployment اجرا نشده است.
- `attachments.inventory.read` در همان سامانه واگذاری دسترسی حساب تعریف شده؛ مدیر کل تعیین‌شده از سیاست مرکزی استفاده می‌کند و کاربران عادی نیازمند تخصیص صریح هستند. نقش System Manager به‌تنهایی مجوز تازه ایجاد نمی‌کند.
- حذف/بازیابی درخواست همان مجوز ویرایش درخواست را دارد. فیلد، scope، شرکت و حساسیت فایل حفظ می‌شوند؛ حذف مرجع در values_json محرمانگی را پاک نمی‌کند.
- داده قدیمی بدون منشأ برای اتصال تازه پذیرفته نیست. فایل همان رکورد قدیمی از مسیر اثبات‌شده قابل دریافت می‌ماند؛ برای اتصال تازه باید منشأ سمت سرور موجود باشد؛ marker قدیمی بدون آن برای آپلود تازه کافی نیست.
- فایل‌های صف قدیمی حذف نمی‌شوند و خودکار بازپخش نمی‌شوند؛ بازیابی کار ارسال‌نشده نیازمند بررسی کاربر در فرم اصلی است.
- هیچ پاک‌سازی انبوه، عمومی‌کردن فایل، سیستم موازی یا تغییر در هسته Frappe/ERPNext/HRMS و تنظیمات CI انجام نشده است. رنگ، فونت، منو و هدرهای سالم تغییر نکرده‌اند.
- فایل‌های تست با قرارداد جدید تطبیق داده شده‌اند، اما اجرا نشده‌اند و شاهد قبولی نیستند. هیچ بررسی runtime یا تصویری انجام نشده است.
- این شاخه باید پیش‌نویس بماند؛ باقی‌مانده‌های بالا مانع ادعای تکمیل نهایی‌اند.


## تطبیق Patchهای تکمیلی

منابع بررسی: `C:/Users/User/Downloads/frappe-erp-next-2.patch` (۱۰ فایل) و
`C:/Users/User/Downloads/flutter-asoud-erp.patch` (۹ فایل). Patch کامل بدون بررسی اعمال نشد.

- پیشرفت، حفظ موفق‌ها، انتخاب محدود stream و حالت busy فرم از Patch فرانت تطبیق داده شد؛ توقف فایل‌های بعدی، retry حافظه‌ای و پاک‌سازی هنگام تغییر scope تکمیل شد.
- بازیابی در فرم ویرایش از همان update موجود استفاده می‌کند و `deleted_attachments` همراه allowed_actions می‌گیرد. scope عمومی تحمیلی Patch حذف شد؛ اصل scope/field/sensitivity سرور حفظ می‌شود.
- تشخیص retry دقیق قبل از ظرفیت با تابع مشترک و یک query متادیتا ادغام شد؛ خواندن بایت‌ها محدود است و MD5 معیار برابری نیست.
- بودجه مجموع دستور، موجودی فرمِ متعلق به خود کاربر، نام‌های نمایشی و محدودیت فهرست فرم ادغام شدند.
- محافظ alias موجود به جای helper موازی تقویت شد؛ استثنای MASKED فقط برای همان درخواست است و گواهی و درخواست دیگر مجوز مستقل دارند.
- حذف فیزیکی درخواست/فرم مسدود است؛ marker حذف قدیمی بدون منشأ قابل اثبات خودکار به فایل عمومی بازیابی نمی‌شود.
- تست‌ها و مستندات Patch با قرارداد نهایی تطبیق داده شدند؛ توقع بازیابی عمومی یا حذف فیزیکی حفظ نشد. هیچ تستی اجرا نشده است.

## بررسی ایستا

`git diff --check` بدون خطای whitespace بود. `graphify update .` با exit 0 تمام شد:
بک‌اند ۱۲۹۰۱ node و ۳۹۲۷۴ edge؛ فرانت ۲۱۲۲۳ node و ۳۲۵۴۲ edge.
ابزار فرانت ۱۵۳ فیلد گراف را اصلاح کرد و هیچ node/edge را کنار نگذاشت؛ نام communityها
در هر دو گراف تغییر کرد. برچسب معنایی مستندات بازتولید نشد. این خروجی آزمون runtime نیست.

## Changed files

- `CHANGELOG.md`
- `asoud_erp/api/v1/auth.py`
- `asoud_erp/api/v1/directives.py`
- `asoud_erp/api/v1/forms.py`
- `asoud_erp/api/v1/personnel_file.py`
- `asoud_erp/api/v1/sync.py`
- `asoud_erp/api/v1/workflow_request.py`
- `asoud_erp/api/v1/workflow_runtime.py`
- `asoud_erp/asoud_erp/doctype/asoud_workflow_request/asoud_workflow_request.py`
- `asoud_erp/install.py`
- `asoud_erp/integration_tests/request_helpers.py`
- `asoud_erp/integration_tests/test_directives.py`
- `asoud_erp/integration_tests/test_request_attachments.py`
- `asoud_erp/integration_tests/test_workflow_access.py`
- `asoud_erp/patches.txt`
- `asoud_erp/patches/v0_22/attachment_retention.py`
- `asoud_erp/services/action_permissions.py`
- `asoud_erp/services/attachment_retention.py`
- `asoud_erp/services/communication_access.py`
- `asoud_erp/services/form_schema.py`
- `asoud_erp/services/office_permission_profiles.py`
- `asoud_erp/services/personnel_contract.py`
- `asoud_erp/services/personnel_documents.py`
- `asoud_erp/services/personnel_native.py`
- `asoud_erp/services/private_file.py`
- `asoud_erp/services/request_access.py`
- `asoud_erp/services/request_attachments.py`
- `asoud_erp/services/secretariat_letter_files.py`
- `asoud_erp/services/security_audit.py`
- `asoud_erp/services/workflow_attachment_content.py`
- `asoud_erp/services/workflow_user_action.py`
- `asoud_erp/tests/test_private_file_download.py`
- `asoud_erp/tests/test_request_attachments_pure.py`
- `asoud_erp/tests/test_workflow_attachment_content.py`
- `docs/api/forms.md`
- `docs/api/manifest.json`
- `docs/api/request_templates.md`
- `docs/attachments-review-20261229.md`
- `docs/directives-implementation.md`
- `e2e/tests/directive-file-access.spec.ts`
- `e2e/tests/requests.spec.ts`
- `graphify-out/GRAPH_REPORT.md`
- `graphify-out/graph.html`
- `graphify-out/graph.json`
- `graphify-out/manifest.json`
- `pyproject.toml`
- `uv.lock`
