"""The canary's one job is to tell an outage apart from a contract change.

A public API is not our dependency to gate a PR on, so the canary runs on a
schedule and its exit code is non-zero only on real drift. The value of the
whole thing rests on one distinction:

* the API is down or slow (a timeout, a 5xx, an HTML maintenance page) -- the
  API's weather, retried, reported as `unreachable`, never alarmed;
* the API answered 200 and a field the connector parses is gone -- the contract
  changing under us, which is `drift` and the reason the canary exists.

Getting that backwards in either direction is the failure mode. Alarm on an
outage and the canary gets muted; stay quiet on drift and it was pointless. So
these tests drive the classifier with an injected fetch -- no network -- through
both, and a couple of ways an outage can disguise itself as drift.
"""

from __future__ import annotations

import json

import pytest

from scripts import connector_canary as canary

_HEALTHY_OPENALEX = {
    "meta": {"next_cursor": None},
    "results": [
        {
            "id": "https://openalex.org/W123",
            "display_name": "CRISPR research",
            "authorships": [{"author": {"display_name": "Ada Researcher"}}],
        }
    ],
}

# A 200 whose identifier field was renamed -- the exact shape of real drift.
_DRIFTED_OPENALEX = {
    "results": [
        {
            "openalex_id": "W123",
            "display_name": "CRISPR research",
        }
    ]
}


def _fetch_returning(document):
    body = json.dumps(document)
    return lambda url, fmt, timeout, max_chars: body


def _no_sleep(_seconds):
    return None


# --------------------------------------------------------------------------
# the two outcomes that matter
# --------------------------------------------------------------------------


def test_a_healthy_api_reads_as_ok():
    outcome = canary.check_source(
        "openalex", fetch=_fetch_returning(_HEALTHY_OPENALEX), sleep=_no_sleep
    )
    assert outcome["status"] == "ok"
    assert outcome["records"] == 1
    assert outcome["missing_expected"] == []


def test_a_renamed_required_field_reads_as_drift():
    """The case the canary exists for. A 200 body missing id is
    the contract changing, not an outage."""
    outcome = canary.check_source(
        "openalex", fetch=_fetch_returning(_DRIFTED_OPENALEX), sleep=_no_sleep
    )
    assert outcome["status"] == "drift"
    assert "results.[].id" in outcome["missing_required"]


def test_a_missing_expected_field_is_noted_but_not_drift():
    """Losing a title degrades quality; it does not make the source drift, so it
    must not fail the run."""
    degraded = {"results": [{"id": "https://openalex.org/W123"}]}  # no title
    outcome = canary.check_source(
        "openalex", fetch=_fetch_returning(degraded), sleep=_no_sleep
    )
    assert outcome["status"] == "ok"
    assert outcome["missing_expected"]  # the title path is noted


# --------------------------------------------------------------------------
# an outage must never read as drift
# --------------------------------------------------------------------------


def test_a_transport_failure_reads_as_unreachable_not_drift():
    def boom(url, fmt, timeout, max_chars):
        raise TimeoutError("connection timed out")

    outcome = canary.check_source("openalex", fetch=boom, sleep=_no_sleep)
    assert outcome["status"] == "unreachable"


def test_a_200_that_is_not_json_reads_as_unreachable():
    """An HTML maintenance page served with 200 is the API's weather, not a
    contract change, and must not be reported as drift."""

    def html(url, fmt, timeout, max_chars):
        return "<html>down for maintenance</html>"

    outcome = canary.check_source("openalex", fetch=html, sleep=_no_sleep)
    assert outcome["status"] == "unreachable"


def test_a_transient_failure_is_retried_then_succeeds():
    calls = {"n": 0}

    def flaky(url, fmt, timeout, max_chars):
        calls["n"] += 1
        if calls["n"] < 2:
            raise ConnectionError("reset")
        return json.dumps(_HEALTHY_OPENALEX)

    outcome = canary.check_source("openalex", fetch=flaky, sleep=_no_sleep)
    assert outcome["status"] == "ok"
    assert calls["n"] == 2


def test_persistent_failure_gives_up_as_unreachable():
    calls = {"n": 0}

    def always_down(url, fmt, timeout, max_chars):
        calls["n"] += 1
        raise ConnectionError("reset")

    outcome = canary.check_source("openalex", fetch=always_down, sleep=_no_sleep)
    assert outcome["status"] == "unreachable"
    assert calls["n"] == canary._RETRIES  # it really retried, did not give up early


# --------------------------------------------------------------------------
# the run, and the exit contract a trend gate keys on
# --------------------------------------------------------------------------


def test_a_run_reports_each_source_and_separates_drift_from_outage():
    def fetch(url, fmt, timeout, max_chars):
        if "openalex" in url:
            return json.dumps(_DRIFTED_OPENALEX)
        raise TimeoutError("down")

    report = canary.run(("openalex", "clinicaltrials"), fetch=fetch, sleep=_no_sleep)

    assert report["drifted"] == ["openalex"]
    assert report["unreachable"] == ["clinicaltrials"]


def _report(**kw):
    base = {"results": {}, "drifted": [], "unreachable": [], "parse_errors": []}
    base.update(kw)
    return base


