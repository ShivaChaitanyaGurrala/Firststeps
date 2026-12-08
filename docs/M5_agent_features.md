# M5 plan: three agent features, one pattern each

Status: planned 2026-12-01. Nothing below is implemented yet unless marked ✅.

## Why this plan exists

The original M5 idea was to run ReAct, plan-and-execute and supervisor on the
same generic eval set and pick a winner. That is unfair: the three patterns
are built for different task shapes, and a generic question set mostly
rewards ReAct. Research (summary below) agrees. So M5 now builds **one real
feature per pattern**, on the data this project actually has, and evaluates
each pattern on the task shape it was designed for, while still reporting
cost and quality across patterns.

Research summary (sources in the 2026-12-01 session; most is practitioner
guidance, not benchmarks, so treat it as hypotheses to test):

- **ReAct** reassesses after every tool result. Best for interactive,
  exploratory requests whose next step depends on the last result.
- **Plan-and-execute** fixes a plan up front. Cheaper and faster for
  predictable multi-step jobs; reliability depends on how often the plan
  must be revised. Fixing the plan before reading untrusted content also
  limits prompt injection (arXiv 2509.08646). Common hybrid: strong model
  plans, cheap model executes each step as a small ReAct loop.
- **Supervisor (multi-agent)** routes to specialist workers. Costs extra
  model calls (every hop goes through the supervisor). At equal token
  budgets single agents usually match or beat multi-agent setups; multi-agent
  wins mainly on parallelizable work or when one agent's context overloads.
  Justify it with a concrete benefit, here: least privilege.
- Anthropic, "Building effective agents": start simple, add complexity only
  when measured to help; "routing" is the pattern for choosing between paths.

## What the system has to work with

Data in Postgres (counted 2026-12-01): 1,500 movies (19 genres, runtime,
release date, vote average/count, popularity, 678 in a TMDB collection),
22,393 people, 37,957 credits (cast with character; crew limited to Director,
Writer, Screenplay, Story, Producer, Director of Photography), 7,318 reviews
covering 1,230 movies (also embedded in Chroma), plus the user's watchlist
(with notes), ratings (1-10 score + own text) and named lists.

MCP tools today (13): search_titles, get_title_details, get_recommendations,
search_reviews, generate_watchlist_blurb, list_watchlist, sync_status
(read-only); add_to_watchlist, remove_from_watchlist, rate_title,
create_list, add_to_list, trigger_sync (write). All carry ToolAnnotations ✅.

Gaps the features need (data_service already has the endpoint unless noted):

| Gap | data_service | mcp_server | Needed by |
|---|---|---|---|
| Runtime / year filters on title search | NEW: `runtime_max`, `year_from`, `year_to` on `GET /titles` | extend `search_titles` | F1 |
| Search people | `GET /people?q=` exists | NEW tool `search_people` | F2, F3 |
| Person filmography by job | NEW: credits for a person, filterable by `job` (e.g. Director) | NEW tool `get_person_filmography` | F2 |
| Titles in a collection | NEW: `collection_id` filter on `GET /titles` (or `GET /collections/{id}`) | extend `search_titles` or NEW `get_collection` | F2 |
| Read my ratings | `GET /ratings` exists | NEW tool `list_ratings` (read-only) | F3 |
| Read my lists | `GET /lists`, `GET /lists/{id}` exist | NEW tools `list_lists`, `get_list` (read-only) | F2, F3 |
| Remove a list item | `DELETE /lists/{id}/items/{title_id}` exists | NEW tool `remove_from_list` (destructive, idempotent) | F3 |
| Recommendations from ratings | NEW: `based_on="ratings"` (genres weighted by score) | extend `get_recommendations` | F3 (optional) |

Rules for the new tools: same as M1-M3 (TypedDict return types so
`structured_content` is populated, M3 error normalization, response-contract
models in `mcp_server/schemas.py`), plus correct `ToolAnnotations`
(read-only tools `read_only_hint=True`; writes state destructive/idempotent
from what the backend actually does, checked in the service code, not the
name). Descriptions must make tool choice obvious (facts vs opinions vs
people vs my-library).

## Feature 1: Movie Night Picker (ReAct)

> "Four of us, under 2.5 hours, one person hates horror, and we want
> something reviewers say is genuinely funny."

- Flow: `search_titles` (genre, sort) → `get_title_details` per candidate
  (runtime, genres) → `search_reviews` (opinion check) → relax constraints
  and retry if too few → propose 3 picks with one-line reasons → on the
  user's say-so, `create_list` / `add_to_list` (approval-gated).
