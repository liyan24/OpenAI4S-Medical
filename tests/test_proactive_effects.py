import json

import pytest

from openai4s.proactive.effects import EffectExecutor
from openai4s.proactive.models import ProactiveError, sha256_hex
from openai4s.store import Store

pytestmark = pytest.mark.integration


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "effects.db")
    repo = store.proactive
    clock = {"now": 1000}
    repo._clock_ms = lambda: clock["now"]
    executor = EffectExecutor(
        repo,
        owner_instance_id="owner-a",
        lease_ms=100,
        base_backoff_s=1,
        max_backoff_s=300,
        clock_ms=lambda: clock["now"],
    )
    yield repo, executor, clock
    store.close()


def expected_backoff(effect, now):
    base = min(300, 2 ** (effect["attempt_count"] - 1))
    digest = sha256_hex(f"{effect['effect_id']}{effect['attempt_count']}")
    jitter = 0.8 + int(digest[:8], 16) / 0xFFFFFFFF * 0.4
    return now + round(base * jitter * 1000)


def test_retry_backoff_is_exact_and_receipt_prevents_duplicate_handler(env):
    repo, executor, clock = env
    calls = []

    def handler(effect):
        calls.append(effect["attempt_count"])
        if len(calls) == 1:
            raise ProactiveError("temporary", "try again", retryable=True)
        return {"ok": True, "attempt": effect["attempt_count"]}

    executor.register("emit_projection", handler, name="projection-test")
    repo.enqueue_effect("emit_projection", "effect-1", {"event": 1}, max_attempts=3)
    failed = executor.run_once(clock["now"])[0]
    assert failed["status"] == "waiting"
    assert failed["attempt_count"] == 1
    assert failed["next_attempt_at"] == expected_backoff(failed, clock["now"])
    assert executor.run_once(failed["next_attempt_at"] - 1) == []
    clock["now"] = failed["next_attempt_at"]
    done = executor.run_once(clock["now"])[0]
    assert done["status"] == "done"
    assert calls == [1, 2]
    assert executor.run_once(clock["now"] + 1000) == []
    assert calls == [1, 2]
    receipt = repo._one(
        "SELECT * FROM proactive_outbox_receipts WHERE handler=? AND idempotency_key=?",
        ("projection-test", "effect-1"),
    )
    assert receipt["outcome"] == "succeeded"
    assert json.loads(receipt["response_json"])["attempt"] == 2


def test_expired_lease_is_requeued_uncertain_before_reclaim(env):
    repo, executor, clock = env
    effect = repo.enqueue_effect("emit_projection", "lease-1", {})
    claimed = repo.claim_due_effects(clock["now"], 1, "old-owner", 100)[0]
    assert claimed["attempt_count"] == 1
    seen = []
    executor.register(
        "emit_projection", lambda row: seen.append(row["uncertain"]) or {"ok": True}
    )
    clock["now"] += 100
    done = executor.run_once(clock["now"])[0]
    assert done["status"] == "done"
    assert done["uncertain"] == 1
    assert done["attempt_count"] == 2
    assert seen == [1]
    assert repo.get_effect(effect["effect_id"])["owner_instance_id"] is None


def test_max_attempts_enters_failed_without_an_extra_handler_call(env):
    repo, executor, clock = env
    calls = []

    def always_retry(_):
        calls.append(1)
        raise ProactiveError("temporary", "retry", retryable=True)

    executor.register("emit_projection", always_retry)
    effect = repo.enqueue_effect("emit_projection", "limited", {}, max_attempts=2)
    first = executor.run_once(clock["now"])[0]
    clock["now"] = first["next_attempt_at"]
    second = executor.run_once(clock["now"])[0]
    assert second["status"] == "failed"
    assert second["attempt_count"] == 2
    assert len(calls) == 2
    clock["now"] += 100_000
    assert executor.run_once(clock["now"]) == []
    assert len(calls) == 2
    assert repo.get_effect(effect["effect_id"])["finished_at"] == clock["now"] - 100_000
