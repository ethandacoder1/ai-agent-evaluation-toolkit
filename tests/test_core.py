import copy
import unittest

from eval_toolkit.core import (
    EvaluationError, check_thresholds, compare_reports, dataset_fingerprint,
    estimate_cost, evaluate, latency_summary, load_records, normalize,
    normalized_exact_match, percentile, repeatability_score, report_to_csv,
    report_to_markdown, required_keyword_coverage, strict_exact_match,
    validate_report,
)

CASES = [
    {"id": "a", "expected": "Paris", "keywords": ["paris"]},
    {"id": "b", "keywords": ["spaced repetition", "recall"]},
]
PREDICTIONS = [
    {"id": "a", "output": "Paris", "latency_ms": 100, "input_tokens": 1000, "output_tokens": 500},
    {"id": "a", "output": "paris!", "latency_ms": 200, "input_tokens": 1000, "output_tokens": 500},
    {"id": "a", "output": "London", "latency_ms": 300, "input_tokens": 1000, "output_tokens": 500},
    {"id": "b", "output": "Spaced repetition plus recall", "latency_ms": 400,
     "input_tokens": 1000, "output_tokens": 500},
]
PRICED = {"input_price_per_1k": 0.15, "output_price_per_1k": 0.60}


def priced_report(predictions, cases=None):
    return evaluate(cases or [{"id": "a", "expected": "x"}], predictions, **PRICED)


class MetricTests(unittest.TestCase):
    def test_keyword_coverage_is_fraction_present(self):
        self.assertEqual(required_keyword_coverage(["paris", "france"],
                                                   "Paris is nice"), 0.5)
        self.assertEqual(required_keyword_coverage([], "anything"), 1.0)

    def test_percentile_nearest_rank(self):
        self.assertEqual(percentile(list(range(1, 101)), 95), 95)
        self.assertEqual(latency_summary([100, 200, 300])["median_ms"], 200)

    def test_repeatability_modal_share(self):
        self.assertAlmostEqual(
            repeatability_score(["Paris", "paris", "London"]), 2 / 3)

    def test_cost_estimation_raw(self):
        self.assertAlmostEqual(estimate_cost(2000, 1000, 0.15, 0.60), 0.9)
        with self.assertRaises(EvaluationError):
            estimate_cost(-1, 0, 0.1, 0.1)
        with self.assertRaises(EvaluationError):
            estimate_cost(0, 0, None, 0.1)


class EvaluateTests(unittest.TestCase):
    def test_full_report(self):
        report = evaluate(CASES, PREDICTIONS, **PRICED)
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["cases"], 2)
        self.assertAlmostEqual(report["normalized_exact_match_accuracy"], 2 / 3)
        self.assertEqual(report["repeatability"]["repeated_groups"], 1)
        self.assertEqual(report["tokens"]["known_input_tokens"], 4000)
        self.assertEqual(report["tokens"]["known_output_tokens"], 2000)
        self.assertEqual(report["cost"]["state"], "complete")
        self.assertGreater(report["estimated_cost_usd"], 0)
        validate_report(report)

    def test_unknown_prediction_id_rejected(self):
        with self.assertRaises(EvaluationError):
            evaluate(CASES, [{"id": "nope", "output": "x"}])

    def test_duplicate_case_id_rejected(self):
        with self.assertRaises(EvaluationError):
            evaluate([{"id": "a", "expected": "x"},
                      {"id": "a", "expected": "y"}], PREDICTIONS)

    def test_case_without_predictions_is_reported_not_fatal(self):
        report = evaluate(CASES + [{"id": "c", "expected": "x"}], PREDICTIONS)
        self.assertEqual(report["cases_with_predictions"], 2)
        self.assertAlmostEqual(report["coverage"]["case_coverage"], 2 / 3)


