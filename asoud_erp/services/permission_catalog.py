"""The permission matrix catalogue behind «دسترسی‌ها» with simple / medium / advanced levels (pure).

* simple   - one module-level switch: view the data of the module (``read`` only);
* medium   - per document type: view, create, edit, delete;
* advanced - medium plus the controlled operations: submit, cancel, amend (only for
  submittable document types), print, email, export, report, share, import.

Before this module the server returned the four medium actions only, so the app showed
the same list for «متوسط» and «پیشرفته». The server now states, per row, exactly which
actions each level contains (``levels``), and ``apply`` validates against that list.
"""

MEDIUM_ACTIONS = ("read", "create", "write", "delete")
SUBMIT_ACTIONS = ("submit", "cancel", "amend")
EXTRA_ACTIONS = ("print", "email", "export", "report", "share", "import")
ADVANCED_ONLY = SUBMIT_ACTIONS + EXTRA_ACTIONS
ALL_ACTIONS = MEDIUM_ACTIONS + ADVANCED_ONLY

ACTION_TITLES = {
    "read": "مشاهده", "create": "ایجاد", "write": "ویرایش", "delete": "حذف",
    "submit": "ثبت قطعی", "cancel": "لغو سند", "amend": "اصلاح سند", "print": "چاپ",
    "email": "ارسال ایمیل", "export": "خروجی", "report": "گزارش", "share": "اشتراک‌گذاری",
    "import": "ورود اطلاعات",
}

#: Read-only configuration screens expose just «read» in every level.
READ_ONLY_DOCTYPES = frozenset({"User", "System Settings", "Salary Component"})

# Office templates cannot grant deletion of official HR records. Native
# workflows keep their existing cancellation and amendment authorities.
PROTECTED_HR_DOCTYPES = frozenset({
    'Employee', 'ASOUD Personnel Record', 'Contract', 'Employee Checkin', 'Attendance',
    'Salary Slip', 'Payroll Entry', 'Additional Salary', 'Employee Promotion',
    'Employee Transfer', 'Exit Interview', 'Full and Final Statement',
    'Salary Structure Assignment', 'Salary Structure',
})

MODULES: dict[str, tuple[tuple[str, str], ...]] = {
    "دبیرخانه": (("ASOUD Secretariat", "مشخصات و تنظیمات دبیرخانه"),),
    "گردش کار": (("ASOUD Workflow Definition", "تعریف گردش کار"),
                ("ASOUD Workflow Stage", "ایستگاه گردش کار"),
                ("ASOUD Workflow Transition", "مسیر بین ایستگاه‌ها"),
                ("ASOUD Document Template", "قالب سند")),
    "ساختار سازمانی": (("ASOUD Organization Chart", "چارت سازمانی"),),
    "حسابداری": (("Journal Entry", "سند حسابداری"), ("Payment Entry", "دریافت و پرداخت"), ("Account", "حساب‌ها"),
                 ("GL Entry", "دفتر کل و تراز آزمایشی")),
    "اشخاص و شرکت‌ها": (("Customer", "مشتریان"), ("Supplier", "تأمین‌کنندگان"), ("Contact", "مخاطبان"),
                         ("Address", "نشانی‌های طرف‌حساب")),
    "کالا و انبار": (("Item", "کالاها"), ("Warehouse", "انبارها"), ("Stock Entry", "ورود و خروج انبار")),
    "خرید": (("Material Request", "درخواست کالا"), ("Purchase Order", "سفارش خرید"), ("Purchase Invoice", "فاکتور خرید")),
    "فروش": (("Quotation", "پیش‌فاکتور"), ("Sales Order", "سفارش فروش"), ("Sales Invoice", "فاکتور فروش")),
    "منابع انسانی": (
        ("Employee", "پرسنل (پرونده پرسنلی)"),
        ("Contract", "قراردادهای پرسنلی"),
        ("ASOUD Party Profile", "اشخاص و پرونده‌های شخصی"),
        ("ASOUD Personnel Catalog Option", "فهرست‌های پایه پرسنلی"),
        ("ASOUD Office Insurance Provider", "مراکز بیمه دفتر"),
        ("ASOUD Personnel Record", "مدارک و سوابق پرسنلی"),
        ("Department", "واحدهای سازمانی"),
        ("Designation", "سمت‌ها"),
        ("Branch", "شعبه‌ها"),
        ("Employment Type", "انواع استخدام"),
        ("Holiday List", "تقویم تعطیلات"),
        ("Shift Type", "انواع شیفت"),
        ("Shift Assignment", "تخصیص شیفت"),
        ("Shift Request", "درخواست تغییر شیفت"),
        ("Employee Checkin", "تردد"),
        ("Attendance", "حضور و غیاب"),
        ("Attendance Request", "درخواست حضور"),
        ("Leave Type", "انواع مرخصی"),
        ("Leave Allocation", "تخصیص مرخصی"),
        ("Leave Application", "درخواست مرخصی"),
        ("Travel Request", "مأموریت"),
        ("Employee Advance", "مساعده"),
        ("Expense Claim", "هزینه‌های پرسنلی"),
        ("Salary Structure", "ساختار حقوق"),
        ("Salary Component", "اقلام مشترک حقوق (مشاهده)"),
        ("Salary Structure Assignment", "تخصیص مؤثر ساختار حقوق"),
        ("Salary Slip", "فیش حقوقی"),
        ("Payroll Entry", "محاسبه حقوق"),
        ("Additional Salary", "حقوق و کسورات اضافی"),
        ("Appraisal Cycle", "دوره ارزیابی"),
        ("Appraisal", "ارزیابی عملکرد"),
        ("Employee Promotion", "ارتقا"),
        ("Employee Transfer", "انتقال پرسنل"),
        ("Training Event", "رویداد آموزشی"),
        ("Exit Interview", "مصاحبه خروج"),
        ("Full and Final Statement", "تسویه حساب"),
        ("ASOUD Work Report", "گزارش کار"),
        ("ASOUD Internal Communication", "نامه‌ها و دستورات"),
        ("Note", "اطلاعیه‌های سازمانی"),
        ("ASOUD Employee Invitation", "دعوت‌نامه حساب پرسنل"),
    ),
    "تنظیمات": (("System Settings", "تنظیمات سامانه"),),
    "مدیریت کاربران": (("User", "کاربران"),),
}


