import json
from types import SimpleNamespace

import pytest

from openai4s.proactive.assessor import Assessor
from openai4s.proactive.evals import EvalService
from openai4s.proactive.intake import IntakeService
from openai4s.proactive.policy import Gate
from openai4s.proactive.scheduler import SourceScheduler
from openai4s.proactive.service import ProactiveService
from openai4s.proactive.sources.base import SourceError
from openai4s.proactive.sources.data_quality import DataQualitySource
from openai4s.proactive.sources.his_increment import HisIncrementSource
from openai4s.proactive.sources.literature_watch import LiteratureWatchSource
from openai4s.store import Store

pytestmark = [pytest.mark.integration, pytest.mark.stubbed_backend]

NOW = 1_704_110_400_000


def config():
    return SimpleNamespace(
        enabled=True,
        mode="shadow",
        his_increment_enabled=True,
        literature_watch_enabled=True,
        data_quality_enabled=True,
        his_increment_interval_s=300,
        literature_interval_s=21600,
        data_quality_interval_s=3600,
    )


def visit(key, time, department="a"):
    return [key, department, time]


def his_result(rows, backend="postgres"):
    return {
        "columns": ["visit_key", "dept_id", "visit_time"],
        "rows": rows,
        "rowcount": len(rows),
        "source": backend,
    }


def count_result(count):
    return {
        "columns": ["result_count"],
        "rows": [[count]],
        "rowcount": 1,
        "source": "postgres",
    }


def pubmed_result(*records):
    results = []
    for pmid, date in records:
        results.append(
            {
                "id": pmid,
                "title": f"Study {pmid}",
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "attributes": {
                    "pmid": pmid,
                    "pubdate": date,
                    "journal": "Journal",
                    "doi": f"10.1/{pmid}",
                },
            }
        )
    return {
        "database": "pubmed",
        "results": results,
        "provenance": {"response_sha256": "upstream-hash"},
    }


class FakeContext:
    def __init__(self):
        self.his_results = []
        self.science_results = []
        self.his_specs = []
        self.science_calls = []

    def his_query(self, spec):
        self.his_specs.append(dict(spec))
        if not self.his_results:
            raise AssertionError("unexpected HIS query")
        result = self.his_results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def science_search(self, database, query, **kwargs):
        self.science_calls.append((database, query, kwargs))
        if not self.science_results:
            raise AssertionError("unexpected science query")
        result = self.science_results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def screen(self, value, source):
        return {"status": "clean"}

    def clock_ms(self):
        return NOW


class FakeEvals:
    def __init__(self):
        self.calls = []

    def run_once(self, now_ms):
        self.calls.append(now_ms)


@pytest.fixture
def repo(tmp_path):
    store = Store(tmp_path / "sources.db")
    repo = store.proactive
    repo._clock_ms = lambda: NOW
    content = {
        "projects": [{"project_id": "default", "department_ids": ["a", "b"]}],
        "principals": [],
        "source_rules": [
            {
                "source_kind": kind,
                "project_id": "default",
                "reviewed": True,
            }
            for kind in ("his_increment", "literature_watch", "data_quality")
        ],
        "mandate_templates": [],
        "auto_accept_rules": [],
        "quotas": {},
    }
    repo.activate_policy(
        repo.insert_policy_draft(1, content, "seed", "admin")["policy_version_id"]
    )
    yield repo
    store.close()


def add_source(repo, source, name="default"):
    return repo.upsert_source(
        source.kind,
        name,
        source.validate_config(source._config),
        source_id=f"src-{source.kind}",
        enabled=True,
        mode="shadow",
    )


def scheduler(repo, sources, context):
    evals = FakeEvals()
    return (
        SourceScheduler(
            repo,
            {source.kind: source for source in sources},
            context,
            evals,
            config(),
            intake=IntakeService(repo, clock_ms=lambda: NOW),
            clock_ms=lambda: NOW,
        ),
        evals,
    )


def test_his_cursor_idempotence_and_late_overlap_do_not_regress(repo):
    source = HisIncrementSource(
        {
            "enabled": True,
            "source_id": "src-his_increment",
            "allowed_dept_ids": ["a", "b"],
            "initial_position": "explicit",
            "initial_time": "2024-01-01T00:00:00Z",
        }
    )
    row = add_source(repo, source)
    context = FakeContext()
    context.his_results = [
        his_result(
            [
                visit("v1", "2024-01-01T00:01:00Z"),
                visit("v2", "2024-01-01T00:02:00Z", "b"),
            ]
        ),
        his_result(
            [
                visit("v1", "2024-01-01T00:01:00Z"),
                visit("v2", "2024-01-01T00:02:00Z", "b"),
            ]
        ),
        his_result(
            [
                visit("v2", "2024-01-01T00:02:00Z", "b"),
                visit("late", "2024-01-01T00:01:30Z"),
            ]
        ),
    ]
    engine, evals = scheduler(repo, [source], context)
    first = engine.poll_once(row["source_id"], NOW)
    assert len(first["intake"]["evals"]) == 1
    assert evals.calls == [NOW]
    trigger = first["intake"]["triggers"][0]
    body = json.loads(trigger["body_json"])
    assert body["department_counts"] == {"a": 1, "b": 1}
    assert "visit_key" not in trigger["body_json"]
    cursor = json.loads(repo.get_source(row["source_id"])["cursor_json"])
    assert cursor["postgres"]["key"] == "v2"

    repeated = engine.poll_once(row["source_id"], NOW + 1000)
    assert repeated["intake"]["evals"] == []
    late = engine.poll_once(row["source_id"], NOW + 2000)
    assert len(late["intake"]["evals"]) == 1
    late_body = json.loads(late["intake"]["triggers"][0]["body_json"])
    assert late_body["increment_count"] == 1
    cursor = json.loads(repo.get_source(row["source_id"])["cursor_json"])
    assert cursor["postgres"]["key"] == "v2"
    assert "late" in cursor["postgres"]["recent_keys"]
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_triggers")["n"] == 2


