"""The committed synthetic experiment must stay reproducible.

These tests recompute headline metrics from the committed cases and
predictions and compare them with the committed reports, and check the
generator still produces the committed predictions. If the experiment
data or the scoring rules change, the reports and EXPERIMENT.md have to
be regenerated in the same change.
"""
import importlib.util
import json
import unittest
from collections import Counter
from pathlib import Path

from eval_toolkit import evaluate, load_records

ROOT = Path(__file__).resolve().parent.parent
EXPERIMENTS = ROOT / "experiments"
PRICES = {"input_price_per_1k": 0.15, "output_price_per_1k": 0.60}


def load_generator():
    spec = importlib.util.spec_from_file_location(
        "generate_predictions", EXPERIMENTS / "generate_predictions.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_records(EXPERIMENTS / "cases.jsonl")
        cls.predictions = {
            name: load_records(EXPERIMENTS / f"predictions_config_{name}.jsonl")
            for name in ("a", "b")
        }
        cls.reports = {
            name: json.loads(
                (EXPERIMENTS / f"report_config_{name}.json").read_text(
                    encoding="utf-8"))
            for name in ("a", "b")
        }

    def test_case_set_shape_and_categories(self):
        self.assertEqual(len(self.cases), 36)
        self.assertEqual(
            Counter(case["category"] for case in self.cases),
            {"factual": 8, "numeric": 8, "negation": 7,
             "format": 7, "keyword": 6})
        self.assertTrue(all(case.get("prompt") for case in self.cases))

    def test_generator_reproduces_committed_predictions(self):
        generator = load_generator()
        generated_a, generated_b = generator.build_predictions(self.cases)
        self.assertEqual(generated_a, self.predictions["a"])
        self.assertEqual(generated_b, self.predictions["b"])

    def test_headline_metrics_match_committed_reports(self):
        for name in ("a", "b"):
            with self.subTest(config=name):
                recomputed = evaluate(
                    self.cases, self.predictions[name], **PRICES)
                committed = self.reports[name]
                self.assertEqual(recomputed["cases"], committed["cases"])
                self.assertEqual(
                    recomputed["predictions"], committed["predictions"])
                for field in ("normalized_exact_match_accuracy",
                              "required_keyword_coverage"):
                    self.assertAlmostEqual(
                        recomputed[field], committed[field], places=9)
                self.assertAlmostEqual(
                    recomputed["coverage"]["case_coverage"],
                    committed["coverage"]["case_coverage"], places=9)
                self.assertAlmostEqual(
                    recomputed["latency"]["p95_ms"],
                    committed["latency"]["p95_ms"], places=9)
                self.assertEqual(
                    recomputed["cost"]["state"], committed["cost"]["state"])
                if committed["cost"]["estimated_total_usd"] is None:
                    self.assertIsNone(recomputed["cost"]["estimated_total_usd"])
                else:
                    self.assertAlmostEqual(
                        recomputed["cost"]["estimated_total_usd"],
                        committed["cost"]["estimated_total_usd"], places=9)

    def test_config_a_passes_gates_and_config_b_does_not(self):
        statuses = {
            name: {entry["metric"]: entry["status"]
                   for entry in self.reports[name]["thresholds"]}
            for name in ("a", "b")
        }
        self.assertEqual(set(statuses["a"].values()), {"pass"})
        self.assertEqual(statuses["b"]["normalized_exact_match_accuracy"],
                         "fail")
        self.assertEqual(statuses["b"]["required_keyword_coverage"], "fail")
        self.assertEqual(statuses["b"]["case_coverage"], "fail")
        # Partial telemetry must not certify latency or cost.
        self.assertEqual(statuses["b"]["latency_p95_ms"], "indeterminate")
        self.assertEqual(statuses["b"]["estimated_cost_usd"], "indeterminate")
        self.assertEqual(self.reports["b"]["cost"]["state"], "partial")
        self.assertIsNone(self.reports["b"]["cost"]["estimated_total_usd"])

    def test_comparison_refuses_deltas_for_dropped_cases(self):
        comparison = self.reports["b"]["comparison"]
        self.assertTrue(comparison["case_coverage"]["comparable"])
        self.assertAlmostEqual(
            comparison["case_coverage"]["delta"], -4 / 36, places=9)
        for metric in ("normalized_exact_match_accuracy",
                       "required_keyword_coverage",
                       "latency_p95_ms",
                       "estimated_cost_usd"):
            with self.subTest(metric=metric):
                self.assertFalse(comparison[metric]["comparable"])
                self.assertIsNone(comparison[metric]["delta"])

    def test_experiment_is_labeled_synthetic(self):
        text = (EXPERIMENTS / "EXPERIMENT.md").read_text(encoding="utf-8")
        self.assertIn("not a real LLM benchmark", text)
        for predictions in self.predictions.values():
            self.assertEqual(
                {record["model"] for record in predictions},
                {"synthetic-rule-based"})


if __name__ == "__main__":
    unittest.main()