# Additional records already used by the public product services. These are
# site-manager native rights, not safe office-template grants for shared data.
SITE_MODULES = {
    'دفاتر و تنظیمات پایه': (('Company', 'دفاتر و شرکت‌ها'), ('Fiscal Year', 'سال مالی'),
        ('Cost Center', 'مراکز هزینه'), ('Currency', 'ارزها')),
    'خزانه‌داری و بانک': (('Bank', 'بانک‌ها'), ('Bank Account', 'حساب‌های بانکی'),
        ('Bank Transaction', 'تراکنش بانکی'), ('Mode of Payment', 'روش‌های دریافت و پرداخت')),
    'اشخاص و شرکت‌ها': (('Customer Group', 'گروه مشتریان'), ('Supplier Group', 'گروه تأمین‌کنندگان'),
        ('Territory', 'مناطق طرف‌حساب'), ('ASOUD Floating Detail', 'تفصیلی شناور'), ('ASOUD Detail Group', 'گروه تفصیلی')),
    'فرم‌ها و اسناد': (('ASOUD Form', 'فرم‌ها و قالب اسناد'), ('ASOUD Form Entry', 'فرم‌ها و اسناد ثبت‌شده')),
    'گردش کار و کارتابل': (('ASOUD Workflow Request', 'درخواست‌ها'), ('ASOUD Workflow Instance', 'گردش‌های در حال اجرا'),
        ('ASOUD Workflow Task', 'وظایف کارتابل')),
    'پروژه‌ها و وظایف': (('Project', 'پروژه‌ها'), ('Task', 'وظایف'), ('ToDo', 'ارجاع کار'), ('Timesheet', 'زمان‌کار پروژه')),
    'تقویم و فایل‌ها': (('Event', 'رویدادها و جلسات'), ('File', 'فایل‌ها و پیوست‌ها')),
    'پشتیبانی': (('Issue', 'درخواست پشتیبانی'), ('Asset', 'دارایی‌ها')),
}


def levels_for(doctype: str, is_submittable: bool = False) -> dict[str, list[str]]:
    """The actions each level offers for one document type."""
    if doctype == 'GL Entry':
        return {'simple': ['read'], 'medium': ['read'], 'advanced': ['read', 'report']}
    if doctype in READ_ONLY_DOCTYPES:
        return {"simple": ["read"], "medium": ["read"], "advanced": ["read"]}
    if doctype == 'Salary Structure Assignment':
        return {'simple': ['read'], 'medium': ['read', 'create', 'write'],
                'advanced': ['read', 'create', 'write', 'submit', 'cancel', 'report']}
    medium = [action for action in MEDIUM_ACTIONS if action != 'delete' or doctype not in PROTECTED_HR_DOCTYPES]
    advanced = list(medium)
    advanced += [a for a in SUBMIT_ACTIONS if is_submittable]
    advanced += list(EXTRA_ACTIONS)
    return {"simple": ["read"], "medium": medium, "advanced": advanced}


