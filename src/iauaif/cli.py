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
    console = Console()

    if err := validate_config(config, args):
        console.print(f"[red]Error:[/red] {err}")
        return 1

    # Calibration phase
    calibration_ids = config.known_valid + config.known_invalid
    console.print("[bold]Calibration phase[/bold] — probing known-valid and known-invalid...")
    calibration_results = await run_probes(
        config,
        calibration_ids,
        warmup=True,
        verbose=args.verbose,
    )

    # Quick analysis to check baseline distinguishability
    calibration_analysis = analyze(
        calibration_results,
        config.known_valid,
        config.known_invalid,
        [],  # No test identifiers yet
        confidence_threshold=args.confidence,
    )

    if not calibration_analysis.channel_detected:
        console.print(
            "\n[red]Aborting:[/red] Timing channel not detected. "
            "Known-valid and known-invalid baselines are not statistically different "
            f"(p={calibration_analysis.baseline_p_value:.4f}). "
            "The target may not be vulnerable, or try more rounds/different identifiers."
        )
        return 1

    # Testing phase
    console.print("\n[bold]Testing phase[/bold] — probing test identifiers...")
    test_results = await run_probes(
        config,
        config.test_identifiers,
        warmup=False,
        verbose=args.verbose,
    )

    all_results = calibration_results + test_results
    analysis = analyze(
        all_results,
        config.known_valid,
        config.known_invalid,
        config.test_identifiers,
        confidence_threshold=args.confidence,
    )

    # Report
    report(all_results, analysis, format=args.output)

    return 0


def main() -> None:
    """Entry point."""
    sys.exit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
