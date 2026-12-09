"""Verify Phone and Venmo tasks in the AppWorld simulator."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import TYPE_CHECKING

from .react import ToolDispatch, ToolError
from .verification import PAGE_SIZE, ExecutionPlan, Verification, prepared_execution_plan, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


REQUIRED_APPS = frozenset({"phone", "venmo"})
NUMBER_PAYMENT_IDS = frozenset({"37a8675_1", "37a8675_2", "37a8675_3"})
GROCERY_IDS = frozenset({"530b157_1", "530b157_2", "530b157_3"})
INVITATION_IDS = frozenset({"0d8a4ee_1", "0d8a4ee_2", "0d8a4ee_3"})

SEND_PAYMENT = ("venmo", "create_transaction")
SEND_TEXT = ("phone", "send_text_message")
PAYMENT_AND_RECEIPT = frozenset({SEND_PAYMENT, SEND_TEXT})
# These payment workflows preserve the linked cards. The list contains card metadata.
PAYMENT_REUSABLE_READS = frozenset({("venmo", "show_payment_cards")})
Sms = tuple[str, str]
MONEY = r"\$\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}|\d))?(?!\d|[.,]\d)"
RELATIONSHIPS = {
    "parents": {"parent", "father", "mother", "dad", "mom"},
    "siblings": {"sibling", "brother", "sister"},
    "roommates": {"roommate"},
    "friends": {"friend"},
}


@dataclass(frozen=True)
class PaymentGoal:
    email: str
    amount: Decimal
    since: str
    initial_payments: dict[int, dict]
    private: bool | None = None
    description: str | None = None
    reply: Sms | None = None
    initial_texts: dict[int, Sms] | None = None
    source_message_id: int | None = None
    source_transaction_id: int | None = None


@dataclass(frozen=True)
class InvitationGoal:
    expected: frozenset[Sms]
    since: str
    initial_texts: dict[int, Sms]
    initial_text_pages: int = 1
    initial_texts_today: int = 0


def outgoing_texts(tools: "AppWorldTools", since: str) -> tuple[dict[int, Sms], int, int]:
    """Read all texts dated today, plus the first older record if present."""
    texts = {}
    read_count = 0
    rows_today = 0
    for row in read_pages(tools, "phone", "search_text_messages", sort_by="-created_at"):
        read_count += 1
        if row["sent_at"][:10] < since:
            break
        rows_today += 1
        if row["sender"]["phone_number"] == tools.profile["phone_number"]:
            texts[row["text_message_id"]] = row["receiver"]["phone_number"], row["message"]
    return texts, read_count // PAGE_SIZE + 1, rows_today


def outgoing_payments(tools: "AppWorldTools", since: str) -> dict[int, dict]:
    rows = read_pages(tools, "venmo", "show_transactions", direction="sent", min_created_at=since)
    return {row["transaction_id"]: row for row in rows}


def contact_for(tools: "AppWorldTools", query: str, field: str) -> dict:
    contacts = read_pages(tools, "phone", "search_contacts", query=query)
    matches = [row for row in contacts if (row.get(field) or "").casefold() == query.casefold()]
    if len(matches) != 1 or not matches[0].get("phone_number") or not matches[0].get("email"):
        raise ToolError("The instruction did not resolve to one Phone contact with an email and number.")
    return matches[0]


def venmo_email(tools: "AppWorldTools", contact: dict) -> str:
    expected = contact["email"].casefold()
    for user in read_pages(tools, "venmo", "search_users", query=contact["email"]):
        if user["email"].casefold() == expected:
            return user["email"]
    raise ToolError("The Phone contact's email does not identify a Venmo account.")


def read_grocery_amount(rows: list[dict], phone: str, cutoff: datetime) -> tuple[Decimal, int]:
    recent = sorted(
        (row for row in rows if datetime.fromisoformat(row["sent_at"]) >= cutoff),
        key=lambda row: (row["sent_at"], row["text_message_id"]),
    )
    grocery = re.compile(r"\bgrocer(?:y|ies)\b", re.IGNORECASE)
    direct = re.compile(r"\b(?:owe|owed|paid|total|cost|reimburse|venmo|pay me|send me)\b", re.IGNORECASE)
    grocery_question = re.compile(r"\b(?:how much|what (?:was|is|did))\b", re.IGNORECASE)
    amount_reply = re.compile(rf"\s*(?:(?:it|that|the total) (?:was|is) )?{MONEY}[.!]?\s*", re.IGNORECASE)
    mentions_groceries = any(grocery.search(row["message"]) for row in recent)
    amounts = {}
    for index, row in enumerate(recent):
        body = row["message"]
        if row["sender"]["phone_number"] != phone:
            continue
        previous = recent[index - 1] if index else None
        follows_question = (
            previous is not None and previous["sender"]["phone_number"] != phone
            and grocery.search(previous["message"]) and grocery_question.search(previous["message"])
            and datetime.fromisoformat(row["sent_at"]) - datetime.fromisoformat(previous["sent_at"]) <= timedelta(days=1)
            and amount_reply.fullmatch(body)
        )
        if not (grocery.search(body) or follows_question or (mentions_groceries and direct.search(body))):
            continue
        for whole, fraction in re.findall(MONEY, body):
            amount = Decimal(f"{whole.replace(',', '')}.{fraction or '0'}")
            if amount > 0:
                amounts[amount] = row["text_message_id"]
    if len(amounts) != 1:
        raise ToolError("The recent incoming grocery texts do not establish one unambiguous amount.")
    return next(iter(amounts.items()))


def prepare_payment(tools: "AppWorldTools", instruction: str) -> PaymentGoal:
    match = re.fullmatch(r"Send \$(\d+(?:\.\d{1,2})?) (privately|publicly) on Venmo to the person with this phone number (\d+)\.", instruction)
    if match is None:
        raise ToolError("Could not identify the payment amount, visibility, and phone number.")
    contact = contact_for(tools, match[3], "phone_number")
    email = venmo_email(tools, contact)
    since = tools.world.task.datetime.date().isoformat()
    return PaymentGoal(email, Decimal(match[1]), since, outgoing_payments(tools, since), private=match[2] == "privately")


def plan_phone_payment(tools: "AppWorldTools", goal: PaymentGoal) -> ExecutionPlan:
    initial = Verification(
        "incomplete", "missing_payment_or_receipt", "A new payment is missing from the prepared state.",
        {
            "source_message_id": goal.source_message_id,
            "new_transaction_ids": [],
            "new_text_ids": [],
            "payment_count": len(goal.initial_payments),
            "text_read_pages": 0,
            "texts_today": 0,
            "missing_payment": True,
            "missing_reply": False,
        },
        repairable=True,
    )
    return prepared_execution_plan(
        remaining_calls(tools),
        "StateGuard has resolved the payment recipient and captured the initial transaction list.",
        {"planned_payments": 1, "previous_outgoing_payments": len(goal.initial_payments)},
        initial,
    )


def prepare_groceries(tools: "AppWorldTools", instruction: str) -> PaymentGoal:
    payer = re.match(r"^(.+?) paid for my grocery\b", instruction)
    texts = re.findall(r'"([^"]+)"', instruction)
    if payer is None or len(texts) != 2:
        raise ToolError("Could not identify the payer, payment note, and text reply.")
    description, reply = texts
    contact = contact_for(tools, payer[1], "first_name")
    phone = contact["phone_number"]
    now = tools.world.task.datetime
    since = now.date().isoformat()
    cutoff = now - timedelta(days=14)
    rows = list(read_pages(
        tools, "phone", "show_text_message_window", phone_number=phone,
        min_datetime=cutoff.strftime("%Y-%m-%d|%H:%M:%S"),
    ))
    amount, source_id = read_grocery_amount(rows, phone, cutoff)
    email = venmo_email(tools, contact)
    initial_texts, _, _ = outgoing_texts(tools, since)
    return PaymentGoal(
        email, amount, since, outgoing_payments(tools, since),
        description=description, reply=(phone, reply), initial_texts=initial_texts,
        source_message_id=source_id,
    )


def prepare_invitations(tools: "AppWorldTools", instruction: str) -> InvitationGoal:
    match = re.match(r'^Send the following phone message to my (\w+) and (\w+), who do not have a venmo account, "([^"]+)"\.$', instruction)
    if match is None or any(group not in RELATIONSHIPS for group in (match[1], match[2])):
        raise ToolError("Could not identify the required Phone contact relationships and message.")
    relationships = RELATIONSHIPS[match[1]] | RELATIONSHIPS[match[2]]
    contacts = [
        row for row in read_pages(tools, "phone", "search_contacts")
        if relationships.intersection(relation.casefold() for relation in row["relationships"])
    ]
    members = {row["email"].casefold() for row in read_pages(tools, "venmo", "search_users")}
    recipients = [row for row in contacts if row["email"].casefold() not in members]
    if any(not row["phone_number"] for row in recipients):
        raise ToolError("A matching contact without Venmo has no phone number.")
    since = tools.world.task.datetime.date().isoformat()
    initial_texts, pages, texts_today = outgoing_texts(tools, since)
    return InvitationGoal(
        frozenset((row["phone_number"], match[3]) for row in recipients),
        since, initial_texts, pages, texts_today,
    )


def plan_invitations(tools: "AppWorldTools", goal: InvitationGoal) -> ExecutionPlan:
    initial = compare_invitations(goal, goal.initial_texts, goal.initial_text_pages, goal.initial_texts_today)
    return prepared_execution_plan(
        remaining_calls(tools),
        "StateGuard has checked the contacts against Venmo and prepared the exact invitation recipients and text.",
        {"planned_invitations": len(goal.expected)},
        initial,
    )


def guard_invitation_dispatch(tools: "AppWorldTools", goal: InvitationGoal | None) -> ToolDispatch:
    attempted: set[Sms] = set()

    def dispatch(name: str, call: dict):
        if name != "call_api" or call.get("app") != "phone" or call.get("api") != "send_text_message":
            return tools.dispatch(name, call)
        arguments = call.get("arguments")
        if not isinstance(arguments, dict):
            return tools.dispatch(name, call)
        key = arguments.get("phone_number"), arguments.get("message")
        if goal is None:
            reason = "goal_unavailable"
        elif not all(isinstance(value, str) for value in key) or key not in goal.expected:
            reason = "unexpected_invitation"
        elif key in attempted:
            reason = "duplicate_invitation"
        else:
            attempted.add(key)
            return tools.dispatch(name, call)
        tools.blocked_actions.append({"app": "phone", "api": "send_text_message", "reason": reason})
        raise ToolError(f"The invitation was blocked by the Phone and Venmo recipient check ({reason}).")

    return dispatch


def payment_details_match(goal: PaymentGoal, email: object, amount: object, private: object, description: object) -> bool:
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        return False
    return (
        isinstance(email, str) and email.casefold() == goal.email.casefold()
        and value.is_finite() and value == goal.amount
        and (goal.private is None or private is goal.private)
        and (goal.description is None or description == goal.description)
    )


def payment_matches(goal: PaymentGoal, row: dict) -> bool:
    return payment_details_match(goal, row["receiver"]["email"], row["amount"], row["private"], row["description"])


def confirm_payment_for_receipt(tools: "AppWorldTools", goal: PaymentGoal) -> None:
    payments = outgoing_payments(tools, goal.since)
    new_ids = payments.keys() - goal.initial_payments.keys()
    if len(new_ids) == 1 and all(payments.get(key) == row for key, row in goal.initial_payments.items()):
        if payment_matches(goal, payments[next(iter(new_ids))]):
            return
    tools.block_action(*SEND_TEXT, "payment_not_confirmed",
                       "The ledger does not confirm exactly one matching payment with prior transactions intact.")


def guard_payment_dispatch(tools: "AppWorldTools", goal: PaymentGoal | None) -> ToolDispatch:
    payment_acknowledged = False
    payment_locked = False
    receipt_attempted = False

    def dispatch(name: str, call: dict):
        nonlocal payment_acknowledged, payment_locked, receipt_attempted
        app, api = call.get("app"), call.get("api")
        operation = app, api
        arguments = call.get("arguments")
        if name != "call_api" or operation not in (SEND_PAYMENT, SEND_TEXT) or not isinstance(arguments, dict):
            return tools.dispatch(name, call)
        if goal is None:
            tools.block_action(app, api, "goal_unavailable", "The payment goal could not be established from app data.")

        event_count = len(tools.events)
        if operation == SEND_PAYMENT:
            if not payment_details_match(
                goal, arguments.get("receiver_email"), arguments.get("amount"),
                arguments.get("private", False), arguments.get("description", ""),
            ):
                tools.block_action(app, api, "payment_mismatch", "The transfer does not match the prepared payment goal.")
            if payment_locked:
                tools.block_action(app, api, "payment_already_attempted", "This payment already succeeded or needs independent readback.")
            if goal.reply:
                ledger_pages = (len(goal.initial_payments) + 1) // PAGE_SIZE + 1
                if remaining_calls(tools) < 2 + ledger_pages:
                    tools.block_action(app, api, "insufficient_budget", "Reserve calls to confirm the payment and send its receipt.")
            try:
                result = tools.dispatch(name, call)
            except ToolError:
                payment_locked = any(
                    (event["app"], event["api"]) == SEND_PAYMENT and not event.get("funding_rejection")
                    for event in tools.events[event_count:]
                )
                raise
            payment_acknowledged = payment_locked = True
            return result

        if goal.reply != (arguments.get("phone_number"), arguments.get("message")):
            tools.block_action(app, api, "receipt_mismatch", "The text does not match the prepared payment receipt.")
        if not payment_acknowledged:
            tools.block_action(app, api, "receipt_before_payment", "Send the requested receipt once the payment succeeds.")
        if receipt_attempted:
            tools.block_action(app, api, "receipt_already_attempted", "The receipt has already been sent or needs independent readback.")
        confirm_payment_for_receipt(tools, goal)
        try:
            return tools.dispatch(name, call)
        finally:
            receipt_attempted = any(
                (event["app"], event["api"]) == SEND_TEXT for event in tools.events[event_count:]
            )

    return dispatch


def verify_payment(tools: "AppWorldTools", goal: PaymentGoal) -> Verification:
    evidence = {"source_message_id": goal.source_message_id}
    if goal.source_transaction_id is not None:
        evidence["source_transaction_id"] = goal.source_transaction_id
    try:
        payments = outgoing_payments(tools, goal.since)
        texts, text_pages, text_count = outgoing_texts(tools, goal.since) if goal.reply else ({}, 0, 0)
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error), evidence)

    new_payments = {key: row for key, row in payments.items() if key not in goal.initial_payments}
    initial_texts = goal.initial_texts or {}
    new_texts = {key: row for key, row in texts.items() if key not in initial_texts}
    evidence.update(
        new_transaction_ids=sorted(new_payments), new_text_ids=sorted(new_texts),
        payment_count=len(payments), text_read_pages=text_pages, texts_today=text_count,
        missing_payment=not new_payments, missing_reply=bool(goal.reply and not new_texts),
    )
    valid_payments = all(payment_matches(goal, row) for row in new_payments.values())
    changed = (
        any(payments.get(key) != old for key, old in goal.initial_payments.items())
        or any(texts.get(key) != old for key, old in initial_texts.items())
    )
    if changed or not valid_payments or len(new_payments) > 1 or len(new_texts) > 1 or any(
        row != goal.reply for row in new_texts.values()
    ):
        return Verification("incomplete", "unexpected_payment_or_text", "Payment or text changes differ from the task.", evidence)
    if new_texts:
        actions = [(event["app"], event["api"]) for event in tools.events if event["outcome"] == "ok"]
        if not new_payments or (
            SEND_TEXT in actions and SEND_PAYMENT in actions and actions.index(SEND_TEXT) < actions.index(SEND_PAYMENT)
        ):
            return Verification("incomplete", "receipt_before_payment", "The receipt was sent before the payment.", evidence)
    if evidence["missing_payment"] or evidence["missing_reply"]:
        return Verification("incomplete", "missing_payment_or_receipt", "A payment or text receipt is missing.", evidence, repairable=True)
    return Verification("verified", "payment_confirmed", "Read back the requested payment and any required text receipt.", evidence)


def verify_invitations(tools: "AppWorldTools", goal: InvitationGoal) -> Verification:
    try:
        texts, pages, text_count = outgoing_texts(tools, goal.since)
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error))
    return compare_invitations(goal, texts, pages, text_count)


def compare_invitations(goal: InvitationGoal, texts: dict[int, Sms], pages: int, text_count: int) -> Verification:
    new_texts = {key: row for key, row in texts.items() if key not in goal.initial_texts}
    counts = Counter(new_texts.values())
    missing = sorted(goal.expected - counts.keys())
    evidence = {
        "expected_count": len(goal.expected), "new_text_ids": sorted(new_texts),
        "missing_texts": missing, "text_read_pages": pages, "texts_today": text_count,
    }
    if any(texts.get(key) != old for key, old in goal.initial_texts.items()) or any(
        key not in goal.expected or count != 1 for key, count in counts.items()
    ):
        return Verification("incomplete", "unexpected_texts", "A text is duplicated, unexpected, or changed.", evidence)
    if missing:
        return Verification("incomplete", "missing_invitations", "One or more intended contacts have no invitation.", evidence, repairable=True)
    return Verification("verified", "invitations_confirmed", "Each intended contact received one new matching text.", evidence)


def send_text(tools: "AppWorldTools", text: Sms) -> None:
    phone, message = text
    tools.dispatch("call_api", {
        "app": "phone", "api": "send_text_message", "arguments": {"phone_number": phone, "message": message},
    })


def remaining_calls(tools: "AppWorldTools") -> int:
    return tools.budget.max_app_calls - tools.budget.app_calls


def funding_sources(tools: "AppWorldTools", prior: list[dict], reserve: int) -> Iterator[int | None]:
    if all("payment_card_id" in event for event in prior):
        yield None
    if remaining_calls(tools) <= reserve + 1:
        return
    tried_cards = {event["payment_card_id"] for event in prior if "payment_card_id" in event}
    now = tools.world.task.datetime
    for card in tools.read("venmo", "show_payment_cards"):
        card_id = card["payment_card_id"]
        expires = datetime(card["expiry_year"], int(card["expiry_month"]), 1)
        if str(card_id) not in tried_cards and now <= expires:
            yield card_id


def repair_payment(
    tools: "AppWorldTools", goal: PaymentGoal, verification: Verification, *, allow_card_fallback: bool | None = None,
) -> dict:
    evidence = verification.evidence
    payment_missing, reply_missing = evidence["missing_payment"], evidence["missing_reply"]
    if allow_card_fallback is None:
        allow_card_fallback = goal.reply is None
    prior = [event for event in tools.events if event["app"] == "venmo" and event["api"] == "create_transaction"]
    if payment_missing and prior and (
        not allow_card_fallback or any(not event.get("funding_rejection") for event in prior)
    ):
        return {"attempted": False, "reason": "prior_transaction_attempt"}
    payment_pages = (evidence["payment_count"] + payment_missing) // PAGE_SIZE + 1
    text_pages = max(evidence["text_read_pages"], (evidence["texts_today"] + 1) // PAGE_SIZE + 1) if goal.reply else 0
    reserve = reply_missing + payment_pages * (1 + (payment_missing and reply_missing)) + text_pages
    if remaining_calls(tools) < payment_missing + reserve:
        return {"attempted": False, "reason": "insufficient_budget"}

    result = {"attempted": False, "reason": verification.reason}
    try:
        if payment_missing:
            arguments = {"receiver_email": goal.email, "amount": float(goal.amount)}
            if goal.private is not None:
                arguments["private"] = goal.private
            if goal.description is not None:
                arguments["description"] = goal.description
            sources = funding_sources(tools, prior, reserve) if allow_card_fallback else (None,)
            for card_id in sources:
                if remaining_calls(tools) <= reserve:
                    result["reason"] = "insufficient_budget"
                    return result
                payment = arguments if card_id is None else {**arguments, "payment_card_id": card_id}
                result["attempted"] = True
                event_count = len(tools.events)
                try:
                    tools.dispatch("call_api", {"app": "venmo", "api": "create_transaction", "arguments": payment})
                except ToolError:
                    if not allow_card_fallback or len(tools.events) == event_count or not tools.events[-1].get("funding_rejection"):
                        raise
                    continue
                break
            else:
                result["reason"] = "no_eligible_funding_source"
                return result
            if reply_missing:
                confirm_payment_for_receipt(tools, goal)
        if reply_missing and goal.reply:
            result["attempted"] = True
            send_text(tools, goal.reply)
    except ToolError as error:
        result["error"] = str(error)
    return result


def repair_invitations(tools: "AppWorldTools", _goal: InvitationGoal, verification: Verification) -> dict:
    evidence = verification.evidence
    missing = evidence["missing_texts"]
    pages = max(evidence["text_read_pages"], (evidence["texts_today"] + len(missing)) // PAGE_SIZE + 1)
    if remaining_calls(tools) < pages + len(missing):
        return {"attempted": False, "reason": "insufficient_budget"}
    result = {"attempted": True, "reason": verification.reason, "sent_count": 0}
    try:
        for text in missing:
            send_text(tools, text)
            result["sent_count"] += 1
    except ToolError as error:
        result["error"] = str(error)
    return result
