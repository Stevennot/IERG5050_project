"""Plan and verify a Phone-to-CSV RSVP update using only public app reads."""

import csv
from dataclasses import dataclass
from io import StringIO
from pathlib import PurePosixPath
import re
import unicodedata
from typing import TYPE_CHECKING

from .react import ToolDispatch, ToolError
from .verification import PAGE_SIZE, ExecutionPlan, Verification, prepared_execution_plan, read_pages

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


TASK_IDS = frozenset({"b9c5c9a_1", "b9c5c9a_2", "b9c5c9a_3"})
REQUIRED_APPS = frozenset({"phone", "file_system"})
UPDATE_CSV = ("file_system", "update_file")
REUNION = re.compile(r"\breunion\b", re.I)
EVENT = re.compile(r"\b(?:party|get[ -]together)\b", re.I)
INVITE = re.compile(r"\b(?:invit\w*|join|come|coming|attend|make it|rsvp|having|throwing|hosting|see you)\b", re.I)
TENTATIVE = re.compile(
    r"\b(?:maybe|possibly|not sure|don't know|can't confirm|may not|might not|might come|might be able"
    r"|let you know|tentative|undecided)\b",
    re.I,
)
DECLINE = re.compile(
    r"\b(?:(?:can't|cannot|won't|will not|wouldn't|couldn't|unable to|not going to|not able to)"
    r" (?:be able to )?(?:be there|attend|join|come|make it)"
    r"|not coming|not attending|count me out|have to miss|have to pass|regret to decline)\b",
    re.I,
)
ACCEPT = re.compile(
    r"\b(?:i(?:'ll| will| can| am| plan to| intend to| would love to|'d love to|'m going to|'m able to"
    r"|'m planning to| would be happy to) (?:be there|be at (?:the )?(?:reunion|party)|come|attend|join|make it)"
    r"|i'm (?:in|coming|attending)|count me in|see you there|can't wait to (?:come|attend|join)"
    r"|looking forward to|would love to come|happy to join|confirmed)\b",
    re.I,
)
REPLY_LABELS = {
    "yes": {"yes", "y", "true", "1", "attending", "accepted", "coming", "confirmed"},
    "no": {"no", "n", "false", "0", "not attending", "declined", "not coming"},
    "maybe": {"maybe", "tentative", "undecided", "unsure", "unknown", "pending"},
}
LABEL_PAIRS = (("yes", "no"), ("y", "n"), ("true", "false"), ("1", "0"),
               ("attending", "not attending"), ("coming", "not coming"),
               ("accepted", "declined"), ("confirmed", "declined"))


@dataclass(frozen=True)
class RsvpGoal:
    path: str
    original: tuple[tuple[str, ...], ...]
    expected: tuple[tuple[str, ...], ...]
    status_column: int
    content: str
    reply_ids: tuple[int, ...]


def normalized(value: str) -> str:
    clean = unicodedata.normalize("NFKC", value).casefold().replace("_", " ")
    return " ".join(re.findall(r"\w+", clean))


