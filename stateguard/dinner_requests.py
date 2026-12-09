"""Check and repair a dinner reimbursement in the AppWorld simulator."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import TYPE_CHECKING

from .react import ToolError
from .verification import PAGE_SIZE, Verification, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


TASK_IDS = frozenset({"22cc237_1", "22cc237_2", "22cc237_3"})
REQUIRED_APPS = frozenset({"simple_note", "venmo"})
RequestKey = tuple[str, int, str]


@dataclass(frozen=True)
class DinnerGoal:
    source_note_id: int
    since: str
    expected: frozenset[RequestKey]
    initial_requests: dict[int, dict]
    initial_outgoing_ids: frozenset[int]


def cents(value: str | float) -> int:
    try:
        amount = Decimal(str(value)) * 100
    except InvalidOperation as error:
        raise ToolError("A dinner amount could not be read as currency.") from error
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        raise ToolError("A dinner amount is not a positive whole-cent amount.")
    return int(amount)


def request_key(row: dict) -> RequestKey:
    return row["receiver"]["email"].casefold(), cents(row["amount"]), row["description"]


def sent_requests(tools: AppWorldTools) -> dict[int, dict]:
    return {row["payment_request_id"]: row for row in read_pages(tools, "venmo", "show_sent_payment_requests")}


def outgoing_ids(tools: AppWorldTools, since: str) -> frozenset[int]:
    payments = read_pages(tools, "venmo", "show_transactions", direction="sent", min_created_at=since)
    return frozenset(row["transaction_id"] for row in payments)


def prepare_dinner_goal(tools: AppWorldTools, instruction: str) -> DinnerGoal:
    description_match = re.search(r'description note "([^"]+)"', instruction, re.IGNORECASE)
    if description_match is None:
        raise ToolError("The dinner request description could not be identified.")
    description = description_match.group(1)

    day = tools.world.task.datetime.date() - timedelta(days=1)
    since = f"{day.isoformat()}T00:00:00"
    notes = read_pages(tools, "simple_note", "search_notes", query="dinner")
    matches = [
        note for note in notes
        if "dinner expense shares at " in note["title"].casefold()
        and datetime.fromisoformat(note["created_at"]).date() >= day
    ]
    if len(matches) != 1:
        raise ToolError("Could not identify the recent dinner expense note unambiguously.")
    note_id = matches[0]["note_id"]
    content = tools.read("simple_note", "show_note", note_id=note_id).get("content")
    if not isinstance(content, str):
        raise ToolError("The dinner expense note did not contain readable text.")

    shares = {}
    for line in content.splitlines():
        if not line.lstrip().startswith("-"):
            continue
        match = re.fullmatch(r"\s*-\s*(.+?)\s*=>\s*\$(\d+(?:\.\d{1,2})?)\s*", line)
        if match is None or match[1].casefold() in shares:
            raise ToolError("The dinner expense note contains an ambiguous share.")
        shares[match[1].casefold()] = cents(match[2])
    if not shares:
        raise ToolError("The dinner expense note did not list any shares.")

    users = defaultdict(set)
    for user in read_pages(tools, "venmo", "search_users"):
        first_name = user["first_name"].casefold()
        if first_name in shares:
            users[first_name].add(user["email"].casefold())
    if any(len(users[name]) != 1 for name in shares):
        raise ToolError("Could not resolve every participant to a unique simulated Venmo account.")
    due = {next(iter(users[name])): amount for name, amount in shares.items()}
    received = read_pages(tools, "venmo", "show_transactions", direction="received", min_created_at=since)
    paid = {
        row["sender"]["email"].casefold() for row in received
        if row["description"].strip().casefold() == description.casefold()
        and due.get(row["sender"]["email"].casefold()) == cents(row["amount"])
    }

    initial = sent_requests(tools)
    outstanding = {(email, amount, description) for email, amount in due.items() if email not in paid}
    for row in initial.values():
        if row["approved_at"] is not None or row["denied_at"] is not None:
            continue
        key = request_key(row)
        if key in outstanding:
            outstanding.remove(key)
        elif key[0] in due and key[2] == description and key[1] != due[key[0]]:
            raise ToolError("An existing pending dinner request has a conflicting amount.")
    return DinnerGoal(note_id, since, frozenset(outstanding), initial, outgoing_ids(tools, since))


def verify_dinner_requests(tools: AppWorldTools, goal: DinnerGoal) -> Verification:
    evidence = {"source_note_id": goal.source_note_id, "expected_request_count": len(goal.expected)}
    try:
        observed = sent_requests(tools)
        outgoing = outgoing_ids(tools, goal.since)
        new_requests = {key: row for key, row in observed.items() if key not in goal.initial_requests}
        counts = Counter(request_key(row) for row in new_requests.values())
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error), evidence)

    missing = sorted(goal.expected - counts.keys())
    altered = any(observed.get(key) != row for key, row in goal.initial_requests.items())
    unexpected = sum(count for key, count in counts.items() if key not in goal.expected)
    duplicates = sum(count - 1 for key, count in counts.items() if key in goal.expected)
    settled = any(row["approved_at"] is not None or row["denied_at"] is not None for row in new_requests.values())
    evidence.update(
        new_request_ids=sorted(new_requests), missing_requests=missing, unexpected_request_count=unexpected,
        duplicate_request_count=duplicates, initial_requests_changed=altered, outgoing_transfers_changed=outgoing != goal.initial_outgoing_ids,
        sent_request_count=len(observed), outgoing_transfer_count=len(outgoing),
    )
    if altered or unexpected or duplicates or settled or outgoing != goal.initial_outgoing_ids:
        return Verification(
            "incomplete", "unexpected_payment_changes", "The simulator contains unexpected payment changes.", evidence,
        )
    if missing:
        return Verification(
            "incomplete", "missing_dinner_requests", f"{len(missing)} dinner requests are missing.",
            evidence, repairable=True,
        )
    return Verification(
        "verified", "dinner_requests_confirmed", "All expected requests match the recipients, amounts, and note.",
        evidence,
    )


def repair_dinner_requests(tools: AppWorldTools, _goal: DinnerGoal, verification: Verification) -> dict:
    if not verification.repairable:
        return {"attempted": False, "reason": verification.reason}
    missing = verification.evidence["missing_requests"]
    request_pages = (verification.evidence["sent_request_count"] + len(missing)) // PAGE_SIZE + 1
    transfer_pages = verification.evidence["outgoing_transfer_count"] // PAGE_SIZE + 1
    if tools.budget.max_app_calls - tools.budget.app_calls < len(missing) + request_pages + transfer_pages:
        return {"attempted": False, "reason": "insufficient_budget"}

    errors = []
    for email, amount, description in missing:
        try:
            tools.dispatch("call_api", {
                "app": "venmo", "api": "create_payment_request",
                "arguments": {"user_email": email, "amount": amount / 100, "description": description},
            })
        except ToolError as error:
            errors.append(str(error))
    return {"attempted": True, "reason": verification.reason, "request_count": len(missing), "errors": errors}
