# Implementation Plan: Timing-Based User Enumeration Tool
 
## Concept
 
Many web applications replaced explicit "account not found" messages with ambiguous
responses like *"If an account exists, we'll send an email."* The response **body** is
identical regardless of whether the account exists — but the **time** it takes to respond
often isn't, because:
 
- **Account doesn't exist:** Fast path — DB lookup fails, no email sent, return immediately.
- **Account exists:** Slow path — DB lookup succeeds, email/SMS dispatch is triggered,
  then return.
 
This tool automates the detection of that timing side-channel.
 
---
 
## Architecture
 
```
if-a-user-account-is-found/
├── README.md
├── LICENSE                    # MIT
├── pyproject.toml             # Project metadata + dependencies
├── src/
│   └── iauaif/                # Package ("if a user account is found")
│       ├── __init__.py
│       ├── cli.py             # CLI entry point (argparse)
│       ├── requester.py       # HTTP request engine with precise timing
│       ├── analyzer.py        # Statistical analysis of timing data
│       ├── reporter.py        # Output formatting (terminal, JSON, CSV)
│       └── config.py          # Request configuration / template handling
└── examples/
    └── example_config.yaml    # Example target configuration
```
 
### Language: Python 3.10+
 
Standard for pentesting tooling, matches the ecosystem (Burp extensions, sqlmap, etc.),
and `httpx` gives us async + precise timing without external compiled deps.
 
---
 
## Component Design
 
### 1. `config.py` — Request Configuration
 
Holds a dataclass representing a single probe configuration:
 
```python
@dataclass
class ProbeConfig:
    url: str                          # Target endpoint
    method: str                       # GET, POST, etc.
    headers: dict[str, str]           # Custom headers (cookies, CSRF, etc.)
    body_template: str                # Request body with {identifier} placeholder
    known_valid: list[str]            # Identifiers known to exist (baseline "slow")
    known_invalid: list[str]          # Identifiers known to NOT exist (baseline "fast")
    test_identifiers: list[str]       # Identifiers to classify
    rounds: int                       # Requests per identifier (default: 10)
    timeout: float                    # Per-request timeout in seconds
    delay: float                      # Delay between requests (rate limiting)
    follow_redirects: bool            # Follow HTTP redirects
```
 
Loadable from a YAML file or constructed entirely from CLI flags for simple cases.
 
### 2. `requester.py` — HTTP Engine
 
Responsibilities:
- Send HTTP requests and measure **wall-clock response time** with `time.perf_counter()`
  (nanosecond-resolution monotonic clock).
- Use `httpx.AsyncClient` for connection reuse (important: reusing a connection removes
  TCP/TLS handshake variance from measurements).
- Support configurable concurrency — but default to **sequential** requests to avoid
  server-side queuing noise.
- Return a list of `(identifier, response_status, response_time_ms, response_length)` tuples.
- Implement jitter/delay between requests to avoid rate limiting and reduce network noise.
- Discard the first request per session (connection warmup).
 
Key design decisions:
- **No async fan-out by default.** Sequential requests give cleaner timing data. Parallelism
  is opt-in for speed when the user is confident the server can handle it.
- Pre-resolve DNS once and pin it, so DNS variance doesn't pollute measurements.
 
### 3. `analyzer.py` — Statistical Analysis
 
Given timing samples grouped by category (known-valid, known-invalid, test), perform:
 
1. **Descriptive stats** per group: mean, median, std dev, min, max, IQR.
2. **Welch's t-test** (unequal variance) between known-valid and known-invalid baselines
   to confirm the side-channel exists (p < 0.05 threshold, configurable).
3. **Classification** of each test identifier: compare its timing distribution to both
   baselines using the t-test. Report which baseline it's statistically closer to,
   plus a confidence indicator.
4. **Outlier filtering**: Use IQR method to discard outlier measurements (network hiccups)
   before analysis.
 
No ML, no over-engineering — classical hypothesis testing is the right tool here.
 
### 4. `reporter.py` — Output
 
Formats:
- **Terminal** (default): Color-coded table using `rich`. Shows per-identifier verdict
  (LIKELY EXISTS / LIKELY NOT FOUND / INCONCLUSIVE) with timing stats.
- **JSON**: Machine-readable output with all raw timing data + analysis results.
- **CSV**: Raw timing data export for external analysis.
 
### 5. `cli.py` — CLI Interface
 
```
usage: iauaif [-h] -u URL -m METHOD [-H HEADER] -b BODY
              --known-valid ID [ID ...] --known-invalid ID [ID ...]
              [--test ID [ID ...]] [--test-file FILE]
              [-r ROUNDS] [-d DELAY] [--timeout SECONDS]
              [-o {table,json,csv}] [--confidence FLOAT]
              [-c CONFIG_FILE]
              [-v]
```
 
Workflow when invoked:
1. Parse args / load config.
2. **Calibration phase**: Probe known-valid and known-invalid identifiers to establish
   baselines. Abort early if baselines are not statistically distinguishable (the
   side-channel doesn't exist or isn't detectable).
3. **Testing phase**: Probe each test identifier.
4. **Analysis phase**: Classify and report.
 
---
 
## Dependencies
 
- `httpx` — async HTTP client with connection pooling
- `pyyaml` — config file parsing
- `rich` — terminal output formatting
- `scipy` — `scipy.stats.ttest_ind` for Welch's t-test (lightweight, well-established)
 
Dev:
- `pytest` — tests
- `ruff` — linting
 
---
 
## Implementation Order
 
1. **`config.py`** — Data structures and YAML loading
2. **`requester.py`** — HTTP engine with timing measurement
3. **`analyzer.py`** — Statistical analysis
4. **`reporter.py`** — Output formatting
5. **`cli.py`** — Wire everything together
6. **`pyproject.toml`** — Packaging, entry point (`iauaif` command)
7. **`examples/example_config.yaml`** — Documented example config
8. **`README.md`** — Usage docs, explanation of the technique, ethical use notice
 
---
 
## Ethical Use Notice (for README)
 
This tool is intended for **authorized security testing only**. Timing-based user
enumeration is a recognized vulnerability (CWE-208, OWASP Authentication Testing).
Only use this against systems you have explicit written authorization to test.