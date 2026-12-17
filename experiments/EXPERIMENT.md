# Worked experiment: known-fault injection with synthetic configurations

**This is not a real LLM benchmark.** No model was called, no model
output was recorded, and no latency or token count was measured. The two
configurations are transparent rule-based responders defined in
`generate_predictions.py`, and their telemetry comes from fixed formulas
in that script. The point is fault injection: inject known regressions
into recorded outputs, then check whether the toolkit's metrics, gates,
and comparison logic catch them, refuse what they cannot verify, and
mislead in the places the README warns about. Effect sizes here say
nothing about any real model or prompt change.

## Design

36 designed cases in `cases.jsonl`, each with a prompt, a category, and
scoring content (an expected answer, required keywords, or both):

| Category | Cases | What it probes |
|---|---:|---|
| factual | 8 | Short factual answers with an answer-only instruction |
| numeric | 8 | Arithmetic, unit conversion, decimals, percent, signed values |
| negation | 7 | Truthful statements that require a negation |
| format | 7 | Exact output formats: ISO date, uppercase code, list, JSON, and similar |
| keyword | 6 | Open answers scored only by required-keyword coverage |

30 cases have an expected answer and are exact-match scored. All 36 have
keywords and are keyword scored. Micro and macro averages coincide in
both reports because every case has exactly one run per configuration.

Two configurations answer the same cases:

- **Config A, careful** (`predictions_config_a.jsonl`, 36 predictions).
  A canned knowledge table and composed sentences, answering in the
  requested format. It deliberately gives three valid equivalents that
  normalized exact match rejects, listed under metric errors below, and
  one keyword answer that genuinely omits a required element.
- **Config B, regressed** (`predictions_config_b.jsonl`, 32 predictions).
  The same base answers passed through fixed regression transforms: a
  preamble on short factual and numeric answers, truncation of
  multi-part answers to the first part, dropped units, truncated
  decimals, a dropped minus sign, removed negations that flip statement
  meaning, and per-case format violations. Config B also drops four
  cases entirely (`capital-japan`, `quarter-percent`, `ice-hot`,
  `git-workflow`), omits latency on 8 of its 32 predictions, and omits
  at least one token count on 7 of 32. Those gaps are deliberate, so
  missing-telemetry handling and baseline incomparability are exercised
  rather than assumed.

Telemetry is synthetic. Input and output tokens approximate four
characters per token, and latency is `220 + 6 * len(prompt) + 18 *
output words` milliseconds for Config A, scaled by 0.82 for Config B,
so the regressed configuration looks faster on paper. Prices of $0.15
per 1k input tokens and $0.60 per 1k output tokens are illustrative
arithmetic inputs, not a claim about any provider.

## How to reproduce

From the repository root, with no install step:

```bash
# Verify the committed predictions match the generator exactly:
python experiments/generate_predictions.py --check
# Or regenerate them (byte-identical):
python experiments/generate_predictions.py

GATES="--input-price-per-1k 0.15 --output-price-per-1k 0.60 \
  --min-normalized-exact-match 0.85 \
  --min-required-keyword-coverage 0.85 \
  --min-case-coverage 1.0 \
  --max-p95-latency-ms 2000 --max-cost-usd 0.50"

# Config A report. Exits 0: every gate passes.
python -m eval_toolkit experiments/cases.jsonl \
  experiments/predictions_config_a.jsonl $GATES \
  --format json --output experiments/report_config_a.json
python -m eval_toolkit experiments/cases.jsonl \
  experiments/predictions_config_a.jsonl $GATES \
  --output experiments/report_config_a.md

# Config B report, compared against Config A as the baseline.
# Exits 1 by design: gates fail and two gates are indeterminate.
python -m eval_toolkit experiments/cases.jsonl \
  experiments/predictions_config_b.jsonl $GATES \
  --compare experiments/report_config_a.json \
  --format json --output experiments/report_config_b.json
python -m eval_toolkit experiments/cases.jsonl \
  experiments/predictions_config_b.jsonl $GATES \
  --compare experiments/report_config_a.json \
  --output experiments/report_config_b.md
```

The committed reports are `report_config_a.json`, `report_config_a.md`,
`report_config_b.json`, and `report_config_b.md` in this directory.
`tests/test_experiment.py` checks that the committed reports still match
recomputation from the committed cases and predictions, and that the
generator still reproduces the committed predictions.

## Results

| Metric | Config A (careful) | Config B (regressed) |
|---|---|---|
| Predictions / case coverage | 36, 100.0% (36/36) | 32, 88.9% (32/36) |
| Normalized exact match | 90.0% (27/30) | 7.4% (2/27) |
| Required-keyword coverage | 93.5% (33.667/36) | 59.4% (19/32) |
| Latency mean / median / p95 / max | 667.0 / 658.0 / 910.0 / 970.0 ms (n=36 of 36) | 554.1 / 556.5 / 731.0 / 840.0 ms (n=24 of 32, coverage 75.0%) |
| Known tokens | 600 input, 171 output, complete | 480 input, 112 output; 4 predictions missing input counts, 3 missing output counts |
| Estimated cost | complete, $0.1926 | partial, total unknown; known subtotal $0.1392 is not the total |

