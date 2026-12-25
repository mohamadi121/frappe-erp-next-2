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

سیاست شخص در تنظیمات پایه خواندنی است. پیشوند و پسوند خالی‌اند. انتخاب دستی کد جامع، تغییر دامنهٔ یکتایی و بازنویسی کد موجود فعال نیستند. کلید قبلی تولید خودکار تفصیلی عمومی مستقل است. شمارهٔ اختصاصی از فرم استاندارد Employee با مجوزهای همان سند قابل تعریف است. اولویت شمارهٔ اختصاصی به نمایش سازمانی پرونده محدود است. جست‌وجوی کد مشترک و قراردادهای قبلی مشترک باقی می‌مانند.

## شرکت و سطح دسترسی

شرکت مستقل یک Company بدون والد است. برای هلدینگ، گروه استاندارد با is_group در ERPNext تعریف و در راه‌اندازی آسود ثبت می‌شود. شرکت جدید با parent_company مجاز زیر آن قرار می‌گیرد. شعبه در جزئیات شرکت ثبت می‌شود. نام شعبه طبق نام‌گذاری استاندارد در سطح سایت یکتا است. شعبه محیط کاری یا کارفرمای مستقل ایجاد نمی‌کند. فرم دفتر موجود برای تغییر والد سازمانی استفاده نمی‌شود.

مجوز ثبت شعبه به مدیر سیستم دارای دسترسی همان شرکت و حق ایجاد استاندارد Branch محدود است. مدیر سیستم به تنهایی لزوماً مجوز استاندارد شعبه ندارد. نمایش شعبه تابع مجوز خواندن Frappe است. عضویت شعبه یا دانستن کد، مجوز شرکت دیگری ایجاد نمی‌کند. مالکیت، User Permission، انتساب نقش دفتری و اشتغال فعال همچنان ورودی‌های جداگانهٔ company_access هستند. قواعد موجود دربارهٔ اشتغال فعال تغییر نکرده‌اند. انتخاب محیط در session.select_office دوباره فهرست مجاز را می‌سنجد. session_scope برای بازگرداندن نشست در اجرای موقت مدیریتی است.

کنترل‌های اختصاصی Branch و Employee به همان دو سند محدودند. فیلتر عمومی جدید و مسیر دور زدن مجوز اضافه نشده است. رکورد قدیمی شعبه بدون شرکت خودکار منتسب نمی‌شود. فرم‌ساز و گردش کار فقط بررسی شدند. هسته، حسابداری، خرید، فروش و محاسبات حقوق تغییر نکردند.

## برنامهٔ مهاجرت پیشنهادی

۱. از پایگاه و فایل‌ها نسخهٔ بازیابی تهیه و بازیابی را در محیط جدا آزمایش کنید. روی کپی مجاز با allow_tests و Administrator خروجی person_identity_audit.mapping_report را بگیرید. ردیف‌های فاقد تفصیلی، چندتفصیلی، والد مبهم، شعب بی‌شرکت و کارکنان ناسازگار را جدا ثبت کنید.

۲. پیش از استقرار نوع فیلد موجود Branch.company را بررسی کنید. اگر Link به Company نیست، عملیات را متوقف و تعارض را برای تصمیم مدیر ثبت کنید. پس از تأیید، ابتدا افزونه و bench migrate و سپس Flutter مستقر شوند. پچ در نبود فیلد تنها ستون اختیاری را می‌افزاید. اجرای مجدد آن فیلد موجود را بازنویسی نمی‌کند.

۳. نگاشت شعب قدیمی، تغییر شرکت به شعبه، تغییر مالک کد یا ادغام پرونده به پروندهٔ تغییر جداگانه با تأیید مدیر نیاز دارد. نگاشت باید شامل کلید مبدأ، مقصد، مقدار قبلی و نتیجه باشد. در اجرای مجدد ردیف منطبق رد شود و ردیف تغییرکرده برای بررسی بماند.

