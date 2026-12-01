"""Graph 2: planner-executor. One node writes a multi-step plan up front,
an executor carries out each step with tools, and a final node composes the
answer. Better for predictable multi-step jobs, at the cost of a plan that
can go stale when a step's result changes what should happen next.

Feature: F2 Filmography / Franchise Deep-Dive (docs/M5_agent_features.md),
e.g. "rank every Nolan film by what reviewers say vs the TMDB rating and
save it as a list 'Nolan ranked'" (or a collection: "the Dark Knight
trilogy").

Why this pattern for F2:
  - steps are predictable once the set of films is known, so re-asking the
    model after each of ~30 tool calls is waste;
  - the user approves THE PLAN ONCE (including its writes) instead of N
    per-call prompts; this is the plan-level answer to guardrails.py's
    "approve one call or the whole turn" question;
  - the plan is fixed before untrusted review text is read, which limits
    prompt injection.

Needs backend work first (not built yet): search_people,
get_person_filmography, a collection filter / get_collection, list_lists /
get_list (create_list isn't idempotent, so check before creating).
"""

from typing import Any

from langchain_core.tools import BaseTool


def build_graph(tools: list[BaseTool]) -> Any:
    """Build and compile the planner-executor graph.

    TODO(you):
    1. Add `PlanExecuteState(AgentState)` in state.py with `plan`,
       `step_index`, `step_results`.
    2. Node `planner`: get_llm("strong"), returns the plan as validated
       structured output (a list of steps), not free text you have to
       parse. List the plan's writes explicitly so they can be approved.
    3. Node `executor`: for the current step, run a small tool-using loop
       on get_llm("cheap") (reuse react.build_graph as a subgraph if it
       fits).
    3b. Plan approval: interrupt once with the whole plan (and its writes)
       before executing; same payload shape as the ReAct approval so
       cli.py stays generic.
    4. Node `replan`: after each step decide continue, revise the plan, or
       finish. The failure mode to test for is "plan says X, step 1's result
       makes X pointless, agent does X anyway".
    5. Same guardrails as ReAct: approval before mutating tools, and a step
       budget.
    Register it: GRAPHS["plan_execute"] = build_graph in graphs/__init__.py.
    """
    raise NotImplementedError
