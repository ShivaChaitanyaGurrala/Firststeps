"""The agent's ONLY door to the outside world: mcp_server's tools, fetched
over the MCP protocol and handed to LangGraph as LangChain tools.

mcp_server exposes 13 tools. Read-only: search_titles, get_title_details,
get_recommendations, list_watchlist, sync_status, search_reviews,
generate_watchlist_blurb. Mutating: add_to_watchlist, remove_from_watchlist,
rate_title, create_list, add_to_list, trigger_sync.

DECIDED (2026-11-28):
  - Approach A: hand-convert with the MCP SDK's own `mcp.Client` +
    LangChain `StructuredTool`. NOT langchain-mcp-adapters: its latest
    release (0.3.2) requires mcp 1.x and would downgrade this project's
    mcp 2.0.0, breaking mcp_server. Revisit B only once it supports mcp 2.x,
    and try it in a throwaway venv, not this one.
  - Session ownership: the CALLER owns the MCP session. cli.py (and later
    evals / the M6 UI) does `async with Client(url, ...) as client:` and
    passes `client` in. This module never opens or closes a connection, so
    the session is entered and exited in one task (anyio requires that; see
    the M1 cancel-scope lesson).
  - Placement: "client inside the agent module" pattern for now. Keep the
    interface tiny (load_tools(client) -> list[BaseTool], is_mutating(tool)
    -> bool) so graphs never touch `mcp` directly and this can later move
    to a shared tool-manager layer or behind a gateway (M7-M9) unchanged.

mcp 2.0 client API (verified against the installed SDK):
  Client(url_str, read_timeout_seconds=...)       # url string, transport auto
  await client.list_tools(cursor=...)             # PAGINATED -> ListToolsResult
  Tool fields: name, description, input_schema (JSON Schema dict),
               annotations (ToolAnnotations | None), output_schema
  await client.call_tool(name, arguments, read_timeout_seconds=...)
  CallToolResult fields: is_error, structured_content (dict | None),
               content (list of blocks; text blocks have .text)
"""

from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from langsmith.run_helpers import get_current_run_tree
from mcp import Client
from mcp.types import CallToolResult

from agent.config import settings


def _text_of(result: CallToolResult) -> str:
    """Join the text blocks of an MCP result into one string (Piece 3's
    helper). Non-text blocks (images, resources) are skipped; none of our
    13 tools return those today."""
    parts = [block.text for block in result.content if getattr(block, "text", None)]
    return "\n".join(parts)


def _trace_meta() -> dict[str, str] | None:
    """The current LangSmith run as `langsmith-trace` + `baggage` entries for
    the MCP request's `_meta`, so mcp_server (and the services behind it)
    continue THIS trace instead of starting their own. None when nothing is
    being traced. See mcp_server/tracing.py for the receiving side."""
    run = get_current_run_tree()
    return run.to_headers() if run is not None else None


def _make_tool_call(client: Client, tool_name: str) -> Callable[..., Awaitable[Any]]:
    """Factory that fixes `client` and `tool_name` for ONE tool (Piece 4).

    Each call of this function gets its own `tool_name`, so the inner
    `call` keeps it. Defining `call` directly inside load_tools' for-loop
    would make every tool call the LAST tool's name (late binding).
    """

    async def call(**kwargs: Any) -> Any:
        # LangChain passes the model's arguments as keyword args, already
        # validated against args_schema (= the tool's MCP input_schema).
        result = await client.call_tool(
            tool_name,
            kwargs,
            read_timeout_seconds=settings.mcp_timeout_seconds,
            meta=_trace_meta(),  # distributed tracing, see _trace_meta
        )
        if result.is_error:
            # Return, don't raise: the model reads this and can fix its
            # arguments or pick another tool. M3 shapes the message
            # server-side (ToolError), so it's already readable.
            return f"Tool error from {tool_name}: {_text_of(result) or 'unknown error'}"
        if result.structured_content is not None:
            # Normal path: every mcp_server tool has a TypedDict return type.
            return result.structured_content
        return _text_of(result)

    return call


