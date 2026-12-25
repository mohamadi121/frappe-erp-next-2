# گزارش معماری آسود | ASOUD-ARCH-01

[نمودارهای رابطهٔ موجود و هدف و قرارداد API](api/arch01.md)

## هویت و کدگذاری

| مسیر | رفتار و اثر |
| --- | --- |
| organization_for | فقط دفتر ثبت‌شده و زنجیرهٔ معتبر Company پذیرفته می‌شود. چرخه، والد گم‌شده و والد غیرگروهی رد می‌شوند. متن قدیمی parent_office مرجع ارتباط نیست. |
| prepare_creation و prepare_new_profile | شناسهٔ درخواست به کاربر و محتوای ثبت مقید است. شباهت نام یا تعارض شناسه، بررسی می‌خواهد. موبایل مبنای ادغام نیست. |
| allocate و profile_identities | person_code در نام‌گذاری سند و کلید یکتا استفاده می‌شود. شناسهٔ جدید فنی است و وضعیت اولیه Pending می‌ماند. |
| profile_codes و employee_codes | تنها تفصیلی فعال با گروه معتبر پذیرفته می‌شود. کد به‌صورت رشته باقی می‌ماند. بیش از یک نگاشت پرسنلی به نتیجهٔ قطعی منجر نمی‌شود. |
| review_identity | مدیر باید مجوز هر دو پرونده و سازمان معتبر مشترک داشته باشد. پیوند به هویت تأییدشده مستلزم تطبیق کد ملی معتبر است. |
| پرونده پرسنل | شمارهٔ اختصاصی از فیلد استاندارد Employee خوانده می‌شود. در نبود آن کد جامع نمایش داده می‌شود. مقدار پیش‌فرض محاسبه می‌شود و در رکوردهای قدیمی نوشته نمی‌شود. |

هویت مرکزی فعلی برای شخص حقیقی است. اعتبارسنجی شناسهٔ حقوقی در party_validation موجود است، اما قرارداد تأیید فعلی کد ملی حقیقی می‌خواهد. گسترش به شخصیت حقوقی به تعیین نوع هویت، قاعدهٔ تطبیق شناسهٔ ملی حقوقی و تأیید مستقل نیاز دارد. تبدیل خودکار پروفایل‌های حقوقی در این بسته انجام نمی‌شود. مشتری، تأمین‌کننده، کارمند و کاربر کلیدهای مستقل خود را دارند.

## سیاست کد جامع

مرجع نهایی این بسته Floating Detail است. یکتایی روی کل سایت، نوع Data و قفل مشترک تخصیص حفظ می‌شوند. کد گروه هم نقطهٔ شروع و هم حداقل عرض است. عدد بعدی پس از بیشینهٔ گروه تعیین می‌شود و مقادیر مصرف‌شده در گروه‌های دیگر کنار گذاشته می‌شوند. پیش‌نمایش شماره را رزرو نمی‌کند. ثبت و تخصیص در تراکنش سرور انجام می‌شوند. کد عمومی کاربر با شمارهٔ فنی Employee یکی فرض نمی‌شود.

مدیر سیستم با مجوز نوشتن تنظیمات همان شرکت از «جزئیات دفتر» یا «تنظیمات پایه» سیاست را ویرایش می‌کند. سرور نسخهٔ خوانده‌شده را زیر قفل با نسخهٔ جاری مقایسه می‌کند. تغییر هم‌زمان درخواستی با نسخهٔ قدیمی را رد می‌کند. تغییر مستقیم از فرم استاندارد تنظیمات شرکت هم مجاز نیست.

