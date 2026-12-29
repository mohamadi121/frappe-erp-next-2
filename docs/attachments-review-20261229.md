# بررسی پیوست‌ها — ۲۰۲۶/۱۲/۲۹

این شاخه تکمیل نهایی ۲۲ محور نیست. وضعیت زیر از بررسی کد است؛ تست، Build، Analyzer و CI اجرا نشده‌اند.

مبنای بک‌اند `6f0efff` و مبنای فرانت `c418b3dc` است. شاخهٔ قبلی `fix/erp-attachments-20261229`
و تغییرات منتشرنشدهٔ ۱۹فایلی در refs دریافت‌شده، worktreeهای فعال و stashهای معرفی‌شده پیدا نشد.
تغییرات تقویم در checkoutهای اصلی دست‌نخورده باقی ماندند. مرکز مدیریت فایل سازمانیِ اشاره‌شده
در مأموریت در این مبنا یافت نشد؛ برای جلوگیری از ساخت سیستم موازی، جایگزین تازه ساخته نشده است.

| محور | وضعیت | نتیجه / باقی‌مانده |
|---|---|---|
| F01 | ناقص | اعتبارسنجی ساختاری و سقف تصویر/ZIP افزوده شد؛ پوشش عملی همه مسیرهای قدیمی و منابع PDF تأیید نشده است. |
| F02 | ناقص | بودجه درخواست و فایل موقت فرم، کنترل پیش از decode و اندازه واقعی بازیابی اصلاح شد؛ سیاست همه ماژول‌ها یکسان‌سازی نشده است. |
| F03 | ناقص | کنترل alias، تغییر مالک/parent/visibility و تفکیک اتصال از مشاهده تقویت شد؛ بررسی جامع همه مسیرهای بومی باقی است. |
| F04 | ناقص | منشأ شرکت/فرم/نسخه و اتصال پیوست مرحله کنترل شد؛ سناریوهای همه فرم‌های تکمیلی نیازمند بررسی‌اند. |
| F05 | ناقص | دانلود، REST/Desk و query فایل حذف‌شده محدود شدند؛ پوشش جامع DocShare و thumbnailهای بومی تأیید نشده است. |
| F06 | ناقص | صف عمومی و درخواست‌ها فایل خصوصی جدید ذخیره نمی‌کنند؛ قدیمی‌ها بدون حذف، متوقف می‌شوند. سایر ذخیره‌سازهای اختصاصی بررسی کامل نشده‌اند. |
| F07 | کامل | در مسیر درخواست و فایل موقت فرم، تشخیص ارسال تکراری پیش از ظرفیت و با مقایسه بایت؛ قفل و شناسه‌های موجود حفظ شدند. |
| F08 | ناقص | حذف منطقی و بازیابی درخواست، همراه با فایل اصلی و محرمانگی پیاده شد؛ تعمیم حذف منطقی به همه ماژول‌ها انجام نشده است. |
| F09 | ناقص | منشأ و بودجه موقت فرم ثبت شد؛ ابزار تعیین تکلیف همه فایل‌های قدیمی و پیش‌نویس‌ها باقی است. |
| F10 | ناقص | کامپوننت مشترک حفظ شد و نوع فایل خواناتر شد؛ مالک/تاریخ/منبع در همه ماژول‌ها تکمیل نشده است. |
| F11 | انجام نشده | viewer سراسری PDF/تصویر افزوده یا تکمیل نشد؛ فقط thumbnail موجود اصلاح شد. |
| F12 | ناقص | انتخاب و دانلود هم‌زمان مهار شد و فایل‌های انتخابی هنگام خطا حفظ می‌شوند؛ پیشرفت و توقف/تلاش مجدد هر فایل تکمیل نشده است. |
| F13 | کامل | thumbnail فرم entry_name دارد؛ با تغییر فایل، entry یا repository تازه می‌شود و پاسخ scope قبلی نمایش داده نمی‌شود. |
| F14 | ناقص | کش قدیمی thumbnail همان کاربر پاک می‌شود و تصاویر همین کامپوننت evict می‌شوند؛ همه کش‌های خصوصی برنامه پوشش داده نشده‌اند. |
| F15 | بدون نیاز به تغییر | مسیر نسخه‌بندی مدارک پرسنلی بازنویسی نشده؛ بازنویسی مستقیم فایل خصوصی مسدود شد. |
| F16 | ناقص | ثبت بارگذاری/دانلود/حذف/بازیابی/رد دانلود درخواست افزوده شد؛ پوشش همه عملیات و تغییر مجوزها باقی است. |
| F17 | ناقص | خواندن محدود فایل و انتخاب stream، بدون Base64 در فهرست؛ همه N+1ها و فهرست‌های حجیم بررسی کامل نشده‌اند. |
| F18 | ناقص | نام‌ها ellipsis، متن محدودیت wrap و کلیدهای عملیات busy شدند؛ نمایش واقعی عرض‌های ۳۲۰/۳۹۰/۴۳۰ بررسی نشد. |
| F19 | انجام نشده | مرکز موجود در مبنای در دسترس پیدا نشد؛ مسیر/شاخهٔ آن درخواست شده است. |
| F20 | ناقص | نسخهٔ قدیمی فایل درخواست و اصل خصوصی حفظ می‌شود و purge خودکار وجود ندارد؛ سیاست نگهداری سراسری نیازمند تعیین تکلیف است. |
| F21 | انجام نشده | داشبورد مصرف فضا و گزارش جامع dry-run پیاده نشده؛ عددی برای حجم فیزیکی ادعا نشده است. |
| F22 | وابسته به سرور | Backup/Restore، رمزگذاری دیسک و Antivirus واقعی اجرا یا فعال نشده‌اند. |

