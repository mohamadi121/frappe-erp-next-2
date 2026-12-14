"""The shared reset-scope rule: only a verified reset may delete identified records."""

import sys
import types

import pytest

from asoud_erp.demo import markers as m
from asoud_erp.tests import _fake_site as fake


@pytest.fixture
def scope_env(monkeypatch):
    """reset_scope re-imported against the in-memory fake frappe."""
    site = fake.Site()
    frappe, _utils = fake.install(site)
    monkeypatch.setitem(sys.modules, "frappe", frappe)
    restore = fake.isolate(["asoud_erp.services.reset_scope"])
    module = __import__("asoud_erp.services.reset_scope", fromlist=["delete_allowed"])
    yield types.SimpleNamespace(frappe=frappe, module=module, monkeypatch=monkeypatch)
    restore()


def test_no_flag_and_no_scope_refuses_every_delete(scope_env):
    assert not scope_env.module.delete_allowed("ASOUD Person Identity", "ID-1", m.COMPANY)
    assert not scope_env.module.delete_allowed("ASOUD Party Profile", "P-1", m.COMPANY)


def test_scope_allows_only_named_targets_of_listed_companies(scope_env):
    scope = {"companies": (m.COMPANY,),
             "targets": {"ASOUD Person Identity": ("ID-1",), "ASOUD Party Profile": ("P-1",)}}
    scope_env.frappe.flags.asoud_setup_reset_scope = scope
    module = scope_env.module
    assert module.delete_allowed("ASOUD Person Identity", "ID-1", m.COMPANY)
    assert not module.delete_allowed("ASOUD Person Identity", "ID-2", m.COMPANY)
    assert not module.delete_allowed("ASOUD Party Profile", "P-1", "Other Company")
    assert not module.delete_allowed("ASOUD Floating Detail", "FD-1", m.COMPANY)


def test_scope_needs_both_name_and_company(scope_env):
    scope_env.frappe.flags.asoud_setup_reset_scope = {
        "companies": (), "targets": {"ASOUD Person Identity": ("ID-1",)}}
    assert not scope_env.module.delete_allowed("ASOUD Person Identity", "ID-1", m.COMPANY)


def test_demo_flag_allows_only_the_demo_company(scope_env):
    scope_env.frappe.flags.asoud_demo_reset = True
    module = scope_env.module
    assert module.delete_allowed("ASOUD Person Identity", "ID-1", m.COMPANY)
    assert not module.delete_allowed("ASOUD Person Identity", "ID-1", "Other Company")


def test_demo_flag_does_not_override_a_real_scope(scope_env):
    # A setup-reset scope is authoritative when present, even with the demo flag set.
    scope_env.frappe.flags.asoud_demo_reset = True
    scope_env.frappe.flags.asoud_setup_reset_scope = {
        "companies": ("Other Company",), "targets": {"ASOUD Person Identity": ("ID-1",)}}
    assert not scope_env.module.delete_allowed("ASOUD Person Identity", "ID-1", m.COMPANY)