from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from stateguard.phone_venmo import InvitationGoal
from stateguard.react import RunBudget, ToolError
from stateguard.verification import Verification
from stateguard.verification_flow import VENMO_INVITATIONS, VerificationWorkflow, run_verification
from stateguard.workflow_bridge import graph_python


class TestPreparedHandoff(TestCase):
    def make_workflow(self):
        budget = RunBudget(16, 40, app_calls=8)
        tools = SimpleNamespace(
            budget=budget, dispatch=lambda *_: budget.count_app_call(),
            unexpected_successful_writes=lambda: [], blocked_actions=[], reused_reads=[],
        )
        goal = InvitationGoal(frozenset({("100", "Join us.")}), "2025-01-01", {}, 2, 22)
        readbacks = []

        def read_back(tools, goal):
            readbacks.append(goal)
            return Verification("verified", "fresh_readback", "Checked the current state.")

        recipe = replace(VENMO_INVITATIONS, prepare=lambda *_: goal, verify=read_back)
        workflow = VerificationWorkflow(recipe, tools, "", lambda *_: self.fail("Unexpected model call"), repair_enabled=True)
        self.assertEqual(workflow.prepare(), {"route": "execute_plan"})
        return workflow, readbacks

    def test_reuses_prepared_state_once_then_checks_final_state(self):
        workflow, readbacks = self.make_workflow()
        workflow.execute_plan()
        self.assertTrue(workflow.used_prepared_verification)
        self.assertTrue(workflow.planned_execution["attempted"])
        self.assertEqual(readbacks, [])
        self.assertEqual(workflow.verify(), {"repairable": False})
        self.assertEqual(workflow.verification.reason, "fresh_readback")
        self.assertEqual(readbacks, [workflow.goal])

    def test_intervening_api_call_requires_fresh_verification(self):
        workflow, readbacks = self.make_workflow()
        workflow.tools.budget.count_app_call()
        workflow.execute_plan()
        self.assertFalse(workflow.planned_execution["attempted"])
        workflow.verify()
        self.assertFalse(workflow.used_prepared_verification)
        self.assertEqual(readbacks, [workflow.goal])

    def test_failed_preparation_ends_graph_before_execution(self):
        def fail_preparation(*_):
            raise ToolError("Ambiguous recipient")

        workflow, _ = self.make_workflow()
        recipe = replace(workflow.recipe, prepare=fail_preparation)
        before = workflow.tools.budget.app_calls
        for repair in (False, True):
            claim, trace = run_verification(recipe, workflow.tools, "", workflow.execute_react, graph_python(), repair=repair)
            self.assertFalse(claim.success)
            self.assertEqual(trace["verification"]["reason"], "goal_preparation_failed")
            self.assertEqual(trace["workflow"]["steps"], ["prepare"])
            self.assertEqual(workflow.tools.budget.app_calls, before)