class ScoringEdgeCaseTests(unittest.TestCase):
    def test_keyword_must_be_whole_token_not_substring(self):
        self.assertEqual(required_keyword_coverage(["cat"],
                                                   "category theory"), 0.0)
        self.assertEqual(required_keyword_coverage(["42"], "420"), 0.0)
        self.assertEqual(required_keyword_coverage(["cat"], "the cat sat"), 1.0)

    def test_keyword_phrase_must_be_contiguous(self):
        self.assertEqual(required_keyword_coverage(
            ["spaced repetition"], "spaced out repetition"), 0.0)
        self.assertEqual(required_keyword_coverage(
            ["spaced repetition"], "Spaced-repetition works"), 1.0)

    def test_keyword_case_punctuation_and_accents(self):
        self.assertEqual(required_keyword_coverage(["EPEE"], "an épée!"), 1.0)
        self.assertEqual(required_keyword_coverage(["paris"], "PARIS."), 1.0)

    def test_empty_or_duplicate_keywords(self):
        with self.assertRaises(EvaluationError):
            required_keyword_coverage(["!!!"], "anything")
        with self.assertRaises(EvaluationError):
            required_keyword_coverage("paris", "paris")
        self.assertEqual(required_keyword_coverage(["paris", "Paris"],
                                                   "london"), 0.0)

    def test_numbers_keep_sign_and_decimal_point(self):
        self.assertFalse(normalized_exact_match("-5", "5"))
        self.assertTrue(normalized_exact_match("3.14", "3.14"))
        self.assertFalse(normalized_exact_match("3.14", "314"))
        self.assertTrue(normalized_exact_match("1,000", "1000"))
        self.assertTrue(normalized_exact_match("12,345,678", "12345678"))
        self.assertEqual(normalize("épée"), "epee")

    def test_non_string_text_rejected_not_stringified(self):
        with self.assertRaises(EvaluationError):
            required_keyword_coverage(["42"], 42)

    def test_a08_false_exact_matches_fixed(self):
        # Each pair normalized to the same tokens before the fix.
        self.assertFalse(normalized_exact_match("C++", "C"))
        self.assertFalse(normalized_exact_match("C#", "C"))
        self.assertTrue(normalized_exact_match("C++", "c++"))
        self.assertFalse(normalized_exact_match("1,2", "12"))
        self.assertFalse(normalized_exact_match("\u22125", "5"))
        self.assertTrue(normalized_exact_match("\u22125", "-5"))
        self.assertFalse(normalized_exact_match("1.2.3", "1.2 3"))
        self.assertFalse(normalized_exact_match("1.2.3", "12.3"))
        self.assertTrue(normalized_exact_match("1.2.3", "1.2.3"))
        self.assertFalse(normalized_exact_match("", "!!!"))
        self.assertFalse(normalized_exact_match("!!!", "???"))
        self.assertTrue(normalized_exact_match("", ""))
        self.assertTrue(normalized_exact_match("!!!", "!!!"))
        self.assertFalse(normalized_exact_match("foo_bar", "foo bar"))

    def test_a08_keyword_token_boundaries(self):
        self.assertEqual(required_keyword_coverage(["42"], "42nd place"), 0.0)
        self.assertEqual(required_keyword_coverage(["42nd"], "42nd place"), 1.0)
        self.assertEqual(required_keyword_coverage(["c++"], "written in C"), 0.0)
        self.assertEqual(required_keyword_coverage(["c++"], "written in C++"), 1.0)
        self.assertEqual(required_keyword_coverage(["42"], "answer: 42."), 1.0)

    def test_strict_exact_match_option(self):
        self.assertTrue(strict_exact_match("Paris", "Paris"))
        self.assertFalse(strict_exact_match("Paris", "paris"))
        self.assertFalse(strict_exact_match("Paris", " Paris"))
        report = evaluate([{"id": "a", "expected": "Paris"}],
                          [{"id": "a", "output": "paris"},
                           {"id": "a", "output": "Paris"}],
                          strict_exact_match=True)
        self.assertEqual(report["exact_match_mode"], "strict")
        self.assertEqual(report["normalized_exact_match_accuracy"], 0.5)


class PercentileTests(unittest.TestCase):
    def test_small_n_p95_is_max_below_20_only(self):
        self.assertEqual(percentile([10, 20, 30], 95), 30)
        self.assertEqual(percentile(list(range(1, 20)), 95), 19)  # n=19, max
        self.assertEqual(percentile(list(range(1, 21)), 95), 19)  # n=20, not max
        self.assertTrue(latency_summary(list(range(19)))["p95_is_maximum"])
        self.assertFalse(latency_summary(list(range(20)))["p95_is_maximum"])

    def test_even_count_median_averages_middle_two(self):
        self.assertEqual(latency_summary([100, 200])["median_ms"], 150)

    def test_out_of_range_percentile_rejected(self):
        for pct in (0, -5, 101):
            with self.assertRaises(EvaluationError):
                percentile([1, 2, 3], pct)

    def test_empty_latency_is_none_not_zero(self):
        summary = latency_summary([], total_predictions=3)
        self.assertEqual(summary["count"], 0)
        self.assertEqual(summary["missing"], 3)
        self.assertEqual(summary["coverage"], 0.0)
        self.assertFalse(summary["complete"])
        self.assertIsNone(summary["p95_ms"])


