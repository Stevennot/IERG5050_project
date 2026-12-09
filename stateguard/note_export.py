"""Check Simple Note exports against files in the AppWorld simulator."""

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING

from .appworld_tools import DirectoryNotFound
from .react import ApiBudgetExhausted, ToolDispatch, ToolError
from .verification import ExecutionPlan, Verification, prepared_execution_plan, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


TASK_IDS = frozenset({"6c2c621_1", "6c2c621_2", "6c2c621_3"})
REQUIRED_APPS = frozenset({"simple_note", "file_system"})
DIRECTORY_READBACK_CALLS = 1
CALLS_PER_NEW_FILE = 3
EXPORT_WRITES = frozenset({("file_system", "create_directory"), ("file_system", "create_file")})


@dataclass(frozen=True)
class ExportGoal:
    directory: str
    notes: dict[str, int]
    initial_files: frozenset[str]
    initial_directory_exists: bool = False
    initial_listing_app_calls: int | None = None
    source_digests: dict[int, str] = field(default_factory=dict)
    confirmed_files: set[str] = field(default_factory=set)


def listed_files(tools: "AppWorldTools", directory: str) -> tuple[bool, frozenset[str]]:
    try:
        paths = tools.read("file_system", "show_directory", directory_path=directory, entry_type="files", recursive=False)
    except DirectoryNotFound:
        return False, frozenset()
    return True, frozenset(PurePosixPath(path).name for path in paths)


def prepare_export(tools: "AppWorldTools", instruction: str) -> ExportGoal:
    match = re.search(r' to "(~/[^"]+/)" directory', instruction)
    if match is None:
        raise ToolError("The export directory is missing from the instruction.")
    directory = match[1]
    notes = {}
    for note in read_pages(tools, "simple_note", "search_notes"):
        name = re.sub(r"\s+", "_", note["title"]) + ".md"
        if not note["title"] or "/" in name or "\\" in name or name in notes:
            raise ToolError("The note titles do not map to distinct Markdown filenames.")
        notes[name] = note["note_id"]
    exists, initial_files = listed_files(tools, directory)
    return ExportGoal(
        directory, notes, initial_files, exists,
        initial_listing_app_calls=tools.budget.app_calls,
    )


def remaining_calls(tools: "AppWorldTools") -> int:
    return tools.budget.max_app_calls - tools.budget.app_calls


def initial_listing_is_current(tools: "AppWorldTools", goal: ExportGoal) -> bool:
    return goal.initial_listing_app_calls == tools.budget.app_calls


