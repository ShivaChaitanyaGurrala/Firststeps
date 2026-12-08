"""Distributed LangSmith tracing for mcp_server: continue the caller's trace
on the way in, pass it on to data_service/rag_service on the way out.

Why: the agent, mcp_server, rag_service and data_service are separate
processes. Without this, each one starts its own root trace and a single
user turn shows up in LangSmith as several unrelated traces. With it, one
turn is one waterfall: LangGraph -> tool -> mcp_server tool -> rag_service
/ data_service spans.

How the trace context travels:
  agent ──MCP tools/call, params._meta = {langsmith-trace, baggage}──>
  mcp_server (LangSmithTraceMiddleware: continue trace, open a tool span)
  ──HTTP headers langsmith-trace + baggage (inject_trace_headers)──>
  rag_service / data_service (their FastAPI middleware continues it)

MCP `_meta` is the protocol's slot for this kind of per-request side data
(the SDK's own OpenTelemetry middleware reads `traceparent` from the same
place). Transport headers would not work: they're fixed per session, and one
session serves many turns.

`baggage` carries the caller's LangSmith project, so every span lands in the
agent's project (tmdb-agent) regardless of what this process is set to.
"""

from contextlib import nullcontext
from typing import Any

import httpx
from langsmith.run_helpers import get_current_run_tree, trace, tracing_context
from pydantic import BaseModel

from mcp.server.context import CallNext, HandlerResult, ServerMiddleware, ServerRequestContext

# Header names LangSmith's RunTree.to_headers() produces and
# tracing_context(parent=...) / RunTree.from_headers() reads.
TRACE_KEYS = ("langsmith-trace", "baggage")


def _trace_headers_from_meta(meta: Any) -> dict[str, str] | None:
    if not meta:
        return None
    get = meta.get if hasattr(meta, "get") else lambda k: getattr(meta, k, None)
    headers = {k: v for k in TRACE_KEYS if isinstance(v := get(k), str)}
    return headers if "langsmith-trace" in headers else None


def _summarize(result: HandlerResult) -> dict[str, Any]:
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json", exclude_none=True, by_alias=True)
    return result if isinstance(result, dict) else {"result": result}


class LangSmithTraceMiddleware(ServerMiddleware[Any]):
    """Wraps every tools/call in a LangSmith "tool" span.

    With trace headers in `_meta`, the span nests under the caller's run.
    Without them (MCP Inspector, another client), it's a root trace in this
    process's own LangSmith project. Other methods (tools/list, initialize,
    resources, prompts) pass through untraced.
    """

    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        if ctx.method != "tools/call" or not ctx.params:
            return await call_next(ctx)

        tool_name = ctx.params.get("name", "unknown")
        parent = _trace_headers_from_meta(ctx.meta)
        with tracing_context(parent=parent) if parent else nullcontext():
            with trace(
                name=f"mcp_server:{tool_name}",
                run_type="tool",
                inputs={"arguments": ctx.params.get("arguments") or {}},
                metadata={"service": "mcp_server", "mcp.method": ctx.method},
            ) as run:
                result = await call_next(ctx)
                outputs = _summarize(result)
                is_error = outputs.get("isError") or outputs.get("is_error")
                run.end(outputs=outputs, error="tool_error" if is_error else None)
                return result


def inject_trace_headers(request: httpx.Request) -> None:
    """httpx request hook: forward the current LangSmith run to the next
    service. No-op when nothing is being traced."""
    run = get_current_run_tree()
    if run is not None:
        request.headers.update(run.to_headers())
