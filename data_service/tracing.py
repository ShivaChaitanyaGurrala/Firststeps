"""Continue a caller's LangSmith trace across the HTTP hop into data_service.

mcp_server forwards `langsmith-trace` + `baggage` headers on every request
(mcp_server/tracing.py). When they're present, this middleware records ONE
span per request ("GET /titles/search") nested under the caller's run and in
the caller's project. Without them it does nothing, so the Streamlit UI,
sync jobs and tests never create stray root traces here.

langsmith.middleware.TracingMiddleware (used by rag_service) only sets the
parent; rag_service has @traceable functions to fill it. data_service has
none, so this middleware also opens the span itself.
"""

from typing import Any

from langsmith.run_helpers import trace, tracing_context


class ContinueTraceMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if "langsmith-trace" not in headers:
            await self.app(scope, receive, send)
            return

        status: dict[str, int] = {}

        async def send_with_status(message: dict) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        with tracing_context(parent=headers):
            with trace(
                name=f"{scope['method']} {scope['path']}",
                run_type="chain",
                inputs={"query": scope.get("query_string", b"").decode("latin-1")},
                metadata={"service": "data_service"},
            ) as run:
                await self.app(scope, receive, send_with_status)
                code = status.get("code", 0)
                run.end(
                    outputs={"status_code": code},
                    error=f"HTTP {code}" if code >= 400 else None,
                )
