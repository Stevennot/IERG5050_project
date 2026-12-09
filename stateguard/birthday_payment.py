"""Prepare a simulated birthday payment using Phone and Venmo history."""

from decimal import Decimal
import re

from . import phone_venmo
from .appworld_tools import AppWorldTools
from .react import ToolError
from .verification import Verification, read_pages


TASK_IDS = frozenset({"270f1ff_1", "270f1ff_2", "270f1ff_3"})
MULTIPLIERS = {"twice": 2, "thrice": 3, "four times": 4}


def prepare_birthday_payment(tools: AppWorldTools, instruction: str) -> phone_venmo.PaymentGoal:
    match = re.search(
        r"Today is my (son|daughter)'s birthday\. Venmo (?:him|her) (twice|thrice|four times) the money\b",
        instruction,
    )
    quoted = re.findall(r'"([^"]+)"', instruction)
    if match is None or len(quoted) != 2:
        raise ToolError("Could not identify the child, multiplier, payment note, and receipt.")

    contact = birthday_contact(tools, match[1])
    email = phone_venmo.venmo_email(tools, contact)
    amount, transaction_id = birthday_amount(tools, email, MULTIPLIERS[match[2]])
    since = tools.world.task.datetime.date().isoformat()
    initial_texts, _, _ = phone_venmo.outgoing_texts(tools, since)
    return phone_venmo.PaymentGoal(
        email, amount, since, phone_venmo.outgoing_payments(tools, since),
        private=True, description=quoted[0], reply=(contact["phone_number"], quoted[1]),
        initial_texts=initial_texts, source_transaction_id=transaction_id,
    )


def birthday_contact(tools: AppWorldTools, relationship: str) -> dict:
    today = tools.world.task.datetime.date()
    contacts = list(read_pages(tools, "phone", "search_contacts", relationship=relationship))
    if len(contacts) > 1:
        contacts = [
            row for row in contacts
            if (row.get("birthday") or "").endswith(today.strftime("-%m-%d"))
        ]
    if len(contacts) != 1 or not contacts[0].get("phone_number") or not contacts[0].get("email"):
        raise ToolError("Could not identify one child with a Phone number and contact email.")

    return contacts[0]


def birthday_amount(tools: AppWorldTools, email: str, multiplier: int) -> tuple[Decimal, int]:
    today = tools.world.task.datetime.date()
    try:
        last_birthday = today.replace(year=today.year - 1).isoformat()
    except ValueError as error:
        raise ToolError("Could not determine an exact calendar date for the last birthday.") from error


    previous = list(read_pages(
        tools, "venmo", "show_transactions", direction="sent", user_email=email,
        min_created_at=last_birthday, max_created_at=last_birthday,
    ))
    if len(previous) > 1:
        previous = [row for row in previous if re.search(r"\bbirthday\b", row["description"], re.IGNORECASE)]
    if len(previous) != 1:
        raise ToolError("Venmo history does not establish a unique gift on the previous birthday.")
    gift = previous[0]
    amount = Decimal(str(gift["amount"])) * multiplier
    return amount, gift["transaction_id"]


def repair_birthday_payment(
    tools: AppWorldTools, goal: phone_venmo.PaymentGoal, verification: Verification,
) -> dict:
    return phone_venmo.repair_payment(tools, goal, verification, allow_card_fallback=True)

