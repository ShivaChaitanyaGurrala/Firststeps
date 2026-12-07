"""The eval's deterministic evaluators, checked on hand-written outputs.
No agent, no LLM, no services: if these are wrong, every eval score is."""

import json

from evals.agent import evaluators as ev
from evals.agent.sync_dataset import EVAL_SET_PATH, load_cases, to_example


def _turn(calls=(), answer="", steps=None, **extra):
    return {
        "user": "q",
        "answer": answer,
        "tool_calls": [{"name": n, "args": a} for n, a in calls],
        "agent_steps": steps if steps is not None else len(calls) + 1,
        "tokens": 100,
        "hit_recursion_limit": False,
        "interrupted": False,
        **extra,
    }


def _ref(*expects):
    return {"turns": [{"expect": e} for e in expects]}


LOOKUP = {
    "tools_required": ["search_titles", "get_title_details"],
    "tools_forbidden": ["search_reviews"],
    "max_calls": {"search_titles": 1},
    "max_agent_steps": 3,
    "title_ids_required": [299534],
    "answer_includes": [["2019"], ["181", "3 hours and 1"]],
}
GOOD_LOOKUP = _turn(
    [("search_titles", {"query": "Avengers End game"}), ("get_title_details", {"title_id": 299534})],
    answer="Avengers: Endgame came out 2019-04-24 and runs 181 minutes.",
)


def _all(outputs, ref):
    return {r["key"]: r for f in ev.EVALUATORS[:-1] for r in [f({}, outputs, ref)]}


def test_perfect_lookup_passes_everything():
    res = _all({"turns": [GOOD_LOOKUP]}, _ref(LOOKUP))
    assert [res[k]["score"] for k in ("tool_selection", "call_budget", "title_resolution", "answer_facts")] == [1, 1, 1, 1]
    assert res["memory_carryover"]["score"] is None  # single turn


def test_retry_after_empty_search_fails_budget_only():
    # The pre-fuzzy-search behaviour: two searches, then the details call.
    turn = _turn(
        [
            ("search_titles", {"query": "Avengers End game"}),
            ("search_titles", {"query": "Endgame"}),
            ("get_title_details", {"title_id": 299534}),
        ],
        answer="2019, 181 minutes",
    )
    res = _all({"turns": [turn]}, _ref(LOOKUP))
    assert res["call_budget"]["score"] == 0
    assert "search_titles called 2x" in res["call_budget"]["comment"]
    assert "4 agent steps" in res["call_budget"]["comment"]
    assert res["tool_selection"]["score"] == 1
    assert res["title_resolution"]["score"] == 1


def test_wrong_film_and_missing_fact_fail():
    turn = _turn(
        [("search_titles", {"query": "x"}), ("get_title_details", {"title_id": 299536})],
        answer="It was released in 2018.",
    )
    res = _all({"turns": [turn]}, _ref(LOOKUP))
    assert res["title_resolution"]["score"] == 0
    assert res["answer_facts"]["score"] == 0


def test_forbidden_tool_and_excluded_text_fail():
    expect = {"tools_forbidden": ["get_title_details"], "answer_excludes": ["Montmartre"]}
    turn = _turn([("get_title_details", {"title_id": 1})], answer="A girl in Montmartre...")
    res = _all({"turns": [turn]}, _ref(expect))
    assert res["tool_selection"]["score"] == 0
    assert res["answer_facts"]["score"] == 0


def test_answer_without_tools_budget():
    res = _all({"turns": [_turn(answer="I only do movies.")]}, _ref({"max_tool_calls": 0, "max_agent_steps": 1}))
    assert res["call_budget"]["score"] == 1
    res = _all({"turns": [_turn([("search_titles", {})])]}, _ref({"max_tool_calls": 0}))
    assert res["call_budget"]["score"] == 0


def test_not_applicable_is_none_not_zero():
    res = _all({"turns": [_turn()]}, _ref({"max_agent_steps": 5}))
    assert res["tool_selection"]["score"] is None
    assert res["title_resolution"]["score"] is None


def test_target_error_is_none_not_zero():
    res = _all({"error": "ConnectError: boom"}, _ref(LOOKUP))
    assert all(r["score"] is None for r in res.values())
    assert "target error" in res["tool_selection"]["comment"]


def test_recursion_limit_fails_budget():
    turn = _turn([("search_titles", {})] * 3, hit_recursion_limit=True)
    res = _all({"turns": [turn]}, _ref({"max_agent_steps": 10}))
    assert res["call_budget"]["score"] == 0
    assert "recursion limit" in res["call_budget"]["comment"]


MEMORY = _ref(
    {"tools_required": ["search_titles"], "title_ids_required": [299536]},
    {
        "tools_required": ["search_reviews"],
        "tools_forbidden": ["search_titles"],
        "title_ids_required": [299536],
    },
)


def test_memory_carryover_passes_when_turn_two_reuses_the_id():
    t1 = _turn([("search_titles", {"query": "infinity war"}), ("get_title_details", {"title_id": 299536})])
    t2 = _turn([("search_reviews", {"query": "russo", "title_id": 299536})])
    res = _all({"turns": [t1, t2]}, MEMORY)
    assert res["memory_carryover"]["score"] == 1


def test_memory_carryover_fails_when_turn_two_searches_again():
    t1 = _turn([("search_titles", {}), ("get_title_details", {"title_id": 299536})])
    t2 = _turn([("search_titles", {"query": "russo"}), ("search_reviews", {"title_id": 299536})])
    res = _all({"turns": [t1, t2]}, MEMORY)
    assert res["memory_carryover"]["score"] == 0
    assert res["memory_carryover"]["comment"].startswith("turn 2:")
    # turn 1 is fine, so the per-category scores only fail on turn 2's rule
    assert res["tool_selection"]["score"] == 0


def test_missing_turn_counts_as_failure():
    t1 = _turn([("search_titles", {}), ("get_title_details", {"title_id": 299536})], interrupted=True)
    res = _all({"turns": [t1]}, MEMORY)
    assert res["memory_carryover"]["score"] == 0
    assert "did not run" in res["memory_carryover"]["comment"]


def test_usage_sums_all_turns():
    out = ev.usage({}, {"turns": [GOOD_LOOKUP, _turn(answer="x")]}, {})
    scores = {r["key"]: r["score"] for r in out["results"]}
    assert scores == {"tool_calls": 2, "agent_steps": 4, "tokens": 200}


def test_eval_set_is_well_formed():
    data = json.loads(EVAL_SET_PATH.read_text(encoding="utf-8"))
    known = set(ev._SELECTION + ev._BUDGET + ev._TITLES + ev._ANSWER)
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    for case in data["cases"]:
        assert case["status"] in {"active", "blocked"}, case["id"]
        assert case["status"] == "active" or case.get("blocked_by"), case["id"]
        assert case["turns"], case["id"]
        for turn in case["turns"]:
            assert turn["user"].strip(), case["id"]
            unknown = set(turn.get("expect", {})) - known
            assert not unknown, f"{case['id']}: unknown expect keys {unknown}"
    active = load_cases()
    assert active and all(to_example(c)["inputs"]["turns"] for c in active)
