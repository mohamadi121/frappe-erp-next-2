"""Shared open-task rule: office scope, actionability and counter/list agreement.

Runs on an installed site (CI only). Proves the home counter, the cartable list and
"needs my action" all use one rule: a task is counted when it is still assigned to the
user, still Open, in the selected office, and the user is still an authorised assignee
of its stage. Done, cancelled, reassigned-away and permission-lost tasks are excluded.
"""
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

from asoud_erp.api.v1 import dashboard, workflow, workflow_runtime
from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER, APITestCase, _employee, _user
from asoud_erp.integration_tests.request_fixtures import make_definition
from asoud_erp.integration_tests.tenancy import EMPLOYEE_B_USER, SECOND_COMPANY, setup_tenancy


class TestOpenTasksScope(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_tenancy()
        cls.account = _user('asoud.open-tasks@example.com', ['System Manager'])
        # The account and the starter both need access to both offices so the
        # two-company scope tests can start a workflow in each.
        cls.granted = []
        for company in (cls.company, SECOND_COMPANY):
            for user in (cls.account, EMPLOYEE_USER):
                if not frappe.db.exists('User Permission', {'user': user, 'allow': 'Company', 'for_value': company}):
                    frappe.permissions.add_user_permission('Company', company, user, ignore_permissions=True)
                    cls.granted.append((user, company))
        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        # Later modules (office navigation) expect EMPLOYEE_USER to see only its own office.
        for user, company in cls.granted:
            frappe.db.delete('User Permission', {'user': user, 'allow': 'Company', 'for_value': company})
        frappe.db.commit()
        super().tearDownClass()

    def make_action(self, company, rule=None, **settings):
        # Design edits (save_stage_settings/save_start_settings) need System Manager;
        # run all fixture creation as Administrator and switch user only for the calls
        # under test (APITestCase.setUp already starts each test as Administrator).
        frappe.set_user('Administrator')
        definition, stages = make_definition(company, approvals=0, fields=[])
        stage = next(item for item in stages.values() if item.stage_type == 'User Task')
        config = {'title': 'اقدام کاربر', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'allow_draft': True, 'allow_add_attachments': False,
            'assignment_rule': rule or {'basis': 'Subject', 'subject': 'Initiator'}, **settings}
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Inactive')
        workflow.save_stage_settings(definition, stage.name, config)
        workflow.save_start_settings(definition, 'Manual', ['Employee', 'System Manager'], 'General Subject',
            settings={'trigger_type': 'Manual', 'initiator_roles': ['Employee', 'System Manager']})
        frappe.db.set_value('ASOUD Workflow Definition', definition, 'status', 'Active')
        return definition, stage.name

    def start(self, definition, user=EMPLOYEE_USER):
        frappe.set_user(user)
        instance = workflow_runtime.start_workflow_instance(definition, 'بررسی اقدام', reason='آزمون')['data']['name']
        task = frappe.db.get_value('ASOUD Workflow Task', {'workflow_instance': instance, 'assigned_to': user}, 'name')
        return instance, task

    def test_home_counter_and_cartable_agree_for_one_office(self):
        definition, _ = self.make_action(self.company)
        _, task = self.start(definition)
        frappe.set_user(EMPLOYEE_USER)
        home = dashboard.get_home_summary(self.company)['data']['open_documents']
        # The paged cartable's meta.total is the shared count, so it must equal the
        # home counter for the same office scope.
        cartable = workflow_runtime.list_my_workflow_tasks(status='Open', company=self.company, paged=1)
        self.assertEqual(home['my_open_tasks'], 1)
        self.assertEqual(cartable['meta']['total'], 1)
        self.assertIn(task, [row['name'] for row in cartable['data']['items']])

    def test_all_offices_covers_every_permitted_office(self):
        definition_a, _ = self.make_action(self.company)
        definition_b, _ = self.make_action(SECOND_COMPANY)
        instance_a, task_a = self.start(definition_a)
        instance_b, task_b = self.start(definition_b)
        frappe.set_user(EMPLOYEE_USER)
        # One office at a time sees only its own task.
        self.assertEqual(workflow_runtime.list_my_workflow_tasks(status='Open', company=self.company)['meta']['total'], 1)
        self.assertEqual(workflow_runtime.list_my_workflow_tasks(status='Open', company=SECOND_COMPANY)['meta']['total'], 1)
        # all_offices sees both.
        both = workflow_runtime.list_my_workflow_tasks(status='Open', all_offices=1)
        self.assertEqual(both['meta']['total'], 2)
        self.assertEqual({task_a, task_b}, {row['name'] for row in both['data']})
        frappe.set_user('Administrator')
        frappe.db.delete('User Permission', {'user': EMPLOYEE_USER, 'allow': 'Company', 'for_value': SECOND_COMPANY})
        frappe.set_user(EMPLOYEE_USER)
        paged = workflow_runtime.list_my_workflow_tasks(status='Open', all_offices=1, paged=1)['data']
        self.assertEqual(paged['total'], 1)
        self.assertEqual([row['name'] for row in paged['items']], [task_a])
        self.assertIsNone(paged['next_cursor'])
        implicit = workflow_runtime.list_my_workflow_tasks(status='Open', paged=1)['data']
        self.assertEqual([row['name'] for row in implicit['items']], [task_a])
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.list_my_workflow_tasks(company=SECOND_COMPANY, all_offices=1)
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.get_workflow_instance(instance_b)

    def test_workflow_list_pages_after_company_scope(self):
        token = uuid4().hex[:8]
        start = frappe.get_doc("User", self.account)
        for office in (self.company, self.company, SECOND_COMPANY):
            definition, _ = self.make_action(office)
            frappe.db.set_value('ASOUD Workflow Definition', definition, 'workflow_title', f'{token}-{definition}')
        frappe.set_user(start.name)
        page = workflow.list_workflows(search=token, paged=1, page_length=1)['data']
        self.assertEqual(page['total'], 3)
        self.assertEqual(page['next_cursor'], 1)
        frappe.set_user('Administrator')
        frappe.db.delete('User Permission', {'user': self.account, 'allow': 'Company', 'for_value': SECOND_COMPANY})
        frappe.set_user(self.account)
        second = workflow.list_workflows(search=token, paged=1, start=1, page_length=1)['data']
        self.assertEqual(second['total'], 2)
        self.assertIsNone(second['next_cursor'])
        self.assertEqual(second['items'][0]['company'], self.company)
        with self.assertRaises(frappe.PermissionError):
            workflow.list_workflows(company=SECOND_COMPANY, paged=1)

    def test_done_and_cancelled_tasks_are_not_counted(self):
        definition, _ = self.make_action(self.company)
        _, task = self.start(definition)
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 1)
        workflow_runtime.complete_workflow_task(task, 'Complete', response={'action_result': 'done'})
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 0)
        # A cancelled task (the instance ended) is not counted either.
        definition2, _ = self.make_action(self.company)
        _, task2 = self.start(definition2)
        frappe.db.set_value('ASOUD Workflow Task', task2, 'status', 'Cancelled')
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 0)

    def test_reassigned_away_task_is_not_counted(self):
        role = frappe.get_doc({'doctype': 'Role', 'role_name': f'OpenTasks {uuid4().hex[:10]}'}).insert().name
        for user in (EMPLOYEE_USER, APPROVER_USER):
            frappe.get_doc('User', user).add_roles(role)
        definition, _ = self.make_action(self.company, {'basis': 'Role', 'role': role, 'scope': 'Company'},
            simple_result_style='Report', allow_reassign=True)
        instance, task = self.start(definition)
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 1)
        workflow_runtime.complete_workflow_task(task, 'Claim')
        workflow_runtime.complete_workflow_task(task, 'Reassign', assignee=APPROVER_USER)
        # The task now belongs to APPROVER_USER; EMPLOYEE_USER's counter drops to zero.
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 0)
        frappe.set_user(APPROVER_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 1)

    def test_task_reassigned_outside_the_stage_rule_reaches_the_new_holder(self):
        # A-1: the stage is assigned to the initiator only; reassignment may pick a colleague
        # of the initiator's unit, who is outside the stage rule. The new holder may act, so
        # the task must also be in their cartable and counter.
        department = frappe.get_doc({'doctype': 'Department', 'department_name': f'A1 {uuid4().hex[:8]}',
            'company': self.company}).insert(ignore_permissions=True).name
        token = uuid4().hex[:8]
        holder = _user(f'asoud.a1-holder-{token}@example.com', ['Employee'])
        colleague = _user(f'asoud.a1-colleague-{token}@example.com', ['Employee'])
        for user in (holder, colleague):
            _employee(user, user.split('@')[0], department=department)
        definition, _ = self.make_action(self.company, simple_result_style='Report', allow_reassign=True)
        _, task = self.start(definition, user=holder)

        def counter(user, company=None):
            frappe.set_user(user)
            return dashboard.get_home_summary(company or self.company)['data']['open_documents']['my_open_tasks']

        def cartable(user):
            frappe.set_user(user)
            return [row['name'] for row in workflow_runtime.list_my_workflow_tasks(
                status='Open', company=self.company, paged=1)['data']['items']]

        frappe.set_user(holder)
        # An unauthorised target (another office) is still refused.
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.complete_workflow_task(task, 'Reassign', assignee=EMPLOYEE_B_USER)
        workflow_runtime.complete_workflow_task(task, 'Reassign', assignee=colleague)

        self.assertEqual(counter(colleague), 1)
        self.assertIn(task, cartable(colleague))
        # The office scope still applies: the task belongs to the first office only.
        self.assertEqual(counter(colleague, SECOND_COMPANY) if frappe.db.exists('User Permission', {
            'user': colleague, 'allow': 'Company', 'for_value': SECOND_COMPANY}) else 0, 0)
        # The previous holder loses the task and the right to act on it.
        self.assertEqual(counter(holder), 0)
        self.assertNotIn(task, cartable(holder))
        frappe.set_user(holder)
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.complete_workflow_task(task, 'Complete', response={'action_note': 'مسئول قبلی'})
        frappe.set_user(colleague)
        workflow_runtime.complete_workflow_task(task, 'Complete', response={'action_note': 'مسئول جدید'})
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task, 'status'), 'Completed')
        self.assertEqual(counter(colleague), 0)

    def test_permission_lost_task_is_not_counted(self):
        # A task whose stage's authorised assignees no longer include the user is not
        # actionable, even though it is still assigned to them and Open.
        role = frappe.get_doc({'doctype': 'Role', 'role_name': f'OpenTasksLost {uuid4().hex[:10]}'}).insert().name
        for user in (EMPLOYEE_USER, APPROVER_USER):
            frappe.get_doc('User', user).add_roles(role)
        definition, _ = self.make_action(self.company, {'basis': 'Role', 'role': role, 'scope': 'Company'})
        instance, task = self.start(definition)
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 1)
        # The user loses the role that authorised the stage (APPROVER_USER keeps it, so the
        # stage still has valid assignees); the task is no longer actionable for them.
        frappe.set_user('Administrator')
        frappe.get_doc('User', EMPLOYEE_USER).remove_roles(role)
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 0)
        # The task row still exists and is still assigned to the user (not reassigned away).
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task, 'assigned_to'), EMPLOYEE_USER)
        self.assertEqual(frappe.db.get_value('ASOUD Workflow Task', task, 'status'), 'Open')

    def test_one_request_three_actionable_tasks_counts_three(self):
        # A request with three actionable tasks for one user counts 3 (D-07): the counter
        # is a task counter, never a request counter.
        role = frappe.get_doc({'doctype': 'Role', 'role_name': f'OpenTasks3 {uuid4().hex[:10]}'}).insert().name
        frappe.get_doc('User', EMPLOYEE_USER).add_roles(role)
        definition, _ = self.make_action(self.company, {'basis': 'Role', 'role': role, 'scope': 'Company'})
        instance, _ = self.start(definition)
        # Three open tasks for the same user on the same instance (one request).
        for index in range(2):
            frappe.get_doc({'doctype': 'ASOUD Workflow Task', 'workflow_instance': instance,
                'workflow_stage': frappe.db.get_value('ASOUD Workflow Instance', instance, 'current_stage'),
                'task_title': 'اقدام', 'assigned_to': EMPLOYEE_USER, 'status': 'Open',
                'assigned_on': now_datetime()}).insert(ignore_permissions=True)
        frappe.set_user(EMPLOYEE_USER)
        self.assertEqual(dashboard.get_home_summary(self.company)['data']['open_documents']['my_open_tasks'], 3)
        self.assertEqual(workflow_runtime.list_my_workflow_tasks(status='Open', company=self.company)['meta']['total'], 3)

    def test_inaccessible_office_is_refused_not_ignored(self):
        definition, _ = self.make_action(self.company)
        self.start(definition)
        # EMPLOYEE_B_USER belongs to the second office only; the default office must be
        # refused with the permission error, not silently given an empty list.
        frappe.set_user(EMPLOYEE_B_USER)
        with self.assertRaises(frappe.PermissionError):
            workflow_runtime.list_my_workflow_tasks(status='Open', company=self.company)
        # The same user can still read their own office.
        self.assertTrue(workflow_runtime.list_my_workflow_tasks(status='Open', company=SECOND_COMPANY)['ok'])
