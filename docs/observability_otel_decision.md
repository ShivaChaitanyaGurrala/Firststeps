# Observability: LangSmith tracing now, OpenTelemetry later (maybe never)

Status: decided 2026-12-08. Versions checked: `langsmith` 0.11.2, `mcp` 2.0.0,
`opentelemetry-sdk` 1.44.0.

## Decision

- **Now:** distributed tracing uses LangSmith's own propagation
  (`langsmith-trace` + `baggage` headers). One agent turn is one nested trace
  in LangSmith across agent → mcp_server → rag_service / data_service. The
  rules for keeping it that way are in `CLAUDE.md` ("Observability: one
  request = one trace").
- **Later, optional:** add OpenTelemetry *alongside* it (option C below),
  exported to a separate backend such as Jaeger. It's parked for the last
  milestone and may never be built: this project doesn't need it to reach its
  goals.
- **Rejected:** replacing LangSmith propagation with OTel (options A and B).
  Both lose something we use today. The reasons are under "What we observed".

## What we have today

| Hop | How the trace crosses it | Code |
|---|---|---|
| agent → mcp_server | `langsmith-trace` + `baggage` in the MCP request's `_meta` | `agent/mcp_tools.py::_trace_meta` |
| inside mcp_server | `LangSmithTraceMiddleware` continues the trace and opens one `mcp_server:<tool>` span per `tools/call` | `mcp_server/tracing.py` |
| mcp_server → rag_service / data_service | httpx request hook adds the same two headers | `mcp_server/tracing.py::inject_trace_headers` |
| rag_service | `langsmith.middleware.TracingMiddleware` | `rag_service/main.py` |
| data_service | `ContinueTraceMiddleware`: one span per request, only when a parent arrives | `data_service/tracing.py` |

The caller's LangSmith project travels in `baggage`, so every span lands in
the agent's project. A live turn produced this single tree:

```
LangGraph
  react › LangGraph
    agent › ChatOpenAI
    tools › search_titles
      mcp_server:search_titles
        GET /titles                         (data_service)
    tools › search_reviews
      mcp_server:search_reviews
        search_endpoint                     (rag_service)
          rag_search › chroma_similarity_search, cohere_rerank
    agent › ChatOpenAI
```

Known gaps, each closable with a hand-written `@traceable` span if a
debugging session needs it:

- mcp_server's outgoing HTTP calls have no client-side span, so retries
  (`_post_idempotent`) and unreachable services don't show up.
- There are no SQL spans inside data_service.
- There are no spans for TMDB API calls (`trigger_sync`).
- The Voyage query-embedding call has no span of its own.

## Why OpenTelemetry is worth knowing

OTel is the vendor-neutral standard for traces, metrics and logs. What it
gives that our setup doesn't:

1. **Portability.** W3C `traceparent` / `tracestate` is understood by Jaeger,
   Grafana Tempo, Datadog, Honeycomb, New Relic, Azure Monitor, AWS X-Ray,
   and LangSmith's OTLP endpoint. Switching backends is an exporter config
   change. Our `langsmith-trace` header only means something to LangSmith.
2. **Auto-instrumentation.** Packages for FastAPI, httpx, SQLAlchemy,
   psycopg, requests, gRPC and more create spans with no hand-written code.
   That would close every gap listed above. With LangSmith propagation, each
   span is written by hand.
3. **Interop with code we don't own.** Third-party MCP clients and servers,
   API gateways and service meshes pass `traceparent`. The MCP Python SDK v2
   already traces with OTel by default: the client puts `traceparent` into
   `_meta` (`mcp/shared/jsonrpc_dispatcher.py`) and the server ships an
   `OpenTelemetryMiddleware` that's on by default (`mcp/server/_otel.py`).
   Today those spans go nowhere because no exporter is configured.
4. **Infrastructure observability.** Metrics (latency percentiles, error
   rates, saturation), log correlation by trace id, alerting and service maps.
   LangSmith covers the LLM layer (runs, tokens, evals, Threads), not this.
5. **Cost and retention control.** Sampling, plus routing high-volume
   low-value spans (every SQL query) to cheap storage instead of an LLM
   tracing quota. LangSmith retention on this account is 14 days.
6. **Career relevance.** Client environments usually already have an OTel
   pipeline, and FDE work expects you to plug into it.

None of these is blocking for a single-user learning lab whose observability
need is "see what the agent did".

## How LangSmith handles OpenTelemetry

- **OTLP ingest.** LangSmith accepts OTel spans at
  `https://api.smith.langchain.com/otel/v1/traces`, with headers `x-api-key`
  and `Langsmith-Project`. Plain OTel traces appear as normal nested runs.
- **SDK tracing modes** (`LANGSMITH_TRACING_MODE`, or
  `Client(tracing_mode=...)`):
  - `langsmith` (default): native runs, which is what we use.
  - `otel`: every LangSmith run is exported as an OTel span instead.
  - `hybrid`: both. Meant for sending OTel copies to a second backend.
- **ID mapping.** A run's id is a 16-byte UUID. An OTel span id is 8 bytes.
  - On ingest, LangSmith derives the run id from the span id, zero-padded:
    `00000000-0000-0000-<span id>`.
  - When the SDK exports a native run as OTel, it uses the run UUID's first
    8 bytes as the span id.
  - The two directions don't round-trip, so a plain OTel span can't name a
    native run as its parent.
- **Override attributes.** The documented workaround is to set these on the
  OTel span: `langsmith.trace.id`, `langsmith.span.parent_id`,
  `langsmith.span.id`, `langsmith.span.dotted_order`, and optionally
  `langsmith.trace.session_name`. The span is then placed under the given
  native run.
- **Evals.** The OTel export path in the SDK carries no
  `reference_example_id`, and `evaluate()` / `aevaluate()` have no OTel
  handling. In `otel` mode, the link between experiment runs and dataset
  examples would most likely be lost. This was read from the SDK source, not
  tested live.

## What we observed (2026-12-08)

Tests were run directly against LangSmith. The test projects were deleted
afterwards.

| # | Test | Result |
|---|---|---|
| 1 | Plain OTel trace (root + child) sent to the OTLP endpoint | ✅ Appears, nested correctly. Run ids are `00000000-0000-0000-<span id>`. |
| 2 | OTel span whose parent context is a native run (trace id = native trace UUID, span id = first 8 bytes of the run UUID) | ❌ Never appears: the parent id it maps to doesn't exist. |
| 3 | Same span with the override attributes | ✅ Joins the native trace under the right run. |
| 4 | Plain OTel children of the span from test 3, same project or another project, with or without the native trace id as OTel trace id | ❌ None appeared after 2+ minutes. |

Conclusion from test 4: in a mixed setup, only spans that carry the override
attributes join the native tree. To get one LangSmith tree with OTel
downstream, every service would need:

- a custom span processor that writes the override attributes on every span;
- a way to carry the parent's `dotted_order` across each process boundary.

That rebuilds what our LangSmith headers already do, with more moving parts.

Other findings along the way:

- **Deprecated `Client.list_runs()`.** It's scheduled for removal, and each
  call flags the API key with a "deprecated endpoint" banner (the endpoint
  stops working 2027-02-15). Use `POST /api/v2/runs/query` instead.
  - Valid `selects` include `id`, `name`, `run_type`, `start_time`,
    `trace_id` and `dotted_order`; `parent_run_id` is rejected.
  - Tree depth can be read from `dotted_order`.
- **The SDK's replacement call fails here.** `client.runs.query()` in 0.11.2
  returns an async paginator that failed with
  `TypeError: unsupported operand type(s) for +: 'float' and 'Timeout'`
  (an SDK bug). Calling the REST endpoint directly with httpx works.
- **Threads view.** It groups runs by `thread_id` / `session_id` /
  `conversation_id` metadata. LangGraph copies `configurable.thread_id` into
  run metadata automatically. If threads seem to be missing, check the time
  filter first.
- **Tests were polluting traces.** pytest runs were uploading dozens of stray
  root traces into the agent's project. They now run with
  `LANGSMITH_TRACING=false` (`tests/conftest.py`).

## Options considered

| Option | What it is | Verdict |
|---|---|---|
| **A** | LangSmith for the agent + OTel for services, sent to Jaeger | Rejected. The full tree lives in Jaeger and LangSmith loses the downstream spans. Sending OTel to LangSmith instead needs the per-span override glue (test 4). |
| **B** | Everything in OTel mode, into LangSmith | Rejected. Most likely breaks dataset-linked experiments (13 so far: 9 agent, 4 RAG). |
| **C** | Keep LangSmith propagation; add OTel alongside, sent to Jaeger | **Chosen, but deferred** to the last milestone, possibly never built. |

## If option C is picked up later

1. Dependencies: `opentelemetry-exporter-otlp-proto-http`, plus
   `opentelemetry-instrumentation-fastapi`, `-httpx` and `-sqlalchemy`.
2. One `otel.py` per service that sets a global `TracerProvider` with an OTLP
   exporter pointed at Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT`) and a
   per-service `service.name`. Add a Jaeger container next to Postgres and
   Chroma.
3. Instrument FastAPI (data_service, rag_service), httpx (mcp_server clients)
   and SQLAlchemy (data_service).
4. mcp_server needs nothing extra: the SDK's `OpenTelemetryMiddleware` is
   already on.
5. Agent: the MCP client already injects `traceparent`. To parent it under
   the agent's turn in Jaeger, open an OTel span around each tool call.
6. Keep LangSmith propagation and its `CLAUDE.md` rule unchanged. OTel is
   additive.
7. Verify: one turn shows one tree in LangSmith (as now) and one tree in
   Jaeger covering the same hops plus SQL and HTTP-client spans.

## Sources

- [Trace with OpenTelemetry (LangSmith docs)](https://docs.langchain.com/langsmith/trace-with-opentelemetry)
- [Introducing End-to-End OpenTelemetry Support in LangSmith](https://blog.langchain.com/end-to-end-opentelemetry-langsmith/)
- [Write traces to multiple destinations with replicas](https://docs.langchain.com/langsmith/trace-replicas)
- [Trace Pipecat agents](https://docs.langchain.com/langsmith/trace-with-pipecat): without `LANGSMITH_TRACING_MODE=otel`, LangChain runs form a separate trace
- [LangSmith Cloud changelog](https://docs.langchain.com/langsmith/changelog)
- Installed SDK source: `langsmith/_internal/otel/_otel_exporter.py`, `langsmith/_internal/_otel_utils.py`, `langsmith/client.py` (`_resolve_tracing_mode`), `mcp/server/_otel.py`, `mcp/shared/jsonrpc_dispatcher.py`
