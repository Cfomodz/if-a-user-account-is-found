"""CLI entry point."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from rich.console import Console

from .analyzer import analyze
from .config import ProbeConfig, load_config
from .reporter import report
from .requester import run_probes


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="iauaif",
        description="Timing-based user enumeration detection. Detects when response "
        'time reveals whether an account exists ("if found, we\'ll email you").',
    )
    parser.add_argument(
        "-c",
        "--config",
        dest="config_file",
        metavar="FILE",
        help="Load configuration from YAML file (overrides other options)",
    )
    parser.add_argument(
        "-u",
        "--url",
        required=False,
        help="Target URL (required unless -c/--config used)",
    )
    parser.add_argument(
        "-m",
        "--method",
        default=None,
        help="HTTP method (default: POST, or from config)",
    )
    parser.add_argument(
        "-H",
        "--header",
        dest="headers",
        action="append",
        metavar="HEADER",
        default=[],
        help="Header in 'Name: Value' form (repeatable)",
    )
    parser.add_argument(
        "-b",
        "--body",
        dest="body_template",
        help="Request body with {identifier} placeholder",
    )
    parser.add_argument(
        "--known-valid",
        metavar="ID",
        nargs="+",
        default=[],
        help="Identifiers known to exist (baseline 'slow')",
    )
    parser.add_argument(
        "--known-invalid",
        metavar="ID",
        nargs="+",
        default=[],
        help="Identifiers known to NOT exist (baseline 'fast')",
    )
    parser.add_argument(
        "--test",
        metavar="ID",
        nargs="+",
        default=[],
        dest="test_ids",
        help="Identifiers to classify",
    )
    parser.add_argument(
        "--test-file",
        metavar="FILE",
        help="File with one identifier per line",
    )
    parser.add_argument(
        "-r",
        "--rounds",
        type=int,
        default=None,
        help="Requests per identifier (default: 10, or from config)",
    )
    parser.add_argument(
        "-d",
        "--delay",
        type=float,
        default=None,
        help="Delay between requests in seconds (default: 0.5, or from config)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Per-request timeout (default: 30, or from config)",
    )
    parser.add_argument(
        "-o",
        "--output",
        choices=["table", "json", "csv"],
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument(
        "--confidence",
        type=float,
        default=0.05,
        metavar="FLOAT",
        help="P-value threshold for significance (default: 0.05)",
    )
    parser.add_argument(
        "--min-effect",
        type=float,
        default=None,
        dest="min_effect_ms",
        metavar="MS",
        help="Minimum median gap (ms) for a channel to count as detected "
        "(default: 1.0, or from config)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Verbose output",
    )
    return parser.parse_args()


def build_config(args: argparse.Namespace) -> ProbeConfig:
    """Build ProbeConfig from args, optionally merging with config file."""
    if args.config_file:
        config = load_config(args.config_file)
        # Override only when user explicitly passed CLI options (not argparse defaults)
        if args.url:
            config.url = args.url
        if args.method is not None:
            config.method = args.method.upper()
        if args.body_template:
            config.body_template = args.body_template
        if args.known_valid:
            config.known_valid = args.known_valid
        if args.known_invalid:
            config.known_invalid = args.known_invalid
        if args.test_ids:
            config.test_identifiers = args.test_ids
        if args.test_file:
            path = Path(args.test_file)
            if path.exists():
                config.test_identifiers.extend(
                    line.strip() for line in path.read_text().splitlines() if line.strip()
                )
        if args.rounds is not None:
            config.rounds = args.rounds
        if args.delay is not None:
            config.delay = args.delay
        if args.timeout is not None:
            config.timeout = args.timeout
        if args.min_effect_ms is not None:
            config.min_effect_ms = args.min_effect_ms
        return config

    # Build from CLI only
    headers = {}
    for h in args.headers:
        if ":" in h:
            name, _, value = h.partition(":")
            headers[name.strip()] = value.strip()

    test_ids = list(args.test_ids)
    if args.test_file:
        path = Path(args.test_file)
        if path.exists():
            test_ids.extend(line.strip() for line in path.read_text().splitlines() if line.strip())

    return ProbeConfig(
        url=args.url or "",
        method=(args.method or "POST").upper(),
        headers=headers,
        body_template=args.body_template or "",
        known_valid=args.known_valid,
        known_invalid=args.known_invalid,
        test_identifiers=test_ids,
        rounds=args.rounds if args.rounds is not None else 10,
        timeout=args.timeout if args.timeout is not None else 30.0,
        delay=args.delay if args.delay is not None else 0.5,
        follow_redirects=True,
        min_effect_ms=args.min_effect_ms if args.min_effect_ms is not None else 1.0,
    )


def validate_config(config: ProbeConfig, args: argparse.Namespace) -> str | None:
    """Validate config. Returns error message or None if valid."""
    if not config.url:
        return "URL is required (-u/--url or config file)"
    if not config.body_template and config.method in ("POST", "PUT", "PATCH"):
        return "Request body with {identifier} placeholder is required (-b/--body)"
    if not config.known_valid:
        return "At least one --known-valid identifier is required"
    if not config.known_invalid:
        return "At least one --known-invalid identifier is required"
    if not config.test_identifiers:
        return "At least one test identifier required (--test or --test-file)"
    return None


async def main_async() -> int:
    """Async main entry point."""
    args = parse_args()
    config = build_config(args)
    # Status/progress goes to stderr so stdout stays clean for -o json/-o csv.
    console = Console(stderr=True)

    if err := validate_config(config, args):
        console.print(f"[red]Error:[/red] {err}")
        return 1

    # Probe every identifier (baselines + tests) in a single interleaved run so
    # that latency drift is spread evenly across all of them and cannot masquerade
    # as a per-identifier signal. De-dupe while preserving order.
    all_ids: list[str] = []
    for id_ in config.known_valid + config.known_invalid + config.test_identifiers:
        if id_ not in all_ids:
            all_ids.append(id_)

    console.print(
        f"[bold]Probing[/bold] {len(all_ids)} identifiers, "
        f"{config.rounds} interleaved rounds each..."
    )
    all_results = await run_probes(
        config,
        all_ids,
        warmup=True,
        verbose=args.verbose,
    )

    analysis = analyze(
        all_results,
        config.known_valid,
        config.known_invalid,
        config.test_identifiers,
        confidence_threshold=args.confidence,
        min_effect_ms=config.min_effect_ms,
    )

    if analysis.body_length_differs:
        console.print(
            "[yellow]Warning:[/yellow] known-valid and known-invalid responses have "
            "different body lengths — existence may leak via the response body itself, "
            "independent of timing."
        )

    if not analysis.channel_detected:
        console.print(
            "\n[red]Timing channel not detected.[/red] Known-valid and known-invalid "
            f"baselines are not distinguishable (p={analysis.baseline_p_value:.4f}, "
            f"median gap={analysis.baseline_effect_ms:.2f}ms < {config.min_effect_ms:.2f}ms). "
            "The target may not be vulnerable; try more rounds or different identifiers."
        )
        # Still emit the (inconclusive) machine-readable report for json/csv consumers.
        if args.output in ("json", "csv"):
            report(all_results, analysis, format=args.output)
        return 1

    report(all_results, analysis, format=args.output)

    return 0


def main() -> None:
    """Entry point."""
    sys.exit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
