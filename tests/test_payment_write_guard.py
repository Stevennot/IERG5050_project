from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from stateguard.appworld_tools import AppWorldTools
from stateguard.phone_venmo import PAYMENT_AND_RECEIPT, PAYMENT_REUSABLE_READS, PaymentGoal, guard_payment_dispatch
from stateguard.react import RunBudget, ToolError
from stateguard.verification_flow import GROCERY_REIMBURSEMENT, VerificationWorkflow


def api(method, *parameters):
    return {"method": method, "parameters": [{"name": parameter, "required": False} for parameter in parameters]}


class FakeRequester:
    def __init__(self, payment_outcomes=()):
        self.calls = []
        self.transactions = []
        self.payment_outcomes = iter(payment_outcomes)

    def request(self, app, operation, *, raise_on_failure, **arguments):
        self.calls.append((app, operation, arguments))
        if operation == "create_transaction":
            error = next(self.payment_outcomes, None)
            if error:
                raise RuntimeError(error)
            self.transactions.append({
                "transaction_id": 1, "receiver": {"email": arguments["receiver_email"]},
                "amount": arguments["amount"], "private": arguments["private"], "description": arguments["description"],
            })
            return {"transaction_id": 1}
        if operation == "show_transactions":
            return self.transactions
        if operation == "show_payment_cards":
            return [{"payment_card_id": 28}]
        return {}


def make_tools(*, payment_outcomes=(), guarded=True):
    docs = {
        "venmo": {
            "show_payment_cards": api("GET"),
            "show_transactions": api("GET", "page_index", "page_limit", "direction", "min_created_at"),
            "create_transaction": api("POST", "receiver_email", "amount", "private", "description", "payment_card_id"),
            "add_friend": api("POST", "user_email"),
            "download_transaction_receipt": api("GET", "transaction_id"),
        },
        "phone": {"send_text_message": api("POST", "phone_number", "message")},
    }
    requester = FakeRequester(payment_outcomes)
    world = SimpleNamespace(requester=requester, task=SimpleNamespace(allowed_apps=docs, api_docs=docs))
    options = {"allowed_writes": PAYMENT_AND_RECEIPT, "reusable_reads": PAYMENT_REUSABLE_READS} if guarded else {}
    return AppWorldTools(world, list(docs), RunBudget(16, 40), **options), requester


def call(dispatch, app, operation, **arguments):
    return dispatch("call_api", {"app": app, "api": operation, "arguments": arguments})


