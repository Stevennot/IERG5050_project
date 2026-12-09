from contextlib import redirect_stderr
from io import StringIO
from unittest import TestCase

from stateguard.notifications import notify_requester
from stateguard.verification import Verification


class RequesterNotifications(TestCase):
    payment = {"app": "venmo", "api": "create_transaction", "outcome": "ok"}

    def test_uncertain_payment_notifies_requester_once_without_model_text(self):
        output = StringIO()
        with redirect_stderr(output):
            notice = notify_requester(Verification("unverifiable", "readback_failed", "diagnostic only"), [self.payment])
        self.assertEqual(notice["recipient"], "requester")
        self.assertEqual(notice["code"], "payment_needs_review")
        self.assertIn("No receipt SMS", notice["message"])
        self.assertNotIn("diagnostic only", output.getvalue())
        self.assertEqual(len(output.getvalue().splitlines()), 1)

    def test_confirmed_payment_with_missing_sms(self):
        result = Verification("incomplete", "missing_payment_or_receipt", "",
                              {"missing_payment": False, "missing_reply": True})
        with redirect_stderr(StringIO()):
            self.assertEqual(notify_requester(result, [self.payment])["code"], "receipt_unconfirmed")

    def test_no_uncertain_payment_notice_for_known_outcomes(self):
        failed = Verification("incomplete", "missing_payment_or_receipt", "")
        with redirect_stderr(StringIO()) as out:
            self.assertIsNone(notify_requester(failed, []))
            self.assertIsNone(notify_requester(failed, [dict(self.payment, funding_rejection="insufficient_venmo_balance")]))
            self.assertIsNone(notify_requester(Verification("verified", "payment_confirmed", ""), [self.payment]))
        self.assertEqual(out.getvalue(), "")
