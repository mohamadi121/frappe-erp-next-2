# معماری اطلاعات پرسنلی | ASOUD-ARCH-02

## مرجع داده‌ها و فرادادهٔ نصب‌شده

فراداده با `frappe.get_meta("Employee", cached=False)` روی Site آزمایشی مستقل
بستهٔ اول خوانده شد. نسخه‌ها Frappe **15.116.1**، ERPNext **15.118.3** و HRMS
**15.64.8** بودند. «الزامی» در جدول از `reqd` فراداده می‌آید. اعتبارسنجی
اجرایی ERPNext، از جمله قواعد تاریخ‌ها و وضعیت، علاوه بر این جدول اعمال
می‌شود. فهرست کامل فیلدهای فرم و API در `docs/arch02-dictionary.md` در
مخزن Flutter آمده است.

| فیلد در Employee | نوع و مقصد Link | الزامی | مرجع مقدار |
| --- | --- | --- | --- |
| `first_name` | Data | بله | Employee |
| `middle_name` | Data | خیر | Employee |
| `last_name` | Data | خیر | Employee |
| `employee_name` | Data، فقط خواندنی | خیر | مقدار محاسبه‌شدهٔ ERPNext از نام‌ها |
| `gender` | Link → Gender | بله | Employee و واژه‌نامهٔ Gender |
| `date_of_birth` | Date | بله | Employee |
| `marital_status` | Select | خیر | Employee |
| `blood_group` | Select | خیر | Employee |
| `cell_number` | Data (Phone) | خیر | تماس پرسنلی در Employee |
| `personal_email` | Data (Email) | خیر | تماس پرسنلی در Employee |
| `company_email` | Data (Email) | خیر | تماس کاری در Employee |
| `current_address` | Small Text | خیر | Employee |
| `permanent_address` | Small Text | خیر | Employee |
| `person_to_be_contacted` | Data | خیر | Employee |
| `emergency_phone_number` | Data (Phone) | خیر | Employee |
| `relation` | Data | خیر | Employee |
| `company` | Link → Company | بله | رابطهٔ استخدامی در Employee؛ اطلاعات شرکت در Company |
| `branch` | Link → Branch | خیر | رابطهٔ استخدامی در Employee؛ اطلاعات شعبه در Branch |
| `department` | Link → Department | خیر | رابطهٔ استخدامی در Employee؛ تعریف واحد در Department |
| `designation` | Link → Designation | خیر | رابطهٔ استخدامی در Employee؛ تعریف عنوان در Designation |
| `reports_to` | Link → Employee | خیر | Employee |
| `employment_type` | Link → Employment Type | خیر | Employee |
| `date_of_joining` | Date | بله | Employee |
| `final_confirmation_date` | Date | خیر | Employee |
| `contract_end_date` | Date | خیر | Employee |
| `notice_number_of_days` | Int | خیر | Employee |
| `relieving_date` | Date | خیر | Employee |
| `status` | Select | بله | Employee؛ Active، Inactive، Suspended، Left |
| `employee_number` | Data | خیر | شمارهٔ اختصاصی Employee |
| `user_id` | Link → User | خیر | پیوند اختیاری Employee؛ اطلاعات ورود در User |

`ASOUD Person Identity` مرجع شناسه و وضعیت تأیید هویت مشترک مؤسسه است.
فیلدهای مکمل ایران در `ASOUD Party Profile` موجودند و مرجع خود را حفظ
می‌کنند. کد ملی `national_id`، نام پدر `father_name`، شمارهٔ شناسنامه
`birth_certificate_number` و محل صدور `birth_certificate_issue_place`
هستند. نام و تاریخ تولد استاندارد پس از ثبت Employee از خود Employee
خوانده می‌شوند. مقادیر تأیید هویت مکمل و اطلاعات ورود از مسیرهای مجاز
خودشان تغییر می‌کنند.

## روابط

```mermaid
erDiagram
    Company ||--o{ Employee : employer
    Company o|--o{ Branch : company
    Company ||--o{ Department : company
    Company o|--o{ PartyProfile : scope
    Branch o|--o{ Employee : location
    Department o|--o{ Employee : unit
    Designation o|--o{ Employee : title
    Employee o|--o{ Employee : manager
    PersonIdentity o|--o{ PartyProfile : verified_link
    PartyProfile o|--o{ Employee : personnel_profile
    PartyProfile o|--o| Employee : legacy_primary
    User o|--o{ Employee : login
    PartyProfile ||--o{ FloatingDetail : shared_code_source
    PartyProfile ||--o{ PersonnelRecord : legacy_dossier
    Employee ||--o{ Contract : employment
    PersonnelRecord ||--o{ File : private_attachment
```

آسود برای هر ترکیب شرکت و هویت مشترک حداکثر یک Party Profile نگه می‌دارد.
`Employee.custom_asoud_party_profile` پیوند اختیاری دوره‌های رابطهٔ استخدامی
با همان پرونده است. اشاره‌گر `ASOUD Party Profile.employee` به دورهٔ اصلی
برای سازگاری با پرونده‌های قدیمی حفظ می‌شود. حساب هر دوره از
`Employee.user_id` خوانده می‌شود و هر User حداکثر به یک Employee فعال متصل
می‌شود. اطلاعات قرارداد، سند و پیوست با شناسهٔ اصلی رکورد خودشان حفظ
می‌شوند. کد جامع همچنان از تفصیلی واجد شرایط می‌آید.

