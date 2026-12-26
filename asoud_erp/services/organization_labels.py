"""Known organization labels only; never translate IDs or mutate business data."""

import re

PERSIAN_TITLE = re.compile(r"[آاأإءئؤبپتثجچحخدذرزژسشصضطظعغفقکگلمنوهیيكۀة]")


def persian_designation(value):
    text = str(value or "").strip()
    return text if PERSIAN_TITLE.search(text) and not re.search(r"[a-z]", text, re.I) else ""

LABELS = {
    "all departments": "همهٔ واحدها",
    "administration": "امور اداری",
    "administrative": "امور اداری",
    "finance": "مالی",
    "finance and accounts": "مالی و حسابداری",
    "finance & accounts": "مالی و حسابداری",
    "accounts": "حسابداری",
    "accounting": "حسابداری",
    "human resources": "منابع انسانی",
    "hr": "منابع انسانی",
    "human resources and administration": "منابع انسانی و اداری",
    "human resources & administration": "منابع انسانی و اداری",
    "sales": "فروش",
    "marketing": "بازاریابی",
    "sales and marketing": "فروش و بازاریابی",
    "sales & marketing": "فروش و بازاریابی",
    "purchase": "خرید",
    "purchasing": "خرید",
    "procurement": "تدارکات",
    "purchase and procurement": "خرید و تدارکات",
    "production": "تولید",
    "manufacturing": "تولید",
    "operations": "عملیات",
    "management": "مدیریت",
    "executive": "مدیریت اجرایی",
    "legal": "حقوقی",
    "quality management": "مدیریت کیفیت",
    "quality control": "کنترل کیفیت",
    "quality assurance": "تضمین کیفیت",
    "research and development": "تحقیق و توسعه",
    "research & development": "تحقیق و توسعه",
    "information technology": "فناوری اطلاعات",
    "it": "فناوری اطلاعات",
    "customer service": "خدمات مشتریان",
    "customer support": "پشتیبانی مشتریان",
    "support": "پشتیبانی",
    "logistics": "لجستیک",
    "distribution": "توزیع",
    "warehouse": "انبار",
    "stores": "انبارها",
    "inventory": "موجودی کالا",
    "maintenance": "نگهداری و تعمیرات",
    "projects": "پروژه‌ها",
    "project management": "مدیریت پروژه",
    "engineering": "مهندسی",
    "training": "آموزش",
    "recruitment": "جذب و استخدام",
    "payroll": "حقوق و دستمزد",
    "security": "حراست",
    "ceo": "مدیرعامل",
    "chief executive officer": "مدیرعامل",
    "managing director": "مدیرعامل",
    "general manager": "مدیر کل",
    "director": "مدیر",
    "manager": "مدیر",
    "sales manager": "مدیر فروش",
    "marketing manager": "مدیر بازاریابی",
    "sales executive": "کارشناس فروش",
    "sales representative": "نمایندهٔ فروش",
    "sales officer": "کارشناس فروش",
    "salesperson": "فروشنده",
    "marketing executive": "کارشناس بازاریابی",
    "marketing specialist": "کارشناس بازاریابی",
    "accountant": "حسابدار",
    "senior accountant": "حسابدار ارشد",
    "chief accountant": "رئیس حسابداری",
    "finance manager": "مدیر مالی",
    "accounts manager": "مدیر حسابداری",
    "hr manager": "مدیر منابع انسانی",
    "human resources manager": "مدیر منابع انسانی",
    "hr officer": "کارشناس منابع انسانی",
    "hr executive": "کارشناس منابع انسانی",
    "hr specialist": "کارشناس منابع انسانی",
    "administrative officer": "کارشناس امور اداری",
    "office manager": "مدیر دفتر",
    "purchase manager": "مدیر خرید",
    "purchase officer": "کارشناس خرید",
    "procurement manager": "مدیر تدارکات",
    "warehouse manager": "مدیر انبار",
    "storekeeper": "انباردار",
    "production manager": "مدیر تولید",
    "production supervisor": "سرپرست تولید",
    "operator": "اپراتور",
    "project manager": "مدیر پروژه",
    "it manager": "مدیر فناوری اطلاعات",
    "software developer": "توسعه‌دهندهٔ نرم‌افزار",
    "software engineer": "مهندس نرم‌افزار",
    "engineer": "مهندس",
    "technician": "تکنسین",
    "receptionist": "مسئول پذیرش",
    "secretary": "منشی",
    "driver": "راننده",
}


def organization_label(value):
    text = str(value or "")
    key = re.sub(r"\s+", " ", text.strip()).casefold()
    if key == "associate":
        return "نیازمند تعیین عنوان فارسی"
    return LABELS.get(key, text)


def localize_position(row):
    return {**row, "display_title": organization_label(row.get("title")),
            "department_display_name": organization_label(row.get("department"))}
