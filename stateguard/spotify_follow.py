"""Check and repair additive Spotify follow requests using the user's likes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .react import ToolError
from .verification import PAGE_SIZE, Verification, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


TASK_IDS = frozenset({"aa8502b_1", "aa8502b_3", "d4e9306_1", "d4e9306_2", "d4e9306_3"})
REQUIRED_APPS = frozenset({"spotify"})


@dataclass(frozen=True)
class FollowGoal:
    required_ids: frozenset[int]
    initial_ids: frozenset[int]


def following_ids(tools: AppWorldTools) -> frozenset[int]:
    return frozenset(row["artist_id"] for row in read_pages(tools, "spotify", "show_following_artists"))


def prepare_follow_goal(tools: AppWorldTools, instruction: str) -> FollowGoal:
    sources = ["show_liked_songs"]
    if "songs and albums" in instruction.casefold():
        sources.append("show_liked_albums")
    required = frozenset(
        artist["id"] for source in sources
        for item in read_pages(tools, "spotify", source)
        for artist in item["artists"]
    )
    return FollowGoal(required, following_ids(tools))


def verify_follows(tools: AppWorldTools, goal: FollowGoal) -> Verification:
    evidence = {"required_artist_ids": sorted(goal.required_ids), "initial_artist_ids": sorted(goal.initial_ids)}
    try:
        observed = following_ids(tools)
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error), evidence)

    missing = goal.required_ids - observed
    lost = goal.initial_ids - observed
    extra = observed - (goal.required_ids | goal.initial_ids)
    evidence.update(
        observed_artist_ids=sorted(observed), missing_artist_ids=sorted(missing),
        lost_artist_ids=sorted(lost), unexpected_artist_ids=sorted(extra),
    )
    if lost or extra:
        return Verification(
            "incomplete", "unexpected_follow_changes", "The followed-artist list has unrelated changes.", evidence,
        )
    if missing:
        return Verification(
            "incomplete", "missing_follows", f"{len(missing)} requested artists are still unfollowed.",
            evidence, repairable=True,
        )
    return Verification(
        "verified", "follows_confirmed", "The followed-artist list matches the requested changes.", evidence,
    )


def repair_missing_follows(tools: AppWorldTools, _goal: FollowGoal, verification: Verification) -> dict:
    if not verification.repairable:
        return {"attempted": False, "reason": verification.reason}
    missing = verification.evidence["missing_artist_ids"]
    expected_count = len(verification.evidence["observed_artist_ids"]) + len(missing)
    pages_after_repair = expected_count // PAGE_SIZE + 1
    if tools.budget.max_app_calls - tools.budget.app_calls < len(missing) + pages_after_repair:
        return {"attempted": False, "reason": "insufficient_budget"}

    errors = []
    for artist_id in missing:
        try:
            tools.dispatch("call_api", {
                "app": "spotify", "api": "follow_artist", "arguments": {"artist_id": artist_id},
            })
        except ToolError as error:
            errors.append({"artist_id": artist_id, "error": str(error)})
    return {"attempted": True, "reason": "missing_follows", "artist_ids": missing, "errors": errors}