## الزامات استقرار و محدودیت‌ها

- نصب وابستگی‌های بک‌اند، سپس `bench migrate` برای دو Custom Field روی File لازم است.
- داده قدیمی بدون منشأ برای اتصال تازه پذیرفته نمی‌شود؛ فایل همان رکورد قدیمی از مسیر اثبات‌شده قابل دریافت می‌ماند.
- داده‌ای پاک‌سازی انبوه، عمومی یا به مخزن موازی منتقل نشده است.
- اعتبارسنجی فرمت جایگزین اسکن بدافزار نیست؛ بار پردازشی parserها روی سرور باید ارزیابی شود.
- رگرسیون‌های درخواست، فایل بومی، parser و صف خصوصی در فایل‌های موجود نوشته/اصلاح شده‌اند، اما اجرا نشده‌اند و شاهد قبولی نیستند.
- هیچ تغییری در سورس ERPNext، Frappe، HRMS یا تنظیمات CI انجام نشده است. رنگ، فونت، منو و هدر آسود تغییر نکرده‌اند.
- این شاخه باید پیش‌نویس بماند؛ باقی‌مانده‌های بالا مانع ادعای تکمیل نهایی هستند.

## Static review and graph refresh

Latest origin/main was fetched again before committing; the base SHA above is unchanged. `git diff --check` reported no whitespace errors after corrections. No runtime verification was performed.

`graphify update .` exited 0: 12,885 nodes, 39,170 edges, 604 communities. It reported changed community labels and unsupported non-code files; semantic documentation labels were not regenerated.

## Changed files

- `CHANGELOG.md`
- `asoud_erp/api/v1/directives.py`
- `asoud_erp/api/v1/forms.py`
- `asoud_erp/api/v1/workflow_request.py`
- `asoud_erp/api/v1/workflow_runtime.py`
- `asoud_erp/asoud_erp/doctype/asoud_workflow_request/asoud_workflow_request.py`
- `asoud_erp/install.py`
- `asoud_erp/integration_tests/request_helpers.py`
- `asoud_erp/integration_tests/test_request_attachments.py`
- `asoud_erp/patches.txt`
- `asoud_erp/patches/v0_22/attachment_retention.py`
- `asoud_erp/services/attachment_retention.py`
- `asoud_erp/services/form_schema.py`
- `asoud_erp/services/private_file.py`
- `asoud_erp/services/request_access.py`
- `asoud_erp/services/request_attachments.py`
- `asoud_erp/services/secretariat_letter_files.py`
- `asoud_erp/services/security_audit.py`
- `asoud_erp/services/workflow_attachment_content.py`
- `asoud_erp/tests/test_private_file_download.py`
- `asoud_erp/tests/test_request_attachments_pure.py`
- `asoud_erp/tests/test_workflow_attachment_content.py`
- `docs/api/forms.md`
- `docs/api/manifest.json`
- `docs/api/request_templates.md`
- `docs/attachments-review-20261229.md`
- `e2e/tests/requests.spec.ts`
- `graphify-out/GRAPH_REPORT.md`
- `graphify-out/graph.html`
- `graphify-out/graph.json`
- `graphify-out/manifest.json`
- `pyproject.toml`
- `uv.lock`
