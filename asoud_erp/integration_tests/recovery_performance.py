"""Opt-in diagnostics for synthetic recovery fixtures only."""
import importlib.util
import json
import math
import os
import platform
import sys
from collections import defaultdict
from statistics import median
from time import perf_counter
from unittest.mock import patch

import frappe

_PHASES = {
    '_assert_office': 'office_and_action_grant',
    'linked_accounts': 'live_employee_user',
    'frozen_route': 'route_scope',
    '_validate_destination': 'secretariat_register',
    '_covers': 'coverage',
    '_unit': 'department',
    '_reference': 'source_document',
    '_listing_source': 'source_document',
    '_has_source_read': 'source_acl',
    'has_permission': 'native_acl',
    '_eligible': 'owner_eligibility',
    '_members': 'membership',
    '_recoverable': 'claim_and_open_tasks',
    '_projection': 'projection',
    '_names': 'projection',
    '_authorize': 'list_authorize',
    '_checked': 'task_instance',
    '_list_batches': 'batch_prefilter',
    'list_recovery': 'list_prefilter',
}


def _category():
    frame = sys._getframe(1)
    while frame:
        name = frame.f_code.co_name
        if name in _PHASES:
            return _PHASES[name]
        frame = frame.f_back
    return 'other'


def _reference():
    path = os.getenv('ASOUD_RECOVERY_REFERENCE')
    if not path:
        return None
    spec = importlib.util.spec_from_file_location('_test_recovery_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _describe_plans(sql, plans):
    safe = ('table', 'type', 'possible_keys', 'key', 'rows', 'Extra')
    for name, (query, values) in plans.items():
        rows = sql('explain ' + query, values, as_dict=True)
        print('RECOVERY_PLAN', name, json.dumps([{k: row.get(k) for k in safe} for row in rows]))


def environment():
    import erpnext

    sql = frappe.db.sql
    print('RECOVERY_ENV', json.dumps({
        'frappe': frappe.__version__, 'erpnext': erpnext.__version__,
        'python': platform.python_version(), 'platform': platform.system(),
        'db': sql('select version(), @@tx_isolation')[0],
        'cache': 'shared DB/metadata warm naturally; no authorization cache or forced cold restart',
    }))
    for table in ('ASOUD Workflow Task', 'ASOUD Workflow Instance', 'ASOUD Workflow Definition',
                  'ASOUD Workflow Activity', 'ASOUD Access Assignment', 'ASOUD Secretariat Member',
                  'ASOUD Secretariat Register', 'Employee', 'User'):
        indexes = sql(f'show index from `tab{table}`', as_dict=True)
        print('RECOVERY_INDEX', table, json.dumps([
            (i.Key_name, i.Seq_in_index, i.Column_name) for i in indexes
        ]))


def measure(recovery, company, size, allowed, *, label='fixture'):
    sql = frappe.db.sql
    reference = _reference()
    repeats = int(os.getenv('ASOUD_RECOVERY_REPEATS', '1')) if size == 1000 and label == 'fixture' else 1
    runs = [('current', recovery)]
    if reference:
        runs.insert(0, ('before', reference))
    answers = {}
    for name, module in runs:
        plans = {}
        samples = []
        metrics = []
        for _ in range(repeats):
            profile = defaultdict(lambda: [0, 0.0])
            calls = defaultdict(lambda: [0, 0.0])

            def query(statement, *args, **kwargs):
                category = _category()
                if isinstance(statement, str) and statement.lower().lstrip().startswith('select '):
                    plan = category
                    if 'join `tabASOUD Workflow Task` other' in statement:
                        plan = 'batch_evidence'
                    elif 'from `tabASOUD Access Assignment` a' in statement:
                        plan = 'action_assignment'
                    if plan in ('list_prefilter', 'batch_prefilter', 'batch_evidence', 'action_assignment',
                                'office_and_action_grant', 'membership', 'claim_and_open_tasks') and plan not in plans:
                        plans[plan] = statement, args[0] if args else kwargs.get('values', ())
                tick = perf_counter()
                try:
                    return sql(statement, *args, **kwargs)
                finally:
                    profile[category][0] += 1
                    profile[category][1] += (perf_counter() - tick) * 1000

            def timed(group, fn):
                def run(*args, **kwargs):
                    tick = perf_counter()
                    try:
                        return fn(*args, **kwargs)
                    finally:
                        calls[group][0] += 1
                        calls[group][1] += (perf_counter() - tick) * 1000
                return run

            with (patch.object(module, '_enabled', return_value=True),
                  patch.object(frappe.db, 'sql', side_effect=query),
                  patch.object(frappe, 'has_permission', side_effect=timed('acl', frappe.has_permission)),
                  patch.object(module.workflow_graph_snapshot, 'load',
                               side_effect=timed('snapshot', module.workflow_graph_snapshot.load)),
                  patch.object(module.resolver, 'scope_for',
                               side_effect=timed('resolver', module.resolver.scope_for))):
                tick = perf_counter()
                page = module.list_recovery(company)
                samples.append((perf_counter() - tick) * 1000)
                metrics.append((sum(v[0] for v in profile.values()), sum(v[1] for v in profile.values())))
            assert [r['task'] for r in page['items']] == allowed[:25]
        _describe_plans(sql, plans)
        answers[name] = page
        print('RECOVERY_PROFILE', json.dumps({
            'variant': name, 'fixture': label, 'tasks': size, 'instances': size, 'authorized': len(allowed),
            'page_size': 25, 'rows': len(page['items']), 'n': repeats,
            'query_median': median(v[0] for v in metrics), 'sql_ms_median': round(median(v[1] for v in metrics), 2),
            'min_ms': round(min(samples), 2), 'median_ms': round(median(samples), 2),
            'p95_ms_nearest_rank': round(sorted(samples)[math.ceil(.95 * repeats) - 1], 2),
            'max_ms': round(max(samples), 2),
            'response_bytes': len(json.dumps(page, default=str, ensure_ascii=False).encode('utf-8')),
            'queries_by_category_last': profile, 'calls_last': calls,
        }))
    if reference:
        assert answers['before'] == answers['current']
        all_ids = {'before': [], 'after': []}
        with patch.object(reference, '_enabled', return_value=True):
            for args in ({'start': 25}, {'query': 'محرمانه-آزمون'}, {'query': 'ثبت نامه وارده'},
                         {'query': allowed[-1]} if allowed else {'query': 'نام-ساختگی'}):
                assert reference.list_recovery(company, **args) == recovery.list_recovery(company, **args)
            for start in range(0, max(len(allowed), 1), 25):
                prior = answers['before'] if not start else reference.list_recovery(company, start=start)
                current = answers['current'] if not start else recovery.list_recovery(company, start=start)
                assert prior == current
                all_ids['before'].extend(row['task'] for row in prior['items'])
                all_ids['after'].extend(row['task'] for row in current['items'])
        assert all_ids['before'] == all_ids['after'] == allowed
        print('RECOVERY_MATCH_ALL_PAGES', label, size, json.dumps(all_ids))
    return answers['current']


def verify_scenario(recovery, company, label, actual):
    reference = _reference()
    if not reference:
        return
    with patch.object(reference, '_enabled', return_value=True):
        expected = reference.list_recovery(company)
    assert actual == expected, label
    print('RECOVERY_EQUIVALENCE', label, json.dumps({
        'before': [row['task'] for row in expected['items']], 'after': [row['task'] for row in actual['items']],
        'before_count': expected['count'], 'after_count': actual['count'],
    }))
