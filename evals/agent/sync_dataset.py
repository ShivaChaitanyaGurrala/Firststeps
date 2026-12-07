"""Mirror eval_set.json's ACTIVE cases into a LangSmith Dataset, the way
evals/rag/sync_dataset.py does for the RAG eval. eval_set.json stays the
source of truth; this only copies it.

The dataset holds exactly the active cases: new ones are created, changed
ones updated in place (stable ids from the case id), and examples whose case
was removed or is now blocked are deleted, so a run never scores a stale
case. run_agent_eval.py calls sync() before every run.

    python -m evals.agent.sync_dataset
"""

import json
import uuid
from pathlib import Path

from langsmith import Client

import agent.config  # noqa: F401  side effect: exports LANGSMITH_* from .env

EVAL_SET_PATH = Path(__file__).parent / "eval_set.json"
DATASET_NAME = "tmdb-agent-eval-set"

# Fixed namespace so uuid5(case id) is stable across runs.
_ID_NAMESPACE = uuid.UUID("5d1c7e0a-9b3f-4c2e-8a61-2f0d4b7c9e13")


def load_cases(status: str = "active") -> list[dict]:
    cases = json.loads(EVAL_SET_PATH.read_text(encoding="utf-8"))["cases"]
    return [c for c in cases if c.get("status") == status]


def to_example(case: dict) -> dict:
    return {
        "id": uuid.uuid5(_ID_NAMESPACE, case["id"]),
        "inputs": {"turns": [t["user"] for t in case["turns"]]},
        "outputs": {
            "turns": [{"expect": t.get("expect", {})} for t in case["turns"]],
            "ground_truth": case.get("ground_truth"),
        },
        "metadata": {
            "case_id": case["id"],
            "feature": case["feature"],
            "kind": case["kind"],
            "turns": len(case["turns"]),
        },
    }


def sync() -> None:
    client = Client()
    examples = [to_example(c) for c in load_cases()]
    if not client.has_dataset(dataset_name=DATASET_NAME):
        client.create_dataset(
            DATASET_NAME, description="M5 agent golden set, mirrors evals/agent/eval_set.json"
        )
    existing = {ex.id for ex in client.list_examples(dataset_name=DATASET_NAME)}
    wanted = {ex["id"] for ex in examples}

    to_update = [ex for ex in examples if ex["id"] in existing]
    to_create = [ex for ex in examples if ex["id"] not in existing]
    stale = list(existing - wanted)
    if to_update:
        client.update_examples(dataset_name=DATASET_NAME, updates=to_update)
    if to_create:
        client.create_examples(dataset_name=DATASET_NAME, examples=to_create)
    if stale:
        client.delete_examples(example_ids=stale)
    print(
        f"Synced {len(examples)} active cases to '{DATASET_NAME}' "
        f"({len(to_update)} updated, {len(to_create)} created, {len(stale)} removed)"
    )


if __name__ == "__main__":
    sync()
