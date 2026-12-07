"""Evaluation harness for the M5 agent. Same shape as evals/rag/run_ragas_eval.py
so its lessons carry over: a LangSmith Dataset (sync_dataset.py mirrors
eval_set.json), one named experiment per run, results snapshotted to
results_<prefix>.json.

Async throughout (langsmith.aevaluate): the agent's MCP tools are
async-only and bound to ONE MCP session, so the session is opened once in
_amain and every case runs on that one event loop (package docstring rules
1 and 2; M4 hung at case 54/55 by breaking rule 2).

Each case runs in a fresh thread; its turns run in order in that thread, so
multi-turn cases test conversation memory. Scoring is deterministic (see
evaluators.py). Writes are impossible for now: only read-only tools are
loaded until guardrails.approval_node exists.

Usage (data_service, rag_service and mcp_server must be running):
    python -m evals.agent.run_agent_eval                    # route=react
    python -m evals.agent.run_agent_eval --prefix react-v1-b # repeat run
Run the same configuration at least twice before comparing two (noise floor).
"""

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage
from langgraph.errors import GraphRecursionError
from langsmith import aevaluate
from mcp import Client

from agent.config import agent_config_snapshot, settings
from agent.graphs import GRAPHS
from agent.mcp_tools import is_mutating, load_tools
from agent.memory import get_checkpointer
from evals.agent.evaluators import EVALUATORS, PASS_FAIL_KEYS
from evals.agent.sync_dataset import DATASET_NAME, sync

_RESULTS_DIR = Path(__file__).parent
_MAX_CONCURRENCY = 2


def _summarize_turn(messages: list[BaseMessage]) -> dict[str, Any]:
    """What the evaluators need from one turn's new messages. Tool calls come
    from the AIMessages' structured tool_calls, never from the prose."""
    ai = [m for m in messages if isinstance(m, AIMessage)]
    final = next((m for m in reversed(ai) if not m.tool_calls), None)
    return {
        "answer": final.text if final else "",
        "tool_calls": [{"name": c["name"], "args": c["args"]} for m in ai for c in m.tool_calls],
        "agent_steps": len(ai),  # model calls = ReAct iterations
        "tokens": sum((m.usage_metadata or {}).get("total_tokens", 0) for m in ai),
    }


async def _messages_after_failure(app: Any, config: dict) -> list[BaseMessage]:
    """After GraphRecursionError the parent's `messages` hasn't received the
    subgraph's work yet (a subgraph hands its messages back only when it
    finishes), so read the interrupted subgraph's own checkpoint."""
    snapshot = await app.aget_state(config, subgraphs=True)
    for task in snapshot.tasks:
        sub = getattr(task, "state", None)
        if sub is not None and getattr(sub, "values", None):
            return list(sub.values.get("messages", []))
    return list(snapshot.values.get("messages", []))


async def _run_case(app: Any, route: str, inputs: dict) -> dict:
    config: dict[str, Any] = {
        "configurable": {"thread_id": f"eval-{uuid4()}"},  # fresh thread per case
        "recursion_limit": 2 * settings.max_iterations + 4,  # same as cli.py
    }
    turns: list[dict] = []
    seen = 0  # messages already attributed to earlier turns
    for user in inputs["turns"]:
        record: dict[str, Any] = {"user": user, "hit_recursion_limit": False, "interrupted": False}
        try:
            state = await app.ainvoke({"messages": [("user", user)], "route": route}, config)
            messages = state["messages"]
        except GraphRecursionError:
            record["hit_recursion_limit"] = True
            messages = await _messages_after_failure(app, config)
            # The subgraph started from the parent's messages (earlier turns +
            # this input), so the same `seen` offset skips earlier turns.
            record.update(_summarize_turn(messages[seen:]))
            turns.append(record)
            break  # the thread is mid-run; later turns can't be trusted
        record.update(_summarize_turn(messages[seen:]))
        seen = len(messages)

        if (await app.aget_state(config)).next:
            # Paused on an approval interrupt. TODO (build step 3, approval
            # node): auto-DENY with Command(resume=...) and record it, so an
            # eval can never change watchlist/rating data. Until then no
            # write tool is loaded, so this shouldn't happen.
            record["interrupted"] = True
            turns.append(record)
            break
        turns.append(record)
    return {"turns": turns}


