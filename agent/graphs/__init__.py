"""The three agent architectures, one per M5 feature
(docs/M5_agent_features.md):
  react        -> F1 Movie Night Picker (interactive, step-by-step)
  plan_execute -> F2 Filmography / Franchise Deep-Dive (predictable jobs)
  supervisor   -> F3 Taste Profile & Library Curator (cross-area + writes)

They are NOT ranked on one generic eval set (each pattern targets a
different task shape). Each is evaluated on its own feature's cases and
against a ReAct baseline on those same cases, with equal budgets.

Shared contract, so cli.py, evals and the M6 UI stay graph-agnostic:
build_graph(tools, *, checkpointer=None) -> compiled graph; input
{"messages": [...]}; answer is the last message; the same approval-interrupt
payload shape. Pass a checkpointer only when running a pattern standalone;
inside router.py's parent graph it is a subgraph and inherits the parent's
checkpointer. Private state keys (plan, next_worker) must not collide with
the parent's `messages`/`route`. A graph that
needs special calling code is breaking the contract. Add a graph here once
it exists and cli.py / evals pick it up.
"""

from collections.abc import Callable
from typing import Any

from .react import build_graph as build_react_graph
from .router import build_router_graph

# name -> builder returning a compiled LangGraph graph
GRAPHS: dict[str, Callable[..., Any]] = {}
GRAPHS["router"] = build_router_graph
GRAPHS["react"] = build_react_graph
