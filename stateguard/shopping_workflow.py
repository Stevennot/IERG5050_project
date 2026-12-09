"""Select a purchase capability using only the public request and available apps."""
import json
import re
from copy import copy

from . import cart_allocation, checklist_ledger, scoped_purchase
from .checklist_purchase import ChecklistContext
from .purchase_stages import CategoryPurchase, FeedbackPurchase, PurchaseStages
from .react import CompletionProposal, ModelError, ToolError
from .simulation_clock import SimulationClock
from .zero_recipe import structured


def workflow(model, tools, instruction, time, apps, budget, catalog):
    if "move_product_from_cart_to_wish_list" in catalog.get("amazon", []) and cart_allocation.mentions_cart_allocation(instruction):
        allocation = cart_allocation.workflow(SimulationClock(model, time), tools, instruction, budget)
        if allocation is not None:
            return allocation
    route = "purchase"
    if "gmail" in apps:
        try:
            decision = structured(copy(model), budget, "select_purchase_workflow",
                "Select checklist only for buying the highest-rated outstanding items from a group's emailed "
                "checklist after accounting for participants' commitments. Otherwise select purchase. "
                "This choice only selects an executor. It does not authorize a checkout.",
                json.dumps({"request": instruction, "apps": apps}),
                {"route": {"type": "string", "enum": ["purchase", "checklist"]}}, ["route"])
            route = decision["route"]
            if route not in ("purchase", "checklist"):
                raise ToolError("Unsupported decision")
        except (ToolError, ModelError) as error:
            stop = "model_error" if isinstance(error, ModelError) else "unverifiable"
            return CompletionProposal(False, str(error), stop), {"route": None, "events": [], "effect_reviews": []}
    if route == "checklist":
        claim, detail = checklist_ledger.workflow(ChecklistContext(model, time), tools, instruction, time, apps, budget, catalog)
    else:
        run_type = PurchaseStages
        if CategoryPurchase.request_pattern.fullmatch(instruction.strip()):
            run_type = CategoryPurchase
        elif re.search(r"\b(?:reviews?|feedback|QAs?)\b", instruction, re.I) and re.search(r"\b(?:reported|complaints?|issues?|mentioned)\b", instruction, re.I):
            run_type = FeedbackPurchase
        claim, detail = scoped_purchase.workflow(SimulationClock(model, time), tools, instruction, time, apps, budget, catalog,
                                                 run_type=run_type)
    detail["route"] = route
    return claim, detail
