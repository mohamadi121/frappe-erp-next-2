"""Guard: an integration module that grants a Company permission to a shared
fixture user must also clean it up.

CI runs the integration modules in shards (``.github/integration-modules.txt``).
A module that commits a ``User Permission`` for a shared fixture user (the
accounts every other module reuses) changes what a later module in the same
shard sees. ``test_open_tasks_scope`` did exactly that for ``EMPLOYEE_USER`` and
``test_office_navigation`` failed whenever the shard order put it after.

This test statically scans every ``asoud_erp/integration_tests/test_*.py`` and
fails if a module calls ``add_user_permission(`` while referencing a shared
fixture user, without a ``tearDownClass``/``tearDown``/``addCleanup`` in the
same module. The check is deliberately coarse (the grantee is usually a loop
variable or an attribute, not a literal), so the known false positives are
allow-listed below with a reason.
"""
import ast
import tempfile
from pathlib import Path

INTEGRATION_DIR = Path(__file__).resolve().parent.parent / "integration_tests"

# The shared fixture users (fixtures.py and tenancy.py). A committed grant to
# any of these changes what every other module sees.
SHARED_USER_NAMES = {
    "EMPLOYEE_USER",
    "APPROVER_USER",
    "ACCOUNTANT_USER",
    "ACCOUNTS_A_USER",
    "ACCOUNTS_B_USER",
    "HR_MANAGER_USER",
    "PERSONNEL_USER",
    "MANAGER_USER",
    "SYSTEM_APPROVER_USER",
    "EMPLOYEE_A_USER",
    "EMPLOYEE_B_USER",
}

# Modules that call add_user_permission and reference a shared name, but whose
# grantee is a freshly created per-module user, not a shared fixture user. The
# shared names they reference are only used as workflow starters/assignees.
ALLOWLIST = {
    # The grant belongs to a fresh linked.<random>@example.com account;
    # shared fixture users are only used by unrelated access checks.
    "test_office_permission_profiles.py": "grantee is a new per-test user",
    # Grants Company access to cls.initiator (asoud.start-manager@...), a new
    # user; EMPLOYEE_USER/MANAGER_USER appear only as starters, not grantees.
    "test_workflow_start_settings.py": "grantee is a new per-module user",
    # Grants Company access to cls.account (asoud.action-manager@...), a new
    # user; EMPLOYEE_USER/APPROVER_USER appear only as starters/assignees.
    "test_workflow_user_actions.py": "grantee is a new per-module user",
}


def _call_name(node):
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _module_flags(path):
    """Return (calls_add_user_permission, references_shared_user, has_cleanup)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = references_shared = has_cleanup = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if _call_name(node) == "add_user_permission":
                calls = True
            if _call_name(node) == "addCleanup":
                has_cleanup = True
        if isinstance(node, ast.Name) and node.id in SHARED_USER_NAMES:
            references_shared = True
        if isinstance(node, ast.Attribute) and node.attr in SHARED_USER_NAMES:
            references_shared = True
        if isinstance(node, ast.FunctionDef) and node.name in ("tearDownClass", "tearDown"):
            has_cleanup = True
    return calls, references_shared, has_cleanup


def test_every_module_granting_a_shared_user_cleans_up():
    offenders = []
    for path in sorted(INTEGRATION_DIR.glob("test_*.py")):
        calls, references_shared, has_cleanup = _module_flags(path)
        if not (calls and references_shared and not has_cleanup):
            continue
        if path.name in ALLOWLIST:
            continue
        offenders.append(path.name)
    assert not offenders, (
        "These integration modules call add_user_permission and reference a "
        "shared fixture user but have no tearDownClass/tearDown/addCleanup, so "
        "a committed Company permission can leak into a later CI shard: "
        + ", ".join(offenders)
    )


def test_allowlist_entries_still_call_add_user_permission():
    # If an allow-listed module stops calling add_user_permission, the entry is
    # stale and should be removed rather than left as a silent exception.
    for name in ALLOWLIST:
        path = INTEGRATION_DIR / name
        assert path.exists(), f"allow-listed module missing: {name}"
        calls, _, _ = _module_flags(path)
        assert calls, f"allow-list entry is stale (no add_user_permission): {name}"


def test_guard_catches_a_leak_when_the_cleanup_is_removed():
    # Prove the scanner is not vacuous: a module that grants a shared user but
    # has no cleanup hook must be flagged.
    leaking = (
        "import frappe\n"
        "from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER\n"
        "class T:\n"
        "    @classmethod\n"
        "    def setUpClass(cls):\n"
        "        frappe.permissions.add_user_permission('Company', 'C', EMPLOYEE_USER)\n"
        "        frappe.db.commit()\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "test_fake_leak.py"
        path.write_text(leaking, encoding="utf-8")
        calls, references_shared, has_cleanup = _module_flags(path)
        assert calls and references_shared and not has_cleanup
