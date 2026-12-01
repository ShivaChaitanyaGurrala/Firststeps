"""Terminal chat with the agent: the first way to run it, before M6's UI.

Usage (once implemented; mcp_server must be running with
MCP_TRANSPORT=streamable-http on :8010, plus Docker (Postgres/Chroma),
data_service and rag_service for real tool results):
    uv run python -m agent.cli --graph react
"""

import argparse

from agent.graphs import GRAPHS
from agent.config import settings
from agent.mcp_tools import load_tools, is_mutating
from mcp import Client


async def chat(graph_name: str) -> None:
    """Interactive loop.

    DECIDED: this function OWNS the MCP session. It opens it once with
        async with Client(settings.mcp_server_url,
                          read_timeout_seconds=settings.mcp_timeout_seconds
                          ) as client:
    (`Client` from `mcp`, URL string, transport auto-detected) and passes
    `client` into mcp_tools.load_tools(client). EVERYTHING that uses the
    tools (loading, building the graph, the chat loop) stays INSIDE that
    one `async with` block, so the session is entered and exited in the
    same task (anyio rule; M1 cancel-scope lesson) and is closed cleanly on
    exit, Ctrl+C, or error.

    Build it in TWO PASSES.

    PASS 1 (now, before any graph exists): a tool smoke test.
      TODO(you):
      a. Open the client as above; `tools = await load_tools(client)`.
      b. Print each tool's name and is_mutating(tool), plus the total
         (expect 13 tools, 6 mutating).
      c. Call search_titles THROUGH THE CONVERTED TOOL
         (`await tool.ainvoke({...})`), not via `client` directly; that is
         what proves the conversion works.
      d. Call get_title_details with a bogus id and check you get readable
         error text, not an exception.
      Note: GRAPHS is still empty, so don't touch GRAPHS[graph_name] in this
      pass. `from agent.graphs import GRAPHS` must still import cleanly or
      this file won't start.

    PASS 2 (after graphs/react.py is registered): replace the smoke test
    with the real loop, still inside the same `async with`.
      TODO(you):
    1. Load tools ONCE (load_tools(client)) and build the chosen graph
       from GRAPHS[graph_name]. For the first ReAct version, pass ONLY the
       tools where is_mutating() is False, until guardrails.approval_node +
       memory.py's checkpointer exist; then pass all 13.
    2. Use a fresh `thread_id` per conversation in the graph config
       ({"configurable": {"thread_id": ...}}) so the checkpointer keeps
       history.
    3. Stream events (`graph.astream`) and print each tool call and its
       result as it happens. This trace view is the CLI's real value while
       you debug tool selection.
    4. When the graph pauses on an approval interrupt, show what is about to
       happen, read y/n, and resume with `Command(resume=...)`.
    5. Ctrl+C and errors must end the session cleanly (the `async with`
       closes the MCP connection for you, as long as nothing escapes it),
       and a tool or model failure prints a readable message.
    """
    async with Client(
        settings.mcp_server_url, read_timeout_seconds=settings.mcp_timeout_seconds
    ) as client:
        tools = await load_tools(client)
        # Read-only tools only until guardrails.approval_node + a checkpointer
        # exist; then pass all of them.
        app = GRAPHS[graph_name]([t for t in tools if not is_mutating(t)])
        # ainvoke = run to the end and return the final state. (astream is an
        # async ITERATOR for step-by-step output: `async for chunk in ...`,
        # never `await`; that's Pass 2.) The first argument is the STATE;
        # config (thread_id) goes in config=, and only matters once a
        # checkpointer exists.
        out = await app.ainvoke({"messages": [("user", "what is Inception about?")]})
        print("Graph output:", out["messages"][-1].tool_calls)
        for tool in tools:
            print(f"Tool Name: {tool.name}, is_mutating: {is_mutating(tool)}")
        ainvoke_tool = next((t for t in tools if t.name == "search_titles"), None)
        if ainvoke_tool:
            result = await ainvoke_tool.ainvoke({"query": "Inception"})
            print(f"search_titles result: {result}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the TMDB agent")
    parser.add_argument("--graph", choices=sorted(GRAPHS) or ["react"], default="react")
    args = parser.parse_args()

    import asyncio

    asyncio.run(chat(args.graph))


if __name__ == "__main__":
    main()
