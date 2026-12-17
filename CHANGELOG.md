# Changelog

## Unreleased

- Require matching per-case run counts for aggregate comparison deltas, while retaining descriptive values and case coverage changes. Mark incomplete latency or cost comparisons as unavailable.
- Separate missing model/config values, literal labels, and structured config identities. Preserve ordinary model keys and escape reserved labels. Include `config_kind` in per-case repeatability groups.
- Reject non-finite costs and out-of-range telemetry with clean errors. Avoid overflow in latency medians and emit strict JSON.
- Recompute baseline case content hashes and cross-check per-case status, run counts, coverage and scoring denominators.
- Parse `.json` and `.jsonl` according to their extensions, preserve duplicate-key diagnostics, and split JSONL only at physical newlines.
- Add targeted regression tests for all five changes. Existing report schema version 2 and public function signatures are retained; regenerate older reports for corrected repeatability grouping.