class ValidationTests(unittest.TestCase):
    def test_case_needs_something_to_score(self):
        with self.assertRaises(EvaluationError):
            evaluate([{"id": "a"}], [{"id": "a", "output": "x"}])

    def test_keywords_must_be_list_of_strings(self):
        with self.assertRaises(EvaluationError):
            evaluate([{"id": "a", "keywords": "paris"}],
                     [{"id": "a", "output": "paris"}])

    def test_bad_ids_and_outputs_named(self):
        for cases, predictions in (
            ([{"id": 7, "expected": "x"}], [{"id": "a", "output": "x"}]),
            ([{"id": "a", "expected": "x"}], [{"id": "a", "output": None}]),
            ([{"id": "a", "expected": 42}], [{"id": "a", "output": "42"}]),
        ):
            with self.assertRaises(EvaluationError):
                evaluate(cases, predictions)

    def test_negative_nan_and_bool_measurements_rejected(self):
        case = [{"id": "a", "expected": "x"}]
        for prediction in (
            {"id": "a", "output": "x", "latency_ms": -1},
            {"id": "a", "output": "x", "latency_ms": float("nan")},
            {"id": "a", "output": "x", "latency_ms": True},
            {"id": "a", "output": "x", "input_tokens": -5},
            {"id": "a", "output": "x", "input_tokens": 1.5},
            {"id": "a", "output": "x", "output_tokens": "10"},
            {"id": "a", "output": "x", "config": ""},
            {"id": "a", "output": "x", "config": {"temperature": float("inf")}},
        ):
            with self.assertRaises(EvaluationError, msg=str(prediction)):
                evaluate(case, [prediction])

    def test_empty_inputs_rejected(self):
        with self.assertRaises(EvaluationError):
            evaluate([], PREDICTIONS)
        with self.assertRaises(EvaluationError):
            evaluate(CASES, [])

    def test_all_unknown_ids_reported_at_once(self):
        with self.assertRaises(EvaluationError) as ctx:
            evaluate(CASES, [{"id": "x", "output": "1"},
                             {"id": "y", "output": "2"}])
        self.assertIn("x", str(ctx.exception))
        self.assertIn("y", str(ctx.exception))

    def test_bad_pricing_rejected(self):
        with self.assertRaises(EvaluationError):
            evaluate(CASES, PREDICTIONS, input_price_per_1k=float("inf"))
        with self.assertRaises(EvaluationError):
            evaluate(CASES, PREDICTIONS, output_price_per_1k=-1)