async def load_tools(client: Client) -> list[BaseTool]:
    """Discover every tool on an ALREADY-OPEN MCP session and return them as
    LangChain BaseTools the agent can bind to a model.

    `client` is opened and closed by the caller (see module docstring). Do
    not create a Client here, do not use `async with` here, and do not
    return the client: the return value is the list of tools.

    IMPLEMENTED (2026-11-28). Notes kept as the "why" for each step:
    1. DISCOVER. `tools/list` is its own protocol method, not a tool: call
      Collect every `Tool`. (13 today, but don't assume one page.)
    2. CONVERT each Tool into a `StructuredTool` (langchain_core.tools)
    3. LATE-BINDING TRAP: if you define the async function inside
       `for tool in tools:` and it reads `tool.name`, EVERY wrapper ends up
       calling the LAST tool (closures look the variable up at call time).
       Bind the name per tool: a small factory function that takes the name
       as a parameter, or a default argument (`name=tool.name`). Verify by
       calling search_titles and checking it isn't running something else.
    4. MAP THE RESULT inside that async function:
         is_error True         -> join the text blocks and RETURN them as a
                                  readable string (e.g. "Tool error: ...").
                                  Don't raise: the model reads it and can
                                  fix its arguments (M3 already shapes these
                                  messages server-side).
         structured_content    -> return it (the normal path; every tool has
                                  a TypedDict return type)
         otherwise             -> join the text blocks
    5. TIMEOUT: pass `read_timeout_seconds=settings.mcp_timeout_seconds` on
       every call_tool (cli.py also sets it on the Client). Rule 1: every
       client has a timeout.

    Verify (mcp_server on streamable-http :8010; Docker + data_service +
    rag_service for real call results):
      - 13 tools returned
      - is_mutating True for exactly: add_to_list, add_to_watchlist,
        create_list, rate_title, remove_from_watchlist, trigger_sync
      - `await tool.ainvoke({...})` on search_titles returns structured data
      - get_title_details with a bogus id returns readable error text, no
        exception
      - printing a tool's `.args` shows the schema's fields
    """
    # 1. DISCOVER: page through tools/list until there's no next cursor.
    mcp_tools = []
    cursor = None
    while True:
        result = await client.list_tools(cursor=cursor)
        mcp_tools.extend(result.tools)
        cursor = result.next_cursor
        if not cursor:
            break

    # 2. CONVERT each MCP Tool (a description only) into a LangChain
    #    StructuredTool (description + a function that runs it over MCP).
    converted: list[BaseTool] = []
    for tool in mcp_tools:
        annotations = (
            tool.annotations.model_dump(exclude_none=True) if tool.annotations else None
        )
        converted.append(
            StructuredTool.from_function(
                coroutine=_make_tool_call(
                    client, tool.name
                ),  # 3. factory, not a loop closure
                name=tool.name,
                description=tool.description or "",  # exactly as mcp_server wrote it
                args_schema=tool.input_schema,  # raw JSON Schema dict
                # snake_case keys, e.g. {"read_only_hint": True}; None = unlabelled
                metadata={"annotations": annotations},
            )
        )
    return converted


def is_mutating(tool: BaseTool) -> bool:
    """True if calling this tool changes data, so guardrails.py must ask a
    human first.

    Do NOT hardcode the six names above. The tool's owner (mcp_server)
    declares it via MCP tool annotations, which is DONE: all 13 tools in
    mcp_server/tools/*.py carry `ToolAnnotations` (snake_case fields:
    read_only_hint, destructive_hint, idempotent_hint, open_world_hint).

    TODO(you):
    1. Read the annotations load_tools() put into `tool.metadata`. Shape:
       `tool.metadata == {"annotations": {"read_only_hint": True, ...}}`,
       or `{"annotations": None}` for an unlabelled tool. `tool.metadata`
       itself can also be None on a tool that didn't come from load_tools.
    2. Return False ONLY when read_only_hint is explicitly True.
    3. Return True when metadata is missing, annotations are missing, or
       read_only_hint is None/False. Fail closed: a new or unlabelled tool
       is gated until someone marks it read-only.

    Annotations are hints, not enforcement. The enforcement is
    guardrails.approval_node, which uses this function to decide what to
    gate. We trust them because mcp_server is OUR server; for a third-party
    MCP server you'd keep an agent-side allowlist instead.
    """
    annotations = tool.metadata.get("annotations") if tool.metadata else None
    return not (annotations and annotations.get("read_only_hint") is True)
