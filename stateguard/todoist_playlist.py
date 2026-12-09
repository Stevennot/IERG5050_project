"""Verify a travel playlist before closing its Todoist task."""

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from .phone_venmo import RELATIONSHIPS, remaining_calls
from .react import ToolDispatch, ToolError
from .verification import PAGE_SIZE, ExecutionPlan, Verification, prepared_execution_plan, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppOperation, AppWorldTools


TASK_IDS = frozenset({"986aa4e_1", "986aa4e_2", "986aa4e_3"})
REQUIRED_APPS = frozenset({"todoist", "spotify", "phone"})
ADD_TRACK = ("spotify", "add_song_to_playlist")
REMOVE_TRACK = ("spotify", "remove_song_from_playlist")
POST_COMMENT = ("todoist", "post_task_comment")
COMPLETE_TASK = ("todoist", "update_task")
WRITES = frozenset({ADD_TRACK, REMOVE_TRACK, POST_COMMENT, COMPLETE_TASK})
TRIP = re.compile(r"\btrip to (.+?) with (?:some of )?my ([^.!?]+)", re.IGNORECASE)
RECEIPT = re.compile(r'\bleave a final comment,?\s+"([^"\r\n]+)"', re.IGNORECASE)
PLAYLIST_LINK = re.compile(r"https://spotify\.com/playlists/(\d+)\b")
SUGGESTION = re.compile(r"\s*(add|remove)\s*=>\s*(.+)\s+by\s+(.+?)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class PlaylistGoal:
    task_id: int
    playlist_id: int
    owner: str
    receipt: str
    initial_comments: dict[int, tuple[str, str]]
    initial_tracks: frozenset[int]
    additions: frozenset[int]
    removals: frozenset[int]

    @property
    def expected_tracks(self) -> frozenset[int]:
        return (self.initial_tracks | self.additions) - self.removals

    @property
    def final_comment_pages(self) -> int:
        return (len(self.initial_comments) + 1) // PAGE_SIZE + 1


def contains_phrase(text: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE) is not None


def find_project(tools: "AppWorldTools", destination: str, party: str) -> dict:
    projects = list(read_pages(tools, "todoist", "show_projects", is_archived=False))
    travel = [
        project for project in projects
        if contains_phrase(project["name"], destination) or re.search(r"\b(?:trip|travel)\b", project["name"], re.I)
    ]
    for hint in (destination, party):
        labeled = [project for project in travel if contains_phrase(project["name"], hint)]
        if len(labeled) == 1:
            return labeled[0]
    if len(travel) == 1:
        return travel[0]
    if len(travel) > 1 and party in RELATIONSHIPS:
        contacts = set()
        for relationship in sorted(RELATIONSHIPS[party]):
            contacts.update(
                row["email"].casefold() for row in read_pages(tools, "phone", "search_contacts", relationship=relationship)
                if row["email"] and relationship in (value.casefold() for value in row["relationships"])
            )
        owner = tools.profile["email"].casefold()
        related = []
        for project in travel:
            collaborators = {person["email"].casefold() for person in project["collaborators"]} - {owner}
            if collaborators and collaborators <= contacts:
                related.append(project)
        if len(related) == 1:
            return related[0]
    raise ToolError("The Todoist travel project could not be identified uniquely.")


def check_trip_label(label: str, destination: str, party: str) -> None:
    """Reject contradictory explicit labels; numbered and unstructured titles supply no such evidence."""
    match = re.fullmatch(r"(?:trip planning\s*\||travel plan for)\s*(.+)", label.strip(), re.I)
    if match is None:
        return
    value = match[1].strip().casefold()
    expected = party if value in RELATIONSHIPS else destination
    if value != expected.strip().casefold():
        raise ToolError("A public trip label conflicts with the requested destination or companions.")


def read_comments(tools: "AppWorldTools", task_id: int) -> dict[int, tuple[str, str]]:
    return {
        row["task_comment_id"]: (row["user"]["email"].casefold(), row["content"])
        for row in read_pages(tools, "todoist", "show_task_comments", task_id=task_id)
    }


def read_tracks(tools: "AppWorldTools", playlist_id: int, owner: str, *, trip: tuple[str, str] | None = None) -> frozenset[int]:
    playlist = tools.read("spotify", "show_playlist", playlist_id=playlist_id)
    if trip is not None:
        check_trip_label(playlist.get("title", ""), *trip)
    songs = frozenset(row["id"] for row in playlist["songs"])
    if playlist["owner"]["email"].casefold() != owner or len(songs) != len(playlist["songs"]):
        raise ToolError("Spotify did not return a unique set of tracks in the user's playlist.")
    return songs


def resolve_suggestions(tools: "AppWorldTools", comments: list[str], tracks: frozenset[int]) -> tuple[frozenset[int], frozenset[int]]:
    suggestions = {}
    for comment in comments:
        for line in comment.splitlines():
            if not re.match(r"\s*(?:add|remove)\s*=>", line, re.I):
                continue
            match = SUGGESTION.fullmatch(line)
            if match is None:
                raise ToolError("A playlist suggestion is missing a track title or artist.")
            action, title, artists = match.groups()
            key = title.strip().casefold(), frozenset(name.strip().casefold() for name in artists.split(","))
            action = action.casefold()
            if key in suggestions and suggestions[key][0] != action:
                raise ToolError("The same track has conflicting playlist suggestions.")
            suggestions[key] = action, title.strip()
    if not suggestions:
        raise ToolError("No supported playlist edits were found in the linked task comments.")

    changes = {"add": set(), "remove": set()}
    for (title_key, artists), (action, title) in suggestions.items():
        songs = tools.read("spotify", "search_songs", query=title, page_limit=PAGE_SIZE)
        matches = {
            song["song_id"] for song in songs
            if song["title"].strip().casefold() == title_key
            and frozenset(artist["name"].strip().casefold() for artist in song["artists"]) == artists
        }
        present = matches & tracks
        if present:
            matches = present
        if len(matches) != 1:
            raise ToolError("A suggested track could not be matched to one Spotify recording.")
        changes[action].update(matches)
    if changes["add"] & changes["remove"]:
        raise ToolError("Resolved Spotify recordings have conflicting playlist suggestions.")
    return frozenset(changes["add"]), frozenset(changes["remove"])


def prepare_playlist(tools: "AppWorldTools", instruction: str) -> PlaylistGoal:
    trip, receipt = TRIP.search(instruction), RECEIPT.search(instruction)
    if trip is None or receipt is None:
        raise ToolError("The instruction does not identify a trip and an explicit final comment.")
    destination, party = trip.groups()
    return resolve_playlist(tools, destination, party, receipt[1])


def resolve_playlist(tools: "AppWorldTools", destination: str, party: str, final_comment: str) -> PlaylistGoal:
    project = find_project(tools, destination.strip(), party.strip().casefold())
    check_trip_label(project["name"], destination, party)
    listing = tools.read("todoist", "show_tasks", project_id=project["project_id"], is_completed=False)
    tasks = [*listing["no_section_tasks"], *(row for section in listing["sections"] for row in section["tasks"])]
    owner = tools.profile["email"].casefold()
    linked_tasks = []
    for row in tasks:
        if not re.search(r"\b(?:playlist|spotify|music)\b", row["title"], re.I):
            continue
        comments = read_comments(tools, row["task_id"])
        links = {int(link) for author, content in comments.values() if author == owner for link in PLAYLIST_LINK.findall(content)}
        if len(links) == 1:
            linked_tasks.append((row["task_id"], links.pop(), comments))
    if len(linked_tasks) != 1:
        raise ToolError("The project does not contain a unique task with a playlist linked by the user.")

    task_id, playlist_id, comments = linked_tasks[0]
    tracks = read_tracks(tools, playlist_id, owner, trip=(destination, party))
    # AppWorld can attribute imported suggestions to the user. The explicit edit
    # lines on the uniquely linked task are the input authorized by the instruction.
    adds, removes = resolve_suggestions(tools, [body for _, body in comments.values()], tracks)
    return PlaylistGoal(task_id, playlist_id, owner, final_comment, comments, tracks, adds, removes)


def comment_status(goal: PlaylistGoal, comments: dict[int, tuple[str, str]]) -> tuple[int, bool]:
    new = [value for key, value in comments.items() if key not in goal.initial_comments]
    receipts = new.count((goal.owner, goal.receipt))
    changed = any(comments.get(key) != value for key, value in goal.initial_comments.items())
    return receipts, changed or len(new) != receipts or receipts > 1


def compare_playlist(
    goal: PlaylistGoal, tracks: frozenset[int], comments: dict[int, tuple[str, str]], completed: bool,
) -> Verification:
    receipts, comment_conflict = comment_status(goal, comments)
    additions = goal.additions - tracks
    removals = goal.removals & tracks
    evidence = {
        "missing_additions": sorted(additions), "remaining_removals": sorted(removals),
        "expected_tracks": len(goal.expected_tracks), "observed_tracks": len(tracks),
        "receipt_count": receipts, "task_complete": completed,
    }
    if (goal.expected_tracks - tracks - additions) or (tracks - goal.expected_tracks - removals) or comment_conflict:
        return Verification("incomplete", "unexpected_playlist_or_comment_changes", "The playlist or comments have unrelated changes.", evidence)
    if completed and (additions or removals or receipts != 1):
        return Verification("incomplete", "todoist_completed_prematurely", "Todoist is complete while the playlist or comment is still incomplete.", evidence)
    if additions or removals or not completed:
        return Verification("incomplete", "playlist_work_pending", "The playlist updates or Todoist follow-up are pending.", evidence, repairable=True)
    return Verification("verified", "playlist_and_todoist_confirmed", "The requested playlist, final comment, and completion are verified.", evidence)


def verify_playlist(tools: "AppWorldTools", goal: PlaylistGoal) -> Verification:
    try:
        tracks = read_tracks(tools, goal.playlist_id, goal.owner)
        comments = read_comments(tools, goal.task_id)
        task = tools.read("todoist", "show_task", task_id=goal.task_id)
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error))
    return compare_playlist(goal, tracks, comments, task["is_completed"])


