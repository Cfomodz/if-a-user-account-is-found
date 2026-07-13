# Diagnosis & Fix Plan — why the enumeration tool "isn't working"

> **Status: implemented.** All P0/P1/P2 items below are done. Verified against
> both mock scenarios — the no-signal/drift case now correctly reports "channel
> not detected" (was a p=0.0 false positive), the real-signal case still detects
> and classifies correctly, and `-o json`/`-o csv` emit clean stdout. See
> `tests/test_requester.py` (interleaving) and `tests/test_analyzer.py`
> (effect-size gate, error/body filtering, distance classification).

## TL;DR

The tool gives **confident but unreliable verdicts**. Its statistics are correct
only in an unrealistic best case (huge, clean signal, no network drift). In
realistic conditions it produces **false detections and misclassifications**,
and its `json`/`csv` output is **not machine-parseable** despite the README
claiming it is.

The root problem is a measurement-design flaw — **temporal confounding from
phase-separated, non-interleaved sampling** — plus a handful of concrete code
bugs layered on top.

## How this was verified

Two local mock endpoints were built (identical response bodies, `200 OK`):

1. **Clean 40 ms signal** (valid accounts sleep 40 ms extra). The tool
   classified all three test identifiers correctly. → The core math is fine
   when the signal dwarfs the noise.

2. **No account signal at all**, but latency drifts upward ~0.9 ms/s (server
   warming / growing load — completely normal). Correct answer: *"channel not
   detected."* The tool instead reported:

   ```
   channel_detected: True   baseline_p: 0.000000
   valid(probed 1st) mean: 12.1ms   invalid(probed 2nd) mean: 13.8ms
   c@x.com -> LIKELY_NOT_FOUND
   d@x.com -> INCONCLUSIVE
   ```

   A textbook **false positive**: the baselines differ only because
   `known_valid` was probed *before* `known_invalid` while latency was
   drifting. Verdicts reflect *when* an identifier was probed, not whether the
   account exists.

## Root cause (functional): temporal confounding

- `run_probes` probes each identifier's rounds in one contiguous block, and
  `cli.main_async` runs three fully separate phases in order: **all**
  `known_valid`, then **all** `known_invalid`, then **all** test identifiers
  (`src/iauaif/cli.py:215-249`, `src/iauaif/requester.py:44-55`).
- Any latency that varies with time — JIT warm-up, GC pauses, connection-pool
  state, congestion, load — is therefore **perfectly aliased with identity**.
  A time trend is indistinguishable from the account-existence signal the tool
  is trying to measure.
- Welch's t-test then amplifies the illusion: with many rounds and low
  *within-block* variance, a drift-induced 1–2 ms mean gap yields p ≈ 0,
  i.e. maximum confidence in a spurious result.

This is why a security engineer running it against a real target gets
authoritative-looking output that doesn't replicate.

## Contributing code bugs

1. **`json`/`csv` output is corrupted (breaks documented behaviour).**
   Status lines ("Calibration phase…", "Testing phase…") are printed to
   **stdout** via `console.print` (`src/iauaif/cli.py:216,243`), and the
   verbose/`[warmup]`/`[error]` messages use `print()`
   (`src/iauaif/requester.py:89,103`). The JSON/CSV payload is also written to
   stdout, so the streams interleave and `iauaif -c cfg -o json | jq` fails
   with `Expecting value: line 1 column 1`. Confirmed empirically.

2. **Baselines and tests are measured on different HTTP clients / connection
   pools.** `run_probes` opens its own `httpx.AsyncClient` per call
   (`src/iauaif/requester.py:40`) and is called once for calibration and again
   for testing (`cli.py:217,244`). The two phases have independent keep-alive
   pools, so their absolute latency floors differ — a systematic offset added
   directly on top of the drift problem.

