"""Graph 1: ReAct. The model reasons, calls a tool, sees the result, and
repeats until it can answer. Simplest architecture, and the baseline the
other two must beat to justify their extra structure.

Feature: F1 Movie Night Picker (docs/M5_agent_features.md), e.g. "under 2.5
hours, no horror, reviewers say it's genuinely funny". Fits ReAct because
each step depends on the last result (which candidates, relax and retry).
Also the BASELINE run on F2/F3 cases.

Measure tool calls before and after the planned runtime/year filters on
search_titles: without them the agent needs one get_title_details call per
candidate (the tool-granularity lesson).
"""

from typing import Any

from langchain_core.messages import SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from agent.llm import get_llm
from agent.prompts import get_system_prompt
from agent.state import AgentState


def build_graph(tools: list[BaseTool], *, checkpointer: Any = None) -> Any:
    """Build and compile the ReAct graph.

    TODO(you): build it BY HAND with `StateGraph(AgentState)` first, so you
    see the loop. Do not start from `create_react_agent`.
    1. Node `agent`: call get_llm("cheap" or "strong", your choice, justify
       it) with `.bind_tools(tools)` and the system prompt from prompts.py.
    2. Node `tools`: langgraph.prebuilt's `ToolNode(tools)` is fine to use.
       Wrap tool output with guardrails.wrap_untrusted.
    3. Edges: START -> agent, then a conditional edge (`tools_condition` or
       your own) to `tools` or END, and `tools` -> agent. Put
       guardrails.approval_node between agent and tools, and end the turn
       when guardrails.within_budget returns False.
    4. Return graph.compile(checkpointer=checkpointer). The caller passes
       memory.get_checkpointer() only when this graph is the outermost one;
       as a router subgraph it inherits the parent's.
    5. Only once it works, rebuild it with the prebuilt agent and write down
       what the prebuilt one gives you and what it hides.
    Then register it: GRAPHS["react"] = build_graph in graphs/__init__.py.
    """
    model_with_tools = get_llm("cheap").bind_tools(
        tools
    )  # using cheap for now and upon evaluataion we can change it to strong if needed
    system_prompt = get_system_prompt()

    async def agent_node(state: AgentState) -> dict[str, Any]:
        """Call the model on the system prompt + the WHOLE conversation so far
        (user turns, earlier AIMessages with tool_calls, ToolMessages with
        results), and return a state update that appends its AIMessage.

        The system prompt is prepended per call, not stored in state, so it
        isn't re-saved every turn once a checkpointer exists.
        """
        response = await model_with_tools.ainvoke(
            [SystemMessage(content=system_prompt), *state["messages"]]
        )
        # Keep the whole AIMessage (not .content): its tool_calls drive the
        # conditional edge and ToolNode. add_messages appends it.
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=checkpointer)
