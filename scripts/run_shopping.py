"""Run both shopping workflows on fresh AppWorld accounts for a locally installed task."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

from appworld import AppWorld, evaluate_tasks, load_task_ids, update_root

from stateguard.__main__ import configured_model
from stateguard.appworld_tools import persist_result
from stateguard.checkpoint_workflow import WalletShoppingTools
from stateguard.react import RunBudget, run_react
from stateguard.shopping_workflow import workflow
from stateguard.zero_recipe import Observations


def run(task, arm, parser):
    experiment = f"shopping_{arm}_{uuid4().hex[:12]}"
    budget = RunBudget(max_model_turns=44, max_app_calls=90)
    with AppWorld(task, experiment_name=experiment, load_ground_truth=False, timeout_seconds=None) as world:
        allowed = sorted(set(world.task.allowed_apps) & {"amazon", "gmail", "file_system", "phone"})
        tools = WalletShoppingTools(world, allowed, budget)
        apps = sorted(tools.catalog)
        catalog = {app: sorted(operations) for app, operations in tools.catalog.items()}
        request = world.task.instruction
        time = world.task.datetime.isoformat()
        with configured_model(parser) as model:
            settings = (model.model, model.api_mode, model.reasoning_effort)
            if arm == "ReAct":
                claim = run_react(
                    model, Observations(tools).dispatch, instruction=request, task_time=time,
                    apps=apps, budget=budget,
                    execution_guidance="Available operation names: " + json.dumps(catalog) + " " + tools.wallet_policy,
                )
            else:
                claim, _ = workflow(model, tools, request, time, apps, budget, catalog)
        persist_result(world, claim)
    grade = evaluate_tasks([task], experiment_name=experiment)["individual"][task]
    return {"task": task, "arm": arm, "experiment": experiment, "model_settings": settings,
            "passed": grade["success"], "claimed_complete": claim.success, "usage": asdict(budget)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, help="Shopping task ID in results/cohorts.json")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1] / ".appworld")
    args = parser.parse_args()
    root = args.root.resolve()
    if not (root / "data/datasets/test_challenge.txt").is_file():
        parser.error("Install the AppWorld data under --root before running a shopping task.")
    update_root(str(root))
    if args.task not in load_task_ids("test_challenge"):
        parser.error("The supplied task is not in the installed test_challenge split.")
    for arm in ("ReAct", "StateGuard"):
        print(json.dumps(run(args.task, arm, parser), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
