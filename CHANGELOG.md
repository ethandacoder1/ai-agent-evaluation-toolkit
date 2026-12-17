# Changelog

## Unreleased

- Add a reproducible synthetic fault-injection experiment under `experiments/`: 36 designed cases, a deterministic generator for careful and regressed rule-based configurations, committed JSON and Markdown reports with gates and a baseline comparison, and tests that the committed artifacts still match recomputation. It is not a real LLM benchmark; no model was called and telemetry is formula-based.

- Require matching per-case run counts for aggregate comparison deltas, while retaining descriptive values and case coverage changes. Mark incomplete latency or cost comparisons as unavailable.
- Separate missing model/config values, literal labels, and structured config identities. Preserve ordinary model keys and escape reserved labels. Include `config_kind` in per-case repeatability groups.
- Reject non-finite costs and out-of-range telemetry with clean errors. Avoid overflow in latency medians and emit strict JSON.
- Recompute baseline case content hashes and cross-check per-case status, run counts, coverage and scoring denominators.
- Parse `.json` and `.jsonl` according to their extensions, preserve duplicate-key diagnostics, and split JSONL only at physical newlines.
- Add targeted regression tests for all five changes. Existing report schema version 2 and public function signatures are retained; regenerate older reports for corrected repeatability grouping.
