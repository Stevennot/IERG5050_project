from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from stateguard.appworld_tools import payment_funding_rejection
from stateguard.phone_venmo import InvitationGoal, guard_invitation_dispatch, read_grocery_amount
from stateguard.react import ToolError


def text_row(number: int, sender: str, body: str) -> dict:
    return {
        "text_message_id": number,
        "sender": {"phone_number": sender},
        "message": body,
        "sent_at": f"2025-01-01T12:{number:02}:00",
    }


class PhoneVenmoRegressionTests(TestCase):
    def test_amount_reply_uses_previous_grocery_question(self):
        rows = [
            text_row(4, "contact", "It was $28."),
            text_row(3, "self", "How much was the movie ticket?"),
            text_row(2, "contact", "That was $34.60."),
            text_row(1, "self", "How much did the groceries cost?"),
        ]
        self.assertEqual(read_grocery_amount(rows, "contact", datetime(2025, 1, 1)), (Decimal("34.60"), 2))

    def test_two_supported_amounts_remain_ambiguous(self):
        rows = [
            text_row(1, "self", "How much did the groceries cost?"),
            text_row(2, "contact", "That was $34.60."),
            text_row(3, "contact", "I paid $41.20 for the groceries."),
        ]
        with self.assertRaises(ToolError):
            read_grocery_amount(rows, "contact", datetime(2025, 1, 1))

    def test_only_expected_invitation_reaches_simulator_once(self):
        submitted = []
        tools = SimpleNamespace(dispatch=lambda name, call: submitted.append(call), blocked_actions=[])
        goal = InvitationGoal(frozenset({("100", "Join us.")}), "2025-01-01", {})
        guarded = guard_invitation_dispatch(tools, goal)

        def invite(phone: str, body: str) -> None:
            guarded("call_api", {
                "app": "phone", "api": "send_text_message",
                "arguments": {"phone_number": phone, "message": body},
            })

        invite("100", "Join us.")
        for phone, body in [("200", "Join us."), ("100", "Wrong text."), ("100", "Join us.")]:
            with self.assertRaises(ToolError):
                invite(phone, body)
        self.assertEqual(len(submitted), 1)
        self.assertEqual([row["reason"] for row in tools.blocked_actions], [
            "unexpected_invitation", "unexpected_invitation", "duplicate_invitation",
        ])

    def test_only_definite_funding_rejections_enable_payment_retry(self):
        prefix = 'Response status code is 422:\n'
        self.assertEqual(payment_funding_rejection(prefix + '{"message":"The payment card has expired."}'), "expired_card")
        self.assertEqual(
            payment_funding_rejection(prefix + '{"message":"Your payment card does not have $30 to make this transaction."}'),
            "insufficient_card_funds",
        )
        self.assertIsNone(payment_funding_rejection(prefix + '{"message":"The recipient cannot be found."}'))
        self.assertIsNone(payment_funding_rejection('Response status code is 500:\n{"message":"The payment card has expired."}'))
