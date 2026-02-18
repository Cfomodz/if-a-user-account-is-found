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


def analyze(
    results: list[TimingResult],
    known_valid: list[str],
    known_invalid: list[str],
    test_identifiers: list[str],
    confidence_threshold: float = 0.05,
) -> AnalysisResult:
    """
    Analyze timing results and classify test identifiers.

    1. Compute stats for known-valid and known-invalid baselines
    2. Welch's t-test between baselines to confirm channel exists
    3. Classify each test identifier against both baselines
    """

    def get_times(identifier: str) -> list[float]:
        return [
            r.response_time_ms for r in results if r.identifier == identifier and r.status_code >= 0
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
    channel_detected = baseline_p_value < confidence_threshold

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

        verdict: Literal["LIKELY_EXISTS", "LIKELY_NOT_FOUND", "INCONCLUSIVE"]
        confidence_note: str

        # High p = samples likely from same distribution (similar timings)
        # Low p = samples likely from different distributions
        if p_vs_valid >= confidence_threshold and p_vs_invalid < confidence_threshold:
            verdict = "LIKELY_EXISTS"
            confidence_note = f"p={p_vs_valid:.3f} vs valid (similar)"
        elif p_vs_invalid >= confidence_threshold and p_vs_valid < confidence_threshold:
            verdict = "LIKELY_NOT_FOUND"
            confidence_note = f"p={p_vs_invalid:.3f} vs invalid (similar)"
        else:
            verdict = "INCONCLUSIVE"
            confidence_note = f"p_valid={p_vs_valid:.3f} p_invalid={p_vs_invalid:.3f}"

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
        classifications=classifications,
    )