def plan_playlist(tools: "AppWorldTools", goal: PlaylistGoal) -> ExecutionPlan:
    initial = compare_playlist(goal, goal.initial_tracks, goal.initial_comments, completed=False)
    return prepared_execution_plan(
        remaining_calls(tools),
        "StateGuard prepared the owned Spotify playlist edits and the Todoist follow-up.",
        {"planned_additions": len(initial.evidence["missing_additions"]), "planned_removals": len(initial.evidence["remaining_removals"])},
        initial,
    )


def write(dispatch: ToolDispatch, operation: "AppOperation", **arguments) -> None:
    app, api = operation
    dispatch("call_api", {"app": app, "api": api, "arguments": arguments})


def guard_playlist_dispatch(tools: "AppWorldTools", goal: PlaylistGoal | None) -> ToolDispatch:
    seen = set()

    def dispatch(name: str, call: dict):
        operation = call.get("app"), call.get("api")
        if name != "call_api" or operation not in (ADD_TRACK, REMOVE_TRACK, POST_COMMENT, COMPLETE_TASK):
            return tools.dispatch(name, call)
        args = call.get("arguments")
        if goal is None or not isinstance(args, dict):
            tools.block_action(*operation, "missing_playlist_goal", "A prepared playlist goal is required for this write.")

        if operation in (ADD_TRACK, REMOVE_TRACK):
            track = args.get("song_id")
            allowed = goal.additions - goal.initial_tracks if operation == ADD_TRACK else goal.removals & goal.initial_tracks
            valid = type(track) is int and track in allowed and args == {"playlist_id": goal.playlist_id, "song_id": track}
        else:
            track = None
            allowed_args = {"task_id": goal.task_id, "content": goal.receipt} if operation == POST_COMMENT else {"task_id": goal.task_id, "is_completed": True}
            valid = args == allowed_args and (operation != COMPLETE_TASK or args["is_completed"] is True)
        if not valid or (operation, track) in seen:
            tools.block_action(*operation, "unexpected_playlist_write", "This write is outside the prepared playlist update or has already been attempted.")
        if operation in (POST_COMMENT, COMPLETE_TASK):
            if read_tracks(tools, goal.playlist_id, goal.owner) != goal.expected_tracks:
                tools.block_action(*operation, "playlist_not_verified", "Verify the complete Spotify update before changing Todoist.")
            receipts, conflict = comment_status(goal, read_comments(tools, goal.task_id))
            if conflict or receipts != (1 if operation == COMPLETE_TASK else 0):
                tools.block_action(*operation, "unexpected_receipt_state", "The required Todoist comment state is not confirmed.")
        seen.add((operation, track))
        return tools.dispatch(name, call)

    return dispatch


