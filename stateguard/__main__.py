"""Run ReAct on one AppWorld task, with optional completion verification."""

import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from uuid import uuid4

from appworld import AppWorld, evaluate_tasks, load_task_ids, update_root
import httpx

from .appworld_tools import AppWorldTools, persist_result
from .model import OpenAIModel
from .movie_reply import TASK_ID
from .react import CompletionProposal, RunBudget, ToolDispatch, run_react
from .verification_flow import MOVIE_REPLY, RECIPES, run_verification
from .workflow_bridge import graph_python


def run_experiment(
    root: Path,
    task_id: str,
    apps: list[str],
    model: OpenAIModel | None,
    budget: RunBudget,
    *,
    verify: bool = False,
    repair: bool = False,
) -> dict:
    verify = verify or repair
    recipe = RECIPES.get(task_id) if verify else None
    if verify:
        if recipe is None:
            raise ValueError(f"No verification recipe for {task_id}. See README.md for supported tasks.")
        if not recipe.required_apps.issubset(apps):
            raise ValueError(f"Verification for {task_id} requires: {', '.join(sorted(recipe.required_apps))}.")
    if model is None and not (repair and recipe and recipe.prepare_plan):
        raise ValueError("This task requires a configured ReAct model.")
    update_root(str(root))
    mode = "repair" if repair else ("verify" if verify else "baseline")
    prefix = "react" if mode == "baseline" else mode
    name = f"stateguard_{prefix}_{uuid4().hex[:12]}"
    with AppWorld(
        task_id=task_id,
        experiment_name=name,
        load_ground_truth=False,
        timeout_seconds=None,
    ) as world:
        recipe_options = (
            {"allowed_writes": recipe.allowed_writes, "reusable_reads": recipe.reusable_reads} if recipe else {}
        )
        tools = AppWorldTools(world, apps, budget, **recipe_options)

        def execute_react(dispatch: ToolDispatch, guidance: str | None = None) -> CompletionProposal:
            if model is None:
                raise RuntimeError("ReAct was requested for a model-free planned execution.")
            return run_react(
                model,
                dispatch,
                instruction=world.task.instruction,
                task_time=world.task.datetime.isoformat(),
                apps=apps,
                budget=budget,
                execution_guidance=guidance,
            )

        details = {}
        if recipe is None:
            final_claim = execute_react(tools.dispatch)
        else:
            final_claim, details = run_verification(
                recipe, tools, world.task.instruction, execute_react, graph_python(), repair=repair,
            )
        # Every registered recipe requests an app change. Both arms submit status only.
        if task_id in RECIPES and final_claim.answer is not None:
            details.setdefault("executor_claim", asdict(final_claim))
            final_claim = replace(final_claim, answer=None)
        persist_result(world, final_claim)

    grade = evaluate_tasks([task_id], experiment_name=name)["individual"][task_id]
    summary = {
        "task_id": task_id,
        "experiment": name,
        "mode": mode,
        "model": model.model if model else None,
        "api_mode": model.api_mode if model else None,
        "reasoning_effort": model.reasoning_effort if model else None,
        "apps": apps,
        "claim": asdict(final_claim),
        "usage": asdict(budget),
        "official_pass": grade["success"],
        "official_checks_passed": len(grade["passes"]),
        "official_checks_total": len(grade["passes"]) + len(grade["failures"]),
        **details,
    }
    run_dir = root / "experiments" / "outputs" / name / "tasks" / task_id
    (run_dir / "stateguard.json").write_text(
        json.dumps({**summary, "api_events": tools.events}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


@contextmanager
def configured_model(parser: argparse.ArgumentParser):
    url = os.environ.get("STATEGUARD_BASE_URL", "").strip()
    model_name = os.environ.get("STATEGUARD_MODEL", "").strip()
    if not url or not model_name:
        parser.error("Set STATEGUARD_BASE_URL and STATEGUARD_MODEL. See README.md for configuration.")
    try:
        url_parts = httpx.URL(url)
        if url_parts.scheme not in {"http", "https"} or not url_parts.host or url_parts.query or url_parts.fragment:
            raise ValueError("Invalid API base URL")
    except (httpx.InvalidURL, ValueError):
        parser.error("STATEGUARD_BASE_URL must be an HTTP(S) API base URL.")
    api_key = os.environ.get("STATEGUARD_API_KEY", "").strip() or None
    if url_parts.host == "api.openai.com" and api_key is None:
        parser.error("Set STATEGUARD_API_KEY to use the OpenAI API.")
    api_mode = os.environ.get("STATEGUARD_API_MODE", "chat_completions").strip().lower()
    if api_mode not in {"responses", "chat_completions"}:
        parser.error("STATEGUARD_API_MODE must be responses or chat_completions.")
    effort = os.environ.get("STATEGUARD_REASONING_EFFORT", "").strip().lower() or None
    if effort is not None and effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}:
        parser.error("STATEGUARD_REASONING_EFFORT has an unsupported value.")
    proxy = os.environ.get("STATEGUARD_PROXY", "").strip() or None
    if proxy:
        try:
            proxy_url = httpx.URL(proxy)
            if proxy_url.scheme not in {"http", "https"} or not proxy_url.host:
                raise ValueError("Invalid proxy URL")
        except (httpx.InvalidURL, ValueError):
            parser.error("STATEGUARD_PROXY must be an HTTP(S) proxy URL.")
    with httpx.Client(timeout=45.0, proxy=proxy) as client:
        model = OpenAIModel(client, url, model_name, api_key, api_mode=api_mode, reasoning_effort=effort)
        yield model


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1] / ".appworld"
    )
    parser.add_argument("--task", default=TASK_ID)
    parser.add_argument("--split", choices=("train", "dev", "test_normal"), default="train")
    parser.add_argument("--apps", nargs="+", help="Simulator apps to expose to both execution and verification")
    parser.add_argument("--verify", action="store_true", help="Verify completion through app state")
    parser.add_argument("--repair", action="store_true", help="Verify completion and allow one bounded repair pass")
    parser.add_argument("--max-model-turns", type=positive_int, default=16)
    parser.add_argument("--max-app-calls", type=positive_int, default=40)
    args = parser.parse_args()
    root = args.root.resolve()
    update_root(str(root))
    if not (root / "data" / "datasets" / f"{args.split}.txt").is_file():
        parser.error(f"AppWorld {args.split} data is missing under {root}. See README.md for setup.")
    if args.task not in load_task_ids(args.split):
        parser.error(f"Unknown task {args.task!r} in {args.split}.")
    apps = args.apps or sorted(RECIPES.get(args.task, MOVIE_REPLY).required_apps)

    recipe = RECIPES.get(args.task)
    model_free = args.repair and recipe and recipe.prepare_plan and not os.environ.get("STATEGUARD_MODEL")
    with nullcontext(None) if model_free else configured_model(parser) as model:
        budget = RunBudget(args.max_model_turns, args.max_app_calls)
        try:
            summary = run_experiment(
                root, args.task, apps, model, budget, verify=args.verify, repair=args.repair,
            )
        except ValueError as error:
            parser.error(str(error))
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if summary.get("workflow", {}).get("error"):
        return 1
    executor_claim = summary.get("executor_claim", summary["claim"])
    return 1 if executor_claim["reason"] == "model_error" and not summary["claim"]["success"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