Read the Config B column with its denominators. Its exact-match and
keyword figures are computed over fewer, different cases than Config A,
because four cases have no prediction at all. That is why the comparison
below refuses to turn the difference into a delta.

## Regression caught, and gates

The same five gates were applied to both configurations:

| Gate | Config A | Config B |
|---|---|---|
| Exact match at least 0.85 | PASS (0.90) | FAIL (0.074) |
| Keyword coverage at least 0.85 | PASS (0.935) | FAIL (0.594) |
| Case coverage at least 1.0 | PASS (1.0) | FAIL (0.889) |
| p95 latency at most 2000 ms | PASS (910 ms, complete telemetry) | INDETERMINATE (731 ms on 24 of 32 predictions; partial latency cannot pass without an explicit coverage floor) |
| Cost at most $0.50 | PASS ($0.1926, complete) | INDETERMINATE (cost is partial; missing token counts cannot pass a cost gate) |

Config A exits 0. Config B exits 1, with three failures and two
indeterminate gates. The indeterminate outcomes are the point: Config B
looks faster and its known cost subtotal looks cheaper, and the toolkit
refuses to certify either claim from incomplete telemetry.

## Baseline comparison: incomparability is reported, not hidden

`report_config_b.md` compares Config B against the Config A JSON report
on the same dataset fingerprint. Only case coverage gets a delta
(1.0 to 0.889, delta -0.111). Exact match, keyword coverage, p95
latency, and cost keep their descriptive baseline and current values but
have null deltas marked not comparable, because per-case run counts
differ once four cases are dropped. A naive diff would have reported an
82.6 point exact-match drop and a latency improvement; both would
compare different workloads, and the latency figure also rests on
partial telemetry. To get comparable deltas, Config B would need a
prediction for every case and complete telemetry, then a fresh report.

## Where the metrics judge wrongly

These are the most useful rows in the experiment. Each was verified by
reading the case, the output, and the per-case scores in the reports.

Keyword recall passes negated answers. The negation cases require
keywords such as `paris` and `italy` but, by design, not the word `not`,
which mirrors how keyword sets are often written in practice. Config B
removes the negation, producing "Paris is in Italy", "Water is
flammable", "Penguins can fly", and three more flipped statements. All
six emitted negation cases score 100% required-keyword coverage while
stating the opposite of the truth. Exact match catches them; keyword
coverage alone would certify them.

Normalized exact match rejects valid equivalents. Config A answers
"NYC" for "New York City", "forty two" for "42", and "Earth is not
flat" for "The Earth is not flat". All three are semantically correct
and all three fail exact match; the first two also score 0% keyword
coverage. Config A's 90.0% exact match therefore understates its
correctness on this set: by inspection, all 30 exact-scored answers
have correct content, and its only genuine content gap is the
`healthy-sleep` keyword answer omitting "no screens".

Exact match also overstates Config B's failure, and passes two format
violations. Config B fails exact match on 25 of 27 scored runs, but by
inspection 11 of those 25 still contain the correct content in the
wrong shape, for example "The answer is Paris", "Yes, that is
correct", and the date "2026/01/05" with the wrong separator. Meanwhile
its only two exact-match passes both violate the requested format:
"abc123" where uppercase was required, because normalization folds
case, and "status ok" where a JSON object was required, because
punctuation is a separator. The honest summary is that Config B broke
the output contract almost everywhere, flipped meaning on the negation
cases, and lost content on truncated answers. No single headline number
says all three things.

## Limitations

- Synthetic throughout. The responders, outputs, latency, token counts,
  and prices are constructed. Nothing here estimates real model quality,
  real latency, or real cost.
- Fault injection is partly tautological. Config B was built to fail,
  so catching it validates the detection path, not the size of any real
  regression. A configuration that failed in an unanticipated way could
  still slip past these metrics, as the format passes above show.
- One run per case per configuration, so repeatability is unmeasured
  (reported as n/a with all groups singleton) and micro and macro
  averages cannot differ.
- 36 hand-designed cases are a demonstration set, not a representative
  sample. No confidence intervals are computed, and a handful of cases
  per category cannot support category-level claims.
- The negation keyword sets omit the negation word on purpose, to
  demonstrate a common design flaw. A keyword set that required "not"
  would score those flips at partial coverage instead of full.
- The semantic inspection counts above (valid equivalents, correct
  content in the wrong shape) are the author's reading of 36 short
  answers, not independent grading.
- The base answers are canned, so Config A cannot be wrong in the ways
  a real system is wrong: no hallucination, no sampling variance, no
  prompt sensitivity.
