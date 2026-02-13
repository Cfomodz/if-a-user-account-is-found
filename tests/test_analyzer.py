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
