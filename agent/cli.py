"""Terminal chat with the agent: the first way to run it, before M6's UI.

Usage (mcp_server must be running with MCP_TRANSPORT=streamable-http on
:8010, plus Docker (Postgres/Chroma), data_service and rag_service for real
tool results):
    uv run python -m agent.cli                 # the router picks the route
    uv run python -m agent.cli --route react   # force a route (baselines)
"""

import argparse
import asyncio
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from mcp import Client

from agent.config import agent_config_snapshot, settings
from agent.graphs import GRAPHS
from agent.mcp_tools import is_mutating, load_tools
from agent.memory import get_checkpointer

# Routes the router graph knows. Grows with router stage 2 (plan_execute,
# supervisor); keep in step with router.py's path_map.
ROUTES = ["react"]
PREVIEW_CHARS = 200


def _short(text: str, limit: int = PREVIEW_CHARS) -> str:
    text = " ".join(text.split())  # one line, so the trace stays readable
    return text if len(text) <= limit else text[:limit] + "..."


def _print_message(where: str, msg: BaseMessage) -> None:
    """One trace line per message: a tool call, a tool result, or the answer."""
    if isinstance(msg, AIMessage) and msg.tool_calls:
        for call in msg.tool_calls:
            print(f"  {where:<14} -> {call['name']}({call['args']})")
    elif isinstance(msg, ToolMessage):
        marker = "!!" if msg.status == "error" else "<-"
        print(f"  {where:<14} {marker} {msg.name}: {_short(msg.text)}")
    elif isinstance(msg, AIMessage):
        # Responses API content is a list of blocks; .text joins the text ones.
        print(f"\n{msg.text}\n")


async def _run_turn(app: Any, inputs: dict[str, Any], config: dict[str, Any]) -> None:
    """Stream one user turn and print every hop as it happens.

    stream_mode="updates" yields each node's state update; subgraphs=True
    also yields updates from INSIDE the pattern subgraphs, as
    (namespace, {node_name: update}). namespace is () for the router graph
    and ("react:<task id>",) inside ReAct.
    """
    async for namespace, update in app.astream(
        inputs, config=config, stream_mode="updates", subgraphs=True
    ):
        if not namespace:
            # Router-level update. The finished subgraph hands its messages
            # back here too; they were already printed from inside, so skip
            # them to avoid printing the answer twice.
            continue
        subgraph = namespace[-1].split(":")[0]
        for node, node_update in update.items():
            if not node_update:  # some nodes return no update (None / {})
                continue
            for msg in node_update.get("messages", []):
                _print_message(f"{subgraph} > {node}", msg)


async def chat(route: str | None) -> None:
    """Interactive loop.

    DECIDED: this function OWNS the MCP session. Everything that uses the
    tools (loading, building the graph, the chat loop) stays INSIDE the one
    `async with Client(...)` block, so the session is entered and exited in
    the same task (anyio rule; M1 cancel-scope lesson) and is closed cleanly
    on exit, Ctrl+C, or error.

    Pass 1 (tool smoke test) ✅ done. Pass 2 ✅: router graph, one thread_id
    per session, streaming trace, per-turn error handling.

    TODO(you), when guardrails.approval_node exists (build step 3):
      - pass ALL tools, not only the read-only ones.
      - after each turn, `state = await app.aget_state(config)`; if
        `state.next` is non-empty the graph paused on an approval interrupt:
        show the payload (state.tasks[...].interrupts), read y/n, and resume
        with `app.astream(Command(resume=...), config, ...)`.
    """
    async with Client(
        settings.mcp_server_url, read_timeout_seconds=settings.mcp_timeout_seconds
    ) as client:
        tools = await load_tools(client)
        # Read-only tools only until guardrails.approval_node exists.
        read_only_tools = [t for t in tools if not is_mutating(t)]
        # The router is the outermost graph, so it alone gets the
        # checkpointer; the pattern subgraphs inherit it.
        app = GRAPHS["router"](read_only_tools, checkpointer=get_checkpointer())

        thread_id = str(uuid4())
        config: dict[str, Any] = {
            "configurable": {"thread_id": thread_id},
            # Hard backstop against runaway loops (raises GraphRecursionError).
            # Each tool round = 2 steps (agent + tools), plus a few for the
            # router and subgraph entry/exit. The graceful per-turn budget is
            # guardrails.within_budget (build step 3).
            "recursion_limit": 2 * settings.max_iterations + 4,
            "metadata": agent_config_snapshot(),
        }
        print(
            f"thread {thread_id} | {len(read_only_tools)}/{len(tools)} tools "
            f"(read-only) | route: {route or 'router decides'}"
        )
        print("Type 'exit', 'quit' or an empty line to leave.\n")

        while True:
            try:
                # to_thread: plain input() would block the event loop that
                # also runs the MCP session's background tasks.
                user_input = (await asyncio.to_thread(input, "> ")).strip()
            except (EOFError, KeyboardInterrupt):
                break  # Ctrl+Z / Ctrl+C at the prompt ends the session
            if user_input.lower() in {"", "exit", "quit"}:
                break

            # Send `route` EVERY turn (None included): it is checkpointed, so
            # an omitted route would silently reuse the previous turn's.
            inputs = {"messages": [("user", user_input)], "route": route}
            try:
                await _run_turn(app, inputs, config)
            except Exception as e:  # model, MCP, or recursion-limit failure
                # Readable message, session stays alive for the next turn.
                print(f"\n[error] {type(e).__name__}: {e}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the TMDB agent")
    parser.add_argument(
        "--route",
        choices=ROUTES,
        default=None,
        help="force a route instead of letting the router decide",
    )
    args = parser.parse_args()

    try:
        asyncio.run(chat(args.route))
    except KeyboardInterrupt:
        # Ctrl+C while a turn is running: asyncio cancels chat(), the
        # `async with` closes the MCP session, then this ends quietly.
        pass
    print("bye")


if __name__ == "__main__":
    main()
