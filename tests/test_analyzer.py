"""Tests for analyzer module."""

from iauaif.analyzer import analyze, compute_stats, iqr_filter, welch_ttest
from iauaif.requester import TimingResult


def test_iqr_filter_removes_outliers():
    """IQR filter removes extreme values."""
    values = [10.0, 11.0, 12.0, 13.0, 14.0, 100.0]  # 100 is outlier
    filtered = iqr_filter(values)
    assert 100.0 not in filtered
    assert len(filtered) == 5


def test_compute_stats_empty():
    """Empty list returns zero stats."""
    stats = compute_stats([])
    assert stats.count == 0
    assert stats.mean == 0


def test_compute_stats_basic():
    """Stats computed correctly for simple data."""
    stats = compute_stats([10.0, 20.0, 30.0])
    assert stats.count == 3
    assert stats.mean == 20.0
    assert stats.median == 20.0
    assert stats.min == 10.0
    assert stats.max == 30.0


def test_welch_ttest_distinct_groups():
    """Welch's t-test returns low p for clearly distinct groups."""
    # Clearly different means
    a = [1.0, 2.0, 3.0, 4.0, 5.0]
    b = [100.0, 101.0, 102.0, 103.0, 104.0]
    p = welch_ttest(a, b)
    assert p < 0.01


def test_welch_ttest_similar_groups():
    """Welch's t-test returns high p for similar groups."""
    a = [10.0, 11.0, 12.0, 13.0, 14.0]
    b = [10.5, 11.5, 12.5, 13.5, 14.5]
    p = welch_ttest(a, b)
    assert p > 0.05


def test_effect_size_gate_rejects_tiny_significant_gap():
    """A statistically significant but practically negligible gap is NOT a channel.

    Both baselines are ~10ms, differing by ~0.2ms median. With low variance the
    Welch p-value is tiny, but the median gap is below min_effect_ms, so the tool
    must report the channel as not detected rather than crying wolf on noise.
    """
    valid_times = [10.0 + i * 0.001 for i in range(20)]
    invalid_times = [10.2 + i * 0.001 for i in range(20)]
    results = [TimingResult("valid", 200, t, 100) for t in valid_times] + [
        TimingResult("invalid", 200, t, 100) for t in invalid_times
    ]
    analysis = analyze(
        results, known_valid=["valid"], known_invalid=["invalid"], test_identifiers=[]
    )
    assert analysis.baseline_p_value < 0.05  # significant...
    assert analysis.baseline_effect_ms < 1.0  # ...but negligible
    assert not analysis.channel_detected


def test_http_error_responses_are_excluded():
    """4xx/5xx (e.g. rate-limit) samples must not pollute the baselines."""
    # Valid baseline: real 250ms samples plus junk 5ms 429s that would skew it fast.
    results = (
        [TimingResult("valid", 200, 250.0 + i, 100) for i in range(8)]
        + [TimingResult("valid", 429, 5.0, 20) for _ in range(8)]
        + [TimingResult("invalid", 200, 50.0 + i, 100) for i in range(8)]
    )
    analysis = analyze(
        results, known_valid=["valid"], known_invalid=["invalid"], test_identifiers=[]
    )
    # If the 429s leaked in, the valid mean would be dragged far below 250.
    assert analysis.baseline_valid_stats.mean > 200
    assert analysis.baseline_valid_stats.count == 8


def test_body_length_difference_flagged():
    """Differing response body sizes between baselines are surfaced."""
    results = [TimingResult("valid", 200, 250.0 + i, 500) for i in range(6)] + [
        TimingResult("invalid", 200, 50.0 + i, 100) for i in range(6)
    ]
    analysis = analyze(
        results, known_valid=["valid"], known_invalid=["invalid"], test_identifiers=[]
    )
    assert analysis.body_length_differs is True


def test_valid_account_near_but_not_identical_to_baseline():
    """A valid account that differs *significantly* from the valid baseline but
    sits far closer to it than to invalid must still classify as LIKELY_EXISTS.

    With tiny variance the t-test flags a 1-2ms shift as 'significant', so strict
    'indistinguishable from valid' would wrongly return INCONCLUSIVE. Distance
    breaks the tie.
    """
    valid_times = [50.0 + i * 0.05 for i in range(20)]  # ~50.5ms, tight
    invalid_times = [9.0 + i * 0.05 for i in range(20)]  # ~9.5ms
    test_times = [52.0 + i * 0.05 for i in range(20)]  # ~52.5ms: clearly valid cluster
    results = (
        [TimingResult("valid", 200, t, 100) for t in valid_times]
        + [TimingResult("invalid", 200, t, 100) for t in invalid_times]
        + [TimingResult("t", 200, t, 100) for t in test_times]
    )
    analysis = analyze(
        results, known_valid=["valid"], known_invalid=["invalid"], test_identifiers=["t"]
    )
    c = analysis.classifications[0]
    assert c.p_vs_valid < 0.05  # significantly different from the valid baseline...
    assert c.verdict == "LIKELY_EXISTS"  # ...yet correctly placed in the valid cluster


def test_midpoint_sample_is_inconclusive():
    """A sample sitting between the two baselines gets no confident verdict."""
    valid_times = [50.0 + i * 0.05 for i in range(20)]
    invalid_times = [10.0 + i * 0.05 for i in range(20)]
    test_times = [30.0 + i * 0.05 for i in range(20)]  # right at the midpoint
    results = (
        [TimingResult("valid", 200, t, 100) for t in valid_times]
        + [TimingResult("invalid", 200, t, 100) for t in invalid_times]
        + [TimingResult("t", 200, t, 100) for t in test_times]
    )
    analysis = analyze(
        results, known_valid=["valid"], known_invalid=["invalid"], test_identifiers=["t"]
    )
    assert analysis.classifications[0].verdict == "INCONCLUSIVE"


def test_analyze_full_flow():
    """Analyze produces correct structure with distinguishable baselines."""
    # Simulated: valid=slow (~250ms), invalid=fast (~50ms)
    # test1 uses same times as valid (identical distribution), test2 same as invalid
    valid_times = [248 + i * 0.2 for i in range(10)]
    invalid_times = [48 + i * 0.2 for i in range(10)]
    results = (
        [TimingResult("valid", 200, t, 100) for t in valid_times]
        + [TimingResult("invalid", 200, t, 100) for t in invalid_times]
        + [TimingResult("test1", 200, t, 100) for t in valid_times]  # Same as valid
        + [TimingResult("test2", 200, t, 100) for t in invalid_times]  # Same as invalid
    )
    analysis = analyze(
        results,
        known_valid=["valid"],
        known_invalid=["invalid"],
        test_identifiers=["test1", "test2"],
    )
    assert analysis.channel_detected
    assert len(analysis.classifications) == 2
    assert analysis.classifications[0].verdict == "LIKELY_EXISTS"
    assert analysis.classifications[1].verdict == "LIKELY_NOT_FOUND"
