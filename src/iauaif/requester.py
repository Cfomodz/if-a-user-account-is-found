"""HTTP request engine with precise timing measurement."""

from __future__ import annotations

import asyncio
import random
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


async def run_probes(
    config: ProbeConfig,
    identifiers: list[str],
    *,
    warmup: bool = True,
    verbose: bool = False,
) -> list[TimingResult]:
    """
    Send HTTP requests for each identifier and measure response times.

    Uses sequential requests by default. Discards first request (warmup).
    Applies delay with jitter between requests.
    """
    results: list[TimingResult] = []

    async with httpx.AsyncClient(
        timeout=config.timeout,
        follow_redirects=config.follow_redirects,
    ) as client:
        for identifier in identifiers:
            identifier_results = await _probe_identifier(
                client=client,
                config=config,
                identifier=identifier,
                warmup=warmup,
                verbose=verbose,
            )
            results.extend(identifier_results)
            warmup = False  # Only warmup on first identifier's first request

    return results


async def _probe_identifier(
    client: httpx.AsyncClient,
    config: ProbeConfig,
    identifier: str,
    warmup: bool,
    verbose: bool,
) -> list[TimingResult]:
    """Probe a single identifier multiple times (config.rounds)."""
    results: list[TimingResult] = []
    body = config.render_body(identifier)

    for i in range(config.rounds + (1 if warmup else 0)):
        # Apply delay with jitter between requests
        if i > 0 or not warmup:
            jitter = config.delay * 0.2 * (2 * random.random() - 1)
            await asyncio.sleep(max(0, config.delay + jitter))

        start = time.perf_counter()
        try:
            response = await client.request(
                method=config.method,
                url=config.url,
                headers=config.headers,
                content=body,
            )
            elapsed_ms = (time.perf_counter() - start) * 1000
            body_len = len(response.content)

            # Discard warmup result
            if warmup and i == 0:
                if verbose:
                    print(f"  [warmup] {identifier}: {elapsed_ms:.1f}ms (discarded)")
                continue

            results.append(
                TimingResult(
                    identifier=identifier,
                    status_code=response.status_code,
                    response_time_ms=elapsed_ms,
                    response_length=body_len,
                )
            )
        except httpx.RequestError as e:
            elapsed_ms = (time.perf_counter() - start) * 1000
            if verbose:
                print(f"  [error] {identifier}: {e}")
            results.append(
                TimingResult(
                    identifier=identifier,
                    status_code=-1,
                    response_time_ms=elapsed_ms,
                    response_length=0,
                )
            )

    return results