def number(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def parse_csv(content: str) -> tuple[tuple[str, ...], ...]:
    try:
        rows = tuple(tuple(row) for row in csv.reader(StringIO(content.removeprefix("\ufeff"), newline=""), strict=True))
    except csv.Error as error:
        raise ToolError("The RSVP file is not valid CSV.") from error
    if not rows or len(rows[0]) < 2 or not any(rows[1:]) or any(
        row and len(row) != len(rows[0]) for row in rows[1:]
    ):
        raise ToolError("The RSVP CSV does not have a consistent header and row shape.")
    return rows


def index_of(headers: list[str], labels: set[str]) -> int | None:
    matches = [i for i, header in enumerate(headers) if header in labels]
    if len(matches) > 1:
        raise ToolError("The RSVP CSV contains ambiguous columns.")
    return matches[0] if matches else None


def csv_structure(rows: tuple[tuple[str, ...], ...]) -> tuple[int, str, tuple[int, ...], int | None]:
    headers = [normalized(header.partition("(")[0]) for header in rows[0]]
    status = index_of(headers, {
        "rsvp", "rsvp status", "rsvp response", "attending", "attendance", "coming", "coming or not",
        "can come", "will attend", "will come", "confirmed", "response", "reply", "status",
    })
    if status is None:
        raise ToolError("The CSV does not expose an RSVP column.")
    phone = index_of(headers, {"phone", "phone number", "mobile", "cell", "contact number", "number"})
    email = index_of(headers, {"email", "email address"})
    name = index_of(headers, {"name", "full name", "friend", "guest", "invitee", "person", "participant", "contact", "attendee"})
    first = index_of(headers, {"first name", "firstname", "first"})
    last = index_of(headers, {"last name", "lastname", "surname", "last"})
    invited = index_of(headers, {"invited", "is invited", "invitation sent"})
    if phone is not None:
        return status, "phone", (phone,), invited
    if email is not None:
        return status, "email", (email,), invited
    if name is not None:
        return status, "name", (name,), invited
    if first is not None:
        return status, "name", (first,) if last is None else (first, last), invited
    raise ToolError("The RSVP CSV does not identify its participants.")


def locate_csv(tools: "AppWorldTools", directory: str):
    paths = tools.read("file_system", "show_directory", directory_path=directory, substring=".csv", entry_type="files", recursive=False)
    csv_paths = [path for path in paths if PurePosixPath(path).suffix.casefold() == ".csv"]
    named = [path for path in csv_paths if re.search(r"rsvp|reunion|party|guest|attendance|invite", PurePosixPath(path).stem, re.I)]
    candidates = []
    for path in named or csv_paths:
        if tools.budget.max_app_calls - tools.budget.app_calls <= 3:
            raise ToolError("The API budget could not identify a unique RSVP file.")
        content = tools.read("file_system", "show_file", file_path=path)["content"]
        try:
            rows = parse_csv(content)
            structure = csv_structure(rows)
        except ToolError:
            continue
        candidates.append((path, content, rows, structure))
    if len(candidates) != 1:
        raise ToolError("The public directory and CSV headers did not identify one RSVP file.")
    return candidates[0]


def participant_rows(tools: "AppWorldTools", rows, field: str, columns: tuple[int, ...], invited: int | None) -> dict[str, int]:
    email_to_phone = {}
    if field == "email":
        for contact in read_pages(tools, "phone", "search_contacts"):
            email = contact["email"].casefold().strip()
            phone = number(contact["phone_number"])
            if email in email_to_phone and email_to_phone[email] != phone:
                raise ToolError("A CSV email matches multiple Phone contacts.")
            email_to_phone[email] = phone
    participants = {}
    for index, row in enumerate(rows[1:], start=1):
        if not row or invited is not None and row[invited].strip().casefold() not in REPLY_LABELS["yes"]:
            continue
        value = " ".join(row[col].strip() for col in columns).strip()
        if field == "email":
            value = email_to_phone.get(value.casefold(), "")
        else:
            value = number(value) if field == "phone" else normalized(value)
        if not value or value in participants:
            raise ToolError("A CSV participant is missing or ambiguous in Phone.")
        participants[value] = index
    return participants


def invitation(message: str, event: re.Pattern = REUNION) -> bool:
    return bool(event.search(message) and INVITE.search(message))


def reply_label(message: str) -> str | None:
    text = unicodedata.normalize("NFKC", message).replace("’", "'").casefold()
    if TENTATIVE.search(text):
        return "maybe"
    if DECLINE.search(text) or re.match(r"^\s*(?:no|nope|nah|sorry[, ]+no)\b", text):
        return "no"
    if ACCEPT.search(text) or re.match(r"^\s*(?:yes|yep|yeah|yup|absolutely|definitely|of course|sure|i can)\b", text):
        return "yes"
    return None


def latest_reply(messages: list[tuple[dict, bool]]) -> tuple[str, int] | None:
    current = None
    context = False
    event = REUNION if any(REUNION.search(row["message"]) for row, _ in messages) else EVENT
    for row, outgoing in sorted(messages, key=lambda item: (item[0]["sent_at"], item[0]["text_message_id"])):
        message = row["message"]
        if outgoing:
            if invitation(message, event):
                current = None
                context = True
            elif not event.search(message):
                context = False
            continue
        labelled = reply_label(message)
        if labelled is not None and (context or event.search(message)):
            current = labelled, row["text_message_id"]
            context = True
    return current


def collect_replies(tools: "AppWorldTools", participants: dict[str, int], field: str) -> dict[int, tuple[str, int]]:
    conversations: dict[int, list[tuple[dict, bool]]] = {index: [] for index in participants.values()}
    senders: dict[int, str] = {}
    boundaries: dict[int, str] = {}
    owner_number = number(tools.profile["phone_number"])
    for page_index in range(tools.budget.max_app_calls):
        if tools.budget.max_app_calls - tools.budget.app_calls <= 3:
            raise ToolError("The API budget could not establish the latest RSVP replies.")
        page = tools.read("phone", "search_text_messages", page_index=page_index, page_limit=PAGE_SIZE, sort_by="-created_at")
        for row in page:
            outgoing = number(row["sender"]["phone_number"]) == owner_number
            other = row["receiver"] if outgoing else row["sender"]
            phone = number(other["phone_number"])
            name = normalized(other["name"])
            key = phone if field in ("phone", "email") else name
            index = participants.get(key)
            if index is None and field == "name" and name:
                index = participants.get(name.split()[0])
            if index is None:
                continue
            if index in senders and senders[index] != phone:
                raise ToolError("Multiple Phone participants match the same CSV row.")
            senders[index] = phone
            conversations[index].append((row, outgoing))
            message = row["message"]
            if (outgoing and invitation(message)) or (
                not outgoing and REUNION.search(message) and reply_label(message) is not None
            ):
                boundaries.setdefault(index, row["sent_at"])
        if len(page) < PAGE_SIZE or (
            len(boundaries) == len(participants) and page[-1]["sent_at"] < min(boundaries.values())
        ):
            break
    return {index: reply for index, thread in conversations.items() if (reply := latest_reply(thread)) is not None}


def csv_labels(rows, status_column: int) -> dict[str, str]:
    annotation = re.search(r"\(([^)]+)\)", rows[0][status_column])
    if annotation:
        values = [part.strip() for part in re.split(r"[/,|]", annotation[1])]
        declared = {label: [v for v in values if v.casefold() in aliases] for label, aliases in REPLY_LABELS.items()}
        if all(len(declared[label]) == 1 for label in ("yes", "no")):
            return {label: options[0] for label, options in declared.items() if len(options) == 1}
    observed = {row[status_column].strip() for row in rows[1:] if row and row[status_column].strip()}
    known = {label: [value for value in observed if value.casefold() in values] for label, values in REPLY_LABELS.items()}
    if any(len(values) > 1 for values in known.values()):
        raise ToolError("The RSVP CSV has multiple formats for the same response.")
    forms = {label: values[0] for label, values in known.items() if values}
    pair = next(
        ((yes, no) for yes, no in LABEL_PAIRS if any(value.casefold() in (yes, no) for value in forms.values())),
        ("yes", "no"),
    )
    exemplar = next(iter(forms.values()), "")

    def style(value: str) -> str:
        if exemplar and exemplar.isupper():
            return value.upper()
        if exemplar and exemplar.islower():
            return value
        return value.capitalize()
    return {label: forms.get(label, style(value)) for label, value in zip(("yes", "no", "maybe"), (*pair, "maybe"))}


def prepare_rsvp(tools: "AppWorldTools", instruction: str) -> RsvpGoal:
    directories = re.findall(r'"(~/[^"\r\n]+/)"', instruction)
    if len(directories) != 1:
        raise ToolError("The instruction does not identify a single RSVP directory.")
    return resolve_rsvp(tools, directories[0])


def resolve_rsvp(tools: "AppWorldTools", directory: str) -> RsvpGoal:
    path, original, rows, (status, field, columns, invited) = locate_csv(tools, directory)
    participants = participant_rows(tools, rows, field, columns, invited)
    if not participants:
        raise ToolError("The RSVP CSV did not identify any invited participants.")
    replies = collect_replies(tools, participants, field)
    if not replies:
        raise ToolError("Phone did not provide a clear RSVP for this reunion.")
    labels = csv_labels(rows, status)
    updated = list(rows)
    for index, (label, _) in replies.items():
        if label not in labels:
            raise ToolError("A latest reply does not fit the RSVP values declared in the CSV.")
        row = rows[index]
        updated[index] = row[:status] + (labels[label],) + row[status + 1:]
    expected = tuple(updated)
    content = original
    if expected != rows:
        eol = "\r\n" if "\r\n" in original else "\n"
        buffer = StringIO(newline="")
        csv.writer(buffer, lineterminator=eol).writerows(expected)
        content = buffer.getvalue()
        if not original.endswith(("\n", "\r")):
            content = content.removesuffix(eol)
        if original.startswith("\ufeff"):
            content = "\ufeff" + content
    return RsvpGoal(path, rows, expected, status, content, tuple(sorted(message_id for _, message_id in replies.values())))


def compare_rsvp(goal: RsvpGoal, actual: tuple[tuple[str, ...], ...]) -> Verification:
    evidence = {
        "reply_ids": list(goal.reply_ids),
        "updated_rows": sum(a != b for a, b in zip(goal.original, goal.expected, strict=True)),
    }
    def protected(rows):
        return tuple(row[:goal.status_column] + row[goal.status_column + 1:] for row in rows[1:])

    if actual[0] != goal.original[0] or protected(actual) != protected(goal.original):
        return Verification("incomplete", "unexpected_rsvp_changes", "The CSV structure or unrelated data changed.", evidence)
    if actual != goal.expected:
        return Verification("incomplete", "missing_rsvp_update", "The CSV does not reflect all resolved latest RSVPs.", evidence, repairable=True)
    return Verification("verified", "rsvp_confirmed", "The CSV matches the latest resolved RSVPs and preserves the other data.", evidence)


def plan_rsvp(tools: "AppWorldTools", goal: RsvpGoal) -> ExecutionPlan:
    initial = compare_rsvp(goal, goal.original)
    return prepared_execution_plan(
        tools.budget.max_app_calls - tools.budget.app_calls,
        "StateGuard has resolved the RSVP changes from Phone and prepared the CSV update.",
        {"resolved_replies": len(goal.reply_ids), "planned_row_updates": initial.evidence["updated_rows"]},
        initial,
    )


def guard_rsvp_dispatch(tools: "AppWorldTools", goal: RsvpGoal | None) -> ToolDispatch:
    def dispatch(name: str, call: dict):
        if name == "call_api" and (call.get("app"), call.get("api")) == UPDATE_CSV:
            args = call.get("arguments")
            if goal is None or not isinstance(args, dict) or args.get("file_path") != goal.path or args.get("content") != goal.content:
                tools.block_action(*UPDATE_CSV, "unexpected_rsvp_update", "Only the prepared RSVP update is allowed.")
        return tools.dispatch(name, call)
    return dispatch


def verify_rsvp(tools: "AppWorldTools", goal: RsvpGoal) -> Verification:
    try:
        file = tools.read("file_system", "show_file", file_path=goal.path)
        return compare_rsvp(goal, parse_csv(file["content"]))
    except ToolError as error:
        return Verification("unverifiable", "readback_failed", str(error))


def repair_rsvp(tools: "AppWorldTools", goal: RsvpGoal, verification: Verification) -> dict:
    if tools.budget.max_app_calls - tools.budget.app_calls < 2:
        return {"attempted": False, "reason": "insufficient_budget"}
    result = {"attempted": True, "reason": verification.reason}
    try:
        tools.dispatch("call_api", {
            "app": "file_system", "api": "update_file",
            "arguments": {"file_path": goal.path, "content": goal.content},
        })
    except ToolError as error:
        result["error"] = str(error)
    return result

