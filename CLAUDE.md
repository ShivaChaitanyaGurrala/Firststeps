# Project rules

## Observability: one request = one trace (mandatory)

Every request that crosses a service boundary (agent → mcp_server →
rag_service / data_service, and anything added later: UI, gateway, new
services or tools) must show up in LangSmith as ONE nested trace, not as
separate root traces per process.

Decided 2026-12-08: LangSmith's own propagation (`langsmith-trace` +
`baggage`), not OpenTelemetry. Replacing it with OTel was tested and rejected:
plain OTel spans don't nest under LangSmith runs, and full OTel mode likely
breaks dataset-linked evals. OTel *alongside* it (sent to Jaeger) is parked
for the last milestone, optional. Do not swap the propagation to OTel without
re-reading `docs/observability_otel_decision.md` (tradeoffs, test results,
plan).

When you add or change a service, a client, a tool, or a transport:

1. **Outbound:** pass the current LangSmith run along with the call. MCP:
   `langsmith-trace` + `baggage` in the request's `_meta`
   (`agent/mcp_tools.py::_trace_meta`). HTTP: the `inject_trace_headers`
   httpx request hook (`mcp_server/tracing.py`). Every new httpx client gets
   that hook.
2. **Inbound:** continue the caller's trace. MCP server:
   `LangSmithTraceMiddleware`. FastAPI with `@traceable` code:
   `langsmith.middleware.TracingMiddleware`. FastAPI without it:
   `data_service/tracing.py::ContinueTraceMiddleware` (span only when a
   parent arrives, never stray roots).
3. **Config:** the service's `config.py` exports `LANGSMITH_*` to
   `os.environ` (pydantic-settings does not). The caller's project travels in
   `baggage`, so downstream spans land in the caller's project.
4. **Conversations:** pass a `thread_id` (or `session_id`) in run metadata so
   turns group in the Threads view.
5. **Guardrails and routing** (input screens, approval, budget) are their own
   graph nodes, so they appear as named spans before the agent runs.
6. **Verify before calling it done:** run one real turn and confirm the
   whole path nests under one root with no stray roots (query
   `/api/v2/runs/query`; `Client.list_runs` is deprecated and flags the API
   key). Tests run with `LANGSMITH_TRACING=false` (`tests/conftest.py`).

## Keep the project-flow slides current

`docs/slides/project-flow.html` is the project walkthrough deck (visual-explainer slide deck, self-contained HTML, no build step).

Before any commit + push you make in this repo:

1. Check whether the change affects what the deck shows: services/ports/stores, the query flow, MCP tools (count, read-only vs mutating), ingest pipelines, retrieval knobs, eval results (`evals/rag/results_*.json`, `evals/agent/results_*.json`), M5 build-order status, open decisions, or next steps.
2. If it does, edit the affected slides **in place** in that file (no copies, no new deck). Take every number from the repo, never from memory.
3. Re-run the overflow check: open it in headless Edge/Chrome with `--force-prefers-reduced-motion` at 1440×900 and 1280×600 and confirm the console logs `Slide delivery check passed`.
4. Include the updated deck in the same commit, and say in the commit message which slides changed.

If nothing the deck shows changed, leave it alone.

Safety net for pushes made outside Claude: `.githooks/pre-push` warns (never blocks) when pushed commits touch service code, eval results, or `docs/M5_agent_features.md` without touching the deck. Enable once per clone with `git config core.hooksPath .githooks`. When committing the hook, keep it executable: `git add --chmod=+x .githooks/pre-push`.