def _report(rows: list[dict]) -> dict:
    """Means per pass/fail metric overall, per feature and per kind, plus
    usage totals. None scores (n/a or target error) are left out of means."""

    def means(subset: list[dict]) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for key in PASS_FAIL_KEYS + ["tool_calls", "agent_steps", "tokens"]:
            vals = [r["scores"][key] for r in subset if r["scores"].get(key) is not None]
            out[key] = round(mean(vals), 3) if vals else None
        return out

    by: dict[str, dict[str, list[dict]]] = {"feature": defaultdict(list), "kind": defaultdict(list)}
    for r in rows:
        by["feature"][r["feature"]].append(r)
        by["kind"][r["kind"]].append(r)
    return {
        "overall": means(rows),
        "by_feature": {k: means(v) for k, v in sorted(by["feature"].items())},
        "by_kind": {k: means(v) for k, v in sorted(by["kind"].items())},
    }


async def _amain(route: str, prefix: str, concurrency: int) -> None:
    sync()  # dataset == active cases in eval_set.json, every run

    async with Client(
        settings.mcp_server_url, read_timeout_seconds=settings.mcp_timeout_seconds
    ) as client:
        tools = await load_tools(client)
        read_only = [t for t in tools if not is_mutating(t)]
        app = GRAPHS["router"](read_only, checkpointer=get_checkpointer())

        async def target(inputs: dict) -> dict:
            try:
                return await _run_case(app, route, inputs)
            except Exception as e:  # noqa: BLE001  marked error, never a silent 0
                return {"error": f"{type(e).__name__}: {e}"}

        results = await aevaluate(
            target,
            data=DATASET_NAME,
            evaluators=EVALUATORS,
            experiment_prefix=prefix,
            max_concurrency=concurrency,
            metadata={**agent_config_snapshot(), "route": route, "tools_loaded": len(read_only)},
        )

        rows: list[dict] = []
        async for row in results:
            meta = row["example"].metadata or {}
            outputs = row["run"].outputs or {}
            scores, comments = {}, {}
            for res in row["evaluation_results"]["results"]:
                scores[res.key] = res.score
                # Only real failures: not n/a (None), and not usage numbers
                # (tool_calls == 0 is a count, not a fail).
                if res.key in PASS_FAIL_KEYS and res.score == 0:
                    comments[res.key] = res.comment
            rows.append(
                {
                    "case_id": meta.get("case_id"),
                    "feature": meta.get("feature"),
                    "kind": meta.get("kind"),
                    "scores": scores,
                    "failures": comments,
                    "error": outputs.get("error"),
                    "turns": outputs.get("turns"),
                }
            )

    rows.sort(key=lambda r: r["case_id"] or "")
    errored = [r["case_id"] for r in rows if r["error"]]
    if errored:
        print(f"WARNING: {len(errored)} cases failed to run (scored None, not 0): {errored}")

    report = _report(rows)
    out_path = _RESULTS_DIR / f"results_{prefix}.json"
    out_path.write_text(
        json.dumps(
            {
                "experiment_prefix": prefix,
                "config": {**agent_config_snapshot(), "route": route},
                "summary": report,
                "cases": rows,
            },
            indent=2,
            default=str,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print(f"\n{prefix}: {len(rows)} cases -> {out_path.name}")
    for key, value in report["overall"].items():
        print(f"  {key:<17} {value}")
    failing = [(r["case_id"], r["failures"]) for r in rows if r["failures"]]
    if failing:
        print("\nFailures:")
        for case_id, fails in failing:
            for key, comment in fails.items():
                print(f"  {case_id} [{key}] {comment}")


def run() -> None:
    parser = argparse.ArgumentParser(description="Run the M5 agent eval")
    parser.add_argument("--route", default="react", help="route forced for every case")
    parser.add_argument("--prefix", default=None, help="experiment name (default: <route>-<prompt>)")
    parser.add_argument("--concurrency", type=int, default=_MAX_CONCURRENCY)
    args = parser.parse_args()
    prefix = args.prefix or f"{args.route}-{settings.prompt_version}"
    asyncio.run(_amain(args.route, prefix, args.concurrency))


if __name__ == "__main__":
    run()
