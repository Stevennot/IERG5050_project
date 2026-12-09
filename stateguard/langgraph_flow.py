"""Run the verification graph in the LangGraph Python environment."""

from importlib.metadata import version
import json
import sys
from typing import NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph


class GraphState(TypedDict):
    repair_enabled: bool
    route: NotRequired[str]
    repairable: NotRequired[bool]
    repair_attempted: NotRequired[bool]


def host_step(step: str) -> dict:
    print(json.dumps({"step": step}), flush=True)
    return json.loads(sys.stdin.readline())


def after_verification(state: GraphState) -> str:
    if state["repair_enabled"] and state["repairable"]:
        return "repair"
    return END


def after_repair(state: GraphState) -> str:
    return "reverify" if state["repair_attempted"] else END


def main() -> None:
    options = json.loads(sys.stdin.readline())
    graph = StateGraph(GraphState)
    for step in ("prepare", "execute", "execute_plan", "verify", "repair", "reverify"):
        graph.add_node(step, lambda _state, step=step: host_step(step))

    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", lambda state: state["route"], {
        "stop": END, "execute": "execute", "execute_plan": "execute_plan",
    })
    graph.add_edge("execute_plan", "verify")
    graph.add_edge("execute", "verify")
    graph.add_conditional_edges("verify", after_verification, ["repair", END])
    graph.add_conditional_edges("repair", after_repair, ["reverify", END])
    graph.add_edge("reverify", END)
    graph.compile().invoke({"repair_enabled": options["repair_enabled"]})
    print(json.dumps({"finished": True, "langgraph_version": version("langgraph")}), flush=True)


if __name__ == "__main__":
    main()