| گزینه | قاعده |
| --- | --- |
| یکتایی و منبع | در کل سایت و از تفصیلی فعال یکتا. هیچ مجوزی با دانستن کد به دست نمی‌آید. |
| شروع و عرض | خالی به معنی استفاده از کد گروه است. شروع رشته‌ای از ۱ تا ۱۸ رقم و عرض حداقل ۱ تا ۱۸ رقم است. طول رشتهٔ شروع حفظ می‌شود. |
| پیشوند و پسوند | هر کدام حداکثر هشت حرف لاتین یا خط تیره. حروف بزرگ ذخیره می‌شوند. |
| روش تخصیص | ثبت عادی شخص حقیقی از طریق save_party خودکار یا دستی است. در حالت دستی مدیر سیستم و در صورت فعال بودن گزینه، مدیر حسابداری مجازند. ثبت دستی آنلاین است. |
| شمارهٔ پرسنلی | مقدار اختصاصی از Employee خوانده می‌شود و در نبود آن کد جامع مبناست. غیرفعال‌کردن امکان اختصاصی، شمارهٔ قبلی را تغییر نمی‌دهد. |
| مشتری و تأمین‌کننده | کد شخص با گروه اولیه پیوند دارد. نقش بعدی کد مستقل جدیدی نمی‌سازد. شناسه‌های سندهای تجاری مستقل‌اند. |

مثلاً با شروع ۰۰۰۰۷۱، عرض ۶، پیشوند X- و پسوند Q، دو ثبت آزمایشی به ترتیب `X-000071Q` و `X-000072Q` دریافت کردند. ثبت دستی `X-000091Q` موفق و تکرار آن رد شد. کد شخص در ویرایش عادی بازتخصیص نمی‌یابد. مسیرهای راه‌اندازی داخلی و ثبت کارمند خارج از save_party از روال قبلی خود استفاده می‌کنند. تنظیم تولید خودکار تفصیلی عمومی مستقل است.

## شرکت و سطح دسترسی

شرکت مستقل یک Company بدون والد است. برای هلدینگ، گروه استاندارد با is_group در ERPNext تعریف و در راه‌اندازی آسود ثبت می‌شود. شرکت جدید با parent_company مجاز زیر آن قرار می‌گیرد. شعبه در جزئیات شرکت ثبت می‌شود. نام شعبه طبق نام‌گذاری استاندارد در سطح سایت یکتا است. شعبه محیط کاری یا کارفرمای مستقل ایجاد نمی‌کند. فرم دفتر موجود برای تغییر والد سازمانی استفاده نمی‌شود.

مجوز ثبت شعبه به مدیر سیستم دارای دسترسی همان شرکت و حق ایجاد استاندارد Branch محدود است. مدیر سیستم به تنهایی لزوماً مجوز استاندارد شعبه ندارد. نمایش شعبه تابع مجوز خواندن Frappe است. عضویت شعبه یا دانستن کد، مجوز شرکت دیگری ایجاد نمی‌کند. مالکیت، User Permission، انتساب نقش دفتری و اشتغال فعال همچنان ورودی‌های جداگانهٔ company_access هستند. قواعد موجود دربارهٔ اشتغال فعال تغییر نکرده‌اند. انتخاب محیط در session.select_office دوباره فهرست مجاز را می‌سنجد. session_scope برای بازگرداندن نشست در اجرای موقت مدیریتی است.

فهرست و خواندن مستقیم تفصیلی مرتبط با شخص در Frappe به شرکت مالک پرونده محدود می‌شوند. آزمون مستقل نشان داد پیش از اصلاح، تفصیلی شرکت دوم در فهرست شرکت اول ظاهر می‌شد. آزمون پس از اصلاح هر دو مسیر را تأیید کرد.

کنترل‌های اختصاصی Branch و Employee به همان دو سند محدودند. فیلتر عمومی جدید و مسیر دور زدن مجوز اضافه نشده است. رکورد قدیمی شعبه بدون شرکت خودکار منتسب نمی‌شود. فرم‌ساز و گردش کار فقط بررسی شدند. هسته، حسابداری، خرید، فروش و محاسبات حقوق تغییر نکردند.

## برنامهٔ مهاجرت پیشنهادی

۱. از پایگاه و فایل‌ها نسخهٔ بازیابی تهیه و بازیابی را در محیط جدا آزمایش کنید. روی کپی مجاز با allow_tests و Administrator خروجی person_identity_audit.mapping_report را بگیرید. ردیف‌های فاقد تفصیلی، چندتفصیلی، والد مبهم، شعب بی‌شرکت و کارکنان ناسازگار را جدا ثبت کنید.