def contents_digest(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def read_source(tools: "AppWorldTools", goal: ExportGoal, note_id: int) -> str:
    content = tools.read("simple_note", "show_note", note_id=note_id).get("content")
    if not isinstance(content, str):
        raise ToolError("Simple Note did not return note content as text.")
    goal.source_digests[note_id] = contents_digest(content)
    return content


def plan_export(tools: "AppWorldTools", goal: ExportGoal) -> ExecutionPlan:
    missing_count = len(goal.notes.keys() - goal.initial_files)
    present_count = len(goal.notes) - missing_count
    initial_readback = 0 if initial_listing_is_current(tools, goal) else DIRECTORY_READBACK_CALLS
    readback = initial_readback + 2 * present_count
    directory_only = not goal.initial_directory_exists and not goal.notes
    followup = DIRECTORY_READBACK_CALLS if missing_count or directory_only else 0
    available = remaining_calls(tools)
    verified_files = min(missing_count, max(0, (available - readback - followup) // CALLS_PER_NEW_FILE))
    full_cost = readback + followup + CALLS_PER_NEW_FILE * missing_count + directory_only
    return prepared_execution_plan(
        available,
        f"StateGuard has prepared the export and can export and verify up to {verified_files} missing files.",
        {
            "expected_files": len(goal.notes),
            "missing_at_start": missing_count,
            "api_calls_available_after_prepare": available,
            "planned_verified_creates": verified_files,
            "minimum_api_calls_after_prepare_for_full_verified_export": full_cost,
            "full_verified_export_fits": full_cost <= available,
        },
    )


def guard_export_dispatch(tools: "AppWorldTools", goal: ExportGoal | None) -> ToolDispatch:
    def dispatch(name: str, call: dict):
        app, api = call.get("app"), call.get("api")
        arguments = call.get("arguments")
        if name != "call_api" or not isinstance(app, str) or not isinstance(api, str) or not isinstance(arguments, dict):
            return tools.dispatch(name, call)
        if (app, api) in EXPORT_WRITES:
            if goal is None:
                tools.block_action(app, api, "goal_unavailable", "The export goal could not be established.")
            if api == "create_directory":
                path = arguments.get("directory_path")
                if not isinstance(path, str) or PurePosixPath(path) != PurePosixPath(goal.directory):
                    tools.block_action(app, api, "export_path_mismatch", "That directory is outside the export goal.")
            else:
                path = arguments.get("file_path")
                target = PurePosixPath(path) if isinstance(path, str) else PurePosixPath()
                note_id = goal.notes.get(target.name)
                if target.parent != PurePosixPath(goal.directory) or note_id is None:
                    tools.block_action(app, api, "export_path_mismatch", "That file is outside the export goal.")
                if arguments.get("overwrite", False) is not False or target.name in goal.initial_files:
                    tools.block_action(app, api, "export_overwrite", "Existing files are preserved during this export.")
                content = arguments.get("content", "")
                if not isinstance(content, str) or goal.source_digests.get(note_id) != contents_digest(content):
                    tools.block_action(app, api, "export_source_mismatch", "The file content must match the corresponding source note.")
        result = tools.dispatch(name, call)
        if goal is not None and (app, api) == ("simple_note", "show_note") and isinstance(result, dict):
            note_id, content = result.get("note_id"), result.get("content")
            if note_id in goal.notes.values() and isinstance(content, str):
                goal.source_digests[note_id] = contents_digest(content)
        return result

    return dispatch


def verify_export(tools: "AppWorldTools", goal: ExportGoal) -> Verification:
    evidence = {
        "expected_file_count": len(goal.notes),
        "minimum_new_file_calls_from_initial_state": 2 * len(goal.notes.keys() - goal.initial_files),
    }
    try:
        reuse_listing = initial_listing_is_current(tools, goal)
        if reuse_listing:
            exists, files = goal.initial_directory_exists, goal.initial_files
        else:
            exists, files = listed_files(tools, goal.directory)
        missing = sorted(goal.notes.keys() - files)
        extras = sorted(files - goal.initial_files - goal.notes.keys())
        removed = sorted(goal.initial_files - files)
        evidence.update(
            missing_files=missing, unexpected_files=extras, removed_files=removed,
            reused_initial_listing=reuse_listing,
        )
        if extras or removed:
            return Verification("incomplete", "unexpected_file_changes", "The export changed files outside its intended set.", evidence)
        matching = goal.notes.keys() & files
        goal.confirmed_files.intersection_update(matching)
        pending = sorted(matching - goal.confirmed_files, key=lambda name: (goal.notes[name] not in goal.source_digests, name))
        mismatches = []
        reused_digests = 0
        for name in pending:
            note_id = goal.notes[name]
            source_known = note_id in goal.source_digests
            if remaining_calls(tools) < 1 + (not source_known):
                break
            if source_known:
                reused_digests += 1
            else:
                read_source(tools, goal, note_id)
            file = tools.read("file_system", "show_file", file_path=goal.directory + name)
            content = file.get("content")
            if not isinstance(content, str) or contents_digest(content) != goal.source_digests[note_id]:
                mismatches.append(name)
            else:
                goal.confirmed_files.add(name)
        unverified = sorted(matching - goal.confirmed_files - set(mismatches))
        evidence.update(
            content_checks=len(goal.confirmed_files) + len(mismatches),
            verified_file_count=len(goal.confirmed_files), unverified_files=unverified,
            mismatched_files=mismatches, reused_source_digests=reused_digests,
        )
    except ApiBudgetExhausted:
        return Verification(
            "unverifiable", "export_readback_budget",
            "The remaining API budget could not complete export verification.", evidence,
        )
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error), evidence)
    if mismatches:
        return Verification("incomplete", "export_content_mismatch", "An exported file differs from the source note.", evidence)
    if missing or not exists:
        return Verification("incomplete", "missing_exports", "Some notes or the destination directory are absent.", evidence, repairable=True)
    if unverified:
        return Verification("unverifiable", "export_content_budget", "The file list matches, but the remaining budget cannot check every file's content.", evidence)
    return Verification("verified", "note_exports_confirmed", "Every exported Markdown file matches its source note.", evidence)


def repair_export(tools: "AppWorldTools", goal: ExportGoal, verification: Verification) -> dict:
    missing = verification.evidence["missing_files"]
    readback = DIRECTORY_READBACK_CALLS + sum(
        1 + (goal.notes[name] not in goal.source_digests) for name in verification.evidence["unverified_files"]
    )
    available = remaining_calls(tools) - readback
    selected = missing[:max(0, available // CALLS_PER_NEW_FILE)]
    if (missing and not selected) or (not missing and available < 1):
        return {"attempted": False, "reason": "insufficient_budget"}
    result = {"attempted": True, "reason": verification.reason, "created_count": 0, "planned_creates": len(selected)}
    try:
        if not missing:
            tools.dispatch("call_api", {
                "app": "file_system", "api": "create_directory",
                "arguments": {"directory_path": goal.directory, "recursive": True},
            })
        for name in selected:
            content = read_source(tools, goal, goal.notes[name])
            tools.dispatch("call_api", {
                "app": "file_system", "api": "create_file",
                "arguments": {"file_path": goal.directory + name, "content": content, "overwrite": False},
            })
            result["created_count"] += 1
    except ToolError as error:
        result["error"] = str(error)
    return result
