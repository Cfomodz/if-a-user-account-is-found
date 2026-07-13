"""Tests for the request engine — focused on interleaved sampling."""

from __future__ import annotations

import json
import random

import httpx

from iauaif import requester
from iauaif.config import ProbeConfig


def _install_recording_transport(monkeypatch) -> list[str]:
    """Patch requester's AsyncClient to record the identifier order via a mock transport."""
    order: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            email = json.loads(request.content.decode()).get("email", "")
        except Exception:
            email = ""
        order.append(email)
        body = b'{"message": "If an account exists, we will send an email."}'
        return httpx.Response(200, content=body)

    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(requester.httpx, "AsyncClient", factory)
    return order


def _run(coro):
    import asyncio

    return asyncio.run(coro)


def test_sampling_is_interleaved_not_grouped(monkeypatch):
    """Each timed round probes every identifier once — samples are not grouped by id.

    This is the fix for temporal confounding: if all of 'a' were probed before all
    of 'b', latency drift would alias with identity. We assert every consecutive
    window of len(ids) after warm-up is a permutation of the identifier set.
    """
    random.seed(0)
    order = _install_recording_transport(monkeypatch)
    ids = ["a@x.com", "b@x.com", "c@x.com"]
    config = ProbeConfig(
        url="http://mock/api",
        body_template='{"email": "{identifier}"}',
        rounds=4,
        delay=0.0,
    )

    results = _run(requester.run_probes(config, ids, warmup=True, verbose=False))

    # Warm-up: one discarded request per identifier, then rounds*len(ids) timed.
    assert len(order) == len(ids) + config.rounds * len(ids)
    assert len(results) == config.rounds * len(ids)

    # Every identifier is sampled exactly `rounds` times.
    for id_ in ids:
        assert sum(1 for r in results if r.identifier == id_) == config.rounds

    # Each round (window of len(ids)) in the timed results is a full permutation.
    timed = [r.identifier for r in results]
    for start in range(0, len(timed), len(ids)):
        window = timed[start : start + len(ids)]
        assert set(window) == set(ids)


def test_no_identifiers_returns_empty(monkeypatch):
    _install_recording_transport(monkeypatch)
    config = ProbeConfig(url="http://mock/api", body_template="{identifier}")
    results = _run(requester.run_probes(config, [], warmup=True))
    assert results == []
