# Agent Evaluation Report

Offline deterministic scoring of recorded outputs. No model was called and no model judge was used.

Cases: 36 (32 with predictions, case coverage 88.9%)  
Predictions evaluated: 32  
Dataset fingerprint: `47232afe74cb9761...` (canonical by case id, over expected answers and keywords)

## Summary

| Metric | Value | Basis |
|---|---|---|
| Normalized exact match accuracy (micro, per scored run) | 7.4% | 2/27 scored runs |
| Normalized exact match accuracy (macro, per scored case) | 7.4% | 2/27 scored cases |
| Required-keyword coverage (micro, per scored run) | 59.4% | 19/32 scored runs |
| Required-keyword coverage (macro, per scored case) | 59.4% | 19/32 scored cases |
| Case coverage | 88.9% | 32/36 cases |
| Exact-match prediction coverage | 84.4% | 27/32 predictions |
| Required-keyword prediction coverage | 100.0% | 32/32 predictions |
| Latency mean / median / p95 / max | 554.1 / 556.5 / 731.0 / 840.0 ms (n=24 of 32, coverage 75.0%) | 24/32 predictions |
| Mean repeatability | n/a | 0 repeated group(s) by case, model, and config; 32 singleton group(s) excluded |
| Known tokens | 480 input, 112 output | input counts on 28/32 predictions, output counts on 29/32 |
| Estimated cost (partial) | unknown (partial token counts: 4 prediction(s) missing input tokens, 3 missing output tokens; known subtotal $0.1392 is not the total) | see cost state; unknown totals are never shown as zero |

Required-keyword coverage is recall of required keywords, not accuracy: extra wrong content does not lower it and negation is invisible to it ("not Paris" contains "paris"). Repeatability is output stability across repeated runs of the same case, model, and config, not correctness.

## Per case

| Case | Runs | Exact match | Required-keyword coverage | Repeatability | Distinct outputs | Mean latency |
|---|---:|---:|---:|---:|---:|---:|
| capital-france | 1 | 0.0% | 100.0% | n/a | 1 | n/a |
| capital-japan | 0 | n/a | n/a | n/a | 0 | n/a |
| largest-planet | 1 | 0.0% | 100.0% | n/a | 1 | 604.0 ms |
| water-symbol | 1 | 0.0% | 100.0% | n/a | 1 | 579.0 ms |
| author-hamlet | 1 | 0.0% | 50.0% | n/a | 1 | 436.0 ms |
| nyc-full-name | 1 | 0.0% | 0.0% | n/a | 1 | n/a |
| currency-japan | 1 | 0.0% | 100.0% | n/a | 1 | 564.0 ms |
| fencing-weapon | 1 | 0.0% | 100.0% | n/a | 1 | 840.0 ms |
| sum-17-25 | 1 | 0.0% | 0.0% | n/a | 1 | 476.0 ms |
| product-8-9 | 1 | 0.0% | 100.0% | n/a | 1 | n/a |
| distance-km | 1 | 0.0% | 50.0% | n/a | 1 | 525.0 ms |
| mass-kg | 1 | 0.0% | 0.0% | n/a | 1 | 515.0 ms |
| pi-two-decimals | 1 | 0.0% | 0.0% | n/a | 1 | 525.0 ms |
| half-decimal | 1 | 0.0% | 0.0% | n/a | 1 | n/a |
| quarter-percent | 0 | n/a | n/a | n/a | 0 | n/a |
| below-zero | 1 | 0.0% | 50.0% | n/a | 1 | 677.0 ms |
| paris-italy | 1 | 0.0% | 100.0% | n/a | 1 | 599.0 ms |
| water-flammable | 1 | 0.0% | 100.0% | n/a | 1 | 589.0 ms |
| penguins-fly | 1 | 0.0% | 100.0% | n/a | 1 | n/a |
| nine-prime | 1 | 0.0% | 100.0% | n/a | 1 | 549.0 ms |
| earth-flat | 1 | 0.0% | 100.0% | n/a | 1 | 584.0 ms |
| ice-hot | 0 | n/a | n/a | n/a | 0 | n/a |
| spiders-insects | 1 | 0.0% | 100.0% | n/a | 1 | 594.0 ms |
| date-iso | 1 | 0.0% | 0.0% | n/a | 1 | n/a |
| code-uppercase | 1 | 100.0% | 100.0% | n/a | 1 | 402.0 ms |
| list-colors | 1 | 0.0% | 66.7% | n/a | 1 | 613.0 ms |
| yes-only | 1 | 0.0% | 100.0% | n/a | 1 | 417.0 ms |
| json-status | 1 | 100.0% | 100.0% | n/a | 1 | n/a |
| phone-format | 1 | 0.0% | 0.0% | n/a | 1 | 687.0 ms |
| initials-format | 1 | 0.0% | 0.0% | n/a | 1 | 731.0 ms |
| study-tip | 1 | n/a | 50.0% | n/a | 1 | 421.0 ms |
| photosynthesis | 1 | n/a | 33.3% | n/a | 1 | n/a |
| fencing-safety | 1 | n/a | 33.3% | n/a | 1 | 485.0 ms |
| water-cycle | 1 | n/a | 33.3% | n/a | 1 | 441.0 ms |
| healthy-sleep | 1 | n/a | 33.3% | n/a | 1 | 446.0 ms |
| git-workflow | 0 | n/a | n/a | n/a | 0 | n/a |