class TestPaymentWriteGuard(TestCase):
    def setUp(self):
        self.goal = PaymentGoal(
            "recipient@example.com", Decimal("31.60"), "2025-01-01", {},
            private=True, description="Birthday", reply=("5551234567", "Happy birthday!"),
        )
        self.payment = {
            "receiver_email": self.goal.email, "amount": 31.60, "private": True, "description": "Birthday",
        }
        self.text = {"phone_number": self.goal.reply[0], "message": self.goal.reply[1]}

    def test_blocks_unrelated_writes_including_receipt_download(self):
        tools, requester = make_tools()
        with self.assertRaises(ToolError):
            call(tools.dispatch, "venmo", "add_friend", user_email="stranger@example.com")
        with self.assertRaises(ToolError):
            call(tools.dispatch, "venmo", "download_transaction_receipt", transaction_id=1)
        with self.assertRaises(ToolError):
            tools.read("venmo", "download_transaction_receipt", transaction_id=1)
        self.assertEqual(requester.calls, [])
        self.assertEqual(tools.budget.app_calls, 0)
        self.assertEqual([row["reason"] for row in tools.blocked_actions], ["write_outside_task"] * 2)

    def test_blocks_mismatched_payments_and_receipts_and_permits_confirmed_funding_retry(self):
        rejection = 'Response status code is 422:\n{"message":"Your Venmo balance does not have $31.60 to make this transaction."}'
        tools, requester = make_tools(payment_outcomes=(rejection, None))
        dispatch = guard_payment_dispatch(tools, self.goal)
        for changes in (
            {"receiver_email": "stranger@example.com"}, {"amount": 35}, {"private": False},
            {"description": "Wrong note"},
        ):
            with self.assertRaises(ToolError):
                call(dispatch, "venmo", "create_transaction", **{**self.payment, **changes})
        with self.assertRaises(ToolError):
            call(dispatch, "phone", "send_text_message", **self.text)
        with self.assertRaises(ToolError):
            call(dispatch, "venmo", "create_transaction", **self.payment)
        call(dispatch, "venmo", "create_transaction", payment_card_id=28, **self.payment)
        with self.assertRaises(ToolError):
            call(dispatch, "venmo", "create_transaction", **self.payment)
        with self.assertRaises(ToolError):
            call(dispatch, "phone", "send_text_message", **{**self.text, "message": "Wrong receipt"})
        call(dispatch, "phone", "send_text_message", **self.text)
        with self.assertRaises(ToolError):
            call(dispatch, "phone", "send_text_message", **self.text)
        self.assertEqual([operation for _, operation, _ in requester.calls], [
            "create_transaction", "create_transaction", "show_transactions", "send_text_message",
        ])
        self.assertEqual(tools.budget.app_calls, 4)

    def test_receipt_requires_one_matching_saved_transaction(self):
        for fault in ("missing", "mismatched", "duplicate"):
            with self.subTest(fault=fault):
                tools, requester = make_tools()
                dispatch = guard_payment_dispatch(tools, self.goal)
                call(dispatch, "venmo", "create_transaction", **self.payment)
                if fault == "missing":
                    requester.transactions.clear()
                elif fault == "mismatched":
                    requester.transactions[0]["amount"] += 1
                else:
                    requester.transactions.append({**requester.transactions[0], "transaction_id": 2})
                with self.assertRaises(ToolError):
                    call(dispatch, "phone", "send_text_message", **self.text)
                with self.assertRaises(ToolError):
                    call(dispatch, "venmo", "create_transaction", **self.payment)
                self.assertEqual([op for _, op, _ in requester.calls], ["create_transaction", "show_transactions"])

    def test_insufficient_budget_blocks_payment_before_writing(self):
        tools, requester = make_tools()
        tools.budget.max_app_calls = 2
        with self.assertRaises(ToolError):
            call(guard_payment_dispatch(tools, self.goal), "venmo", "create_transaction", **self.payment)
        self.assertEqual(requester.calls, [])
        self.assertEqual(tools.blocked_actions[-1]["reason"], "insufficient_budget")

    def test_uncertain_transfer_blocks_another_attempt_before_readback(self):
        tools, requester = make_tools(payment_outcomes=("Response status code is 502:\n{}",))
        dispatch = guard_payment_dispatch(tools, self.goal)
        with self.assertRaises(ToolError):
            call(dispatch, "venmo", "create_transaction", **self.payment)
        with self.assertRaises(ToolError):
            call(dispatch, "venmo", "create_transaction", payment_card_id=28, **self.payment)
        self.assertEqual(len(requester.calls), 1)
        self.assertEqual(tools.blocked_actions[0]["reason"], "payment_already_attempted")

    def test_reuses_card_metadata_only_in_the_configured_workflow(self):
        for guarded, charged_calls in ((True, 1), (False, 2)):
            tools, requester = make_tools(guarded=guarded)
            cards = call(tools.dispatch, "venmo", "show_payment_cards")
            cards[0]["payment_card_id"] = -1
            self.assertEqual(tools.read("venmo", "show_payment_cards"), [{"payment_card_id": 28}])
            self.assertEqual(tools.budget.app_calls, charged_calls)
            self.assertEqual(len(requester.calls), charged_calls)

    def test_successful_out_of_scope_event_invalidates_verification(self):
        tools, requester = make_tools()
        tools.events.append({"app": "venmo", "api": "add_friend", "outcome": "ok"})
        workflow = VerificationWorkflow(GROCERY_REIMBURSEMENT, tools, "", lambda _, guidance: None)
        workflow.goal = self.goal
        self.assertEqual(workflow.verify(), {"repairable": False})
        self.assertEqual(workflow.verification.reason, "unexpected_writes")
        self.assertEqual(requester.calls, [])
