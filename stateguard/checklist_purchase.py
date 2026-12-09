"""Shared evidence for reconciling a checklist and ranking products by available quantity."""
import json

from .purchase_stages import PurchaseStages
from .react import ToolError
from .simulation_clock import SimulationClock


class ChecklistContext(SimulationClock):
    def __init__(self, model, time):
        super().__init__(model, time)
        self.prefix += (
            "When a group divides a numbered checklist and agrees to buy the rest, treat an unqualified "
            "commitment to a listed item as taking that line's requested quantity. A specific quantity "
            "covers only that quantity. A question, refusal or unrelated thread is not a commitment. "
            "Use later corrections and ask if the scope remains genuinely unresolved. Compute the remaining "
            "quantity for each line before shopping. When selecting a single highest-rated available option "
            "for a line, compare offers able to supply the required quantity.\n"
        )


OFFER_HELP = ("Find one highest-rated product that can supply the entire requested quantity. "
              "Pass product_type (exact category) and quantity (positive integer).")


def compact_read(app, api, result):
    if (app, api) == ("gmail", "show_thread"):
        return {"email_thread_id": result["email_thread_id"], "emails": [
            {"email_id": m["email_id"], "subject": m["subject"], "sender": m["sender"]["name"], "body": m["body"]}
            for m in result["emails"]]}
    if (app, api) == ("amazon", "search_products"):
        return [{k: row[k] for k in ("product_id", "product_type", "name", "rating", "inventory_quantity", "price")}
                for row in result]
    return result


class ChecklistPurchase(PurchaseStages):
    execution_hint = (PurchaseStages.execution_hint + " Use gmail.show_thread to read the checklist and replies. "
                      "For each outstanding category, use amazon.best_available_offer with its remaining quantity. "
                      "Cite the resulting product IDs in purchase_exact. Read the actual order after checkout.")

    def call(self, app, api, values):
        result = super().call(app, api, values)
        compact = compact_read(app, api, result)
        if compact is not result:
            self.events[-1]["observation"] = json.dumps(compact, ensure_ascii=False)
        return compact

    def best_offer(self, values):
        if not isinstance(values, dict):
            raise ToolError(OFFER_HELP)
        category, quantity = values.get("product_type"), values.get("quantity")
        if not isinstance(category, str) or not category.strip() or type(quantity) is not int or quantity < 1:
            raise ToolError(OFFER_HELP)
        page = 0
        while True:
            rows = self.call("amazon", "search_products", {"product_type": category, "sort_by": "-rating",
                             "page_limit": 20, "page_index": page})
            for item in rows:
                if item["inventory_quantity"] >= quantity:
                    return {"product": item, "quantity": quantity, "search_read_id": self.events[-1]["id"]}
            if len(rows) < 20:
                raise ToolError(f"No single offer for '{category}' can supply {quantity} units.")
            page += 1

    def dispatch(self, name, args):
        if args.get("app") == "amazon":
            if name == "list_apis":
                return super().dispatch(name, args) + ["best_available_offer"]
            if args.get("api") == "best_available_offer":
                if name == "describe_api":
                    return {"description": OFFER_HELP}
                if name == "call_api":
                    return self.best_offer(args.get("arguments"))
        return super().dispatch(name, args)