class ReportContentTests(unittest.TestCase):
    def test_keyword_free_case_does_not_inflate_coverage(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "wrong"}])
        self.assertIsNone(report["required_keyword_coverage"])
        self.assertIsNone(report["per_case"][0]["required_keyword_coverage"])

    def test_empty_expected_is_a_real_expectation(self):
        report = evaluate([{"id": "a", "expected": ""}],
                          [{"id": "a", "output": ""},
                           {"id": "a", "output": "words"},
                           {"id": "a", "output": "!!!"}])
        self.assertAlmostEqual(report["normalized_exact_match_accuracy"], 1 / 3)

    def test_coverage_split_and_macro_accuracy(self):
        cases = [{"id": "a", "expected": "x", "keywords": ["x"]},
                 {"id": "b", "expected": "y"}]
        predictions = [{"id": "a", "output": "x"}] * 3 + \
                      [{"id": "b", "output": "wrong"}]
        report = evaluate(cases, predictions)
        self.assertEqual(report["normalized_exact_match_accuracy"], 0.75)
        self.assertEqual(report["normalized_exact_match_accuracy_macro"], 0.5)
        coverage = report["coverage"]
        self.assertEqual(coverage["case_coverage"], 1.0)
        self.assertEqual(
            coverage["normalized_exact_match_prediction_coverage"], 1.0)
        self.assertEqual(coverage["required_keyword_prediction_coverage"], 0.75)
        self.assertEqual(
            coverage["required_keyword_prediction_coverage_numerator"], 3)
        partial = evaluate(cases, [{"id": "a", "output": "x"}])
        self.assertEqual(partial["coverage"]["case_coverage"], 0.5)
        self.assertEqual(partial["failures"][0]["reasons"],
                         ["missing_prediction"])

    def test_micro_macro_basis_numerators_and_denominators(self):
        report = evaluate(CASES, PREDICTIONS, **PRICED)
        exact = report["metric_basis"]["normalized_exact_match"]
        self.assertEqual(exact["micro"]["denominator"], 3)
        self.assertEqual(exact["micro"]["numerator"], 2.0)
        self.assertEqual(exact["macro"]["denominator"], 1)
        keyword = report["metric_basis"]["required_keyword_coverage"]
        self.assertEqual(keyword["micro"]["denominator"], 4)
        self.assertEqual(keyword["macro"]["denominator"], 2)
        self.assertAlmostEqual(
            keyword["micro"]["numerator"] / keyword["micro"]["denominator"],
            report["required_keyword_coverage"])

    def test_failures_show_expected_vs_actual(self):
        report = evaluate(CASES, PREDICTIONS)
        failure = [f for f in report["failures"] if f["id"] == "a"][0]
        self.assertEqual(failure["expected"], "Paris")
        self.assertEqual(failure["output"], "London")
        self.assertEqual(failure["missing_keywords"], ["paris"])

    def test_missing_tokens_and_latency_counted(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "x"},
                           {"id": "a", "output": "x", "latency_ms": 10,
                            "input_tokens": 5, "output_tokens": 5}])
        self.assertEqual(
            report["tokens"]["predictions_missing_either_token_count"], 1)
        self.assertEqual(report["latency"]["missing"], 1)
        self.assertFalse(report["pricing"]["specified"])

    def test_repeatability_detail_and_singleton_exclusion(self):
        report = evaluate(CASES, PREDICTIONS)
        case_a, case_b = report["per_case"]
        self.assertEqual(case_a["distinct_outputs"], 2)
        self.assertEqual(case_a["most_common_output"], "paris")
        self.assertAlmostEqual(case_a["repeatability"], 2 / 3)
        self.assertIsNone(case_b["repeatability"])  # singleton, excluded
        self.assertEqual(report["repeatability"]["singleton_groups"], 1)

    def test_by_model_breakdown(self):
        cases = [{"id": "a", "expected": "x", "keywords": ["x"]}]
        predictions = [
            {"id": "a", "output": "x", "model": "v1", "latency_ms": 100},
            {"id": "a", "output": "y", "model": "v2", "latency_ms": 300},
            {"id": "a", "output": "x", "latency_ms": 200},
        ]
        report = evaluate(cases, predictions)
        self.assertEqual(
            report["by_model"]["v1"]["normalized_exact_match_accuracy"], 1.0)
        self.assertEqual(
            report["by_model"]["v2"]["normalized_exact_match_accuracy"], 0.0)
        self.assertIn("(unspecified)", report["by_model"])