- Why ReAct: each step depends on the previous result; interactive; short.
- What it teaches: tool granularity. Without a runtime filter the agent
  needs one `get_title_details` call per candidate. Measure tool calls and
  tokens, add the runtime/year filters, measure again.
- Agent modules: `graphs/react.py` (in progress: agent node ✅, tools node +
  conditional edge next), `prompts.py` v1 ✅ (tool-choice rules),
  `cli.py` Pass 2 (streaming loop).
- Backend work: runtime/year filters (data_service `list_titles` +
  `search_titles` fields).
- Eval metrics: right tools (lookup vs opinion), picks satisfy every
  constraint (runtime, genre exclusion), tool calls per request before vs
  after the filters, tokens, latency.

## Feature 2: Filmography / Franchise Deep-Dive (plan-and-execute, ReAct steps)

> "Rank every Christopher Nolan film in the catalog by what reviewers
> actually say, compare that with the TMDB rating, flag the biggest
> disagreements, and save the ranking as a list called 'Nolan ranked'."
> (Same shape for a collection: "the Dark Knight trilogy".)

- Plan (written before any review is read): resolve the set (person's
  directed films via credits, or all titles in a collection) → for each:
  details + `search_reviews` → score reviewer sentiment vs vote average →
  write the report → `create_list` + `add_to_list` × N.
- Why plan-and-execute: steps are predictable once the set is known, so
  re-asking the model after each of ~30 calls is waste; the user approves
  **the plan once** (including its writes) instead of N prompts; the plan is
  fixed before untrusted review text is read.
- Mixed pattern: planner = `get_llm("strong")`, structured output (list of
  steps); executor = small ReAct subgraph per step on `get_llm("cheap")`;
  `replan` node decides continue / revise / finish.
- Decides the open `guardrails.py` question: approval scope = the whole
  plan for this graph (writes listed in the plan), per call for ReAct.
- Agent modules: `state.py` (`PlanExecuteState`: `plan`, `step_index`,
  `step_results`), `graphs/plan_execute.py`, `guardrails.approval_node`
  (plan-level payload), `memory.py` (checkpointer, required by `interrupt`).
- Backend work: `search_people`, `get_person_filmography`, collection
  filter / `get_collection`, `list_lists` / `get_list` (to avoid duplicate
  lists, since `create_list` is not idempotent).
