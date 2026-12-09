"""Shared types and paginated reads for task verification."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import count
from typing import Literal, TYPE_CHECKING

from .react import ToolError

if TYPE_CHECKING:
    from .appworld_tools import AppWorldTools


PAGE_SIZE = 20


@dataclass(frozen=True)
class Verification:
    status: Literal["verified", "incomplete", "unverifiable"]
    reason: str
    summary: str
    evidence: dict = field(default_factory=dict)
    repairable: bool = False


@dataclass(frozen=True)
class ExecutionPlan:
    evidence: dict
    prepared_verification: Verification | None = None


def prepared_execution_plan(
    remaining_api_calls: int,
    summary: str,
    evidence: dict,
    prepared_verification: Verification | None = None,
) -> ExecutionPlan:
    return ExecutionPlan(
        {**evidence, "summary": summary, "reserved_api_calls": remaining_api_calls},
        prepared_verification,
    )


def read_pages(tools: AppWorldTools, app: str, api: str, **arguments: str) -> Iterator[dict]:
    for page_index in count():
        page = tools.read(app, api, page_index=page_index, page_limit=PAGE_SIZE, **arguments)
        if not isinstance(page, list):
            raise ToolError(f"{app}.{api} did not return a list of records.")
        yield from page
        if len(page) < PAGE_SIZE:
            break