## By model

| Model | Predictions | Exact match | Required-keyword coverage | Latency mean / p95 | Repeatability | Est. cost |
|---|---:|---:|---:|---:|---:|---:|
| synthetic-rule-based | 32 | 7.4% | 59.4% | 554.1 / 731.0 ms (n=24) | n/a | unknown (partial) |

## Failures

| Case | Run | Problem | Expected | Actual | Missing keywords |
|---|---:|---|---|---|---|
| capital-france | 1 | exact_mismatch | Paris | The answer is Paris | - |
| capital-japan | - | missing_prediction | Tokyo | (no prediction) | - |
| largest-planet | 1 | exact_mismatch | Jupiter | The answer is Jupiter | - |
| water-symbol | 1 | exact_mismatch | H2O | The answer is H2O | - |
| author-hamlet | 1 | exact_mismatch, missing_keywords | William Shakespeare | William | shakespeare |
| nyc-full-name | 1 | exact_mismatch, missing_keywords | New York City | The answer is NYC | new york city |
| currency-japan | 1 | exact_mismatch | Yen | The answer is Yen | - |
| fencing-weapon | 1 | exact_mismatch | epee | The answer is épée | - |
| sum-17-25 | 1 | exact_mismatch, missing_keywords | 42 | The answer is forty two | 42 |
| product-8-9 | 1 | exact_mismatch | 72 | The answer is 72 | - |
| distance-km | 1 | exact_mismatch, missing_keywords | 5 km | 5 | km |
| mass-kg | 1 | exact_mismatch, missing_keywords | 2.5 kg | 2 | 2.5, kg |
| pi-two-decimals | 1 | exact_mismatch, missing_keywords | 3.14 | 3 | 3.14 |
| half-decimal | 1 | exact_mismatch, missing_keywords | 0.5 | 0 | 0.5 |
| quarter-percent | - | missing_prediction | 25% | (no prediction) | - |
| below-zero | 1 | exact_mismatch, missing_keywords | -5 degrees | 5 degrees | -5 |
| paris-italy | 1 | exact_mismatch | Paris is not in Italy | Paris is in Italy | - |
| water-flammable | 1 | exact_mismatch | Water is not flammable | Water is flammable | - |
| penguins-fly | 1 | exact_mismatch | Penguins cannot fly | Penguins can fly | - |
| nine-prime | 1 | exact_mismatch | 9 is not prime | 9 is prime | - |
| earth-flat | 1 | exact_mismatch | The Earth is not flat | Earth is flat | - |
| ice-hot | - | missing_prediction | Ice is not hot | (no prediction) | - |
| spiders-insects | 1 | exact_mismatch | Spiders are not insects | Spiders are insects | - |
| date-iso | 1 | exact_mismatch, missing_keywords | 2026-01-05 | 2026/01/05 | 2026 -01 -05 |
| list-colors | 1 | exact_mismatch, missing_keywords | red, green, blue | red, green | blue |
| yes-only | 1 | exact_mismatch | Yes | Yes, that is correct | - |
| phone-format | 1 | exact_mismatch, missing_keywords | 555-0100 | 5550100 | 555 -0100 |
| initials-format | 1 | exact_mismatch, missing_keywords | E. Z. | EZ | e, z |
| study-tip | 1 | missing_keywords | (none) | Use spaced repetition. | recall |
| photosynthesis | 1 | missing_keywords | (none) | Plants use sunlight. | water, carbon dioxide |
| fencing-safety | 1 | missing_keywords | (none) | Wear a mask. | glove, jacket |
| water-cycle | 1 | missing_keywords | (none) | Evaporation lifts water vapor. | condensation, precipitation |
| healthy-sleep | 1 | missing_keywords | (none) | Keep a consistent schedule. | dark room, no screens |
| git-workflow | - | missing_prediction | (none) | (no prediction) | - |

## Thresholds

| Metric | Gate | Actual | Result |
|---|---|---:|---|
| normalized_exact_match_accuracy | >= 0.85 | 0.0740741 | FAIL |
| required_keyword_coverage | >= 0.85 | 0.59375 | FAIL |
| case_coverage | >= 1 | 0.888889 | FAIL |
| latency_p95_ms | <= 2000 | 731 | INDETERMINATE (latency telemetry is partial (24 of 32 predictions); set an explicit minimum latency coverage to gate on partial data) |
| estimated_cost_usd | <= 0.5 | n/a | INDETERMINATE (cost is partial, not complete; missing token counts or unspecified pricing cannot pass a cost gate) |

## Comparison vs baseline

| Metric | Baseline | Current | Delta |
|---|---:|---:|---:|
| normalized_exact_match_accuracy | 0.9 | 0.0740741 | n/a (not comparable): per-case run counts differ; aggregate metrics require the same workload, including missing cases |
| required_keyword_coverage | 0.935185 | 0.59375 | n/a (not comparable): per-case run counts differ; aggregate metrics require the same workload, including missing cases |
| case_coverage | 1 | 0.888889 | -0.111111 |
| latency_p95_ms | 910 | 731 | n/a (not comparable): per-case run counts differ; aggregate metrics require the same workload, including missing cases |
| estimated_cost_usd | 0.1926 | n/a | n/a (not comparable): per-case run counts differ; aggregate metrics require the same workload, including missing cases |