READLESS_ACTIONS = {'Account': frozenset({'create'}), 'ASOUD Internal Communication': frozenset({'create'})}


def validate_grant(values, allowed: set[str], *, requires_read=()) -> str | None:
    """Persian refusal for a list of actions that is not allowed, or None."""
    if not isinstance(values, list) or any(not isinstance(a, str) or a not in allowed for a in values):
        return "عملیات دسترسی مجاز نیست."
    if 'read' not in values and set(values).intersection(requires_read):
        return 'این ترکیب بدون مشاهده مسیر اجرایی امن ندارد؛ مجوز مشاهده را جداگانه انتخاب کنید یا عملیات وابسته را بردارید.'
    # Never add prerequisites or remove another selection implicitly.
    return None


def catalog_rows(exists, submittable, *, site=False) -> list[dict]:
    """Rows of the matrix; ``exists(doctype)``/``submittable(doctype)`` come from the site."""
    rows = []
    modules = {key: list(value) for key, value in MODULES.items()}
    if site:
        for module, items in SITE_MODULES.items():
            modules.setdefault(module, []).extend(items)
    for module, items in modules.items():
        for doctype, title in items:
            if not exists(doctype):
                continue
            levels = levels_for(doctype, bool(submittable(doctype)))
            rows.append({
                "module": module, "doctype": doctype, "title": title,
                # `actions` is the legacy medium list; `advanced_actions` is what only «پیشرفته» adds.
                "actions": levels["medium"],
                "advanced_actions": [a for a in levels["advanced"] if a not in levels["medium"]],
                "levels": levels,
            })
    return rows


# --- ASOUD capabilities (the «what can this role do» layer on top of DocType rights) -----------------
#
# Each capability names the real server gate that enforces it. The system administrator holds
# every capability by definition (``System Manager`` is accepted by every gate); other
# roles hold a capability only through the roles listed in ``roles``.

