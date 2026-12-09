"""Run task-specific AppWorld verification through a shared LangGraph workflow."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import birthday_payment, dinner_requests, movie_reply, note_export, phone_venmo, rsvp, spotify_follow, todoist_playlist, venmo_friends
from .appworld_tools import AppOperation, AppWorldTools
from .notifications import notify_requester
from .react import CompletionProposal, ToolDispatch, ToolError
from .verification import ExecutionPlan, Verification
from .workflow_bridge import WorkflowError, run_langgraph


@dataclass(frozen=True)
class Recipe[GoalT]:
    name: str
    required_apps: frozenset[str]
    prepare: Callable[[AppWorldTools, str], GoalT]
    verify: Callable[[AppWorldTools, GoalT], Verification]
    repair: Callable[[AppWorldTools, GoalT, Verification], dict]
    guard_dispatch: Callable[[AppWorldTools, GoalT | None], ToolDispatch] | None = None
    allowed_writes: frozenset[AppOperation] | None = None
    reusable_reads: frozenset[AppOperation] = frozenset()
    verification_api_reserve: int = 0
    prepare_plan: Callable[[AppWorldTools, GoalT], ExecutionPlan] | None = None


MOVIE_REPLY = Recipe(
    "movie_reply", movie_reply.REQUIRED_APPS, movie_reply.prepare_reply_goal,
    movie_reply.verify_reply, movie_reply.repair_missing_reply,
)
SPOTIFY_FOLLOW = Recipe(
    "spotify_follow", spotify_follow.REQUIRED_APPS, spotify_follow.prepare_follow_goal,
    spotify_follow.verify_follows, spotify_follow.repair_missing_follows,
)
DINNER_REQUESTS = Recipe(
    "dinner_requests", dinner_requests.REQUIRED_APPS, dinner_requests.prepare_dinner_goal,
    dinner_requests.verify_dinner_requests, dinner_requests.repair_dinner_requests,
)
PHONE_NUMBER_PAYMENT = Recipe(
    "phone_number_payment", phone_venmo.REQUIRED_APPS, phone_venmo.prepare_payment,
    phone_venmo.verify_payment, phone_venmo.repair_payment, phone_venmo.guard_payment_dispatch,
    allowed_writes=frozenset({phone_venmo.SEND_PAYMENT}),
    reusable_reads=phone_venmo.PAYMENT_REUSABLE_READS,
    prepare_plan=phone_venmo.plan_phone_payment,
)
GROCERY_REIMBURSEMENT = Recipe(
    "grocery_reimbursement", phone_venmo.REQUIRED_APPS, phone_venmo.prepare_groceries,
    phone_venmo.verify_payment, phone_venmo.repair_payment, phone_venmo.guard_payment_dispatch,
    allowed_writes=phone_venmo.PAYMENT_AND_RECEIPT,
    verification_api_reserve=2,
    reusable_reads=phone_venmo.PAYMENT_REUSABLE_READS,
)
VENMO_INVITATIONS = Recipe(
    "venmo_invitations", phone_venmo.REQUIRED_APPS, phone_venmo.prepare_invitations,
    phone_venmo.verify_invitations, phone_venmo.repair_invitations, phone_venmo.guard_invitation_dispatch,
    allowed_writes=frozenset({phone_venmo.SEND_TEXT}),
    prepare_plan=phone_venmo.plan_invitations,
)
NOTE_EXPORT = Recipe(
    "note_export", note_export.REQUIRED_APPS, note_export.prepare_export,
    note_export.verify_export, note_export.repair_export, note_export.guard_export_dispatch,
    allowed_writes=note_export.EXPORT_WRITES,
    verification_api_reserve=note_export.DIRECTORY_READBACK_CALLS,
    prepare_plan=note_export.plan_export,
)
BIRTHDAY_PAYMENT = Recipe(
    "birthday_payment", phone_venmo.REQUIRED_APPS, birthday_payment.prepare_birthday_payment,
    phone_venmo.verify_payment, birthday_payment.repair_birthday_payment, phone_venmo.guard_payment_dispatch,
    allowed_writes=phone_venmo.PAYMENT_AND_RECEIPT,
    verification_api_reserve=2,
    reusable_reads=phone_venmo.PAYMENT_REUSABLE_READS,
)
VENMO_FRIENDS = Recipe(
    "venmo_friends", venmo_friends.REQUIRED_APPS, venmo_friends.prepare_friends,
    venmo_friends.verify_friends, venmo_friends.repair_friends, venmo_friends.guard_friend_dispatch,
    allowed_writes=frozenset({("venmo", "add_friend")}),
)
RSVP = Recipe(
    "rsvp", rsvp.REQUIRED_APPS, rsvp.prepare_rsvp, rsvp.verify_rsvp, rsvp.repair_rsvp, rsvp.guard_rsvp_dispatch,
    allowed_writes=frozenset({rsvp.UPDATE_CSV}),
    verification_api_reserve=1,
    prepare_plan=rsvp.plan_rsvp,
)
TODOIST_PLAYLIST = Recipe(
    "todoist_playlist", todoist_playlist.REQUIRED_APPS, todoist_playlist.prepare_playlist,
    todoist_playlist.verify_playlist, todoist_playlist.repair_playlist, todoist_playlist.guard_playlist_dispatch,
    allowed_writes=todoist_playlist.WRITES,
    verification_api_reserve=3,
    prepare_plan=todoist_playlist.plan_playlist,
)
RECIPES: dict[str, Recipe[Any]] = {
    **dict.fromkeys(movie_reply.TASK_IDS, MOVIE_REPLY),
    **dict.fromkeys(spotify_follow.TASK_IDS, SPOTIFY_FOLLOW),
    **dict.fromkeys(dinner_requests.TASK_IDS, DINNER_REQUESTS),
    **dict.fromkeys(phone_venmo.NUMBER_PAYMENT_IDS, PHONE_NUMBER_PAYMENT),
    **dict.fromkeys(phone_venmo.GROCERY_IDS, GROCERY_REIMBURSEMENT),
    **dict.fromkeys(phone_venmo.INVITATION_IDS, VENMO_INVITATIONS),
    **dict.fromkeys(note_export.TASK_IDS, NOTE_EXPORT),
    **dict.fromkeys(birthday_payment.TASK_IDS, BIRTHDAY_PAYMENT),
    **dict.fromkeys(venmo_friends.TASK_IDS, VENMO_FRIENDS),
    **dict.fromkeys(rsvp.TASK_IDS, RSVP),
    **dict.fromkeys(todoist_playlist.TASK_IDS, TODOIST_PLAYLIST),
}


class VerificationWorkflow[GoalT]:
    def __init__(
        self, recipe: Recipe[GoalT], tools: AppWorldTools, instruction: str,
        execute_react: Callable[[ToolDispatch, str | None], CompletionProposal],
        *,
        repair_enabled: bool = False,
    ):
        self.recipe = recipe
        self.tools = tools
        self.instruction = instruction
        self.execute_react = execute_react
        self.repair_enabled = repair_enabled
        self.goal: GoalT | None = None
        self.execution_plan: ExecutionPlan | None = None
        self.prepared_app_calls: int | None = None
        self.used_prepared_verification = False
        self.planned_execution: dict | None = None
        self.executor_claim: CompletionProposal | None = None
        self.verification: Verification | None = None
        self.initial_verification: Verification | None = None
        self.repair_log: dict | None = None

    def prepare(self) -> dict:
        try:
            self.goal = self.recipe.prepare(self.tools, self.instruction)
            self.prepared_app_calls = self.tools.budget.app_calls
            if self.repair_enabled and self.recipe.prepare_plan:
                self.execution_plan = self.recipe.prepare_plan(self.tools, self.goal)
        except ToolError as error:
            self.verification = Verification("unverifiable", "goal_preparation_failed", str(error))
            return {"route": "stop"}
        return {"route": "execute_plan" if self.execution_plan else "execute"}

    def execute_plan(self) -> dict:
        if self.goal is None or self.execution_plan is None:
            raise WorkflowError("Planned execution requires a prepared goal and plan.")
        prepared = self.execution_plan.prepared_verification
        if prepared is not None and self.prepared_app_calls == self.tools.budget.app_calls:
            before = prepared
            self.used_prepared_verification = True
        else:
            before = self.recipe.verify(self.tools, self.goal)
        if before.repairable:
            self.planned_execution = self.recipe.repair(self.tools, self.goal, before)
        else:
            self.planned_execution = {"attempted": False, "reason": before.reason}
        if not self.planned_execution["attempted"]:
            self.verification = before
        return {}

    def execute(self) -> dict:
        if self.goal is None:
            raise WorkflowError("Execution requires a prepared goal.")
        dispatch = self.tools.dispatch
        if self.recipe.guard_dispatch:
            dispatch = self.recipe.guard_dispatch(self.tools, self.goal)
        budget = self.tools.budget
        total_limit = budget.max_app_calls
        reserve = self.recipe.verification_api_reserve
        if reserve:
            budget.max_app_calls = max(budget.app_calls, total_limit - reserve)
        try:
            self.executor_claim = self.execute_react(dispatch, None)
        finally:
            budget.max_app_calls = total_limit
        return {}

    def verify(self) -> dict:
        unexpected = self.tools.unexpected_successful_writes()
        if unexpected:
            self.verification = Verification(
                "incomplete", "unexpected_writes", "The task made changes outside its allowed operations.",
                {"unexpected_writes": unexpected},
            )
        elif self.goal is not None:
            # A plan that did no work already checked the current state. Every
            # attempted write, including an uncertain one, needs a fresh read.
            if not self.planned_execution or self.planned_execution["attempted"]:
                self.verification = self.recipe.verify(self.tools, self.goal)
        if self.verification is None:
            raise WorkflowError("Verification ran before goal preparation.")
        if self.initial_verification is None:
            self.initial_verification = self.verification
        allow_repair = self.verification.repairable
        if self.planned_execution:
            allow_repair = allow_repair and self.planned_execution["attempted"] and "error" not in self.planned_execution
        return {"repairable": allow_repair}

    def repair(self) -> dict:
        if self.goal is None or self.verification is None:
            raise WorkflowError("Repair ran before the task could be verified.")
        self.repair_log = self.recipe.repair(self.tools, self.goal, self.verification)
        return {"repair_attempted": self.repair_log["attempted"]}


def run_verification[GoalT](
    recipe: Recipe[GoalT],
    tools: AppWorldTools,
    instruction: str,
    execute_react: Callable[[ToolDispatch, str | None], CompletionProposal],
    interpreter: Path,
    *,
    repair: bool,
) -> tuple[CompletionProposal, dict]:
    run = VerificationWorkflow(recipe, tools, instruction, execute_react, repair_enabled=repair)
    steps: list[str] = []
    graph = {"engine": "langgraph", "steps": steps}
    callbacks = {"prepare": run.prepare, "execute": run.execute, "verify": run.verify}
    if repair:
        callbacks.update(execute_plan=run.execute_plan, repair=run.repair, reverify=run.verify)
    try:
        graph["version"] = run_langgraph(
            interpreter,
            callbacks,
            repair_enabled=repair,
            completed_steps=steps,
        )
        verification = run.verification
        if verification is None:
            raise WorkflowError("The LangGraph worker finished without a task outcome.")
        stopped_at_prepare = steps == ["prepare"] and verification.reason == "goal_preparation_failed"
        if not stopped_at_prepare and ("verify" not in steps or (run.executor_claim is None and run.planned_execution is None)):
            raise WorkflowError("The LangGraph worker finished without executing and verifying the task.")
    except WorkflowError as error:
        graph["error"] = str(error)
        evidence = run.verification.evidence if run.verification is not None else {}
        verification = Verification("unverifiable", "workflow_error", str(error), evidence)

    claim = CompletionProposal(
        verification.status == "verified", verification.summary, verification.status
    )
    details = {"verification_recipe": recipe.name, "verification": asdict(verification), "workflow": graph}
    if isinstance(run.goal, phone_venmo.PaymentGoal):
        notice = notify_requester(verification, tools.events)
        if notice:
            details["notification"] = notice
    if run.execution_plan:
        details["execution_plan"] = {
            **run.execution_plan.evidence,
            "used_prepared_verification": run.used_prepared_verification,
        }
    if run.planned_execution is not None:
        details["planned_execution"] = run.planned_execution
    if tools.blocked_actions:
        details["blocked_actions"] = tools.blocked_actions
    if tools.reused_reads:
        details["reused_reads"] = tools.reused_reads
    if run.executor_claim is not None:
        details["executor_claim"] = asdict(run.executor_claim)
    if repair:
        details["repair"] = run.repair_log or {"attempted": False, "reason": verification.reason}
        if run.initial_verification is not None:
            details["initial_verification"] = asdict(run.initial_verification)
    return claim, details