## برنامهٔ مهاجرت فاز پنجم

1. پیش از اجرا از پایگاه داده و فایل‌های خصوصی نسخهٔ پشتیبان تهیه کنید.
   snapshot فقط خواندنی از شناسه‌، شرکت، revision، پیوندها، کدها، شمار
   قراردادها و پیوست‌ها بگیرید. گزارش را با شناسه‌های فنی تهیه کنید و
   داده‌های حساس را در خروجی عمومی قرار ندهید.
2. ابتدا dry run اجرا کنید. رکوردها را به روابط هم‌دفتر معتبر، Employee
   بدون پرونده، پروندهٔ بدون Employee، پیوند متعارض/مفقود، و تضاد هویت یا
   حساب تقسیم کنید. Employee بدون پرونده در فهرست باقی می‌ماند. برای
   پروندهٔ ناقص یا چند نامزد، بررسی دستی مستند لازم است. نام و موبایل
   معیار ادغام نیستند.
3. فقط برای روابط قطعی هم‌دفتر، در صورت خالی بودن پیوند بومی مقدار را از
   `ASOUD Party Profile.employee` به `Employee.custom_asoud_party_profile`
   منتقل کنید. اگر مقصد مقدار دیگری دارد، مورد را ثبت و رد کنید. هویت و
   حساب را با کنترل دامنه و اعتبارسنجی استاندارد بررسی کنید. حساب دوم،
   کد جامع تازه و شمارهٔ پرسنلی تازه ایجاد نکنید.
4. برای هر فیلد از فرهنگ دادهٔ مصوب استفاده کنید. مقدار Employee پس از
   ثبت تعیین‌کننده است. اختلاف را به گزارش بررسی بفرستید. مقدار خالی
   Employee را خودکار از آینهٔ قدیمی پر نکنید، زیرا می‌تواند حاصلِ پاک
   کردن عمدی باشد. دادهٔ افزونهٔ ایران در مرجع فعلی بماند.
5. عملیات دسته‌ای در واحدهای کوچک و قابل اجرای مجدد انجام شود. پیش از
   نوشتن، revision و پیوند را دوباره بررسی کنید و برای هر دسته savepoint
   و گزارش نتیجه داشته باشید. بازگردانی فقط از روی نسخهٔ پشتیبان و دفتر
   ثبت تغییرات همان اجرا انجام شود.
6. پس از اجرای محدود، نمونه‌های دارای دسترسی‌های مختلف را بررسی کنید.
   شمار و پیوند اسناد خصوصی، قراردادها و Fileها، رشتهٔ شمارهٔ پرسنلی
   (شامل صفر ابتدایی)، وضعیت revision و نتایج جست‌وجو قبل و بعد مقایسه
   شوند. در صورت تغییر ناخواسته یا مغایرت شمار، اجرای بعدی متوقف شود.

بستهٔ دوم فقط تعریف پیوند اختیاری افزونه را برای استقرار آینده اضافه
می‌کند. روی داده‌های واقعی هیچ مهاجرتی در این بسته اجرا نشده است.

## اعتبارسنجی بک‌اند

| بررسی | نتیجه |
| --- | --- |
| `ruff check .` | عبور |
| `python -X utf8 -m pytest -q` | ۲۱۵۱ موفق، ۱ مورد اجرا نشد (skip) |
| `test_personnel.py`، `test_personnel_file.py` و `test_hr_malformed_inputs.py` | ۸۷ موفق |
| فرادادهٔ Employee روی Site ایزوله | تمام ۲۸ فیلد درخواستی و فیلدهای اختیاری `employee_number` و `user_id` یافت شدند |
| `TestASOUDPersonnelNative` روی Site ایزوله | ۱۴ موفق، از جمله نمایش Employee بدون پروفایل، تعارض revision، پاک کردن عمدی، و دسترسی مستقل دوره‌های استخدام |
| `TestHrOnboarding` روی Site ایزوله | ۱۴ سناریوی موفق در دو اجرا، از جمله ثبت بدون User، پیوند حساب موجود، دورهٔ دوم و ایجاد حساب همراه با تکرار امن درخواست |
| `TestHRSelfService` روی Site ایزوله | ۷ موفق، از جمله رد عملیات در دفتر انتخاب‌شدهٔ دیگر |
| `TestAccountOps` روی Site ایزوله | ۱۲ موفق، شامل سازگاری دسترسی قبلی، دعوت و تکرار درخواست |
| Playwright HTTP با نشست واقعی و CSRF | پیوند حساب توسط مدیر منابع انسانی بدون Employee موفق بود (`200`)؛ کاربر فاقد نقش و دفتر دیگر رد شدند (`403`) |

آزمون ثبت بدون User روی نسخهٔ اولیه به دلیل اجباری بودن موبایل شکست
خورد و پس از تغییر عبور کرد. روی Site آزمایشی فقط ساختار فیلدهای مورد
نیاز آزمون نصب شد. ارسال ایمیل واقعی به مقصد خارجی در این Site غیرفعال بود.

[قرارداد ثبت پرسنل و حساب کاربری](api/login-onboarding.md)