class CostCompletenessTests(unittest.TestCase):
    """A01, A04, A11: missing token counts cannot pass as free."""

    def _gate(self, report, limit=100.0):
        return check_thresholds(report, {"estimated_cost_usd": limit})[0]

    def test_input_only_counts_are_partial(self):
        report = priced_report([{"id": "a", "output": "x",
                                 "input_tokens": 1000}])
        self.assertEqual(report["cost"]["state"], "partial")
        self.assertIsNone(report["estimated_cost_usd"])
        self.assertAlmostEqual(report["cost"]["known_subtotal_usd"], 0.15)
        self.assertEqual(report["tokens"]["predictions_missing_output_tokens"], 1)
        self.assertEqual(report["tokens"]["predictions_missing_input_tokens"], 0)
        gate = self._gate(report)
        self.assertEqual(gate["status"], "indeterminate")
        self.assertFalse(gate["passed"])
        self.assertIsNone(gate["actual"])

    def test_output_only_counts_are_partial(self):
        report = priced_report([{"id": "a", "output": "x",
                                 "output_tokens": 1000}])
        self.assertEqual(report["cost"]["state"], "partial")
        self.assertIsNone(report["estimated_cost_usd"])
        self.assertAlmostEqual(report["cost"]["known_subtotal_usd"], 0.60)
        self.assertEqual(report["tokens"]["predictions_missing_input_tokens"], 1)
        self.assertEqual(self._gate(report)["status"], "indeterminate")

    def test_no_counts_is_unavailable(self):
        report = priced_report([{"id": "a", "output": "x"}])
        self.assertEqual(report["cost"]["state"], "unavailable")
        self.assertIsNone(report["estimated_cost_usd"])
        self.assertEqual(report["tokens"]["predictions_missing_both_token_counts"], 1)
        self.assertEqual(self._gate(report)["status"], "indeterminate")

    def test_mixed_complete_and_missing_is_partial(self):
        report = priced_report([
            {"id": "a", "output": "x", "input_tokens": 10, "output_tokens": 10},
            {"id": "a", "output": "x", "input_tokens": 10},
        ])
        self.assertEqual(report["cost"]["state"], "partial")
        self.assertIsNone(report["estimated_cost_usd"])

    def test_explicit_zero_counts_are_complete(self):
        report = priced_report([{"id": "a", "output": "x",
                                 "input_tokens": 0, "output_tokens": 0}])
        self.assertEqual(report["cost"]["state"], "complete")
        self.assertEqual(report["estimated_cost_usd"], 0.0)
        self.assertEqual(self._gate(report, limit=0.0)["status"], "pass")

    def test_complete_counts_pass_and_fail_on_raw_total(self):
        report = priced_report([{"id": "a", "output": "x",
                                 "input_tokens": 1000, "output_tokens": 1000}])
        self.assertEqual(report["cost"]["state"], "complete")
        self.assertAlmostEqual(report["estimated_cost_usd"], 0.75)
        self.assertEqual(self._gate(report, limit=0.75)["status"], "pass")
        self.assertEqual(self._gate(report, limit=0.74)["status"], "fail")

    def test_explicit_free_pricing_differs_from_unspecified(self):
        predictions = [{"id": "a", "output": "x",
                        "input_tokens": 5000, "output_tokens": 5000}]
        free = evaluate([{"id": "a", "expected": "x"}], predictions,
                        input_price_per_1k=0.0, output_price_per_1k=0.0)
        self.assertTrue(free["pricing"]["specified"])
        self.assertEqual(free["cost"]["state"], "complete")
        self.assertEqual(free["estimated_cost_usd"], 0.0)
        unspecified = evaluate([{"id": "a", "expected": "x"}], predictions)
        self.assertFalse(unspecified["pricing"]["specified"])
        self.assertEqual(unspecified["cost"]["state"], "unavailable")
        self.assertIsNone(unspecified["estimated_cost_usd"])
        self.assertIsNone(unspecified["cost"]["known_subtotal_usd"])
        one_side = evaluate([{"id": "a", "expected": "x"}], predictions,
                            input_price_per_1k=0.0)
        self.assertEqual(one_side["cost"]["state"], "unavailable")
        self.assertIsNone(one_side["estimated_cost_usd"])

    def test_unknown_cost_rendering_json_markdown_csv(self):
        report = priced_report([{"id": "a", "output": "x",
                                 "input_tokens": 1000}])
        markdown = report_to_markdown(report)
        self.assertIn("unknown (partial token counts", markdown)
        self.assertIn("known subtotal $0.1500 is not the total", markdown)
        rows = report_to_csv(report).strip().splitlines()
        header = rows[0].split(",")
        values = rows[1].split(",")
        self.assertEqual(values[header.index("cost_state")], "partial")
        self.assertEqual(values[header.index("estimated_cost_usd")], "")
        self.assertEqual(values[header.index("known_cost_subtotal_usd")],
                         "0.15")
        unpriced = evaluate([{"id": "a", "expected": "x"}],
                            [{"id": "a", "output": "x",
                              "input_tokens": 1, "output_tokens": 1}])
        self.assertIn("n/a (pricing not fully specified",
                      report_to_markdown(unpriced))
        unpriced_rows = report_to_csv(unpriced).strip().splitlines()
        unpriced_values = unpriced_rows[1].split(",")
        self.assertEqual(
            unpriced_values[header.index("estimated_cost_usd")], "")
        self.assertEqual(
            unpriced_values[header.index("known_cost_subtotal_usd")], "")