ASOUD_CAPABILITIES: tuple[dict, ...] = (
    {"key": "offices.create", "module": "دفترهای کار", "title": "ایجاد دفتر",
     "gate": "setup.save_office (new)", "roles": ("System Manager", "ASOUD Office Creator")},
    {"key": "offices.view", "module": "دفترهای کار", "title": "مشاهده دفتر",
     "gate": "setup.get_setup_status", "roles": ("System Manager", "Accounts Manager", "Accounts User", "HR Manager")},
    {"key": "offices.edit", "module": "دفترهای کار", "title": "ویرایش دفتر",
     "gate": "setup.save_office (existing)", "roles": ("System Manager", "Accounts Manager")},
    {"key": "offices.manage", "module": "دفترهای کار", "title": "مدیریت دفتر و تنظیمات آن",
     "gate": "setup.update_company_settings", "roles": ("System Manager", "Accounts Manager")},
    {"key": "offices.access", "module": "دفترهای کار", "title": "مدیریت دسترسی دفتر",
     "gate": "access_profiles.save_account_access", "roles": ("ASOUD Role Assigner",)},
    {"key": "roles.manage", "module": "نقش‌ها و دسترسی‌ها", "title": "تعریف و ویرایش نقش و مجوز",
     "gate": "access_profiles.save_profile", "roles": ("ASOUD Role Assigner",)},
    {"key": "roles.assign", "module": "نقش‌ها و دسترسی‌ها", "title": "اختصاص و حذف نقش کاربران",
     "gate": "access_profiles.save_account_access", "roles": ("ASOUD Role Assigner",)},
    {"key": "hr.personnel.view", "module": "منابع انسانی", "title": "مشاهده پرسنل",
     "gate": "personnel.list_personnel", "roles": ("System Manager", "HR Manager")},
    {"key": "hr.personnel.create", "module": "منابع انسانی", "title": "ایجاد پرسنل و حساب کاربری",
     "gate": "hr_onboarding.register_personnel", "roles": ("System Manager", "HR Manager")},
    {"key": "hr.personnel.edit", "module": "منابع انسانی", "title": "ویرایش پرسنل",
     "gate": "personnel.update_personnel", "roles": ("System Manager", "HR Manager")},
    {"key": "hr.reports.view", "module": "منابع انسانی", "title": "مشاهده گزارش‌های پرسنلی",
     "gate": "hr.review_report", "roles": ("System Manager", "HR Manager")},
    {"key": "hr.permissions.manage", "module": "منابع انسانی", "title": "مدیریت مجوزهای مرتبط",
     "gate": "access_profiles.save_account_access", "roles": ("ASOUD Role Assigner",)},
    {"key": "directives.issue", "module": "دستورات", "title": "صدور دستور",
     "gate": "directives.issue", "roles": ("System Manager", "Employee")},
    {"key": "directives.view", "module": "دستورات", "title": "مشاهده دستورات مجاز",
     "gate": "directives.get_directive", "roles": ("System Manager", "Employee")},
    {"key": "directives.refer", "module": "دستورات", "title": "ارجاع دستور",
     "gate": "directives.transfer", "roles": ("System Manager", "Employee")},
    {"key": "directives.reports", "module": "دستورات", "title": "مشاهده گزارش‌های دستور",
     "gate": "directives.reports", "roles": ("System Manager", "Employee")},
    {"key": "directives.read_receipt", "module": "دستورات", "title": "ثبت مشاهده دستور",
     "gate": "directives.mark_directive_read", "roles": ("System Manager", "Employee")},
    {"key": "directives.archive", "module": "دستورات", "title": "بایگانی دستور مختومه",
     "gate": "directives.archive_directive", "roles": ("System Manager", "Employee")},
    {"key": "directives.discard_draft", "module": "دستورات", "title": "کنارگذاری پیش‌نویس",
     "gate": "directives.discard_directive_draft", "roles": ("System Manager", "Employee")},
    # Names of the existing native office + record gates, not new grants.
    {"key": "directives.draft", "module": "دستورات", "title": "ایجاد و ویرایش پیش‌نویس دستور",
     "gate": "directives.save_draft", "roles": ("System Manager", "Employee")},
    {"key": "directives.start", "module": "دستورات", "title": "شروع اجرای دستور",
     "gate": "directives.start", "roles": ("System Manager", "Employee")},
    {"key": "directives.report", "module": "دستورات", "title": "ثبت گزارش اجرای دستور",
     "gate": "directives.report", "roles": ("System Manager", "Employee")},
    {"key": "directives.review", "module": "دستورات", "title": "بررسی و درخواست اصلاح گزارش",
     "gate": "directives.review", "roles": ("System Manager", "Employee")},
    {"key": "directives.close", "module": "دستورات", "title": "اختتام دستور",
     "gate": "directives.close", "roles": ("System Manager", "Employee")},
    {"key": "directives.history", "module": "دستورات", "title": "مشاهده سوابق مجاز دستور",
     "gate": "directives.history", "roles": ("System Manager", "Employee")},
    {"key": "directives.attachment_upload", "module": "دستورات", "title": "بارگذاری پیوست دستور",
     "gate": "directives.upload_attachment", "roles": ("System Manager", "Employee")},
    {"key": "directives.attachment_download", "module": "دستورات", "title": "دریافت پیوست مجاز دستور",
     "gate": "directives.download_attachment", "roles": ("System Manager", "Employee")},
    {"key": "directives.cancel", "module": "دستورات", "title": "لغو دستور باز با دلیل",
     "gate": "directives.cancel_directive", "roles": ("System Manager", "Employee")},
    {"key": "directives.extend", "module": "دستورات", "title": "تمدید مهلت دستور باز",
     "gate": "directives.extend_directive", "roles": ("System Manager", "Employee")},
    {"key": "directives.recovery", "module": "دستورات", "title": "تعیین مدیر جانشین",
     "gate": "directives.recover_directive", "roles": ("System Manager",)},
    {"key": "directives.attachment_discard", "module": "دستورات", "title": "کنارگذاری پیوست موقت شخصی",
     "gate": "directives.discard_staged_attachment", "roles": ("System Manager", "Employee")},
    {"key": "workreports.submit", "module": "گزارش کار", "title": "ارسال گزارش کار به مافوق",
     "gate": "hr.save_report", "roles": ("System Manager", "Employee")},
    {"key": "workreports.review", "module": "گزارش کار", "title": "بررسی گزارش کار",
     "gate": "hr.review_report", "roles": ("System Manager", "HR Manager")},
)


def capabilities_for(held_roles, is_admin: bool) -> list[dict]:
    held = set(held_roles or ())
    return [{"key": c["key"], "module": c["module"], "title": c["title"], "gate": c["gate"],
             "granted": bool(is_admin or held & set(c["roles"]))} for c in ASOUD_CAPABILITIES]
