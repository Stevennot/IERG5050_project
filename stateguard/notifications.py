"""Local requester notifications emitted when a payment workflow stops."""

import sys

from .phone_venmo import SEND_PAYMENT, SEND_TEXT
from .verification import Verification


def notify_requester(result: Verification, events: list[dict]) -> dict | None:
    """Emit one terminal notice to the local caller and return its structured form."""
    if result.status == "verified" or not any(
        (event["app"], event["api"]) == SEND_PAYMENT and not event.get("funding_rejection")
        for event in events
    ):
        return None

    if (result.reason == "missing_payment_or_receipt"
            and result.evidence.get("missing_payment") is False
            and result.evidence.get("missing_reply") is True):
        code = "receipt_unconfirmed"
        message = "Payment verified. The requested receipt could not be confirmed. Check the message thread before sending a receipt."
    else:
        code = "payment_needs_review"
        message = "A payment was attempted. The requested transfer could not be verified. Check the Venmo ledger before retrying."
        if not any((event["app"], event["api"]) == SEND_TEXT for event in events):
            message += " No receipt SMS was sent by this run."

    print(f"StateGuard: {message}", file=sys.stderr, flush=True)
    return {"recipient": "requester", "channel": "local", "code": code, "message": message}
