"""Preserve existing friends while adding eligible Phone contacts in AppWorld."""

from dataclasses import dataclass
import re

from .appworld_tools import AppWorldTools
from .phone_venmo import REQUIRED_APPS, remaining_calls
from .react import ToolDispatch, ToolError
from .verification import PAGE_SIZE, Verification, read_pages


TASK_IDS = frozenset({"ff58e36_1", "ff58e36_2", "ff58e36_3"})
RELATIONSHIPS = {"friends": "friend", "roommates": "roommate", "coworkers": "coworker"}


@dataclass(frozen=True)
class FriendGoal:
    initial: dict[str, str]
    expected_additions: dict[str, str]


def current_friends(tools: AppWorldTools) -> dict[str, str]:
    return {
        row["email"].casefold(): row["friends_since"]
        for row in read_pages(tools, "venmo", "search_friends")
    }


def prepare_friends(tools: AppWorldTools, instruction: str) -> FriendGoal:
    match = re.fullmatch(r"Add all my (\w+) and (\w+) as friends on venmo, if they are not already\.", instruction)
    if match is None or any(group not in RELATIONSHIPS for group in match.groups()):
        raise ToolError("Could not identify both Phone contact groups.")
    groups = {RELATIONSHIPS[group] for group in match.groups()}
    contacts = {
        row["email"].casefold() for row in read_pages(tools, "phone", "search_contacts")
        if groups.intersection(relationship.casefold() for relationship in row["relationships"])
    }
    initial = current_friends(tools)
    additions = {}
    for user in read_pages(tools, "venmo", "search_users"):
        email = user["email"].casefold()
        if email in contacts and email not in initial:
            additions[email] = user["email"]
    return FriendGoal(initial, additions)


def guard_friend_dispatch(tools: AppWorldTools, goal: FriendGoal | None) -> ToolDispatch:
    attempted: set[str] = set()

    def dispatch(name: str, call: dict):
        api = call.get("api")
        if name != "call_api" or call.get("app") != "venmo" or api not in ("add_friend", "remove_friend"):
            return tools.dispatch(name, call)
        arguments = call.get("arguments")
        address = arguments.get("user_email") if isinstance(arguments, dict) else None
        email = address.casefold() if isinstance(address, str) else ""
        if api == "remove_friend":
            reason = "existing_friends_preserved"
        elif goal is None:
            reason = "goal_unavailable"
        elif email not in goal.expected_additions or address != goal.expected_additions[email]:
            reason = "unexpected_friend"
        elif email in attempted:
            reason = "duplicate_friend"
        else:
            attempted.add(email)
            return tools.dispatch(name, call)
        tools.blocked_actions.append({"app": "venmo", "api": api, "reason": reason})
        raise ToolError(f"The friend write was blocked by the Phone and Venmo contact check ({reason}).")

    return dispatch


def verify_friends(tools: AppWorldTools, goal: FriendGoal) -> Verification:
    try:
        observed = current_friends(tools)
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error))
    added = observed.keys() - goal.initial.keys()
    missing = sorted(goal.expected_additions.keys() - added)
    unexpected = added - goal.expected_additions.keys()
    altered = sum(observed.get(email) != since for email, since in goal.initial.items())
    evidence = {
        "expected_additions": len(goal.expected_additions), "observed_friend_count": len(observed),
        "unexpected_additions": len(unexpected), "altered_existing_friends": altered,
        "missing_additions": missing,
    }
    if altered or unexpected:
        return Verification("incomplete", "unexpected_friend_changes", "Existing or out-of-scope friendships changed.", evidence)
    if missing:
        return Verification("incomplete", "missing_friends", "Some eligible contacts have not been added.", evidence, repairable=True)
    return Verification("verified", "friends_confirmed", "All eligible contacts are friends and the prior friends are preserved.", evidence)


def repair_friends(tools: AppWorldTools, goal: FriendGoal, verification: Verification) -> dict:
    missing = verification.evidence["missing_additions"]
    readback_pages = (verification.evidence["observed_friend_count"] + len(missing)) // PAGE_SIZE + 1
    if remaining_calls(tools) < len(missing) + readback_pages:
        return {"attempted": False, "reason": "insufficient_budget"}
    result = {"attempted": True, "reason": verification.reason, "added_count": 0}
    try:
        for email in missing:
            tools.dispatch("call_api", {
                "app": "venmo", "api": "add_friend", "arguments": {"user_email": goal.expected_additions[email]},
            })
            result["added_count"] += 1
    except ToolError as error:
        result["error"] = str(error)
    return result