class RepeatabilityGroupingTests(unittest.TestCase):
    """A05: repeats group by case, model, and config; singletons excluded."""

    def test_mixed_models_are_not_repeats_of_each_other(self):
        cases = [{"id": "a", "expected": "x"}]
        predictions = [
            {"id": "a", "output": "x", "model": "v1"},
            {"id": "a", "output": "y", "model": "v2"},
        ]
        report = evaluate(cases, predictions)
        self.assertIsNone(report["repeatability"]["mean_repeatability"])
        self.assertEqual(report["repeatability"]["repeated_groups"], 0)
        self.assertEqual(report["repeatability"]["singleton_groups"], 2)
        self.assertIsNone(report["per_case"][0]["repeatability"])
        self.assertEqual(len(report["per_case"][0]["repeatability_groups"]), 2)

    def test_same_model_repeats_and_config_split(self):
        cases = [{"id": "a", "expected": "x"}]
        predictions = [
            {"id": "a", "output": "x", "model": "v1", "config": "temp-0"},
            {"id": "a", "output": "x", "model": "v1", "config": "temp-0"},
            {"id": "a", "output": "y", "model": "v1", "config": "temp-1"},
            {"id": "a", "output": "y", "model": "v1",
             "config": {"temperature": 1}},
            {"id": "a", "output": "y", "model": "v1",
             "config": {"temperature": 1.0}},
        ]
        report = evaluate(cases, predictions)
        # temp-0 group repeats and agrees; dict config group repeats and
        # agrees; temp-1 is a singleton. Mean over the two repeated groups.
        self.assertEqual(report["repeatability"]["repeated_groups"], 2)
        self.assertEqual(report["repeatability"]["singleton_groups"], 1)
        self.assertEqual(report["repeatability"]["mean_repeatability"], 1.0)
        self.assertEqual(
            report["by_model"]["v1"]["repeatability"]["repeated_groups"], 2)

    def test_disagreement_within_group_lowers_repeatability(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "x", "model": "v1"},
                           {"id": "a", "output": "y", "model": "v1"}])
        self.assertEqual(report["repeatability"]["mean_repeatability"], 0.5)


class LatencyGateTests(unittest.TestCase):
    """A06: partial latency cannot pass by default."""

    def _report(self):
        return evaluate([{"id": "a", "expected": "x"}],
                        [{"id": "a", "output": "x", "latency_ms": 50},
                         {"id": "a", "output": "x"}])

    def test_partial_latency_gate_indeterminate_by_default(self):
        gate = check_thresholds(self._report(),
                                {"latency_p95_ms": 100})[0]
        self.assertEqual(gate["status"], "indeterminate")
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["actual"], 50)  # observed, but not a pass

    def test_explicit_coverage_allows_partial_latency_gate(self):
        gate = check_thresholds(self._report(), {"latency_p95_ms": 100},
                                min_latency_coverage=0.5)[0]
        self.assertEqual(gate["status"], "pass")
        gate = check_thresholds(self._report(), {"latency_p95_ms": 100},
                                min_latency_coverage=0.75)[0]
        self.assertEqual(gate["status"], "indeterminate")

    def test_complete_latency_gate_passes_and_fails(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "x", "latency_ms": 50}])
        self.assertEqual(check_thresholds(
            report, {"latency_p95_ms": 100})[0]["status"], "pass")
        self.assertEqual(check_thresholds(
            report, {"latency_p95_ms": 40})[0]["status"], "fail")

    def test_no_latency_gate_indeterminate(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "x"}])
        gate = check_thresholds(report, {"latency_p95_ms": 100},
                                min_latency_coverage=0.5)[0]
        self.assertEqual(gate["status"], "indeterminate")
        self.assertIsNone(gate["actual"])


class NoRoundingBeforeGatesTests(unittest.TestCase):
    """A07: raw values decide gates; rendering rounds only."""

    def test_p95_100_04_fails_gate_at_100(self):
        report = evaluate([{"id": "a", "expected": "x"}],
                          [{"id": "a", "output": "x",
                            "latency_ms": 100.04}])
        self.assertEqual(report["latency"]["p95_ms"], 100.04)
        gate = check_thresholds(report, {"latency_p95_ms": 100})[0]
        self.assertEqual(gate["status"], "fail")
        self.assertEqual(gate["actual"], 100.04)

    def test_accuracy_gate_uses_raw_fraction(self):
        report = evaluate(CASES, PREDICTIONS)  # exact match 2/3
        self.assertEqual(check_thresholds(
            report, {"normalized_exact_match_accuracy": 0.6667})[0]["status"],
            "fail")
        self.assertEqual(check_thresholds(
            report, {"normalized_exact_match_accuracy": 2 / 3})[0]["status"],
            "pass")

    def test_report_values_are_unrounded(self):
        report = evaluate(CASES, PREDICTIONS, **PRICED)
        self.assertEqual(report["normalized_exact_match_accuracy"], 2 / 3)
        self.assertEqual(report["latency"]["mean_ms"], 250.0)
        self.assertIn("66.7%", report_to_markdown(report))


