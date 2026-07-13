"""HTTP request engine with precise timing measurement.

Sampling is **interleaved**: every identifier is probed once per round, in a
freshly shuffled order each round, over a single shared connection. This spreads
each identifier's samples evenly across the whole measurement window so that
slow latency drift (server warm-up, GC, load, congestion) cannot be mistaken
for a per-identifier signal.
"""

from __future__ import annotations

import asyncio
import random
import sys
import time
from dataclasses import dataclass

import httpx

from .config import ProbeConfig


@dataclass
class TimingResult:
    """Result of a single timed HTTP request."""

    identifier: str
    status_code: int
    response_time_ms: float
    response_length: int


def _log(message: str) -> None:
    """Emit progress/diagnostic output to stderr (keeps stdout clean for json/csv)."""
    print(message, file=sys.stderr)


async def _timed_request(
    client: httpx.AsyncClient,
    config: ProbeConfig,
    identifier: str,
    body: str,
    verbose: bool,
) -> TimingResult:
    """Issue a single timed request for an identifier."""
    start = time.perf_counter()
    try:
        response = await client.request(
            method=config.method,
            url=config.url,
            headers=config.headers,
            content=body,
        )
        elapsed_ms = (time.perf_counter() - start) * 1000
        return TimingResult(
            identifier=identifier,
            status_code=response.status_code,
            response_time_ms=elapsed_ms,
            response_length=len(response.content),
        )
    except httpx.RequestError as e:
        elapsed_ms = (time.perf_counter() - start) * 1000
        if verbose:
            _log(f"  [error] {identifier}: {e}")
        return TimingResult(
            identifier=identifier,
            status_code=-1,
            response_time_ms=elapsed_ms,
            response_length=0,
        )


async def run_probes(
    config: ProbeConfig,
    identifiers: list[str],
    *,
    warmup: bool = True,
    verbose: bool = False,
) -> list[TimingResult]:
    """
    Probe all identifiers with interleaved, round-robin sampling.

    One shared ``AsyncClient`` (single connection pool) is used for the entire
    run so every identifier shares the same latency floor. When ``warmup`` is
    set, one discarded request is sent per identifier first to prime the
    connection. Each timed round then probes every identifier once in a freshly
    shuffled order, with a jittered delay before each request.
    """
    results: list[TimingResult] = []
    if not identifiers:
        return results

    bodies = {identifier: config.render_body(identifier) for identifier in identifiers}

    async with httpx.AsyncClient(
        timeout=config.timeout,
        follow_redirects=config.follow_redirects,
    ) as client:
        # Warm-up: one discarded request per identifier to establish the
        # connection pool so no timed sample pays cold-connection cost.
        if warmup:
            for identifier in identifiers:
                r = await _timed_request(client, config, identifier, bodies[identifier], verbose)
                if verbose:
                    _log(f"  [warmup] {identifier}: {r.response_time_ms:.1f}ms (discarded)")

        first_request = True
        for round_idx in range(config.rounds):
            order = list(identifiers)
            random.shuffle(order)
            for identifier in order:
                # Jittered delay between every request (skip before the very first).
                if not first_request:
                    jitter = config.delay * 0.2 * (2 * random.random() - 1)
                    await asyncio.sleep(max(0, config.delay + jitter))
                first_request = False

                result = await _timed_request(
                    client, config, identifier, bodies[identifier], verbose
                )
                if verbose:
                    _log(
                        f"  [round {round_idx + 1}] {identifier}: "
                        f"{result.response_time_ms:.1f}ms (status {result.status_code})"
                    )
                results.append(result)

    return results
