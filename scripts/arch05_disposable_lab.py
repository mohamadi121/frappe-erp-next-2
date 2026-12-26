"""Exercise install, backup, restore and optional link backfill in a socket-only lab."""

import argparse
import hashlib
import importlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

SOURCE = "arch05.test"
RESTORE = "arch05-restore.test"
DATABASES = {SOURCE: "arch05_synthetic", RESTORE: "arch05_restored"}
APPS = ("frappe", "erpnext", "hrms", "asoud_erp")
BACKEND = Path(__file__).resolve().parents[1]


def command(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def start_lab(root, bench, processes, *, resume=False):
    sites, database, apps, logs = (root / part for part in ("sites", "database", "apps", "logs"))
    db_socket, redis_socket = root / "db.sock", root / "redis.sock"
    redis = f"unix://{redis_socket}"
    common = {
        "redis_cache": redis, "redis_queue": redis, "redis_socketio": redis,
        "allow_tests": True, "pause_scheduler": 1, "mute_emails": 1,
    }
    db_user = "root"
    db_env = {key: value for key, value in os.environ.items() if key != "MYSQL_PWD"}
    if resume:
        if (not root.name.startswith("asoud-arch05-") or root.parent != Path.home().resolve()
                or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077
                or any(not item.is_dir() or item.is_symlink() for item in (sites, database, logs))
                or json.loads((sites / "common_site_config.json").read_text()) != common
                or (sites / "apps.txt").read_text().splitlines() != list(APPS)
                or db_socket.exists() or redis_socket.exists()):
            raise RuntimeError("Resume requires an inactive, private Phase 5 laboratory")
        for app in APPS:
            expected = BACKEND if app == "asoud_erp" else bench / "apps" / app
            if (apps / app).resolve(strict=True) != expected.resolve(strict=True):
                raise RuntimeError("Unexpected application source in the private lab")
        for site, name in DATABASES.items():
            path = sites / site
            metadata = json.loads((path / "site_config.json").read_text())
            if path.is_symlink() or metadata.get("db_socket") != str(db_socket) or metadata.get("db_name") != name:
                raise RuntimeError("Unexpected restored site configuration")
            if site == RESTORE:
                db_user = metadata.get("db_user") or name
                db_env["MYSQL_PWD"] = metadata["db_password"]
    else:
        for path in (sites, database, apps, logs, sites / "assets"):
            path.mkdir()
        for app in APPS:
            (apps / app).symlink_to(BACKEND if app == "asoud_erp" else (bench / "apps" / app).resolve(strict=True))
        (sites / "apps.txt").write_text("\n".join(APPS) + "\n")
        (sites / "common_site_config.json").write_text(json.dumps(common))
        with (logs / "db-setup.log").open("wb") as stream:
            command(["mariadb-install-db", "--no-defaults", f"--datadir={database}",
                     "--auth-root-authentication-method=normal", "--skip-test-db"], stdout=stream, stderr=subprocess.STDOUT)
    commands = {
        "mariadb": ["mariadbd", "--no-defaults", f"--datadir={database}", f"--socket={db_socket}",
                    f"--pid-file={root / 'db.pid'}", "--skip-networking", "--innodb-buffer-pool-size=128M",
                    "--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci"],
        "redis": ["redis-server", "--port", "0", "--unixsocket", str(redis_socket),
                  "--unixsocketperm", "700", "--dir", str(root), "--save", ""],
    }
    for name, args in commands.items():
        with (logs / f"{name}.log").open("wb") as stream:
            processes.append(subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT))
    for _ in range(60):
        if db_socket.exists() and redis_socket.exists() and subprocess.run(
            ["mariadb-admin", "--no-defaults", f"--socket={db_socket}", "--protocol=socket", f"-u{db_user}", "ping"],
            env=db_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0:
            settings = command(
                ["mariadb", "--no-defaults", f"--socket={db_socket}", "--protocol=socket", f"-u{db_user}", "-N", "-B",
                 "-e", "select @@datadir, @@socket, @@skip_networking"], env=db_env, capture_output=True, text=True,
            ).stdout.strip().split("\t")
            redis_port = command(["redis-cli", "-s", str(redis_socket), "--raw", "config", "get", "port"],
                                 capture_output=True, text=True).stdout.splitlines()
            if ([Path(settings[0]).resolve(), Path(settings[1]).resolve(), settings[2]] !=
                    [database.resolve(), db_socket.resolve(), "1"] or redis_port != ["port", "0"]
                    or root.stat().st_mode & 0o077 or any(path.is_symlink() for path in (sites, database))):
                raise RuntimeError("Private database, Redis, or file isolation check failed")
            print("PASS verified private database, socket-only Redis and files before site creation", flush=True)
            return sites, db_socket
        time.sleep(0.5)
    raise RuntimeError("Private local sockets failed to start")


def make_site(site, sites, socket, password, *, source=None, force=False):
    import frappe
    from frappe.installer import _new_site

    if site not in DATABASES or (force and site != RESTORE):
        raise ValueError("Site or replacement is outside the rehearsal allowlist")
    if socket.parent != sites.parent or not socket.is_socket():
        raise ValueError("Database socket is outside the rehearsal root")
    if force:
        expected = json.loads((sites / RESTORE / "site_config.json").read_text())
        assert expected["db_name"] == DATABASES[RESTORE] and Path(expected["db_socket"]) == socket
    frappe.init(site=site, new_site=True)
    try:
        _new_site(db_name=DATABASES[site], site=site, db_type="mariadb", db_socket=str(socket),
                  db_root_username="root", db_root_password=password, admin_password=secrets.token_urlsafe(24),
                  install_apps=list(APPS[1:]) if source is None else [], source_sql=source, force=force)
        assert set(frappe.get_installed_apps()) == set(APPS)
    finally:
        frappe.destroy()


@contextmanager
def connection(site):
    import frappe

    assert site in DATABASES
    frappe.init(site=site)
    try:
        assert frappe.conf.db_name == DATABASES[site] and frappe.conf.allow_tests
        frappe.connect()
        frappe.set_user("Administrator")
        yield frappe
    finally:
        frappe.destroy()


def seed():
    from erpnext.setup.utils import before_tests

    from asoud_erp.api.v1 import hr_onboarding
    from asoud_erp.integration_tests.fixtures import setup_records
    from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

    with connection(SOURCE) as frappe:
        before_tests()
        company = setup_records()["company"]
        if not frappe.db.exists("ASOUD Company Setup", company):
            frappe.get_doc({"doctype": "ASOUD Company Setup", "company": company, "office_type": "Legal"}).insert()
        for label in ("Verified", "Pending"):
            record = hr_onboarding.register_personnel(company, f"Synthetic QA {label}", gender="Male",
                birth_date="1990-01-01", date_of_joining="2025-01-01", account_mode="none")["data"]
            employee = record["employee_id"]
            frappe.db.set_value("Employee", employee, EMPLOYEE_PROFILE_LINK, None)
            if label == "Verified":
                frappe.db.set_value("ASOUD Person Identity", record["person_id"], "verification_status", "Verified")
                for private in (0, 1):
                    frappe.get_doc({"doctype": "File", "file_name": f"synthetic-qa-{private}.txt", "is_private": private,
                                    "content": f"Phase 5 synthetic archive {private}", "attached_to_doctype": "Employee",
                                    "attached_to_name": employee}).insert()
                frappe.get_doc({"doctype": "Contract", "party_type": "Employee", "party_name": employee,
                                "start_date": "2025-01-01", "contract_terms": "Synthetic QA archive"}).insert()
                payload = {"kind": "attendance", "title": "Synthetic QA attendance", "date": "2026-01-02",
                           "start": "08:00:00", "end": "16:00:00"}
                frappe.get_doc({"doctype": "ASOUD Personnel Record", "company": company, "party": record["profile_id"],
                                "kind": "attendance", "title": payload["title"], "record_date": payload["date"],
                                "payload": json.dumps(payload), "request_id": "arch05-synthetic-legacy"}).insert()
        frappe.db.commit()
    return company


def snapshot(site, *, omit_profile_pointer=False):
    from asoud_erp.services.personnel_employee import EMPLOYEE_PROFILE_LINK

    fields = {
        "ASOUD Party Profile": ["name", "company", "person_identity", "employee"],
        "ASOUD Person Identity": ["name", "organization", "verification_status"],
        "Employee": ["name", "company", "employee_number"],
        "ASOUD Floating Detail": ["name", "detail_code", "linked_doctype", "linked_document"],
        "ASOUD Personnel Record": ["name", "party", "native_name"],
        "Contract": ["name", "party_type", "party_name"],
        "File": ["name", "file_url", "is_private", "attached_to_doctype", "attached_to_name"],
        "GL Entry": ["name", "voucher_type", "voucher_no", "account", "debit", "credit"],
    }
    if not omit_profile_pointer:
        fields["Employee"].append(EMPLOYEE_PROFILE_LINK)
    with connection(site) as frappe:
        values = {kind: frappe.get_all(kind, fields=columns, order_by="name asc") for kind, columns in fields.items()}
        files = {}
        for path in sorted(Path(site).glob("*/files/synthetic-qa-*.txt")):
            files[str(path.relative_to(site))] = hashlib.sha256(path.read_bytes()).hexdigest()
        return ({kind: len(rows) for kind, rows in values.items()}, values, files)


def migrate_restored():
    from frappe.migrate import SiteMigration

    with connection(RESTORE):
        pass
    migration = SiteMigration()
    try:
        migration.run(RESTORE)
    finally:
        # Frappe stops its polling loop before returning, but the thread can
        # still query with the old credentials while a restore replaces them.
        monitor = getattr(migration, "db_monitor", None)
        if monitor is not None and monitor.is_alive():
            monitor.join(timeout=20)
            if monitor.is_alive():
                raise RuntimeError("The restored-site migration monitor did not stop")


def backup_and_rehearse(root, sites, socket, password, company):
    from frappe.installer import extract_files
    from frappe.utils.backups import backup

    from asoud_erp.patches.v0_22.person_policy import execute as ensure_policy_fields
    from asoud_erp.services.person_identity_audit import mapping_report
    from asoud_erp.services.personnel_migration import backfill_employee_profile_links, migrate_legacy_records

    archives = root / "archives"
    archives.mkdir()
    database = archives / "synthetic-database.sql.gz"
    public = archives / "synthetic-public.tar"
    private = archives / "synthetic-private.tar"
    with connection(SOURCE):
        backup(with_files=True, backup_path_db=str(database), backup_path_files=str(public),
               backup_path_private_files=str(private), backup_path_conf=str(archives / "synthetic-config.json"))
    assert all(path.stat().st_size > 0 for path in (database, public, private))
    initial = snapshot(SOURCE)
    assert len(initial[2]) == 2
    print(json.dumps({"backup": "database/public/private", "baseline_counts": initial[0]}), flush=True)

    def restore(force=False):
        make_site(RESTORE, sites, socket, password, source=str(database), force=force)
        for archive in (public, private):
            staging = Path(extract_files(RESTORE, str(archive)))
            if staging != archive and staging.is_relative_to(root):
                staging.unlink(missing_ok=True)
        assert snapshot(RESTORE) == initial

    restore()
    for _ in range(2):
        migrate_restored()
    with connection(RESTORE) as frappe:
        ensure_policy_fields()
        ensure_policy_fields()
        frappe.db.commit()
        inventory = mapping_report()
        legacy = migrate_legacy_records(company)
        plan = backfill_employee_profile_links(company)
        assert plan == backfill_employee_profile_links(company) and plan["counts"].get("ready") == 1
        assert inventory == mapping_report()
        print(json.dumps({"mapping": inventory["counts"], "possible_duplicate_groups": len(
            inventory["possible_duplicate_groups"]), "legacy_events": len(legacy["records"]), "dry_run": plan}), flush=True)
    assert snapshot(RESTORE) == initial

    with connection(RESTORE) as frappe:
        applied = backfill_employee_profile_links(company, dry_run=False)
        assert applied["counts"].get("linked") == 1
        frappe.db.commit()
        repeated = backfill_employee_profile_links(company, dry_run=False)
        assert repeated["counts"].get("already_linked") == 1 and not repeated["counts"].get("linked")
        frappe.db.commit()
    assert snapshot(RESTORE, omit_profile_pointer=True) == snapshot(SOURCE, omit_profile_pointer=True)
    print(json.dumps({"apply": applied, "repeat": repeated, "counts_and_references_preserved": True}), flush=True)
    with connection(RESTORE) as frappe:
        legacy_name = frappe.db.get_value("ASOUD Personnel Record", {"request_id": "arch05-synthetic-legacy"}, "name")
        original = frappe.db.get_value("ASOUD Personnel Record", legacy_name, "payload")
        assert len(legacy["records"]) == 1 and legacy["records"][0]["status"] == "ready_for_validation"
        checkins = frappe.db.count("Employee Checkin")
        counts = []
        for expected in ("migrated", "already_linked"):
            result = migrate_legacy_records(company, dry_run=False)
            assert result["records"][0]["status"] == expected
            counts.append(expected)
        assert frappe.db.count("Employee Checkin") == checkins + 2
        assert frappe.db.get_value("ASOUD Personnel Record", legacy_name, "payload") == original
        print(json.dumps({"legacy_events": counts, "native_checkins_added": 2, "archive_preserved": True}), flush=True)
    restore(force=True)
    print("PASS restore rollback: database counts, links and both file contents", flush=True)


def inventory(root, bench):
    with connection(RESTORE) as frappe:
        result = {"versions": {app: getattr(importlib.import_module(app), "__version__", None) for app in APPS},
                  "python": sys.version.split()[0], "mariadb": frappe.db.sql("select version()")[0][0]}
    sources = {app: BACKEND if app == "asoud_erp" else bench / "apps" / app for app in APPS}
    for app, path in sources.items():
        result.setdefault("commits", {})[app] = command(["git", "-C", str(path), "rev-parse", "HEAD"],
                                                       capture_output=True, text=True).stdout.strip()
        if app != "asoud_erp":
            assert not command(["git", "-C", str(path), "status", "--porcelain"],
                               capture_output=True, text=True).stdout.strip()
    result["packages"] = json.loads(command([sys.executable, "-m", "pip", "list", "--format=json"],
                                             capture_output=True, text=True).stdout)
    result["packages"] = [{"name": item["name"], "version": item["version"]} for item in result["packages"]]
    (root / "sanitized-inventory.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "packages"}), flush=True)


def run_modules(modules):
    import frappe
    from frappe.test_runner import main

    failed = []
    for module in modules:
        with connection(RESTORE):
            frappe.flags.skip_test_records = True
            package = module if module.startswith("asoud_erp.") else f"asoud_erp.integration_tests.{module}"
            result = main(site=RESTORE, app="asoud_erp", module=package)
            if result and not result.wasSuccessful():
                failed.append(module)
    if failed:
        raise RuntimeError(f"Native verification has failing modules: {', '.join(failed)}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--bench", required=True, type=Path)
    args.add_argument("--approved-test-sites", required=True, choices=[f"{SOURCE},{RESTORE}"])
    args.add_argument("--resume-lab", type=Path)
    args.add_argument("--migrate-restored", action="store_true")
    args.add_argument("modules", nargs="*")
    options = args.parse_args()
    if options.migrate_restored and not options.resume_lab:
        args.error("--migrate-restored requires --resume-lab")
    bench = options.bench.resolve(strict=True)
    root = (options.resume_lab.resolve(strict=True) if options.resume_lab
            else Path(tempfile.mkdtemp(prefix="asoud-arch05-", dir=Path.home())))
    processes = []
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.path[0:0] = [str(BACKEND), *(str(bench / "apps" / app) for app in APPS[:-1])]
    print(f"Private disposable lab {root}", flush=True)
    try:
        sites, socket = start_lab(root, bench, processes, resume=bool(options.resume_lab))
        os.chdir(sites)
        if options.resume_lab:
            if options.migrate_restored:
                migrate_restored()
            run_modules(options.modules)
            return
        root_password = secrets.token_hex(24)
        command(["mariadb", "--no-defaults", f"--socket={socket}", "--protocol=socket", "-uroot"],
                input=f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{root_password}';\n".encode(),
                stdout=subprocess.DEVNULL)
        make_site(SOURCE, sites, socket, root_password)
        print("PASS independent fresh install", flush=True)
        company = seed()
        backup_and_rehearse(root, sites, socket, root_password, company)
        inventory(root, bench)
        run_modules(options.modules)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for process in reversed(processes):
            process.wait(timeout=25)
        print("Private lab services stopped", flush=True)


if __name__ == "__main__":
    main()