class ThresholdTests(unittest.TestCase):
    def test_thresholds_pass_fail_and_unmeasured(self):
        report = evaluate(CASES, PREDICTIONS)
        results = check_thresholds(report, {
            "normalized_exact_match_accuracy": 0.5,
            "latency_p95_ms": 100,
            "mean_repeatability": 0.9,
        })
        by_metric = {r["metric"]: r["status"] for r in results}
        self.assertEqual(by_metric, {
            "normalized_exact_match_accuracy": "pass",
            "latency_p95_ms": "fail",
            "mean_repeatability": "fail"})
        no_repeats = evaluate([{"id": "a", "expected": "x"}],
                              [{"id": "a", "output": "x"}])
        unmeasured = check_thresholds(no_repeats, {"mean_repeatability": 0.5})
        self.assertEqual(unmeasured[0]["status"], "indeterminate")
        self.assertFalse(unmeasured[0]["passed"])
        self.assertIsNone(unmeasured[0]["actual"])

    def test_unknown_threshold_metric_rejected(self):
        with self.assertRaises(EvaluationError):
            check_thresholds({}, {"accuracy": 0.9})


class BaselineValidationTests(unittest.TestCase):
    """A03: fabricated or malformed baselines are rejected, not diffed."""

    def _baseline(self):
        return evaluate(CASES, PREDICTIONS, **PRICED)

    def test_fabricated_baseline_rejected(self):
        current = self._baseline()
        for fabricated in (
                {"normalized_exact_match_accuracy": 0.9,
                 "required_keyword_coverage": 0.9},
                {"schema_version": 2,
                 "normalized_exact_match_accuracy": 0.9},
                {"unrelated": 1},
                [1, 2],
                "report"):
            with self.assertRaises(EvaluationError, msg=repr(fabricated)):
                compare_reports(fabricated, current)

    def test_wrong_schema_version_rejected(self):
        baseline = self._baseline()
        baseline["schema_version"] = 1
        with self.assertRaises(EvaluationError) as ctx:
            compare_reports(baseline, self._baseline())
        self.assertIn("schema_version", str(ctx.exception))

    def test_malformed_metric_types_and_bounds_rejected(self):
        mutations = [
            ("normalized_exact_match_accuracy", "0.9"),
            ("normalized_exact_match_accuracy", 1.5),
            ("normalized_exact_match_accuracy", -0.1),
            ("required_keyword_coverage", True),
            ("cases", "2"),
            ("cases", 0),
            ("predictions", -1),
            ("estimated_cost_usd", "free"),
        ]
        for field, value in mutations:
            baseline = self._baseline()
            baseline[field] = value
            with self.assertRaises(EvaluationError, msg=f"{field}={value!r}"):
                validate_report(baseline)

    def test_malformed_nested_blocks_rejected(self):
        def break_latency(report):
            report["latency"]["p95_ms"] = "fast"

        def break_latency_count(report):
            report["latency"]["count"] = 99

        def break_cost_state(report):
            report["cost"]["state"] = "complete"
            report["tokens"]["predictions_missing_input_tokens"] = 1

        def drop_coverage_field(report):
            del report["coverage"]["case_coverage"]

        def break_fingerprint(report):
            report["dataset"]["fingerprint"] = "0" * 64

        def break_repeatability(report):
            report["repeatability"]["mean_repeatability"] = 2.0

        for mutate in (break_latency, break_latency_count, break_cost_state,
                       drop_coverage_field, break_fingerprint,
                       break_repeatability):
            baseline = self._baseline()
            mutate(baseline)
            with self.assertRaises(EvaluationError, msg=mutate.__name__):
                validate_report(baseline)

    def test_changed_expected_answer_rejected_as_unmatched_dataset(self):
        baseline = evaluate(CASES, PREDICTIONS, **PRICED)
        changed_cases = [{"id": "a", "expected": "Lyon",
                          "keywords": ["paris"]}, CASES[1]]
        current = evaluate(changed_cases, PREDICTIONS, **PRICED)
        self.assertNotEqual(baseline["dataset"]["fingerprint"],
                            current["dataset"]["fingerprint"])
        with self.assertRaises(EvaluationError) as ctx:
            compare_reports(baseline, current)
        self.assertIn("different datasets", str(ctx.exception))
        self.assertIn("a", str(ctx.exception))

    def test_added_or_removed_cases_rejected(self):
        baseline = evaluate(CASES, PREDICTIONS, **PRICED)
        bigger = evaluate(CASES + [{"id": "c", "expected": "z"}],
                          PREDICTIONS, **PRICED)
        with self.assertRaises(EvaluationError) as ctx:
            compare_reports(baseline, bigger)
        self.assertIn("added cases: c", str(ctx.exception))

    def test_fingerprint_canonical_by_case_id(self):
        shuffled = list(reversed(CASES))
        self.assertEqual(dataset_fingerprint(CASES),
                         dataset_fingerprint(shuffled))
        keyword_order = [{"id": "b", "keywords": ["recall",
                                                  "spaced repetition"]},
                         CASES[0]]
        self.assertEqual(dataset_fingerprint(CASES)["fingerprint"],
                         dataset_fingerprint(keyword_order)["fingerprint"])

    def test_exact_match_mode_mismatch_rejected(self):
        baseline = evaluate(CASES, PREDICTIONS)
        current = evaluate(CASES, PREDICTIONS, strict_exact_match=True)
        with self.assertRaises(EvaluationError):
            compare_reports(baseline, current)