def test_his_dual_failure_never_fabricates_empty_or_advances_cursor(repo):
    source = HisIncrementSource(
        {
            "enabled": True,
            "allowed_dept_ids": ["a"],
            "initial_position": "explicit",
            "initial_time": "2024-01-01T00:00:00Z",
            "allow_sqlite_fallback": True,
        }
    )
    row = add_source(repo, source)
    before = repo.get_source(row["source_id"])
    context = FakeContext()
    context.his_results = [{"error": "postgres and sqlite failed"}]
    engine, evals = scheduler(repo, [source], context)
    failed = engine.poll_once(row["source_id"], NOW)
    after = repo.get_source(row["source_id"])
    assert failed["error_code"] == "his_unavailable"
    assert after["cursor_json"] == before["cursor_json"]
    assert after["cursor_revision"] == before["cursor_revision"]
    assert after["consecutive_errors"] == 1
    assert after["next_poll_at"] > NOW
    assert evals.calls == []
    assert repo._many("SELECT * FROM proactive_triggers") == []


def test_his_sqlite_cursor_is_independent_and_fixed_query_is_bounded(repo):
    source = HisIncrementSource(
        {
            "enabled": True,
            "allowed_dept_ids": ["a"],
            "allow_sqlite_fallback": True,
            "initial_position": "explicit",
            "initial_time": "2024-01-01T00:00:00Z",
            "batch_size": 2,
        }
    )
    context = FakeContext()
    context.his_results = [his_result([])]
    batch = source.poll(
        context,
        {
            "postgres": {
                "time": "2024-01-02T00:00:00Z",
                "key": "pg-new",
                "recent_keys": [],
            },
            "sqlite": {
                "time": "2024-01-01T00:00:00Z",
                "key": "sqlite-old",
                "recent_keys": [],
            },
        },
        NOW,
    )
    assert batch.events == ()
    context.his_results = [his_result([visit("s1", "2024-01-01T00:01:00Z")], "sqlite")]
    batch = source.poll(context, batch.next_cursor, NOW)
    assert batch.events[0].body["backend"] == "sqlite"
    assert batch.next_cursor["postgres"]["key"] == "pg-new"
    assert batch.next_cursor["sqlite"]["key"] == "s1"
    spec = context.his_specs[-1]
    assert spec["sql"] != spec["sqlite_sql"]
    assert "SELECT visit_key,dept_id,visit_time FROM visit" in spec["sql"]
    assert "ORDER BY visit_time ASC,visit_key ASC LIMIT 3" in spec["sql"]


def test_literature_digest_dedupes_and_rolls_back_only_failed_query(repo):
    source = LiteratureWatchSource(
        {
            "enabled": True,
            "queries": [
                {
                    "query_id": "q1",
                    "pubmed_query": "traditional medicine",
                    "thread_key": "literature-q1",
                },
                {
                    "query_id": "q2",
                    "pubmed_query": "syndrome",
                    "thread_key": "literature-q2",
                },
            ],
        }
    )
    context = FakeContext()
    context.science_results = [
        pubmed_result(("2", "2024 Jan 02"), ("1", "2024 Jan 01")),
        pubmed_result(("2", "2024 Jan 02"), ("1", "2024 Jan 01")),
        pubmed_result(("2", "2024 Jan 02"), ("1", "2024 Jan 01")),
        pubmed_result(("2", "2024 Jan 02"), ("1", "2024 Jan 01")),
    ]
    first = source.poll(context, {}, NOW)
    assert len(first.events) == 2
    q1 = first.events[0]
    assert q1.body["new_pmids"] == ["1", "2"]
    assert q1.body["digest_count"] == 2
    assert "abstract" not in json.dumps(q1.body).lower()
    repeated = source.poll(context, first.next_cursor, NOW + 1000)
    assert repeated.events == ()
    context.science_results = [
        pubmed_result(("2", "2024 Jan 02"), ("1", "2024 Jan 01")),
        SourceError("source_unavailable", True, "offline"),
    ]
    failed = source.poll(context, repeated.next_cursor, NOW + 2000)
    assert failed.events == ()
    assert failed.next_cursor["queries"]["q2"] == repeated.next_cursor["queries"]["q2"]
    assert failed.warnings[0]["query_id"] == "q2"


