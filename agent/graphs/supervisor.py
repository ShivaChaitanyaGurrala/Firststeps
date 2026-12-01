"""Graph 3: supervisor-worker. A supervisor routes each request to a
specialist worker that has only the tools it needs, and workers report back.

Feature: F3 Taste Profile & Library Curator (docs/M5_agent_features.md),
e.g. "profile my taste from my ratings and watchlist, find blind spots,
remove watchlist items I've since rated badly, build a 'Weekend picks'
list".

Worker split (from the plan; justify or change it):
  - profile analyst: list_ratings*, list_watchlist, get_title_details
  - catalog scout:   search_titles, get_recommendations, get_title_details,
                     search_people*
  - review analyst:  search_reviews ONLY (reads untrusted text, no writes)
  - library manager: add_to_watchlist, remove_from_watchlist, create_list,
                     add_to_list, remove_from_list*, list_lists*, get_list*
                     (the ONLY writer; approval-gated)
  (* = new MCP tool, not built yet; see the plan's gap table.)

Why a supervisor for F3: the request spans separate areas with different
permissions. The real benefit is LEAST PRIVILEGE: an injected instruction
in a review reaches a worker that has no write tool. Expected to cost more
tokens than ReAct (research: single agents usually match multi-agent at
equal budgets), so measure whether the isolation is worth it.
"""

from typing import Any

from langchain_core.tools import BaseTool


def build_graph(tools: list[BaseTool]) -> Any:
    """Build and compile the supervisor-worker graph.

    TODO(you):
    1. Partition `tools` by name into the worker groups above. Add a test:
       every tool lands in exactly one worker, and every is_mutating() tool
       only in the library manager.
    2. Node `supervisor`: cheap model, structured output choosing
       `next_worker` or FINISH. Routing errors here are the main failure
       mode, so give the eval set cases that could go to two workers.
    3. One node per worker: a react-style loop over only that worker's tools.
       Consider handing back control with `Command(goto=...)`
       (`langgraph.types`).
    4. Decide what state a worker can see. Passing the whole history is
       simple but costs tokens, so weigh passing a short brief instead.
    5. Same guardrails and budgets as the other graphs.
    Register it: GRAPHS["supervisor"] = build_graph in graphs/__init__.py.
    """
    raise NotImplementedError
