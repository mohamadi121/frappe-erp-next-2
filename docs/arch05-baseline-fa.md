# نسخه‌های پایه و منشأ سورس | QA-501

## نسخهٔ مخازن و کد هسته

| سورس | نسخه یا شاخه | Commit کامل در شروع بستهٔ پنجم |
| --- | --- | --- |
| `mohamadi121/frappe-erp-next-1` | شاخهٔ `version-15` | `fb2a4e5f98c8e900648dd4d55de8b91b41a0dab3` |
| `mohamadi121/frappe-erp-next-2` | ASOUD ERP `0.17.0`، پایهٔ محلی `feat/asoud-arch-04` | `0923e9fa1f74c454c8b98aa17a80e0b8200a7bad` |
| `mohamadi121/flutter-asoud-erp` | نسخهٔ اپ `0.34.1+58`، پایهٔ محلی `feat/asoud-arch-04` | `64b896550972c033c88cc42b5049b78a998f87a8` |

مرجع `version-15` در مخزن اول و برچسب رسمی و متناظر `v15.117.0` در GitHub به همان Commit کامل اشاره می‌کنند. پوشهٔ ZIP اولیه در فضای کاری نسخهٔ `15.117.0` را اعلام می‌کند. تطبیق Commit از GitHub است، زیرا ZIP محلی فراداده Git ندارد. نسخهٔ هسته‌ای که آزمون‌های Bench را اجرا می‌کند `15.118.3` است و با برچسب رسمی همان نسخه تطبیق داده شد. [شاخهٔ مخزن اول](https://github.com/mohamadi121/frappe-erp-next-1/commit/fb2a4e5f98c8e900648dd4d55de8b91b41a0dab3) · [برچسب رسمی v15.117.0](https://github.com/frappe/erpnext/releases/tag/v15.117.0) · [برچسب رسمی v15.118.3](https://github.com/frappe/erpnext/releases/tag/v15.118.3)

| جزء نصب‌شده آزمایشگاه | نسخه | Commit نصب‌شده و برچسب رسمی |
| --- | --- | --- |
| Frappe | `15.116.1` | [`95444a13d13bfaefda943a8597e1de3cf1f2b218`](https://github.com/frappe/frappe/commit/95444a13d13bfaefda943a8597e1de3cf1f2b218) |
| ERPNext | `15.118.3` | [`7098602dccf012a88683da862828899e245e5525`](https://github.com/frappe/erpnext/commit/7098602dccf012a88683da862828899e245e5525) |
| HRMS | `15.64.8` | [`186900a6e3db4e6f927f1ee20df745bbb082638a`](https://github.com/frappe/hrms/commit/186900a6e3db4e6f927f1ee20df745bbb082638a) |

پوشهٔ Git هر سه برنامهٔ هسته در WSL پاک بود. مقایسهٔ Commitهای محلی با برچسب‌ها انجام شد. کد مرحلهٔ پنجم در افزونه و کلاینت قرار دارد.

## ابزار و وابستگی‌ها

| جزء | نسخه یا مرجع قفل |
| --- | --- |
| Flutter | `3.47.1` stable، Framework `6655482ec06e547f90abf8ae7590466f4415978d`، Engine `5d531788691ec3404cac0cee66ead4007b177363` |
| Dart و DevTools | Dart `3.13.1`، DevTools `2.60.0`، محدودهٔ SDK اپ `>=3.4.0 <4.0.0` |
| وابستگی‌های Flutter | `pubspec.lock` در ریشهٔ مخزن Flutter، SHA-256 `da441d6cd9cd6d79eca82530d07a94cf383814c52a0da3ac2262e91bf7a3e939` |
| Python آزمایشگاه | `3.10.12` |
| MariaDB آزمایشگاه | فایل اجرایی `10.6.23-MariaDB-0ubuntu0.22.04.1` روی Ubuntu `22.04` |
| وابستگی‌های نصب‌شده آزمایشگاه | [فهرست نسخه‌های ۱۶۶ بستهٔ Python](arch05-wsl-runtime-inventory.json)، فقط نام و نسخه |
| وابستگی مستقیم افزونه | `openpyxl>=3.1,<4` در [`pyproject.toml`](../pyproject.toml) |
| وابستگی‌های آزمون HTTP | [`e2e/package-lock.json`](../e2e/package-lock.json)، شامل Playwright `1.56.1` |

نسخه‌های بالا محدودهٔ اجرای آزمایشی‌اند. مسیر Bench واقعی عملیاتی و نسخه‌های نصب آن برای این ممیزی استفاده نشده‌اند.