def repair_playlist(tools: "AppWorldTools", goal: PlaylistGoal, verification: Verification) -> dict:
    if not verification.repairable:
        return {"attempted": False, "reason": verification.reason}
    evidence = verification.evidence
    needs_comment = evidence["receipt_count"] == 0
    edits = [(ADD_TRACK, track) for track in evidence["missing_additions"]]
    edits.extend((REMOVE_TRACK, track) for track in evidence["remaining_removals"])
    # Verify Spotify before the Todoist writes, confirm the comment before closing,
    # and reserve a final independent read of the playlist, comments, and task.
    minimum = len(edits) + 1 + needs_comment + goal.final_comment_pages + 1 + 2 + goal.final_comment_pages
    if remaining_calls(tools) < minimum:
        return {"attempted": False, "reason": "insufficient_budget", "required_api_calls": minimum}

    result = {"attempted": False, "reason": verification.reason}
    try:
        for operation, track in edits:
            result["attempted"] = True
            write(tools.dispatch, operation, playlist_id=goal.playlist_id, song_id=track)
        if read_tracks(tools, goal.playlist_id, goal.owner) != goal.expected_tracks:
            return {**result, "reason": "playlist_not_verified"}
        if needs_comment:
            result["attempted"] = True
            write(tools.dispatch, POST_COMMENT, task_id=goal.task_id, content=goal.receipt)
        if comment_status(goal, read_comments(tools, goal.task_id)) != (1, False):
            return {**result, "reason": "receipt_not_verified"}
        result["attempted"] = True
        write(tools.dispatch, COMPLETE_TASK, task_id=goal.task_id, is_completed=True)
    except ToolError as error:
        result["error"] = str(error)
    return result


