# فهرست تغییرات ASOUD-ARCH-05

فهرست از تاریخچهٔ محلی Git به‌دست آمده است. دو گزارش نهایی در بخش تحویل این فهرست ذکر شده‌اند.

## بک‌اند

پایه `0923e9fa1f74c454c8b98aa17a80e0b8200a7bad` و Commitهای بررسی‌شده تا `513f09f66b1621c1ad1f4e72e8a8f0b8154ef85c`.

| Commit کامل | موضوع ثبت‌شده |
| --- | --- |
| `091949dc407082ec22b67fb83911bdd48042a274` | docs: define the employee profile link rehearsal contract |
| `60c2669c94f52d671becf6794889f42d6f59f2ce` | feat(migration): rehearse verified personnel profile links on isolated sites |
| `5355816725e61538ac2b5136713e3a15056177f7` | Enforce personnel scope on native document access |
| `e14c2fa93e6b3af2c9011d47ddb2edef90115290` | Run backend quality and isolated integration coverage in CI |
| `691b15c99f58e944805d19fb6997d4b31e400583` | Document verified upstream revisions and backend QA boundaries |
| `9cea4999c784724f6388367a66d741b75659de07` | docs: document the isolated rollback and refresh the backend graph |
| `f358bb53f5d611d59d6735558f9e587c4bb9c1d4` | fix(migration): report invalid native archive links without payload details |
| `6b7104e9794fdba49fb6a1c310e5d7ab2d1c63bd` | Record Backend regression and isolated-unit evidence |
| `f6f89393f2d466a2f8fa205da5ce46080ac40136` | test(migration): use valid synthetic personnel names |
| `513f09f66b1621c1ad1f4e72e8a8f0b8154ef85c` | chore: refresh the migration audit dependency graph |

| وضعیت | فایل |
| --- | --- |
| `M` | `.github/integration-modules.txt` |
| `M` | `.github/workflows/backend.yml` |
| `M` | `.github/workflows/e2e.yml` |
| `M` | `.github/workflows/erpnext-v15-integration.yml` |
| `M` | `CHANGELOG.md` |
| `M` | `asoud_erp/api/v1/personnel_file.py` |
| `M` | `asoud_erp/hooks.py` |
| `M` | `asoud_erp/integration_tests/test_company_scope_enforced.py` |
| `M` | `asoud_erp/integration_tests/test_personnel_bank.py` |
| `M` | `asoud_erp/integration_tests/test_personnel_file_sections.py` |
| `A` | `asoud_erp/integration_tests/test_personnel_link_migration.py` |
| `M` | `asoud_erp/services/office_permission_scope.py` |
| `M` | `asoud_erp/services/person_identity_audit.py` |
| `M` | `asoud_erp/services/personnel_migration.py` |
| `A` | `asoud_erp/tests/test_personnel_link_migration.py` |
| `A` | `docs/arch05-backend-qa-fa.md` |
| `A` | `docs/arch05-baseline-fa.md` |
| `A` | `docs/arch05-personnel-migration.md` |
| `A` | `docs/arch05-wsl-runtime-inventory.json` |
| `M` | `e2e/playwright.config.ts` |
| `M` | `graphify-out/GRAPH_REPORT.md` |
| `M` | `graphify-out/graph.html` |
| `M` | `graphify-out/graph.json` |
| `M` | `graphify-out/manifest.json` |
| `A` | `scripts/arch05_disposable_lab.py` |

## Flutter

پایه `64b896550972c033c88cc42b5049b78a998f87a8` و Commitهای بررسی‌شده تا `d808ce0c3fa43982c1bda2e815f14f7c9c2cc74a`.

| Commit کامل | موضوع ثبت‌شده |
| --- | --- |
| `d808ce0c3fa43982c1bda2e815f14f7c9c2cc74a` | fix(offline): preserve queued work across upgrades and office changes |

| وضعیت | فایل |
| --- | --- |
| `M` | `.github/workflows/flutter.yml` |
| `M` | `CHANGELOG.md` |
| `A` | `docs/arch05-flutter-qa-fa.md` |
| `M` | `graphify-out/GRAPH_REPORT.md` |
| `M` | `graphify-out/graph.html` |
| `M` | `graphify-out/graph.json` |
| `M` | `graphify-out/manifest.json` |
| `M` | `lib/core/offline/local_database_store.dart` |
| `M` | `lib/core/offline/local_record.dart` |
| `M` | `lib/core/offline/offline_mutation_store.dart` |
| `M` | `lib/core/offline/offline_sync_service.dart` |
| `M` | `lib/features/secretariats/data/secretariat_repository.dart` |
| `M` | `test/core/network/persistent_session_test.dart` |
| `M` | `test/core/offline/local_database_migration_test.dart` |

## تحویل

- [گزارش مدیر پروژه](arch05-manager-report-fa.md)
- `docs/arch05-change-inventory-fa.md`

وضعیت `A` یعنی فایل افزوده شده، `M` یعنی فایل ویرایش شده و `R` یعنی نام فایل تغییر کرده است. این بسته از شاخه‌های محلی تحویل می‌شود و PR یا Merge جدیدی برای آن ایجاد نشده است.