class CompareTests(unittest.TestCase):
    def test_compare_reports_deltas_raw(self):
        baseline = evaluate(CASES, [{"id": "a", "output": "London"},
                                    {"id": "a", "output": "London"},
                                    {"id": "a", "output": "London"},
                                    {"id": "b", "output": "nothing"}])
        current = evaluate(CASES, PREDICTIONS)
        comparison = compare_reports(baseline, current)
        self.assertGreater(
            comparison["normalized_exact_match_accuracy"]["delta"], 0)
        self.assertEqual(comparison["case_coverage"]["delta"], 0.0)

    def test_a04_unknown_cost_not_diffed_as_zero(self):
        complete = priced_report([{"id": "a", "output": "x",
                                   "input_tokens": 1000,
                                   "output_tokens": 1000}])
        partial = priced_report([{"id": "a", "output": "x",
                                  "input_tokens": 1000}])
        unpriced = evaluate([{"id": "a", "expected": "x"}],
                            [{"id": "a", "output": "x",
                              "input_tokens": 1000, "output_tokens": 1000}])
        for baseline, current in ((complete, partial), (partial, complete),
                                  (complete, unpriced), (partial, partial)):
            entry = compare_reports(baseline, current)["estimated_cost_usd"]
            self.assertIsNone(entry["delta"])
            self.assertFalse(entry["comparable"])
        both_complete = compare_reports(complete, complete)
        self.assertEqual(
            both_complete["estimated_cost_usd"]["delta"], 0.0)
        self.assertTrue(both_complete["estimated_cost_usd"]["comparable"])


class LoadRecordsTests(unittest.TestCase):
    def _write(self, text, suffix=".jsonl"):
        import tempfile
        from pathlib import Path
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=suffix, delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        self.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
        return handle.name

    def test_jsonl_malformed_line_names_line_number(self):
        path = self._write('{"id": "a"}\n\n{"id": broken}\n')
        with self.assertRaises(EvaluationError) as ctx:
            load_records(path)
        self.assertIn("line 3", str(ctx.exception))

    def test_a10_leading_blank_lines_count_toward_line_numbers(self):
        path = self._write('\n\n\n{"id": "a"}\nnot json\n')
        with self.assertRaises(EvaluationError) as ctx:
            load_records(path)
        self.assertIn("line 5", str(ctx.exception))

    def test_a10_leading_blank_lines_before_valid_jsonl(self):
        path = self._write('\n\n{"id": "a"}\n{"id": "b"}\n')
        self.assertEqual(load_records(path), [{"id": "a"}, {"id": "b"}])

    def test_a10_leading_blank_lines_before_json_array_and_object(self):
        self.assertEqual(len(load_records(self._write(
            '\n\n[{"id": "a"}, {"id": "b"}]', ".json"))), 2)
        self.assertEqual(load_records(self._write(
            '\n{\n  "id": "a",\n  "expected": "x"\n}', ".json")),
            [{"id": "a", "expected": "x"}])

    def test_json_array_and_single_object(self):
        self.assertEqual(len(load_records(self._write(
            '[{"id": "a"}, {"id": "b"}]', ".json"))), 2)
        self.assertEqual(load_records(self._write(
            '{\n  "id": "a",\n  "expected": "x"\n}', ".json")),
            [{"id": "a", "expected": "x"}])

    def test_empty_duplicate_key_nan_and_non_object_rejected(self):
        for text in ("", "  \n", '{"id": "a", "id": "b"}',
                     '{"id": "a", "latency_ms": NaN}', '[1, 2]', '"hello"'):
            with self.assertRaises(EvaluationError, msg=repr(text)):
                load_records(self._write(text))

    def test_bom_tolerated(self):
        self.assertEqual(load_records(self._write('\ufeff{"id": "a"}')),
                         [{"id": "a"}])


if __name__ == "__main__":
    unittest.main()
