"""Verify and repair the AppWorld movie recommendation reply."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from .react import ToolError
from .verification import PAGE_SIZE, Verification, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


TASK_ID = "29caf6f_1"
TASK_IDS = frozenset({TASK_ID, "29caf6f_2", "29caf6f_3"})
REQUIRED_APPS = frozenset({"phone", "simple_note"})


@dataclass(frozen=True)
class ReplyGoal:
    recipient: str
    request_id: int
    note_id: int
    titles: tuple[str, ...]
    initial_reply_ids: frozenset[int]


def read_conversation(tools: AppWorldTools, recipient: str) -> Iterator[dict]:
    return read_pages(tools, "phone", "search_text_messages", phone_number=recipient)


def prepare_reply_goal(tools: AppWorldTools, instruction: str) -> ReplyGoal:
    requester = re.match(r"^(.+?) has asked\b", instruction)
    if requester is None:
        raise ToolError("The task instruction does not identify the person who requested a reply.")

    requested_name = requester.group(1).strip().casefold()
    incoming = read_pages(tools, "phone", "search_text_messages", query="movie")
    requests = []
    for message in incoming:
        sender = message["sender"]["name"].casefold()
        director = re.search(r"\bmovie from ([^?]+)\?", message["message"], re.IGNORECASE)
        if director and (sender == requested_name or sender.startswith(requested_name + " ")):
            requests.append((message, director.group(1).strip().casefold()))
    if len(requests) != 1:
        raise ToolError("Could not identify a unique movie recommendation request.")
    request, director_name = requests[0]

    notes = read_pages(tools, "simple_note", "search_notes", query="movie recommendations")
    matches = [note for note in notes if note["title"].strip().casefold() == "movie recommendations"]
    if len(matches) != 1:
        raise ToolError("Could not identify a unique movie recommendations note.")
    note_id = matches[0]["note_id"]
    note = tools.read("simple_note", "show_note", note_id=note_id)
    content = note.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ToolError("The movie recommendations note has no readable content.")
    titles = []
    for block in re.split(r"\n\s*\n", content.strip()):
        title, *metadata = block.splitlines()
        for line in metadata:
            field_name, _, value = line.strip().removeprefix("- ").partition(":")
            if field_name.casefold() == "director" and value.strip().casefold() == director_name:
                titles.append(title.strip())
    if not titles or any("," in title for title in titles):
        raise ToolError("Could not derive an unambiguous comma-separated list of requested titles.")

    recipient = request["sender"]["phone_number"]
    initial_reply_ids = frozenset(
        message["text_message_id"] for message in read_conversation(tools, recipient)
        if message["receiver"]["phone_number"] == recipient
    )
    return ReplyGoal(recipient, request["text_message_id"], note_id, tuple(titles), initial_reply_ids)


def verify_reply(tools: AppWorldTools, goal: ReplyGoal) -> Verification:
    evidence = {
        "request_id": goal.request_id,
        "note_id": goal.note_id,
        "expected_titles": goal.titles,
    }
    try:
        messages = list(read_conversation(tools, goal.recipient))
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error), evidence)

    replies = [
        message for message in messages
        if message["receiver"]["phone_number"] == goal.recipient
        and message["text_message_id"] not in goal.initial_reply_ids
    ]
    evidence["conversation_message_count"] = len(messages)
    evidence["new_reply_ids"] = [message["text_message_id"] for message in replies]
    if not replies:
        return Verification(
            "incomplete", "missing_reply", "No new reply to the requester was found.", evidence,
            repairable=True,
        )
    if len(replies) != 1:
        return Verification(
            "incomplete", "multiple_replies", "Expected a single new reply to the requester.", evidence
        )

    observed_titles = [title.strip() for title in replies[0]["message"].split(",")]
    evidence["observed_titles"] = observed_titles
    expected = Counter(title.casefold() for title in goal.titles)
    if Counter(title.casefold() for title in observed_titles) != expected:
        return Verification(
            "incomplete", "title_mismatch", "The new reply does not contain exactly the requested titles.", evidence
        )
    return Verification(
        "verified", "reply_confirmed", "Read back a new reply with the requested titles and recipient.", evidence
    )


def repair_missing_reply(
    tools: AppWorldTools, goal: ReplyGoal, verification: Verification
) -> dict:
    if verification.reason != "missing_reply":
        return {"attempted": False, "reason": verification.reason}
    if any(event["app"] == "phone" and event["api"] == "send_text_message" for event in tools.events):
        return {"attempted": False, "reason": "prior_send_attempt"}

    # Leave room for the send and for reading all pages of the resulting conversation.
    pages_after_send = (verification.evidence["conversation_message_count"] + 1) // PAGE_SIZE + 1
    if tools.budget.max_app_calls - tools.budget.app_calls < 1 + pages_after_send:
        return {"attempted": False, "reason": "insufficient_budget"}

    repair = {"attempted": True, "reason": "missing_reply"}
    try:
        tools.dispatch("call_api", {
            "app": "phone",
            "api": "send_text_message",
            "arguments": {"phone_number": goal.recipient, "message": ", ".join(goal.titles)},
        })
    except ToolError as error:
        repair["error"] = str(error)
    return repair
