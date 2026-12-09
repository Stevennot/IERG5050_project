"""Simulator operations exposed to both experiment arms."""

from copy import deepcopy
import json
from typing import Any, NoReturn

from appworld import AppWorld

from .react import CompletionProposal, RunBudget, ToolError


type AppOperation = tuple[str, str]
STATE_CHANGING_GETS = frozenset({
    ("venmo", "download_bank_transfer_receipt"),
    ("venmo", "download_transaction_receipt"),
})


class DirectoryNotFound(ToolError):
    """The File System simulator confirmed that the requested directory is absent."""


class CheckoutFundsDeclined(ToolError):
    """Amazon confirmed insufficient funds before creating an order or debiting the card."""


def validation_message(error: str) -> str | None:
    status, _, body = error.partition(":\n")
    if status != "Response status code is 422":
        return None
    try:
        response = json.loads(body)
    except json.JSONDecodeError:
        return None
    message = response.get("message") if isinstance(response, dict) else None
    return message if isinstance(message, str) else None


def payment_funding_rejection(error: str) -> str | None:
    message = validation_message(error)
    if message is None:
        return None
    if message.startswith("Your Venmo balance does not have $"):
        return "insufficient_venmo_balance"
    if message.startswith("Your payment card does not have $"):
        return "insufficient_card_funds"
    if message == "The payment card has expired.":
        return "expired_card"
    return None