def test_only_a_contract_problem_is_a_nonzero_exit(monkeypatch):
    """The property a scheduled trend gate depends on: an upstream outage does
    not fail the run, only a real contract problem does."""
    # all unreachable -> exit 0
    monkeypatch.setattr(
        canary, "run", lambda *a, **k: _report(unreachable=["openalex"])
    )
    monkeypatch.setattr("sys.argv", ["connector_canary.py"])
    assert canary.main() == 0

    # a drift -> exit 1
    monkeypatch.setattr(canary, "run", lambda *a, **k: _report(drifted=["openalex"]))
    assert canary.main() == 1

    # a 200 the connector could not read is also a contract problem, and
    # staying silent about it would make the canary pointless in exactly the
    # case that used to crash it.
    monkeypatch.setattr(
        canary, "run", lambda *a, **k: _report(parse_errors=["clinicaltrials"])
    )
    assert canary.main() == 1


# --------------------------------------------------------------------------
# a 200 the connector cannot read is a finding, not a crash
# --------------------------------------------------------------------------


def test_a_parser_failure_on_a_valid_200_is_classified_not_crashed(monkeypatch):
    """The regression.

    When a 200 carries every required field but some optional field changed
    type, `service.search()` raises and `result` is never assigned — and the
    code below the drift check read it anyway. The nightly run died with an
    UnboundLocalError instead of reporting drift, a parse error, or anything at
    all.
    """
    body = json.dumps(
        {"results": [{"id": "https://openalex.org/W123", "sequence": "not-an-object"}]}
    )

    def fetch(_url, _fmt, _timeout, _max_chars):
        return body

    def exploding_search(self, *_a, **_k):
        from openai4s.host.science import ScienceConnectorError

        # Mimic the connector refusing a body it could not normalise, *after*
        # the fetch has been captured.
        self._fetch(_a[0] if _a else "https://example.invalid", "json", 5.0, 10)
        raise ScienceConnectorError("openalex request failed: TypeError: ...")

    monkeypatch.setattr(
        "openai4s.host.science.ScienceConnectorService.search",
        exploding_search,
        raising=True,
    )
    outcome = canary.check_source("openalex", fetch=fetch, sleep=lambda _s: None)

    assert outcome["status"] == "parse_error"
    assert "openalex request failed" in outcome["detail"]


def test_a_dict_shaped_fetch_payload_is_still_captured_for_the_drift_check():
    """The transport may answer with `{content, raw_sha256, raw_bytes}` so the
    provenance envelope can hash the wire. Capturing that dict as if it were
    the body would make every check read "upstream body was not JSON"."""
    body = json.dumps({"results": [{"id": "https://openalex.org/W123"}]})

    def fetch(_url, _fmt, _timeout, _max_chars):
        return {"content": body, "raw_sha256": "0" * 64, "raw_bytes": len(body)}

    outcome = canary.check_source("openalex", fetch=fetch, sleep=lambda _s: None)
    assert outcome["status"] == "ok"
    assert outcome["records"] >= 1


# --------------------------------------------------------------------------
# a permanent HTTP client error is a broken contract, not weather
# --------------------------------------------------------------------------


class _HTTPError(Exception):
    """Stands in for urllib.error.HTTPError, which carries a `.code`."""

    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


def test_a_removed_route_reads_as_http_error_not_unreachable():
    """A 404/410 is the API's contract breaking. Retrying it and reporting
    `unreachable` let the scheduled canary exit 0 while it was already broken."""
    calls = {"n": 0}

    def gone(url, fmt, timeout, max_chars):
        calls["n"] += 1
        raise _HTTPError(410)

    outcome = canary.check_source("openalex", fetch=gone, sleep=_no_sleep)
    assert outcome["status"] == "http_error"
    assert outcome["code"] == 410
    assert calls["n"] == 1, "a permanent client error must not be retried"


def test_a_wrapped_http_error_is_still_classified():
    """The connector wraps transport errors; the code must survive the wrap."""

    def wrapped(url, fmt, timeout, max_chars):
        try:
            raise _HTTPError(404)
        except _HTTPError as inner:
            raise RuntimeError("connector could not trust the response") from inner

    outcome = canary.check_source("openalex", fetch=wrapped, sleep=_no_sleep)
    assert outcome["status"] == "http_error"
    assert outcome["code"] == 404


def test_a_rate_limit_is_transient_not_a_contract_break():
    """429 and 408 stay on the retry path — they are the API's weather."""
    calls = {"n": 0}

    def throttled(url, fmt, timeout, max_chars):
        calls["n"] += 1
        raise _HTTPError(429)

    outcome = canary.check_source("openalex", fetch=throttled, sleep=_no_sleep)
    assert outcome["status"] == "unreachable"
    assert calls["n"] == canary._RETRIES


def test_the_run_fails_on_a_permanent_http_error():
    def gone(url, fmt, timeout, max_chars):
        raise _HTTPError(404)

    report = canary.run(("openalex",), fetch=gone, sleep=_no_sleep)
    assert report["http_errors"] == ["openalex"]