def test_literature_unavailable_does_not_move_any_cursor(repo):
    source = LiteratureWatchSource(
        {
            "enabled": True,
            "queries": [
                {"query_id": "q", "pubmed_query": "query", "thread_key": "thread"}
            ],
        }
    )
    row = add_source(repo, source)
    before = repo.get_source(row["source_id"])
    context = FakeContext()
    context.science_results = [RuntimeError("network disabled")]
    engine, _ = scheduler(repo, [source], context)
    result = engine.poll_once(row["source_id"], NOW)
    assert result["error_code"] == "source_unavailable"
    assert repo.get_source(row["source_id"])["cursor_json"] == before["cursor_json"]
    assert repo._many("SELECT * FROM proactive_triggers") == []


def test_data_quality_threshold_crossing_and_rule_isolation(repo):
    source = DataQualitySource(
        {
            "enabled": True,
            "rules": [
                {"rule_id": "visit_missing_key", "threshold": 0},
                {"rule_id": "diagnosis_orphan_visit", "threshold": 2},
            ],
        }
    )
    context = FakeContext()
    context.his_results = [count_result(3), count_result(1)]
    first = source.poll(context, {}, NOW)
    assert [event.body["rule_id"] for event in first.events] == ["visit_missing_key"]
    assert first.events[0].body["include_samples"] is False
    assert "sample" not in first.events[0].body
    context.his_results = [count_result(3), count_result(3)]
    repeated = source.poll(context, first.next_cursor, NOW + 1000)
    assert [event.body["rule_id"] for event in repeated.events] == [
        "diagnosis_orphan_visit"
    ]
    context.his_results = [count_result(0), {"error": "one rule failed"}]
    recovered = source.poll(context, repeated.next_cursor, NOW + 2000)
    assert recovered.events == ()
    assert recovered.next_cursor["rules"]["visit_missing_key"]["above"] is False
    assert (
        recovered.next_cursor["rules"]["diagnosis_orphan_visit"]
        == repeated.next_cursor["rules"]["diagnosis_orphan_visit"]
    )
    assert recovered.warnings[0]["rule_id"] == "diagnosis_orphan_visit"


def test_all_sources_project_only_shadow_would_accept_suggestions(repo):
    sources = [
        HisIncrementSource(
            {
                "enabled": True,
                "source_id": "src-his_increment",
                "allowed_dept_ids": ["a"],
                "initial_position": "explicit",
                "initial_time": "2024-01-01T00:00:00Z",
            }
        ),
        LiteratureWatchSource(
            {
                "enabled": True,
                "queries": [
                    {"query_id": "q", "pubmed_query": "query", "thread_key": "thread"}
                ],
            }
        ),
        DataQualitySource({"enabled": True, "rules": ["visit_missing_key"]}),
    ]
    rows = [add_source(repo, source) for source in sources]
    context = FakeContext()
    context.his_results = [
        his_result([visit("v1", "2024-01-01T00:01:00Z")]),
        count_result(1),
    ]
    context.science_results = [pubmed_result(("1", "2024 Jan 01"))]

    def model(prompt):
        trusted, untrusted = prompt.split("\nUNTRUSTED_SOURCE_DATA_BEGIN\n")
        gate = json.loads(trusted)["gate"]
        summary = json.loads(untrusted.split("\nUNTRUSTED_SOURCE_DATA_END")[0])
        return {
            "recommendation": "accept",
            "confidence": 1,
            "scope": gate["scope"],
            "evidence_refs": summary["evidence_refs"],
            "reason_code": "shadow_evidence",
        }

    evals = EvalService(
        repo,
        Gate(config(), repo),
        Assessor(model),
        clock_ms=lambda: NOW,
    )
    engine = SourceScheduler(
        repo,
        {source.kind: source for source in sources},
        context,
        evals,
        config(),
        intake=IntakeService(repo, clock_ms=lambda: NOW),
        clock_ms=lambda: NOW,
    )
    for row in rows:
        engine.poll_once(row["source_id"], NOW)
    while evals.run_once(NOW) is not None:
        pass
    service = ProactiveService(lambda: SimpleNamespace(proactive=repo), config())
    suggestions = service.status({"actor_id": "admin", "admin": True}, limit=50)[
        "suggestions"
    ]
    assert len(suggestions) == 3
    assert all(item["mode"] == "shadow" for item in suggestions)
    assert all(item["would_accept"] == 1 for item in suggestions)
    for table in (
        "proactive_tickets",
        "proactive_mandates",
        "proactive_assignments",
        "proactive_effects",
    ):
        assert repo._one(f"SELECT COUNT(*) AS n FROM {table}")["n"] == 0