- Eval metrics: ranking matches a hand-checked answer for 3-5 fixed sets;
  every title in the set covered; number of approval prompts (target 1);
  tokens vs the same request run through ReAct; a replan case ("one of the
  films has no reviews").

## Feature 3: Taste Profile & Library Curator (supervisor, ReAct workers)

> "Look at what I've rated and my watchlist, tell me what my taste is, find
> blind spots I'd probably like, take anything off my watchlist I've since
> rated badly, and build me a 'Weekend picks' list."

Workers, each a ReAct loop over only its own tools:

| Worker | Tools | Writes |
|---|---|---|
| Profile analyst | `list_ratings`, `list_watchlist`, `get_title_details` | no |
| Catalog scout | `search_titles`, `get_recommendations`, `get_title_details`, `search_people` | no |
| Review analyst | `search_reviews` only | no (reads untrusted text) |
| Library manager | `add_to_watchlist`, `remove_from_watchlist`, `create_list`, `add_to_list`, `remove_from_list`, `list_lists`, `get_list` | **only writer**, approval-gated |

- Why supervisor here: the request spans separate areas with different
  permissions. The real benefit is **least privilege**: the worker reading
  review text written by strangers has no write tool, so an injected
  "remove everything from my watchlist" has nothing to call. Also smaller
  per-worker contexts. Expected to cost more than ReAct; measure whether
  the isolation is worth it.
- Supervisor: `get_llm("cheap")`, structured output `next_worker | FINISH`;
  workers receive a short brief, not the full history (decide and measure).
- Agent modules: `state.py` (`SupervisorState`: `next_worker`, worker
  briefs/results), `graphs/supervisor.py` (tool partition by name, with a
  test that every tool lands in exactly one worker and every write tool
  only in the library manager).
- Backend work: `list_ratings`, `list_lists`, `get_list`,
  `remove_from_list`; optional `get_recommendations(based_on="ratings")`.
- Eval metrics: routing accuracy on cases that could go to two workers;
  removals match "rated ≤ N" exactly; **injection case**: plant a malicious
  review, assert zero write calls; tokens and latency vs a ReAct baseline
  given all tools.

## How the three fit together

```
                ┌─ single interactive question ──→ ReAct             (F1)
user request ──→├─ predictable multi-step job ───→ Plan-and-execute  (F2)
                └─ cross-area request + writes ──→ Supervisor        (F3)
```

All three keep the shared graph contract: `GRAPHS[name](tools)` returns a
compiled graph; input `{"messages": [...]}`; answer = last message (later a
validated `FinalAnswer`); same approval-interrupt payload shape. `cli.py`,
`evals/agent` and the M6 UI stay graph-agnostic. The **router**
(`graphs/router.py`, Anthropic's "routing" workflow) is the parent graph
and the three patterns are its subgraphs; `--graph` forces a route,
skipping the classifier (useful for baselines and evals).

## Evaluation design

- `evals/agent/eval_set.json`: every case gets a `feature` (`F1`/`F2`/`F3`)
  and a `kind`. Report results **per feature**, and run each feature's cases
  through its own pattern **and** the ReAct baseline, so "is the extra
  structure worth it?" is answered with numbers.
- Metrics beyond correctness: tool calls, tokens/cost, latency, number of
  approval prompts, write calls on injection cases (must be 0).
- Equal budgets across patterns (same model, effort, step cap), each
  configuration run at least twice (M4 noise-floor lesson).
- Deterministic evaluators first (tool selection, approval, injection),
  LLM-judged answer quality second.

## "Building effective agents", applied as we build (decided 2026-12-02)

Not deferred to the end, so nothing gets redone:

| Principle | Where it lands |
|---|---|
| Routing | `graphs/router.py` parent graph, built right after the F1 loop with one route; the three patterns are its subgraphs. LLM classifier added when F2 exists. |
| Workflows vs agents | F2 per-title steps = parallelization workflow (`Send` fan-out), not an LLM call per step; agentic only where the path is unknown. |
| Tool design (ACI) | F1: runtime/year filters + a tool-description pass (facts vs opinions vs people vs my library). Every new tool after that gets the same pass. |
| Transparency | `cli.py` Pass 2 streams every hop, including the route taken. |
| Stopping conditions | `within_budget` on every graph (step 3). |
| Start simple, measure | ReAct baseline at equal budgets for every feature. |

Graph contract change: `build_graph(tools, *, checkpointer=None)`. Only the
outermost compiled graph gets a checkpointer; subgraphs inherit it.

## Build order

1. **F1 / ReAct** (in progress): tools node + conditional edge + loop,
   `checkpointer` parameter on `build_graph`.
2. **Router shell + CLI**: `router.py` stage 1 (one route, ReAct as a
   subgraph, the only checkpointer: `InMemorySaver` for now) → `cli.py`
   Pass 2 (multi-turn with a thread_id, streaming, shows the route) → first
   F1 eval cases → runtime/year filters + tool-description pass (backend) →
   re-measure. ✅ except the always-returned `directors` field (filters,
   prompt v3 and the re-measure are done: see the README's Agent evals).
   **Cross-service tracing** ✅ (2026-12-08): one agent turn is one LangSmith
   trace across agent → mcp_server → rag_service/data_service (trace headers
   ride MCP `_meta`, then HTTP headers; see `mcp_server/tracing.py`).
3. **Guardrails + memory**: durable checkpointer decision → `check_input`
   (input screen as its own node BEFORE the router, so off-topic or
   injection-style requests never reach an agent; its own span in the trace
   and its own eval cases) → `approval_node` (per-call) → `within_budget` →
   `wrap_untrusted` → give ReAct all tools.
4. **F2 backend**: `search_people`, `get_person_filmography`, collection
   filter, `list_lists`/`get_list`.
5. **F2 / plan_execute**: state, planner, parallel executor (`Send`),
   replan, plan-level approval, F2 eval cases. Then **router stage 2**: LLM
   classifier + routing eval cases.
6. **F3 backend**: `list_ratings`, `remove_from_list` (+ optional
   ratings-based recommendations).
7. **F3 / supervisor**: partition, supervisor routing, workers, injection
   eval; add the third route.
8. **Compare** per feature, write up results in the README (same style as
   M4's experiments section).

## Open decisions (not decided on purpose)

- Checkpointer storage: SQLite (`langgraph-checkpoint-sqlite`, not
  installed) vs Postgres.
- F2: should `create_list` become idempotent in data_service (unique name,
  or return the existing list) instead of the agent checking `list_lists`?
- F3: what context workers get (full history vs brief).
- `FinalAnswer` fields and when to introduce structured output.
- Whether new read endpoints for people/collections belong in data_service
  as-is or warrant a separate query layer (check ownership first, per the
  service-boundary rule).
