"""Parent graph: route each user turn to one pattern subgraph.

Anthropic, "Building effective agents": "routing" = classify the input,
send it to a specialised path. Here the paths are the three pattern graphs
(react / plan_execute / supervisor), added as SUBGRAPHS of this one.

Why one parent graph instead of picking a graph per turn in cli.py:
- One checkpointer and one thread_id per session. Two separately compiled
  graphs must not share a thread_id (their state channels differ).
- Subgraphs share only the `messages` key with this graph. Their private
  keys (plan, step_index, next_worker) stay inside and start fresh each turn.
- Subgraphs are compiled WITHOUT a checkpointer (`build_graph(tools)`); they
  inherit this graph's, which `interrupt()` approvals need.

The router is a CLASSIFIER (one cheap structured-output call), not an agent:
no tools, no loop.
"""

from typing import Any

from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from agent.graphs.react import build_graph
from agent.state import RouterState


def build_router_graph(tools: list[BaseTool], *, checkpointer: Any = None) -> Any:
    """Build the parent graph.

    TODO(you), stage 1 (right after the F1 loop works, one route only):
    1. `RouterState(MessagesState)` with a `route: str` field (so evals and
       the CLI can see which path was taken). Put it in state.py.
    2. Node "react" = build_react_graph(tools) added directly as a node.
    3. START -> conditional edge with a plain-def `route_request(state)` that
       returns "react" for now (or `state["route"]` if the caller forced one,
       e.g. cli.py --graph). Keep the path_map explicit:
       {"react": "react"}. Then "react" -> END.
    4. `compile(checkpointer=checkpointer)` - the ONLY compile in the stack
       that gets a checkpointer.
    5. cli.py talks to this graph from now on; register it in GRAPHS.

    TODO(you), stage 2 (when plan_execute exists):
    6. A "classify" node: get_llm("cheap").with_structured_output(a pydantic
       model with `route: Literal["react", "plan_execute", "supervisor"]`
       and a short `reason`). Versioned prompt in prompts.py. Writes
       `route`; the conditional edge reads it.
    7. Routing eval cases in evals/agent (requests that could plausibly go
       two ways), scored deterministically on `route`.
    8. Decide what a subgraph hands back: its whole transcript (default,
       shared `messages`) or only the final answer (wrap it in a node that
       calls `subgraph.ainvoke` and returns the last message). Measure the
       token cost of the next turn both ways.
    """
    graph = StateGraph(RouterState)
    graph.add_node("react", build_graph(tools))
    graph.add_conditional_edges(START, route_request, {"react": "react"})  # stage 1
    graph.add_edge("react", END)
    return graph.compile(checkpointer=checkpointer)


def route_request(state: RouterState) -> str:
    """Return the subgraph name to route to.

    TODO(you): stage 1: return "react" for now. Stage 2: call a classifier
    node that writes `state["route"]` and return it.
    """
    # `route` is optional input: a TypedDict key the caller didn't send is
    # simply absent (KeyError on state["route"]), and None means "let the
    # router decide". Stage 1 has one path, so both fall back to "react".
    return state.get("route") or "react"
