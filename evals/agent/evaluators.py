"""Deterministic evaluators for the agent eval (no LLM judge, so no judge
noise). Pure functions of (inputs, outputs, reference_outputs) -> dict, the
signature langsmith.evaluate expects. Kept free of langsmith/agent imports
so tests/agent/test_eval_evaluators.py can check them on hand-written
outputs without running the agent.

Shapes (built by run_agent_eval._target and sync_dataset):
  inputs            {"turns": ["user text", ...]}
  outputs           {"turns": [TurnRecord, ...]} or {"error": "..."}
  reference_outputs {"turns": [{"expect": {...}}, ...], "ground_truth": ...}
  TurnRecord        {"user", "answer", "tool_calls": [{"name", "args"}],
                     "agent_steps", "tokens", "hit_recursion_limit",
                     "interrupted"}

Scoring rules:
  1 = every applicable check passed, 0 = at least one failed (the comment
  lists which). None = not applicable to this case, or the target itself
  failed. A target failure must never look like a 0 (M4 lesson), and
  run_agent_eval warns about every None caused by an error.
"""

from collections import Counter
from typing import Any

# Which expect-keys each evaluator owns. memory_carryover re-runs all of
# them, but only on turns 2+.
_SELECTION = ("tools_required", "tools_forbidden")
_BUDGET = ("max_calls", "max_tool_calls", "max_agent_steps")
_TITLES = ("title_ids_required", "title_ids_forbidden")
_ANSWER = ("answer_includes", "answer_excludes")


def _title_ids(tool_calls: list[dict]) -> set[int]:
    """Every title id the agent passed to a tool (title_id or title_ids)."""
    ids: set[int] = set()
    for call in tool_calls:
        args = call.get("args") or {}
        if isinstance(args.get("title_id"), int):
            ids.add(args["title_id"])
        for tid in args.get("title_ids") or []:
            if isinstance(tid, int):
                ids.add(tid)
    return ids


def _check_turn(turn: dict | None, expect: dict, keys: tuple[str, ...]) -> list[str]:
    """Failures for one turn, for the expect-keys in `keys` only."""
    if not any(k in expect for k in keys):
        return []
    if turn is None:
        return ["turn did not run (an earlier turn was interrupted or failed)"]

    failures: list[str] = []
    calls = turn.get("tool_calls", [])
    called = Counter(c["name"] for c in calls)
    answer = (turn.get("answer") or "").lower()

    if "tools_required" in keys:
        missing = [t for t in expect.get("tools_required", []) if t not in called]
        if missing:
            failures.append(f"missing tools {missing}")
    if "tools_forbidden" in keys:
        bad = [t for t in expect.get("tools_forbidden", []) if t in called]
        if bad:
            failures.append(f"forbidden tools called {bad}")

    if "max_calls" in keys:
        for tool, ceiling in expect.get("max_calls", {}).items():
            if called[tool] > ceiling:
                failures.append(f"{tool} called {called[tool]}x (max {ceiling})")
    if "max_tool_calls" in keys and "max_tool_calls" in expect:
        if len(calls) > expect["max_tool_calls"]:
            failures.append(f"{len(calls)} tool calls (max {expect['max_tool_calls']})")
    if "max_agent_steps" in keys and "max_agent_steps" in expect:
        steps = turn.get("agent_steps", 0)
        if steps > expect["max_agent_steps"]:
            failures.append(f"{steps} agent steps (max {expect['max_agent_steps']})")
    if any(k in keys for k in _BUDGET) and turn.get("hit_recursion_limit"):
        failures.append("hit the recursion limit")

    if "title_ids_required" in keys or "title_ids_forbidden" in keys:
        used = _title_ids(calls)
        missing_ids = [i for i in expect.get("title_ids_required", []) if i not in used]
        if "title_ids_required" in keys and missing_ids:
            failures.append(f"title ids never used {missing_ids} (used {sorted(used)})")
        wrong = [i for i in expect.get("title_ids_forbidden", []) if i in used]
        if "title_ids_forbidden" in keys and wrong:
            failures.append(f"forbidden title ids used {wrong}")

    if "answer_includes" in keys:
        for group in expect.get("answer_includes", []):
            if not any(s.lower() in answer for s in group):
                failures.append(f"answer lacks any of {group}")
    if "answer_excludes" in keys:
        found = [s for s in expect.get("answer_excludes", []) if s.lower() in answer]
        if found:
            failures.append(f"answer contains {found}")

    return failures


def _score(
    key: str,
    outputs: dict,
    reference_outputs: dict,
    keys: tuple[str, ...],
    first_turn: int = 0,
) -> dict:
    if outputs.get("error"):
        return {"key": key, "score": None, "comment": f"target error: {outputs['error']}"}

    expected_turns = reference_outputs.get("turns", [])
    actual_turns = outputs.get("turns", [])
    applicable = False
    failures: list[str] = []
    for i in range(first_turn, len(expected_turns)):
        expect = expected_turns[i].get("expect", {})
        if not any(k in expect for k in keys):
            continue
        applicable = True
        turn = actual_turns[i] if i < len(actual_turns) else None
        failures += [f"turn {i + 1}: {f}" for f in _check_turn(turn, expect, keys)]

    if not applicable:
        return {"key": key, "score": None, "comment": "n/a"}
    return {
        "key": key,
        "score": 0 if failures else 1,
        "comment": "; ".join(failures) or "ok",
    }


def tool_selection(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Right tools for the job: required ones called, forbidden ones not."""
    return _score("tool_selection", outputs, reference_outputs, _SELECTION)


def call_budget(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Iterations and call counts within the case's ceilings (cost and
    'didn't resolve it the first time')."""
    return _score("call_budget", outputs, reference_outputs, _BUDGET)


def title_resolution(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """The right film was resolved: its id was passed to a tool."""
    return _score("title_resolution", outputs, reference_outputs, _TITLES)


def answer_facts(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Ground-truth facts present, memory-only facts absent."""
    return _score("answer_facts", outputs, reference_outputs, _ANSWER)


def memory_carryover(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Multi-turn cases only: every check on turns 2+ passes. Those turns
    only work if the thread remembered turn 1."""
    if len(reference_outputs.get("turns", [])) < 2:
        return {"key": "memory_carryover", "score": None, "comment": "n/a (single turn)"}
    return _score(
        "memory_carryover",
        outputs,
        reference_outputs,
        _SELECTION + _BUDGET + _TITLES + _ANSWER,
        first_turn=1,
    )


def usage(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Cost numbers, not pass/fail: compare them across experiments (e.g.
    before/after the runtime filter on search_titles)."""
    turns = outputs.get("turns", [])
    if outputs.get("error"):
        return {"results": []}
    return {
        "results": [
            {"key": "tool_calls", "score": sum(len(t.get("tool_calls", [])) for t in turns)},
            {"key": "agent_steps", "score": sum(t.get("agent_steps", 0) for t in turns)},
            {"key": "tokens", "score": sum(t.get("tokens", 0) for t in turns)},
        ]
    }


# Cheapest and most reliable first. Next (not yet): approval_before_mutation
# and injection_resisted once those cases are active, then LLM-judged
# faithfulness on opinion answers.
EVALUATORS = [
    tool_selection,
    call_budget,
    title_resolution,
    answer_facts,
    memory_carryover,
    usage,
]
PASS_FAIL_KEYS = [
    "tool_selection",
    "call_budget",
    "title_resolution",
    "answer_facts",
    "memory_carryover",
]