۴. تعداد و مقادیر کدها، اسناد و پیوندهای مالی قبل و بعد تطبیق داده شوند. دسترسی مستقیم، فهرست، انتقال شعب و تخصیص هم‌زمان مجدداً آزموده شوند. در صورت مغایرت نوشتن متوقف شود و نسخهٔ قبلی برنامه بازگردد. ستون جدید حاوی داده حذف نشود. بازیابی پایگاه فقط از نسخهٔ تأییدشده و پس از بررسی تغییرات بعدی انجام شود.

هیچ مهاجرتی روی سایت موجود انجام نشد. آزمون واقعی روی سایت موقت با دادهٔ آزمایشی جدا اجرا شد.

## شواهد اجرا

مبنای Backend برابر 25e5ae1 و مبنای Flutter برابر d8774b6 است. شاخهٔ هر دو feat/asoud-arch-01 است.

| بررسی | نتیجه |
| --- | --- |
| python -X utf8 -m pytest -q | 2149 passed, 1 skipped in 12.37s |
| ruff check . | All checks passed! |
| Frappe test_runner، ماژول test_arch01 | Ran 3 tests in 9.132s، OK |
| Frappe test_runner، ماژول test_person_identity | Ran 20 tests in 23.154s، OK |
| flutter analyze --no-pub | No issues found! (ran in 42.4s) |
| flutter test --no-pub -r expanded test/features/office_setup test/features/parties test/features/base_setup test/core/offline/offline_session_switch_test.dart | 01:05 +142: All tests passed! |

پیش از اصلاح، تست Backend با ImportError برای personnel_number و Flutter با نبود parentCompany شکست خورد. تست ابطال کش به‌جای یک رکورد دو رکورد برگرداند. در اجرای نهایی این موارد گذشتند. دو اتصال مستقل MariaDB دو کد متوالی دارای صفر ابتدایی گرفتند. آزمون کاربر دارای مجوز، شعبهٔ خود را دید و به شعبهٔ شرکت دیگر دسترسی نداشت. تست‌های رابط در عرض ۳۲۰، ۳۹۰ و ۴۳۰ اجرا شدند.

محدودیت ارزیابی شامل اجرا نشدن Playwright، شبیه‌ساز موبایل، مجموعهٔ کامل Flutter و ارتقای سایت دارای دادهٔ تاریخی است. ابزار graphify در مسیر اجرایی موجود نبود و نقشهٔ تولیدی بازسازی نشد. بررسی حقوقی در حد تحلیل مدل است. تأیید مدیر و استقرار انجام نشده‌اند.

## فایل‌های تغییرکرده

### Backend
```text
.github/integration-modules.txt
CHANGELOG.md
asoud_erp/api/v1/party.py
asoud_erp/api/v1/personnel_file.py
asoud_erp/api/v1/setup.py
asoud_erp/hooks.py
asoud_erp/install.py
asoud_erp/integration_tests/test_arch01.py
asoud_erp/integration_tests/test_person_identity.py
asoud_erp/patches.txt
asoud_erp/patches/v0_22/__init__.py
asoud_erp/patches/v0_22/branch_company.py
asoud_erp/services/office_structure.py
asoud_erp/services/person_identity.py
asoud_erp/tests/test_arch01.py
docs/api/README.md
docs/api/arch01.md
docs/api/manifest.json
e2e/tests/person-identity.spec.ts
docs/arch01-fa.md
```

### Flutter
```text
CHANGELOG.md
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
lib/features/parties/data/repositories/frappe_party_repository.dart
lib/features/parties/data/repositories/server_first_party_repository.dart
lib/features/parties/domain/entities/party_profile.dart
lib/features/parties/presentation/pages/party_details_page.dart
lib/features/parties/presentation/pages/party_form_page.dart
lib/features/parties/presentation/pages/party_management_page.dart
test/features/office_setup/arch01_test.dart
test/features/office_setup/server_first_office_repository_test.dart
```
