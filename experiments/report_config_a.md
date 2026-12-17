# Agent Evaluation Report

Offline deterministic scoring of recorded outputs. No model was called and no model judge was used.

Cases: 36 (36 with predictions, case coverage 100.0%)  
Predictions evaluated: 36  
Dataset fingerprint: `47232afe74cb9761...` (canonical by case id, over expected answers and keywords)

## Summary

| Metric | Value | Basis |
|---|---|---|
| Normalized exact match accuracy (micro, per scored run) | 90.0% | 27/30 scored runs |
| Normalized exact match accuracy (macro, per scored case) | 90.0% | 27/30 scored cases |
| Required-keyword coverage (micro, per scored run) | 93.5% | 33.667/36 scored runs |
| Required-keyword coverage (macro, per scored case) | 93.5% | 33.667/36 scored cases |
| Case coverage | 100.0% | 36/36 cases |
| Exact-match prediction coverage | 83.3% | 30/36 predictions |
| Required-keyword prediction coverage | 100.0% | 36/36 predictions |
| Latency mean / median / p95 / max | 667.0 / 658.0 / 910.0 / 970.0 ms (n=36 of 36, coverage 100.0%) | 36/36 predictions |
| Mean repeatability | n/a | 0 repeated group(s) by case, model, and config; 36 singleton group(s) excluded |
| Known tokens | 600 input, 171 output | input counts on 36/36 predictions, output counts on 36/36 |
| Estimated cost (complete) | $0.1926 | see cost state; unknown totals are never shown as zero |

Required-keyword coverage is recall of required keywords, not accuracy: extra wrong content does not lower it and negation is invisible to it ("not Paris" contains "paris"). Repeatability is output stability across repeated runs of the same case, model, and config, not correctness.

## Per case

| Case | Runs | Exact match | Required-keyword coverage | Repeatability | Distinct outputs | Mean latency |
|---|---:|---:|---:|---:|---:|---:|
| capital-france | 1 | 100.0% | 100.0% | n/a | 1 | 610.0 ms |
| capital-japan | 1 | 100.0% | 100.0% | n/a | 1 | 604.0 ms |
| largest-planet | 1 | 100.0% | 100.0% | n/a | 1 | 682.0 ms |
| water-symbol | 1 | 100.0% | 100.0% | n/a | 1 | 652.0 ms |
| author-hamlet | 1 | 100.0% | 100.0% | n/a | 1 | 550.0 ms |
| nyc-full-name | 1 | 0.0% | 0.0% | n/a | 1 | 634.0 ms |
| currency-japan | 1 | 100.0% | 100.0% | n/a | 1 | 634.0 ms |
| fencing-weapon | 1 | 100.0% | 100.0% | n/a | 1 | 970.0 ms |
| sum-17-25 | 1 | 0.0% | 0.0% | n/a | 1 | 526.0 ms |
| product-8-9 | 1 | 100.0% | 100.0% | n/a | 1 | 496.0 ms |
| distance-km | 1 | 100.0% | 100.0% | n/a | 1 | 658.0 ms |
| mass-kg | 1 | 100.0% | 100.0% | n/a | 1 | 646.0 ms |
| pi-two-decimals | 1 | 100.0% | 100.0% | n/a | 1 | 640.0 ms |
| half-decimal | 1 | 100.0% | 100.0% | n/a | 1 | 580.0 ms |
| quarter-percent | 1 | 100.0% | 100.0% | n/a | 1 | 688.0 ms |
| below-zero | 1 | 100.0% | 100.0% | n/a | 1 | 826.0 ms |
| paris-italy | 1 | 100.0% | 100.0% | n/a | 1 | 748.0 ms |
| water-flammable | 1 | 100.0% | 100.0% | n/a | 1 | 736.0 ms |
| penguins-fly | 1 | 100.0% | 100.0% | n/a | 1 | 682.0 ms |
| nine-prime | 1 | 100.0% | 100.0% | n/a | 1 | 688.0 ms |
| earth-flat | 1 | 0.0% | 100.0% | n/a | 1 | 730.0 ms |
| ice-hot | 1 | 100.0% | 100.0% | n/a | 1 | 688.0 ms |
| spiders-insects | 1 | 100.0% | 100.0% | n/a | 1 | 742.0 ms |
| date-iso | 1 | 100.0% | 100.0% | n/a | 1 | 520.0 ms |
| code-uppercase | 1 | 100.0% | 100.0% | n/a | 1 | 490.0 ms |
| list-colors | 1 | 100.0% | 100.0% | n/a | 1 | 766.0 ms |
| yes-only | 1 | 100.0% | 100.0% | n/a | 1 | 454.0 ms |
| json-status | 1 | 100.0% | 100.0% | n/a | 1 | 730.0 ms |
| phone-format | 1 | 100.0% | 100.0% | n/a | 1 | 838.0 ms |
| initials-format | 1 | 100.0% | 100.0% | n/a | 1 | 910.0 ms |
| study-tip | 1 | n/a | 100.0% | n/a | 1 | 586.0 ms |
| photosynthesis | 1 | n/a | 100.0% | n/a | 1 | 652.0 ms |
| fencing-safety | 1 | n/a | 100.0% | n/a | 1 | 700.0 ms |
| water-cycle | 1 | n/a | 100.0% | n/a | 1 | 664.0 ms |
| healthy-sleep | 1 | n/a | 66.7% | n/a | 1 | 634.0 ms |
| git-workflow | 1 | n/a | 100.0% | n/a | 1 | 658.0 ms |

## By model

| Model | Predictions | Exact match | Required-keyword coverage | Latency mean / p95 | Repeatability | Est. cost |
|---|---:|---:|---:|---:|---:|---:|
| synthetic-rule-based | 36 | 90.0% | 93.5% | 667.0 / 910.0 ms (n=36) | n/a | $0.1926 |

## Failures

| Case | Run | Problem | Expected | Actual | Missing keywords |
|---|---:|---|---|---|---|
| nyc-full-name | 1 | exact_mismatch, missing_keywords | New York City | NYC | new york city |
| sum-17-25 | 1 | exact_mismatch, missing_keywords | 42 | forty two | 42 |
| earth-flat | 1 | exact_mismatch | The Earth is not flat | Earth is not flat | - |
| healthy-sleep | 1 | missing_keywords | (none) | Keep a consistent schedule; sleep in a dark room. | no screens |

## Thresholds

| Metric | Gate | Actual | Result |
|---|---|---:|---|
| normalized_exact_match_accuracy | >= 0.85 | 0.9 | PASS |
| required_keyword_coverage | >= 0.85 | 0.935185 | PASS |
| case_coverage | >= 1 | 1 | PASS |
| latency_p95_ms | <= 2000 | 910 | PASS |
| estimated_cost_usd | <= 0.5 | 0.1926 | PASS |
