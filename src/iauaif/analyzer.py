"""Statistical analysis of timing data."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from scipy import stats

from .requester import TimingResult


@dataclass
class TimingStats:
    """Descriptive statistics for a group of timing samples."""

    count: int
    mean: float
    median: float
    std: float
    min: float
    max: float
    iqr: float


@dataclass
class ClassificationResult:
    """Classification result for a test identifier."""

    identifier: str
    verdict: Literal["LIKELY_EXISTS", "LIKELY_NOT_FOUND", "INCONCLUSIVE"]
    stats: TimingStats
    p_vs_valid: float
    p_vs_invalid: float
    confidence_note: str


@dataclass
class AnalysisResult:
    """Full analysis output."""

    baseline_valid_stats: TimingStats
    baseline_invalid_stats: TimingStats
    channel_detected: bool
    baseline_p_value: float
    baseline_effect_ms: float = 0.0
    body_length_differs: bool = False
    classifications: list[ClassificationResult] = field(default_factory=list)


def iqr_filter(values: list[float]) -> list[float]:
    """Remove outliers using IQR method."""
    if len(values) < 4:
        return values

    q1 = float(stats.scoreatpercentile(values, 25))
    q3 = float(stats.scoreatpercentile(values, 75))
    iqr = q3 - q1
    lower = q1 - 1.5 * iqr
    upper = q3 + 1.5 * iqr
    return [v for v in values if lower <= v <= upper]


def compute_stats(times: list[float]) -> TimingStats:
    """Compute descriptive statistics for timing samples."""
    if not times:
        return TimingStats(count=0, mean=0, median=0, std=0, min=0, max=0, iqr=0)

    filtered = iqr_filter(times)
    if not filtered:
        filtered = times

    return TimingStats(
        count=len(filtered),
        mean=float(stats.tmean(filtered)),
        median=float(stats.scoreatpercentile(filtered, 50)),
        std=float(stats.tstd(filtered)) if len(filtered) > 1 else 0,
        min=min(filtered),
        max=max(filtered),
        iqr=float(stats.scoreatpercentile(filtered, 75) - stats.scoreatpercentile(filtered, 25)),
    )


def welch_ttest(a: list[float], b: list[float]) -> float:
    """Welch's t-test (unequal variance). Returns p-value."""
    if len(a) < 2 or len(b) < 2:
        return 1.0
    _, p = stats.ttest_ind(a, b, equal_var=False)
    return float(p)


def _is_usable(r: TimingResult) -> bool:
    """Keep only successful (2xx/3xx) responses; drop network errors and HTTP errors.

    A 4xx/5xx (e.g. 429 rate-limit, 500) takes a different code path with
    different timing and must not pollute the baselines.
    """
    return 200 <= r.status_code < 400


def _modal_body_length(results: list[TimingResult], identifiers: list[str]) -> int | None:
    """Most common response body length across the given identifiers (usable responses)."""
    lengths = [
        r.response_length
        for r in results
        if r.identifier in identifiers and _is_usable(r)
    ]
    if not lengths:
        return None
    return max(set(lengths), key=lengths.count)


def _classify(
    *,
    test_median: float,
    valid_median: float,
    invalid_median: float,
    p_vs_valid: float,
    p_vs_invalid: float,
    confidence_threshold: float,
    boundary_band: float = 0.15,
) -> tuple[Literal["LIKELY_EXISTS", "LIKELY_NOT_FOUND", "INCONCLUSIVE"], str]:
    """Classify a test identifier against the two baselines.

    Uses significance *and* relative position, rather than treating "high p" as
    proof of equivalence. A valid account whose timing differs slightly from the
    valid baseline (tiny variance makes it "significant") is still obviously in
    the valid cluster if it sits far closer to the valid median than the invalid
    one — so distance breaks ties that the p-values alone get wrong.
    """
    same_as_valid = p_vs_valid >= confidence_threshold
    same_as_invalid = p_vs_invalid >= confidence_threshold

    # Strong cases: indistinguishable from exactly one baseline.
    if same_as_valid and not same_as_invalid:
        return "LIKELY_EXISTS", f"indistinguishable from valid (p={p_vs_valid:.3f})"
    if same_as_invalid and not same_as_valid:
        return "LIKELY_NOT_FOUND", f"indistinguishable from invalid (p={p_vs_invalid:.3f})"
    if same_as_valid and same_as_invalid:
        # Baselines overlap for this sample / underpowered — no confident call.
        return (
            "INCONCLUSIVE",
            f"resembles both baselines (p_valid={p_vs_valid:.3f} p_invalid={p_vs_invalid:.3f})",
        )

    # Differs from BOTH baselines: fall back to where it sits between them.
    gap = valid_median - invalid_median
    if gap == 0:
        return "INCONCLUSIVE", "baselines coincide; cannot place sample"
    # frac ~1 => at valid end, ~0 => at invalid end, ~0.5 => ambiguous midpoint.
    frac = (test_median - invalid_median) / gap
    if frac >= 0.5 + boundary_band:
        return "LIKELY_EXISTS", f"closer to valid ({frac * 100:.0f}% toward valid)"
    if frac <= 0.5 - boundary_band:
        return "LIKELY_NOT_FOUND", f"closer to invalid ({(1 - frac) * 100:.0f}% toward invalid)"
    return "INCONCLUSIVE", f"between baselines ({frac * 100:.0f}% toward valid)"


