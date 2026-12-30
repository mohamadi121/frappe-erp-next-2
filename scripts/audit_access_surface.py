#!/usr/bin/env python3
"""Inventory API boundaries and mobile references without starting Frappe.

Run python3 scripts/audit_access_surface.py --mobile ../flutter-asoud-erp/lib
and review the output when adding a module. Scanning is evidence of references,
not an assertion that any particular request will be authorized.
"""

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asoud_erp.services import api_manifest  # noqa: E402

API = ROOT / 'asoud_erp/api/v1'
PREFIX = 'asoud_erp.api.v1.'
# This describes existing decision points. It does not configure permissions.
BOUNDARIES = {
    'Office profiles, bounded delegation and protected administrator':
        'access_profiles',
    'Legacy role administration and privileged account operations':
        'role_access role_management user_access',
    'Identity, recovery, current office, API metadata or transport':
        'auth session account_security onboarding api_contract sync',
    'Office owner, site administration and setup restrictions':
        'first_office_setup setup setup_reset',
    'Dashboard projection and underlying record access': 'dashboard',
    'Company, chart action and Account permission': 'account',
    'Shared masters and linked document restrictions': 'detail_group floating_detail',
    'Party action, company record and financial field restrictions': 'party',
    'Company, employee record and personnel actions': 'personnel hr_onboarding hr',
    'Employee, native records, field and attachment rules': 'personnel_file personnel_bank',
    'Organization tree and chart permissions': 'organization',
    'Self-service, owner or assigned approver': 'hr_self_service leave_request',
    'Native HR operations, employee scope and check-in review': 'hr_operations',
    'HR template, issuance and employee scope':
        'employment_certificates employment_contracts hiring_orders personnel_introduction_letters',
    'Payroll and salary document authority with separate decisions': 'salary_change_orders payroll',
    'Personal event, work calendar or office holiday authority': 'calendar',
    'Form design, publication, lifecycle, specialty or explicit per-form rights': 'forms form_excel',
    'Company document designer and target document restrictions': 'document_templates',
    'Workflow design, native definition and linked stages':
        'automatic_actions workflow workflow_operations workflow_templates workflow_paths workflow_versions workflow_wait',
    'Request, participant, current task and record rules': 'workflow_request workflow_runtime request_followup',
    'Secretariat management, native records and membership':
        'secretariats secretariat_coverage secretariat_members secretariat_registers secretariat_workflows',
    'Official correspondence, action, membership, state and confidentiality': 'secretariat_correspondence',
    'Internal communication, sender, recipient and record rules': 'correspondence',
    'Directive actions and named participants': 'directives',
    'Report source, office and permitted records': 'report financial_reports',
    'Existing financial document, role and approval gates': 'payments voucher',
    'Existing native or legacy gates, no new mobile profile switch':
        'buying selling pos sales_orders purchase_request stock projects support',
}


def inventory(mobile):
    rules = {module: boundary for boundary, modules in BOUNDARIES.items() for module in modules.split()}
    if len(rules) != sum(len(modules.split()) for modules in BOUNDARIES.values()):
        raise ValueError('A module has more than one boundary description')
    source = {s['name'] for s in api_manifest.collect_specs(API)}
    manifest = set(api_manifest.build_from_dir(API)['methods'])
    by_module = defaultdict(set)
    for name in source:
        by_module[name.split('.')[-2]].add(name)
    difference = set(rules).symmetric_difference(by_module)
    if difference:
        raise ValueError(f'Review the access boundary for {sorted(difference)}')
    files = sorted(mobile.rglob('*.dart'))
    if not files:
        raise ValueError('Pass the Flutter lib directory with --mobile')
    feature_names, direct, words = set(), set(), set()
    for path in files:
        relative = path.relative_to(mobile)
        if relative.parts[0] == 'features':
            feature_names.add(relative.parts[1])
        data = path.read_text(encoding='utf-8')
        direct.update(re.findall(r'asoud_erp\.api\.v1\.\w+\.\w+', data))
        words.update(re.findall(r'\b[a-z][a-z0-9_]+\b', data))
    if direct - source:
        raise ValueError(f'Review unresolved literals {sorted(direct - source)}')
    lines = [
        '# Mobile access inventory', '',
        f'The scan covers {len(files)} Dart files in lib, {len(feature_names)} feature directories and '
        f'{len(source)} whitelisted API functions across {len(by_module)} modules. '
        f'{len(manifest)} functions appear in the generated application manifest.', '',
        'Feature directories include ' + ', '.join(sorted(feature_names)) + '.', '',
        'The technical endpoints outside the application manifest are '
        + ', '.join(sorted(name.removeprefix(PREFIX) for name in source - manifest)) + '.', '',
        'A literal is a fully qualified name in mobile source. A name match only finds the method token, '
        'which may be ambiguous. Dynamic dispatch, technical calls and personal operations do not justify '
        'new profile switches. Neither count proves authorization or live reachability.', '',
        '| API module | Methods | Full literal | Name match including literals | Decision point |',
        '| --- | ---: | ---: | ---: | --- |',
    ]
    for module, methods in sorted(by_module.items()):
        matched = sum(name.rsplit('.', 1)[1] in words for name in methods)
        lines.append(f'| {module} | {len(methods)} | {len(methods & direct)} | {matched} | {rules[module]} |')
    lines += ['', 'Regenerate with `python3 scripts/audit_access_surface.py --mobile ../flutter-asoud-erp/lib`. '
              'Review changes in both repositories together. Exercise granted, revoked, cross-office and '
              'protected-account cases in a test site before release.', '']
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mobile', type=Path, required=True)
    print(inventory(parser.parse_args().mobile), end='')
