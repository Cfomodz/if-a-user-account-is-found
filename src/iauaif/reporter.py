"""Output formatting (terminal, JSON, CSV)."""

from __future__ import annotations

import json
import sys
from typing import Literal

from rich.console import Console
from rich.table import Table

from .analyzer import AnalysisResult, TimingStats
from .requester import TimingResult


def format_verdict(verdict: str) -> tuple[str, str]:
    """Return (display text, rich color) for verdict."""
    if verdict == "LIKELY_EXISTS":
        return ("LIKELY EXISTS", "green")
    if verdict == "LIKELY_NOT_FOUND":
        return ("LIKELY NOT FOUND", "red")
    return ("INCONCLUSIVE", "yellow")


def report_table(
    analysis: AnalysisResult,
    *,
    console: Console | None = None,
) -> None:
    """Print color-coded table to terminal."""
    cons = console or Console()

    cons.print("\n[bold]Baseline Calibration[/bold]")
    cons.print(
        f"  Known-valid:   n={analysis.baseline_valid_stats.count} "
        f"mean={analysis.baseline_valid_stats.mean:.1f}ms "
        f"median={analysis.baseline_valid_stats.median:.1f}ms"
    )
    cons.print(
        f"  Known-invalid: n={analysis.baseline_invalid_stats.count} "
        f"mean={analysis.baseline_invalid_stats.mean:.1f}ms "
        f"median={analysis.baseline_invalid_stats.median:.1f}ms"
    )
    cons.print(
        f"  Welch's t-test (valid vs invalid): p={analysis.baseline_p_value:.4f}, "
        f"median gap={analysis.baseline_effect_ms:.2f}ms"
    )
    if analysis.channel_detected:
        cons.print("  [green]✓ Timing channel DETECTED[/green] (baselines differ)")
    else:
        cons.print(
            "  [red]✗ Timing channel NOT detected[/red] (baselines not statistically different)"
        )

    cons.print("\n[bold]Test Results[/bold]")
    table = Table(
        show_header=True,
        header_style="bold",
        title="Identifier Classification",
    )
    table.add_column("Identifier", style="cyan")
    table.add_column("Verdict", style="bold")
    table.add_column("Mean (ms)", justify="right")
    table.add_column("Median (ms)", justify="right")
    table.add_column("Std (ms)", justify="right")
    table.add_column("Note")

    for c in analysis.classifications:
        text, color = format_verdict(c.verdict)
        table.add_row(
            c.identifier,
            f"[{color}]{text}[/{color}]",
            f"{c.stats.mean:.1f}",
            f"{c.stats.median:.1f}",
            f"{c.stats.std:.1f}",
            c.confidence_note,
        )

    cons.print(table)


def report_json(
    results: list[TimingResult],
    analysis: AnalysisResult,
    *,
    fp: object = sys.stdout,
) -> None:
    """Output machine-readable JSON with raw data and analysis."""

    def stats_to_dict(s: TimingStats) -> dict:
        return {
            "count": s.count,
            "mean": s.mean,
            "median": s.median,
            "std": s.std,
            "min": s.min,
            "max": s.max,
            "iqr": s.iqr,
        }

    payload = {
        "raw_timings": [
            {
                "identifier": r.identifier,
                "status_code": r.status_code,
                "response_time_ms": r.response_time_ms,
                "response_length": r.response_length,
            }
            for r in results
        ],
        "analysis": {
            "baseline_valid": stats_to_dict(analysis.baseline_valid_stats),
            "baseline_invalid": stats_to_dict(analysis.baseline_invalid_stats),
            "channel_detected": analysis.channel_detected,
            "baseline_p_value": analysis.baseline_p_value,
            "baseline_effect_ms": analysis.baseline_effect_ms,
            "body_length_differs": analysis.body_length_differs,
            "classifications": [
                {
                    "identifier": c.identifier,
                    "verdict": c.verdict,
                    "stats": stats_to_dict(c.stats),
                    "p_vs_valid": c.p_vs_valid,
                    "p_vs_invalid": c.p_vs_invalid,
                    "confidence_note": c.confidence_note,
                }
                for c in analysis.classifications
            ],
        },
    }
    json.dump(payload, fp, indent=2)


def report_csv(
    results: list[TimingResult],
    *,
    fp: object = sys.stdout,
) -> None:
    """Output raw timing data as CSV."""
    print("identifier,status_code,response_time_ms,response_length", file=fp)
    for r in results:
        print(
            f'"{r.identifier}",{r.status_code},{r.response_time_ms:.3f},{r.response_length}',
            file=fp,
        )


OutputFormat = Literal["table", "json", "csv"]


def report(
    results: list[TimingResult],
    analysis: AnalysisResult,
    format: OutputFormat = "table",
) -> None:
    """Dispatch to appropriate report formatter."""
    if format == "table":
        report_table(analysis)
    elif format == "json":
        report_json(results, analysis)
    elif format == "csv":
        report_csv(results)
    else:
        raise ValueError(f"Unknown format: {format}")