۲. پیش از استقرار نوع فیلد موجود Branch.company را بررسی کنید. اگر Link به Company نیست، عملیات را متوقف و تعارض را برای تصمیم مدیر ثبت کنید. پس از تأیید، ابتدا افزونه و bench migrate و سپس Flutter مستقر شوند. دو فیلد اختیاری Branch.company و ASOUD Company Setup.person_code_policy به مدل افزوده می‌شوند. مقدار خالی سیاست همان رفتار پیشین را حفظ می‌کند. اجرای مجدد آن فیلد موجود را بازنویسی نمی‌کند.

۳. نگاشت شعب قدیمی، تغییر شرکت به شعبه، تغییر مالک کد یا ادغام پرونده به پروندهٔ تغییر جداگانه با تأیید مدیر نیاز دارد. نگاشت باید شامل کلید مبدأ، مقصد، مقدار قبلی و نتیجه باشد. در اجرای مجدد ردیف منطبق رد شود و ردیف تغییرکرده برای بررسی بماند.

۴. تعداد و مقادیر کدها، اسناد و پیوندهای مالی قبل و بعد تطبیق داده شوند. دسترسی مستقیم، فهرست، انتقال شعب و تخصیص هم‌زمان مجدداً آزموده شوند. در صورت مغایرت نوشتن متوقف شود و نسخهٔ قبلی برنامه بازگردد. ستون جدید حاوی داده حذف نشود. بازیابی پایگاه فقط از نسخهٔ تأییدشده و پس از بررسی تغییرات بعدی انجام شود.

هیچ مهاجرتی روی سایت موجود انجام نشد. آزمون واقعی روی سایت موقت با دادهٔ آزمایشی جدا اجرا شد.

## شواهد اجرا

مبنای Backend برابر 25e5ae1 و مبنای Flutter برابر d8774b6 است. شاخهٔ هر دو feat/asoud-arch-01 است.

| بررسی | نتیجه |
| --- | --- |
| python -X utf8 -m pytest -q | 2150 passed, 1 skipped in 9.90s |
| ruff check . | All checks passed! |
| flutter test --no-pub --exclude-tags golden -r expanded | 05:55 +2964 ~1: All tests passed! |
| Frappe test_runner، ماژول test_arch01 | Ran 5 tests in 21.135s، OK |
| Frappe test_runner، ماژول test_person_identity | Ran 20 tests in 83.782s، OK |
| flutter analyze --no-pub | No issues found! (ran in 19.9s) |
| flutter test --no-pub -r expanded test/features/office_setup test/features/parties test/features/base_setup test/core/offline/offline_session_switch_test.dart | 00:39 +145: All tests passed! |

پیش از اصلاح، تست Backend با ImportError برای personnel_number و Flutter با نبود parentCompany شکست خورد. تست ابطال کش به‌جای یک رکورد دو رکورد برگرداند. در اجرای نهایی این موارد گذشتند. دو اتصال مستقل MariaDB دو کد متوالی دارای صفر ابتدایی گرفتند. آزمون کاربر دارای مجوز، شعبهٔ خود را دید و به شعبهٔ شرکت دیگر دسترسی نداشت. تست‌های رابط در عرض ۳۲۰، ۳۹۰ و ۴۳۰ اجرا شدند.

در آزمون Playwright با درخواست HTTP واقعی روی سایت موقت، سه نشست مجزا بررسی شد. مدیر مجاز سیاست را ذخیره کرد و تغییر مجدد با نسخهٔ قدیمی پاسخ ۴۱۷ گرفت. کارمند و مدیر فاقد دسترسی به شرکت مقصد برای ثبت شعبه و سیاست پاسخ ۴۰۳ گرفتند. آزمون از کلاینت درخواست Playwright استفاده کرد. مجموعهٔ کامل تست‌های مرورگر اجرا نشد.