3. **Warm-up is disabled for the entire test phase.** The testing call passes
   `warmup=False` (`cli.py:248`), so the first, cold-connection request of the
   test phase is **not** discarded and inflates the first test identifier's
   mean. Even in calibration, warm-up only applies to the *first* identifier —
   `warmup` flips to `False` after the first loop iteration
   (`requester.py:53`), not once per identifier.

4. **Statistical assumptions are violated → overconfident p-values.**
   - Sequential timing samples are autocorrelated and time-confounded; Welch's
     t-test assumes i.i.d. samples, so the reported p ≈ 0.0000 across the board
     is not trustworthy.
   - The classifier treats **p ≥ threshold as "same distribution"**
     (`analyzer.py:157-165`). Failure to reject the null is *not* evidence of
     equivalence; with small samples everything can read "similar," and with
     large samples everything reads "different" (INCONCLUSIVE).

5. **HTTP error / rate-limit responses pollute the data.** Only *network*
   errors get `status_code = -1`; the analyzer keeps every sample with
   `status_code >= 0` (`analyzer.py:107`). A `429` or `500` — different code
   path, different timing — is silently mixed into the baseline.

## Fix plan

### P0 — correctness (makes results trustworthy)

1. **Interleave sampling to de-confound time.** Replace the three sequential
   phases with a single round-robin schedule: one request to each identifier
   per round, looping over rounds, so every identifier is sampled evenly across
   the whole measurement window. Shuffle identifier order each round. This
   removes the alias between time and identity — the single highest-impact fix.
   - Refactor `run_probes` to take *all* identifiers and drive an
     outer loop over rounds, inner loop over a per-round shuffled identifier
     list; keep the per-request jitter delay.
   - Do calibration and testing over the **same** interleaved run (one client),
     which also fixes bugs #2 and #3.

2. **One `AsyncClient` for the whole run** (fixes #2). Establish the connection
   pool once; issue a discarded warm-up request per identifier (or a few global
   warm-ups) before timed rounds.

3. **Filter non-2xx and require identical response bodies** (fixes #5). Drop
   samples whose status code is unexpected, and warn (or abort) if
   `response_length` differs between valid/invalid baselines — a differing body
   means the channel is trivial and timing analysis is moot.

### P1 — statistics (stop overclaiming)

4. **Report effect size + CI, not just a p-value.** Add the median/mean
   difference and a bootstrap confidence interval for
   `valid − invalid`. Base "channel detected" on *both* significance **and** a
   minimum effect size (e.g. difference ≥ some multiple of pooled noise), so a
   0.3 ms drift artifact can't trip detection.

5. **Classify by distance, not by "high p = same."** Replace the
   `p ≥ threshold` equivalence inference with a proper decision: compute where
   each test identifier's distribution sits relative to the two baselines
   (e.g. which baseline it is closer to by standardized mean difference / a
   two-one-sided-test equivalence bound), and only emit EXISTS/NOT_FOUND when
   the separation is both significant and large; otherwise INCONCLUSIVE.

6. **Use a drift-robust statistic** as defense-in-depth: because sampling is now
   interleaved, a per-round *paired* comparison (valid_round_i vs
   invalid_round_i) further cancels slow drift and autocorrelation. Consider a
   Wilcoxon signed-rank / Mann-Whitney alternative to reduce sensitivity to the
   normality assumption.

### P2 — output & UX

7. **Send all status/log output to stderr** (fixes #1) so `-o json`/`-o csv` on
   stdout is clean and pipeable. Point the status `Console(stderr=True)`, route
   `report_json`/`report_csv` to stdout only, and replace the `print()` calls in
   `requester.py` with stderr logging.

8. **Add a regression test for the drift case:** feed the analyzer samples that
   differ only by a time trend and assert the tool does *not* report a channel —
   this locks in the P0 fix.

## Suggested order

P0.1 → P0.2/P0.3 (same refactor) → P2.7 (small, unblocks parsable output for
tests) → P1.4–P1.6 → P2.8 regression test. P0 alone converts the tool from
"confidently wrong under drift" to "honest"; P1 makes the verdicts defensible.
