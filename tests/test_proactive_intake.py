import pytest

from openai4s.proactive.intake import IntakeService
from openai4s.proactive.models import ProactiveError, SourceBatch, SourceEvent
from openai4s.store import Store

pytestmark = pytest.mark.unit


@pytest.fixture
def repo(tmp_path):
    store = Store(tmp_path / "intake.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    policy = repo.insert_policy_draft(1, {"projects": ["p1"]}, "seed", "admin")
    repo.activate_policy(policy["policy_version_id"])
    yield repo
    store.close()


def event(external_id="doctor-1:r1", body=None):
    return SourceEvent(
        external_id,
        "root-1",
        "doctor_request",
        "Cohort report",
        body if body is not None else {"request": "Aggregate", "project_id": "p1"},
        [{"id": external_id, "kind": "doctor_request"}],
        1000,
        "doctor-1",
        "explicit",
    )


def source(repo):
    return repo.upsert_source(
        "doctor_request",
        "requests",
        {"allowed_projects": ["p1"]},
        enabled=True,
        mode="manual",
    )


def batch(events, cursor=None, key="batch-1"):
    return SourceBatch(tuple(events), cursor or {}, key)


def test_duplicate_batch_returns_original_trigger_without_new_eval(repo):
    row = source(repo)
    service = IntakeService(repo, clock_ms=lambda: 1000)
    first = service.accept_batch(row["source_id"], batch([event()], {"seen": 1}))
    repeated = service.accept_batch(row["source_id"], batch([event()], {"seen": 1}))
    assert repeated["triggers"][0]["trigger_id"] == first["triggers"][0]["trigger_id"]
    assert repeated["evals"] == []
    assert len(repo._many("SELECT * FROM proactive_evals")) == 1


def test_conflicting_event_rolls_back_new_rows_and_cursor(repo):
    row = source(repo)
    service = IntakeService(repo, clock_ms=lambda: 1000)
    service.accept_batch(row["source_id"], batch([event()], {"seen": 1}))
    before = repo.get_source(row["source_id"])
    changed = event(body={"request": "Changed", "project_id": "p1"})
    with pytest.raises(ProactiveError) as caught:
        service.accept_batch(
            row["source_id"],
            batch([event("doctor-1:r2"), changed], {"seen": 2}, "batch-2"),
        )
    assert caught.value.code == "idempotency_conflict"
    after = repo.get_source(row["source_id"])
    assert after["cursor_json"] == before["cursor_json"]
    assert after["cursor_revision"] == before["cursor_revision"]
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_triggers")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_evals")["n"] == 1


def test_excessive_nesting_is_rejected_before_persistence(repo):
    row = source(repo)
    nested = {"request": "Aggregate"}
    value = nested
    for _ in range(12):
        value["nested"] = {}
        value = value["nested"]
    before = repo.get_source(row["source_id"])
    with pytest.raises(ProactiveError) as caught:
        IntakeService(repo).accept_batch(row["source_id"], batch([event(body=nested)]))
    assert caught.value.code == "invalid_trigger"
    assert (
        repo.get_source(row["source_id"])["cursor_revision"]
        == before["cursor_revision"]
    )
    assert repo._many("SELECT * FROM proactive_triggers") == []


def test_control_characters_are_normalized_and_incomplete_evidence_fails(repo):
    row = source(repo)
    service = IntakeService(repo)
    cleaned = service.accept_batch(
        row["source_id"],
        batch([event(body={"request": "a\x00b\nc", "project_id": "p1"})]),
    )
    assert "a b" not in cleaned["triggers"][0]["body_json"]
    assert '"request":"ab\\nc"' in cleaned["triggers"][0]["body_json"]
    invalid = SourceEvent(
        "doctor-1:r2",
        "root-2",
        "doctor_request",
        "Title",
        {},
        [{"text": "no ref"}],
        1000,
    )
    with pytest.raises(ProactiveError) as caught:
        service.accept_batch(row["source_id"], batch([invalid], key="batch-2"))
    assert caught.value.code == "invalid_trigger"


def test_doctor_request_normalization_and_explicit_ack_boundary():
    from openai4s.proactive.sources.doctor_request import DoctorRequestSource

    source = DoctorRequestSource({"allowed_projects": ["p1"]}, clock_ms=lambda: 1000)
    request = {
        "request_id": "r1",
        "title": "Cohort",
        "request": "Aggregate",
        "project_id": "p1",
        "desired_scope": {"project_id": "p1", "department_ids": []},
        "expected_policy_version": "pol-1",
        "mandate_ack": True,
    }
    event = source.from_request("doctor-1", request)
    assert event.external_id == "doctor-1:r1"
    assert event.thread_key == "doctor:doctor-1:r1"
    assert event.strength_hint.value == "explicit"
    assert event.body["mandate_ack"] is True
    assert source.poll(None, {}, 1000).events == ()
    rooted = source.from_request("doctor-1", {**request, "root_frame_id": "root-1"})
    assert rooted.thread_key == "root-1"
    with pytest.raises(ProactiveError) as caught:
        source.from_request("doctor-1", {**request, "mandate_ack": 1})
    assert caught.value.code == "mandate_ack_required"
    with pytest.raises(ProactiveError) as caught:
        source.from_request("doctor-1", {**request, "request": "x" * 32001})
    assert caught.value.code == "invalid_trigger"