در آزمون منفی قبل از اصلاح، فهرست استاندارد تفصیلی پروندهٔ شرکت دیگر را نشان داد. پس از اصلاح، آزمون فهرست و خواندن مستقیم گذشت. آزمون سیاست هم تغییر مستقیم سند، ثبت شمارهٔ اختصاصی در حالت ممنوع، نسخهٔ منقضی و مقدار تکراری را بررسی کرد.

شبیه‌ساز اندروید اجرا نشد. دستگاه متصل نبود و دو تلاش دریافت مستقیم تصویر رسمی پس از ۲۴۰ ثانیه قطع شد. فایل integration_test/arch01_test.dart برای آزمون با حساب مدیر و شرکت آزمایشی آماده است. اجرای آن به ASOUD_E2E_URL و ASOUD_E2E_USER و ASOUD_E2E_PASSWORD و ASOUD_E2E_COMPANY احتیاج دارد. این آزمون پیشوند را موقتاً عوض می‌کند و نسخهٔ قبلی را در پایان برمی‌گرداند. ارتقای سایت دارای دادهٔ تاریخی و استقرار عملیاتی انجام نشد. ابزار graphify در مسیر اجرایی موجود نبود و نقشهٔ تولیدی بازسازی نشد.

## فایل‌های تغییرکرده

### Backend
```text
.github/integration-modules.txt
CHANGELOG.md
asoud_erp/api/v1/floating_detail.py
asoud_erp/api/v1/party.py
asoud_erp/api/v1/personnel_file.py
asoud_erp/api/v1/setup.py
asoud_erp/asoud_erp/doctype/asoud_company_setup/asoud_company_setup.json
asoud_erp/asoud_erp/doctype/asoud_company_setup/asoud_company_setup.py
asoud_erp/hooks.py
asoud_erp/install.py
asoud_erp/integration_tests/test_arch01.py
asoud_erp/integration_tests/test_person_identity.py
asoud_erp/patches.txt
asoud_erp/patches/v0_22/__init__.py
asoud_erp/patches/v0_22/branch_company.py
asoud_erp/patches/v0_22/person_policy.py
asoud_erp/services/detail_code_service.py
asoud_erp/services/office_permission_scope.py
asoud_erp/services/office_structure.py
asoud_erp/services/person_identity.py
asoud_erp/services/person_policy.py
asoud_erp/tests/test_arch01.py
docs/api/README.md
docs/api/arch01.md
docs/api/manifest.json
docs/arch01-fa.md
e2e/tests/person-identity.spec.ts
```

### Flutter
```text
CHANGELOG.md
integration_test/arch01_test.dart
lib/features/base_setup/data/repositories/frappe_base_setup_repository.dart
lib/features/base_setup/domain/repositories/base_setup_repository.dart
lib/features/base_setup/presentation/bloc/base_setup_cubit.dart
lib/features/base_setup/presentation/bloc/base_setup_state.dart
lib/features/base_setup/presentation/pages/base_accounting_setup_page.dart
lib/features/office_setup/data/models/office_model.dart
lib/features/office_setup/data/repositories/frappe_office_repository.dart
lib/features/office_setup/data/repositories/server_first_office_repository.dart
lib/features/office_setup/domain/entities/office.dart
lib/features/office_setup/domain/repositories/office_repository.dart
lib/features/office_setup/presentation/pages/office_details_page.dart
lib/features/office_setup/presentation/pages/office_form_page.dart
lib/features/office_setup/presentation/pages/person_policy_editor.dart
lib/features/parties/data/repositories/frappe_party_repository.dart
lib/features/parties/data/repositories/server_first_party_repository.dart
lib/features/parties/domain/entities/party_profile.dart
lib/features/parties/presentation/pages/party_details_page.dart
lib/features/parties/presentation/pages/party_form_page.dart
lib/features/parties/presentation/pages/party_management_page.dart
test/features/office_setup/arch01_test.dart
test/features/office_setup/policy_test.dart
test/features/office_setup/server_first_office_repository_test.dart
```
