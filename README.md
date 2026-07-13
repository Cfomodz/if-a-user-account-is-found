# if-a-user-account-is-found

A tool to detect **timing-based user enumeration** on web applications that respond to password reset requests with ambiguous messages like *"If an account exists, we'll send an email."*

## The Technique

The response **body** is identical regardless of whether the account exists — but the **time** it takes to respond often isn't:

- **Account doesn't exist:** Fast path — DB lookup fails, no email sent, return immediately.
- **Account exists:** Slow path — DB lookup succeeds, email/SMS dispatch is triggered, then return.

This tool automates detection of that timing side-channel using statistical analysis (Welch's t-test) to distinguish baselines and classify unknown identifiers.

## Installation

```bash
pip install -e .
```

Or with uv:

```bash
uv pip install -e .
```

## Usage

### With a config file (recommended)

```bash
iauaif -c examples/example_config.yaml
```

### With CLI flags

```bash
iauaif -u https://example.com/api/forgot-password -m POST \
  -b '{"email": "{identifier}"}' \
  -H "Content-Type: application/json" \
  --known-valid known@example.com \
  --known-invalid fake@invalid.com \
  --test user1@example.com user2@example.com \
  -r 10 -d 0.5
```

### Options

| Option | Description |
|--------|-------------|
| `-c, --config FILE` | Load configuration from YAML |
| `-u, --url URL` | Target endpoint (required unless using config) |
| `-m, --method METHOD` | HTTP method (default: POST) |
| `-H, --header "Name: Value"` | Custom header (repeatable) |
| `-b, --body BODY` | Request body with `{identifier}` placeholder |
| `--known-valid ID [ID ...]` | Identifiers known to exist |
| `--known-invalid ID [ID ...]` | Identifiers known to NOT exist |
| `--test ID [ID ...]` | Identifiers to classify |
| `--test-file FILE` | File with one identifier per line |
| `-r, --rounds N` | Requests per identifier (default: 10) |
| `-d, --delay SEC` | Delay between requests (default: 0.5) |
| `--timeout SEC` | Per-request timeout (default: 30) |
| `-o, --output {table,json,csv}` | Output format |
| `--confidence FLOAT` | P-value threshold (default: 0.05) |
| `--min-effect MS` | Minimum median gap (ms) for a channel to count as detected (default: 1.0) |
| `-v, --verbose` | Verbose output |

### Output formats

- **table** (default): Color-coded terminal output with verdicts (LIKELY EXISTS / LIKELY NOT FOUND / INCONCLUSIVE)
- **json**: Machine-readable output with raw timing data and analysis
- **csv**: Raw timing data export for external analysis

Progress and status messages are written to **stderr**, so `json`/`csv` output on
**stdout** stays clean and pipeable (e.g. `iauaif -c cfg.yaml -o json | jq`).

## Workflow

1. **Interleaved probing:** All identifiers — known-valid, known-invalid, and
   test — are probed in a single run using round-robin sampling (one request to
   each per round, order reshuffled each round, over one shared connection).
   This spreads every identifier's samples evenly across the whole measurement
   window so that latency drift (server warm-up, GC, load, congestion) cannot be
   mistaken for a per-identifier signal.
2. **Channel detection:** Welch's t-test compares the known-valid and
   known-invalid baselines. A channel is reported only when the difference is
   both statistically significant (p < `--confidence`) **and** large enough to
   matter (median gap ≥ `--min-effect`), so sub-millisecond noise can't trip a
   false detection. If not detected, the tool reports that and exits non-zero.
3. **Classification:** Each test identifier is placed relative to both baselines
   using significance and distance — a valid account that differs slightly from
   the valid baseline but sits far closer to it than to invalid is still
   classified as LIKELY EXISTS.

> Non-2xx/3xx responses (e.g. 429 rate-limits) are excluded from the timing
> analysis, and a warning is emitted if valid/invalid responses have different
> body sizes (existence would then leak via the body itself, not just timing).

## Config file example

See `examples/example_config.yaml` for a documented template.

---

## ⚠️ Ethical Use Notice

**This tool is intended for authorized security testing only.**

Timing-based user enumeration is a recognized vulnerability (CWE-208, OWASP Authentication Testing). It can reveal whether email addresses, usernames, or other identifiers are associated with accounts on a target system.

**Only use this tool against systems you have explicit written authorization to test.** Unauthorized testing may violate computer fraud laws and terms of service.

## License

MIT — see [LICENSE](LICENSE).
