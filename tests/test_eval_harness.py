"""The eval harness on all 300 gold conversations must stay accurate (regression guard)."""
import asyncio
import os

from eval.run_eval import load_samples, run_offline

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "data", "sample_conversations.jsonl")


def test_gold_conversations_with_flaky_tms():
    run = asyncio.run(run_offline(load_samples(SAMPLES), fail_rate=0.25, lost_rate=0.25))
    res = run["results"]
    acc = sum(r["passed"] for r in res) / len(res)
    failures = [(r["id"], r["failures"]) for r in res if not r["passed"]][:5]
    assert acc >= 0.98, failures
    assert run["metrics"]["cost"]["per_rescued_inr"] < 10