class AppWorldTools:
    def __init__(
        self, world: AppWorld, apps: list[str], budget: RunBudget, *,
        allowed_writes: frozenset[AppOperation] | None = None,
        reusable_reads: frozenset[AppOperation] = frozenset(),
    ):
        self.world = world
        self.budget = budget
        self.allowed_writes = allowed_writes
        self.reusable_reads = reusable_reads
        self.read_cache: dict[AppOperation, Any] = {}
        self.reused_reads: list[dict[str, str]] = []
        self.events: list[dict[str, str]] = []
        self.blocked_actions: list[dict[str, str]] = []
        self.tokens: dict[str, str] = {}
        self.profile: dict | None = None
        self.passwords: dict[str, str] | None = None
        available = set(world.task.allowed_apps) - {"supervisor", "api_docs"}
        if unsupported := set(apps) - available:
            raise ValueError(f"Apps unavailable for this task: {', '.join(sorted(unsupported))}.")
        self.catalog = {
            app: {
                name: doc for name, doc in world.task.api_docs[app].items()
                if name not in {"login", "logout", "signup"}
            }
            for app in apps
        }

    def _request(self, app: str, api: str, **arguments: Any) -> Any:
        self.budget.count_app_call()
        event = {"app": app, "api": api, "outcome": "ok"}
        self.events.append(event)
        try:
            return self.world.requester.request(app, api, raise_on_failure=True, **arguments)
        except Exception as error:
            event["outcome"] = "error"
            # The AppWorld requester raises plain exceptions for HTTP failures.
            # Keep the status and omit the body, which can include auth inputs.
            message = str(error)
            if app == "venmo" and api == "create_transaction":
                rejection = payment_funding_rejection(message)
                if rejection:
                    event["funding_rejection"] = rejection
                    if arguments.get("payment_card_id") is not None:
                        event["payment_card_id"] = str(arguments["payment_card_id"])
            status = message.partition(":")[0]
            detail = status if status.startswith("Response status code is ") else "request failed"
            if (app, api) == ("amazon", "place_order") and validation_message(message) == (
                "Your payment card doesn't have enough balance to place the order."
            ):
                event["funding_rejection"] = "amazon_insufficient_funds"
                raise CheckoutFundsDeclined("Insufficient card balance. Amazon declined before creating an order.") from error
            if (app, api) == ("file_system", "show_directory"):
                description = validation_message(message) or ""
                if description.startswith("Directory with path ") and description.endswith(" is not available in your account."):
                    raise DirectoryNotFound(f"{app}.{api}: {detail}.") from error
            raise ToolError(f"{app}.{api}: {detail}.") from error

    def is_write(self, app: str, api: str) -> bool:
        doc = self.catalog.get(app, {}).get(api)
        return doc is not None and (
            doc["method"] not in ("GET", "HEAD") or (app, api) in STATE_CHANGING_GETS
        )

    def block_action(self, app: str, api: str, reason: str, message: str) -> NoReturn:
        self.blocked_actions.append({"app": app, "api": api, "reason": reason})
        raise ToolError(message)

    def unexpected_successful_writes(self) -> list[dict[str, str]]:
        if self.allowed_writes is None:
            return []
        return [
            {"app": event["app"], "api": event["api"]} for event in self.events
            if event["outcome"] == "ok" and self.is_write(event["app"], event["api"])
            and (event["app"], event["api"]) not in self.allowed_writes
        ]

    def _access_token(self, app: str) -> str:
        if app not in self.tokens:
            if self.profile is None:
                self.profile = self._request("supervisor", "show_profile")
            if self.passwords is None:
                self.passwords = {
                    row["account_name"]: row["password"]
                    for row in self._request("supervisor", "show_account_passwords")
                }
            if app not in self.passwords:
                raise ToolError(f"The simulated user has no credentials for {app}.")
            username = self.profile["phone_number" if app == "phone" else "email"]
            result = self._request(app, "login", username=username, password=self.passwords[app])
            self.tokens[app] = result["access_token"]
        return self.tokens[app]

    def dispatch(self, name: str, arguments: dict) -> Any:
        app = arguments.get("app")
        if not isinstance(app, str) or app not in self.catalog:
            raise ToolError("Choose one of the apps listed in the task prompt.")
        operations = self.catalog[app]
        if name == "list_apis":
            return sorted(operations)

        api = arguments.get("api")
        if not isinstance(api, str) or api not in operations:
            raise ToolError(f"Unknown simulator operation. Call list_apis for {app}.")
        doc = operations[api]
        parameters = {p["name"]: p for p in doc["parameters"] if p["name"] != "access_token"}
        if name == "describe_api":
            return {
                "description": doc["description"],
                "method": doc["method"],
                "parameters": list(parameters.values()),
                "response_schemas": doc["response_schemas"],
            }
        if name != "call_api":
            raise ToolError(f"Unknown tool: {name}.")
        if self.allowed_writes is not None and self.is_write(app, api) and (app, api) not in self.allowed_writes:
            self.block_action(
                app, api, "write_outside_task",
                f"{app}.{api} changes state outside the prepared task goal.",
            )

        values = arguments.get("arguments")
        if not isinstance(values, dict):
            raise ToolError("The operation's arguments must be a JSON object.")
        if unexpected := values.keys() - parameters.keys():
            raise ToolError(f"Unknown arguments for {app}.{api}: {', '.join(sorted(unexpected))}.")
        if missing := {key for key, param in parameters.items() if param["required"]} - values.keys():
            raise ToolError(f"Missing arguments for {app}.{api}: {', '.join(sorted(missing))}.")
        operation = app, api
        reuse = operation in self.reusable_reads and not values and not self.is_write(app, api)
        if reuse and operation in self.read_cache:
            self.reused_reads.append({"app": app, "api": api})
            return deepcopy(self.read_cache[operation])
        if any(param["name"] == "access_token" for param in doc["parameters"]):
            values = {**values, "access_token": self._access_token(app)}
        result = self._request(app, api, **values)
        if reuse:
            self.read_cache[operation] = deepcopy(result)
        return result

    def read(self, app: str, api: str, **arguments: Any) -> Any:
        doc = self.catalog.get(app, {}).get(api)
        if doc is None or doc["method"] != "GET" or self.is_write(app, api):
            raise ToolError(f"Verification cannot read {app}.{api}.")
        return self.dispatch("call_api", {"app": app, "api": api, "arguments": arguments})


def persist_result(world: AppWorld, proposal: CompletionProposal) -> None:
    # Protocol bookkeeping is the same for both arms and outside the app-operation budget.
    world.requester.request(
        "supervisor",
        "complete_task",
        status="success" if proposal.success else "fail",
        answer=proposal.answer if proposal.success else None,
        raise_on_failure=True,
    )
    # AppWorld writes the evaluator's end-state snapshot when its shell runs a cell.
    result = world.execute("pass")
    if result.strip() != "Execution successful.":
        raise RuntimeError(f"Could not persist the final AppWorld state: {result}")