def analyze(
    results: list[TimingResult],
    known_valid: list[str],
    known_invalid: list[str],
    test_identifiers: list[str],
    confidence_threshold: float = 0.05,
    min_effect_ms: float = 1.0,
) -> AnalysisResult:
    """
    Analyze timing results and classify test identifiers.

    1. Compute stats for known-valid and known-invalid baselines
    2. Welch's t-test between baselines, gated on a minimum effect size, to
       confirm a timing channel actually exists (not just a significant but
       practically negligible difference)
    3. Classify each test identifier against both baselines
    """

    def get_times(identifier: str) -> list[float]:
        return [
            r.response_time_ms
            for r in results
            if r.identifier == identifier and _is_usable(r)
        ]

    valid_times: list[float] = []
    for id_ in known_valid:
        valid_times.extend(get_times(id_))

    invalid_times: list[float] = []
    for id_ in known_invalid:
        invalid_times.extend(get_times(id_))

    # Apply IQR outlier filtering before stats and Welch tests (noisy networks)
    valid_filtered = iqr_filter(valid_times)
    valid_filtered = valid_filtered if valid_filtered else valid_times
    invalid_filtered = iqr_filter(invalid_times)
    invalid_filtered = invalid_filtered if invalid_filtered else invalid_times

    baseline_valid_stats = compute_stats(valid_times)
    baseline_invalid_stats = compute_stats(invalid_times)
    baseline_p_value = welch_ttest(valid_filtered, invalid_filtered)

    # Effect size: a channel must be both statistically significant AND large
    # enough to matter, so sub-millisecond noise cannot trip detection.
    baseline_effect_ms = abs(baseline_valid_stats.median - baseline_invalid_stats.median)
    channel_detected = (
        baseline_p_value < confidence_threshold and baseline_effect_ms >= min_effect_ms
    )

    # If valid/invalid produce different-sized bodies, the "channel" is trivial
    # (the body itself leaks existence) and timing analysis is beside the point.
    valid_len = _modal_body_length(results, known_valid)
    invalid_len = _modal_body_length(results, known_invalid)
    body_length_differs = (
        valid_len is not None and invalid_len is not None and valid_len != invalid_len
    )

    classifications: list[ClassificationResult] = []
    for identifier in test_identifiers:
        test_times = get_times(identifier)
        if not test_times:
            classifications.append(
                ClassificationResult(
                    identifier=identifier,
                    verdict="INCONCLUSIVE",
                    stats=compute_stats([]),
                    p_vs_valid=1.0,
                    p_vs_invalid=1.0,
                    confidence_note="No data",
                )
            )
            continue

        test_filtered = iqr_filter(test_times)
        test_filtered = test_filtered if test_filtered else test_times

        test_stats = compute_stats(test_times)
        p_vs_valid = welch_ttest(test_filtered, valid_filtered)
        p_vs_invalid = welch_ttest(test_filtered, invalid_filtered)

        verdict, confidence_note = _classify(
            test_median=test_stats.median,
            valid_median=baseline_valid_stats.median,
            invalid_median=baseline_invalid_stats.median,
            p_vs_valid=p_vs_valid,
            p_vs_invalid=p_vs_invalid,
            confidence_threshold=confidence_threshold,
        )

        classifications.append(
            ClassificationResult(
                identifier=identifier,
                verdict=verdict,
                stats=test_stats,
                p_vs_valid=p_vs_valid,
                p_vs_invalid=p_vs_invalid,
                confidence_note=confidence_note,
            )
        )

    return AnalysisResult(
        baseline_valid_stats=baseline_valid_stats,
        baseline_invalid_stats=baseline_invalid_stats,
        channel_detected=channel_detected,
        baseline_p_value=baseline_p_value,
        baseline_effect_ms=baseline_effect_ms,
        body_length_differs=body_length_differs,
        classifications=classifications,
    )
