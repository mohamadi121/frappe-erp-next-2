# ممیزی و تغییر محدود فرم‌ساز سند و درخواست

مبنای بررسی، دو سورس محلی Flutter و Backend و گزارش پیشین
`docs/audits/phase-a-2026-11-14/41-form-builder.md` در Flutter است. این گزارش موجودی داده‌های عملیاتی را اثبات نمی‌کند.

## قبل از اصلاح

| مسیر | ابزار و منبع واقعی |
|---|---|
| درخواست نسخه‌دار | `FormsPage.action`، ویرایشگر عمومی و `form_schema.validate_schema`؛ خلاصه بازبینی در `RequestReviewEditor` و `review_text`، نه در کتابخانهٔ فیلدها |
| سند عمومی | همان ویرایشگر و اسکیمای عمومی؛ عملیات بومی جدا در `forms.native_mapping` و `_submit_form` برای Journal Entry و Material Request |
| فرم مرحله | همان قرارداد ساختار با `kind=Stage`؛ کاربرد و نگاشت در سطح مرحله جداست و تغییری نکرد |
| قرارداد کار | `HrContractBuilderPage` و `ArticleCard`، انتخابگر `InsertFieldDrawer`، کنترلر `TemplateTextController`؛ ذخیره/انتشار `save_contract_template` و `publish_contract_template`؛ تکمیل/صدور `prepare_contract`، `save_contract_draft`، `finalize_contract` و چاپ تخصصی قرارداد |
| گواهی اشتغال | `EmploymentCertificateTemplateBuilderPage` و API تخصصی `employment_certificates` برای ذخیره، انتشار، پیش‌نویس و نهایی‌سازی؛ قواعد و خروجی تخصصی |
| معرفی‌نامه | `PersonnelIntroductionLetterTemplateBuilderPage` و `personnel_introduction_letters.save_template_draft / publish_template / save_draft / finalize_letter / print_letter` |
| حکم استخدام | `hiring_orders_page.dart`، `get_hiring_order_template / save_hiring_order_template / publish_hiring_order_template / save_hiring_order / print_hiring_order`؛ از کنترلر توکن استفاده می‌کند ولی فرم طراحی اختصاصی است |
| حکم تغییر حقوق | `salary_change_orders_page.dart` و API `salary_change_orders` برای طراحی، انتشار، ثبت و چاپ؛ ورود مستقیم به سازندهٔ عمومی اثبات نشد |
| تمدید و الحاقیه | عملیات قرارداد در `employment_contracts.save_contract_draft` و `FormsPage.action`، نه قالب مستقل عمومی |

`forms._special_documents` مسیرهای واقعی پنج صادرکنندهٔ منابع انسانی را معرفی می‌کند.
اشتراک `ASOUD Form / Form Revision / Form Entry` به معنی طراحی با رابط عمومی نیست.
`ASOUD Document Template` برای عملیات خودکار گردش‌کار است و جایگزین قالب تخصصی نیست.
`hr_form_catalog.catalog` و `hr_form_presets.json` ده درخواست موجود را معرفی می‌کنند:
مرخصی، مأموریت، اضافه‌کاری، اصلاح تردد، مساعده، گواهی اشتغال، تغییر شیفت،
تسویه‌حساب، آموزش و تجهیزات. این فهرست به معنی اجرای زندهٔ همهٔ آن‌ها نیست.

انواع اعتبارسنجی عمومی سرور در `form_schema.TYPES`:
Text, LongText, Integer, Decimal, Money, Date, Time, DateTime, Select, MultiSelect,
Boolean, Checkbox, Link, Table, Formula, Display, Rating, File, Image, Signature,
Barcode, Schedule. وجود نوع در سرور به معنی دسترسی از کتابخانه نیست:
`basicFieldCards` دوازده کارت اصلی دارد؛ پیوندهای سیستمی و تنظیمات پیشرفته
از مسیرهای خود می‌آیند؛ `ColumnTypeCards` و قیدهای `validate_schema` محدودیت
ستون و نوع فرم را اعمال می‌کنند. این تغییر تمام انواع پذیرفته‌شدهٔ سرور را به کتابخانه اضافه نمی‌کند.

تصویر دوم احتمال جابه‌جایی توکن‌ها را نشان می‌دهد، اما ترتیب
`DEFAULT_CLAUSES` و مراجع `personnel.department` و `contract.work_location`
در سورس درست هستند. محتوای نسخهٔ منتشرشدهٔ تصویر در اختیار نبود؛ هیچ
جایگزینی خودکار برای قالب قرارداد انجام نشد.

## بعد از اصلاح

- **REUSE:** کنترلر و برچسب آبی، انتخابگر قرارداد، گروه‌بندی و الگوی ذخیره/انصراف موجود.
- **EXPOSE / EXTEND:** طراحی فرم ← افزودن فیلد ← «متن قالبی» برای سند عمومی
  و درخواست نسخه‌دار. این حالت همان `Display` با `template_body` است.
  رندر فرم و پیش‌نمایش چاپ عمومی از مقادیر موجود همان فرم استفاده می‌کند.
- توکن‌های ثابت `{{form.key}}` فقط به ورودی‌های ساده و مجاز همان نسخه متصل
  می‌شوند. فیلدهای حساس، پنهان، فایل، جدول، پیوند رکورد، واکشی‌شده و
  محاسباتی در این مرحله منبع درج نیستند. رندر نیز رؤیت طبق قواعد را بررسی می‌کند.
  متن نمایشی در نگاشت سند بومی یا مقادیر ارسالی ثبت نمی‌شود؛ خروجی عمومی با
  متن نسخه و ورودی‌های ثبت‌شده قابل بازسازی است. متن نهاییِ مستقل ثبت نمی‌شود.
- ویرایشگر مواد قرارداد و همهٔ صادرکننده‌ها، گردش‌کارها، نسخه‌های فعال و
  قالب‌های قدیمی بدون تبدیل خودکار می‌مانند. هیچ DocType یا Migration جدیدی لازم نیست.
- بازگشت بدون دادهٔ منتشرشده: فقط تغییرات همین مرحلهٔ دو سورس برگردند.
  پس از انتشار قالب‌های جدید، ابتدا نمایشگری نگه دارید که `template_body` را
  می‌شناسد؛ نسخه یا رکورد تاریخی را حذف یا بازنویسی نکنید.

اتصال ابزار کامل طراحی به قالب‌های تخصصی و اثر آن بر سند نهایی،
منابع اختصاصی دارای مجوز، خروجی PDF نهایی و پذیرش واقعی تمام عملیات،
محدودهٔ باز این مرحله هستند.
