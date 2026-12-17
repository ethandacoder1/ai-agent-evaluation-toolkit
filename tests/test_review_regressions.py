"""Regression tests for the final portfolio review (A-R1 through A-R5)."""
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eval_toolkit import (EvaluationError, compare_reports, estimate_cost,
                          evaluate, latency_summary, load_records,
                          report_to_markdown, validate_report)
from eval_toolkit.cli import main

CASES = [{"id": "a", "expected": "x", "keywords": ["x"]},
         {"id": "b", "expected": "x", "keywords": ["x"]}]
ONE_CASE = CASES[:1]
PRICES = {"input_price_per_1k": 1, "output_price_per_1k": 2}


def run(case_id, output="x", **fields):
    return {"id": case_id, "output": output, **fields}


class WorkloadTests(unittest.TestCase):
    def test_dropped_difficult_case_is_not_an_improvement(self):
        baseline = evaluate(CASES, [run("a"), run("b", "wrong")])
        current = evaluate(CASES, [run("a")])
        comparison = compare_reports(baseline, current)
        for metric in ("normalized_exact_match_accuracy", "required_keyword_coverage"):
            with self.subTest(metric=metric):
                entry = comparison[metric]
                self.assertEqual((entry["baseline"], entry["current"]), (.5, 1))
                self.assertFalse(entry["comparable"])
                self.assertIsNone(entry["delta"])
                self.assertIn("per-case run counts", entry["reason"])
        self.assertEqual(comparison["case_coverage"]["delta"], -.5)
        current["comparison"] = comparison
        self.assertIn("n/a (not comparable): per-case run counts", report_to_markdown(current))

    def test_same_total_but_redistributed_runs_are_not_comparable(self):
        baseline = evaluate(CASES, [run("a"), run("b"), run("b", "wrong")])
        current = evaluate(CASES, [run("a"), run("a"), run("b", "wrong")])
        comparison = compare_reports(baseline, current)
        self.assertFalse(comparison["normalized_exact_match_accuracy"]["comparable"])
        self.assertFalse(comparison["required_keyword_coverage"]["comparable"])
        self.assertEqual(comparison["case_coverage"]["delta"], 0)

    def test_matched_workload_still_reports_real_improvement(self):
        baseline = evaluate(CASES, [run("a"), run("b", "wrong")])
        current = evaluate(list(reversed(CASES)), [run("b"), run("a")])
        self.assertEqual(compare_reports(baseline, current)["normalized_exact_match_accuracy"]["delta"], .5)

    def test_cost_and_latency_not_compared_when_workload_changes(self):
        fields = {"input_tokens": 100, "output_tokens": 10, "latency_ms": 5}
        baseline = evaluate(CASES, [run("a", **fields), run("b", **fields)], **PRICES)
        current = evaluate(CASES, [run("a", **fields)], **PRICES)
        comparison = compare_reports(baseline, current)
        for metric in ("estimated_cost_usd", "latency_p95_ms"):
            self.assertFalse(comparison[metric]["comparable"])
            self.assertIsNone(comparison[metric]["delta"])

    def test_partial_latency_not_comparable_even_with_matched_workload(self):
        baseline = evaluate(CASES, [run("a", latency_ms=5), run("b", latency_ms=10)])
        current = evaluate(CASES, [run("a", latency_ms=1), run("b")])
        self.assertFalse(compare_reports(baseline, current)["latency_p95_ms"]["comparable"])


class IdentityTests(unittest.TestCase):
    def test_object_and_string_config_do_not_merge_global_or_model_groups(self):
        report = evaluate(ONE_CASE, [
            run("a", model="model", config={"temperature": 0}),
            run("a", "wrong", model="model", config='{"temperature":0}'),
        ])
        self.assertIsNone(report["repeatability"]["mean_repeatability"])
        self.assertEqual(report["repeatability"]["singleton_groups"], 2)
        self.assertIsNone(report["by_model"]["model"]["repeatability"]["mean_repeatability"])
        self.assertEqual({g["config_kind"] for g in report["per_case"][0]["repeatability_groups"]},
                         {"object", "label"})

    def test_missing_and_literal_model_labels_are_distinct_and_escape_is_injective(self):
        report = evaluate(ONE_CASE, [run("a"), run("a", "wrong", model="(unspecified)"),
                                     run("a", model="\\(unspecified)")])
        self.assertEqual(report["repeatability"]["singleton_groups"], 3)
        self.assertEqual(set(report["by_model"]), {"(unspecified)", "\\(unspecified)", "\\\\(unspecified)"})
        self.assertEqual(report["by_model"]["(unspecified)"]["normalized_exact_match_accuracy"], 1)
        self.assertEqual(report["by_model"]["\\(unspecified)"]["normalized_exact_match_accuracy"], 0)

    def test_missing_and_literal_config_are_distinct(self):
        report = evaluate(ONE_CASE, [run("a"), run("a", config="(unspecified)")])
        self.assertEqual(report["repeatability"]["singleton_groups"], 2)

    def test_equivalent_structured_configs_still_group(self):
        report = evaluate(ONE_CASE, [run("a", config={"b": [1.0, True], "a": 0}),
                                     run("a", config={"a": 0.0, "b": [1, True]})])
        self.assertEqual(report["repeatability"]["mean_repeatability"], 1)

    def test_invalid_top_level_config_types_rejected(self):
        for value in (True, 42, 1.2, [], ["a"]):
            with self.subTest(value=value), self.assertRaisesRegex(EvaluationError, "string label or a JSON object"):
                evaluate(ONE_CASE, [run("a", config=value)])


class NumericTests(unittest.TestCase):
    def test_cost_overflow_rejected(self):
        with self.assertRaisesRegex(EvaluationError, "not finite|overflow"):
            estimate_cost(10**300, 0, 1e300, 0)
        with self.assertRaises(EvaluationError):
            evaluate(ONE_CASE, [run("a", input_tokens=10**400, output_tokens=0)], **PRICES)

    def test_latency_overflow_rejected(self):
        with self.assertRaisesRegex(EvaluationError, "latency_ms"):
            evaluate(ONE_CASE, [run("a", latency_ms=10**400)])
        with self.assertRaises(EvaluationError):
            latency_summary([10**400])

    def test_large_finite_median_does_not_overflow(self):
        report = evaluate(ONE_CASE, [run("a", latency_ms=1.7e308), run("a", latency_ms=1.7e308)])
        self.assertEqual(report["latency"]["median_ms"], 1.7e308)
        validate_report(report)
        json.dumps(report, allow_nan=False)

    def test_cli_overflow_errors_and_json_serialization_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp) / "cases.json"
            preds = Path(tmp) / "preds.json"
            output = Path(tmp) / "report.json"
            cases.write_text(json.dumps(ONE_CASE), encoding="utf-8")
            output.write_text("keep me", encoding="utf-8")
            for prediction in (run("a", input_tokens=10**300, output_tokens=0), run("a", latency_ms=10**400)):
                preds.write_text(json.dumps([prediction]), encoding="utf-8")
                err, out = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                    code = main([str(cases), str(preds), "--format", "json", "--output", str(output),
                                 "--input-price-per-1k", "1e300", "--output-price-per-1k", "0"])
                self.assertEqual(code, 2)
                self.assertIn("error:", err.getvalue())
                self.assertEqual(output.read_text(), "keep me")
                self.assertEqual(out.getvalue(), "")
            # Fault injection checks the CLI guard even if a future calculation
            # introduces a non-finite value that evades earlier validation.
            with patch("eval_toolkit.cli.evaluate", return_value={"bad": float("inf")}):
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main([str(cases), str(preds), "--format", "json", "--output", str(output)]), 2)
            self.assertEqual(output.read_text(), "keep me")


class BaselineIntegrityTests(unittest.TestCase):
    def test_changed_expected_or_keywords_with_original_hash_is_rejected(self):
        original = evaluate(CASES, [run("a"), run("b")])
        for field, value in (("expected", "different"), ("keywords", ["changed"])):
            baseline = copy.deepcopy(original)
            baseline["per_case"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(EvaluationError, "content hash"):
                compare_reports(baseline, original)

    def test_invalid_per_case_status_or_run_count_is_rejected(self):
        original = evaluate(CASES, [run("a")])
        for index, changes in ((0, {"runs": 2}), (0, {"runs": 0}),
                               (1, {"runs": 1}), (1, {"status": "scored"}),
                               (0, {"status": "missing_predictions"})):
            report = copy.deepcopy(original)
            report["per_case"][index].update(changes)
            with self.subTest(changes=changes), self.assertRaises(EvaluationError):
                validate_report(report)
        validate_report(original)

    def test_keyword_only_case_round_trip(self):
        report = evaluate([{"id": "a", "keywords": ["x"]}], [run("a")])
        validate_report(json.loads(json.dumps(report, allow_nan=False)))


class ParsingTests(unittest.TestCase):
    def test_unicode_line_separators_are_preserved_in_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.jsonl"
            records = [run("a", "a\u0085b\u2028c\u2029d"), run("b")]
            path.write_text("\n\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
            self.assertEqual(load_records(path), records)
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\ninvalid")
            with self.assertRaisesRegex(EvaluationError, "line 5"):
                load_records(path)

    def test_pretty_json_duplicate_key_error_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            for filename in ("cases.json", "cases.data"):
                path = Path(tmp) / filename
                path.write_text('{\n  "id": "a",\n  "id": "b"\n}', encoding="utf-8")
                with self.subTest(filename=filename), self.assertRaisesRegex(EvaluationError, "duplicate key 'id'"):
                    load_records(path)

    def test_nonfinite_float_exponent_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.jsonl"
            path.write_text('{"id":"a","output":"x","latency_ms":1e999}', encoding="utf-8")
            with self.assertRaisesRegex(EvaluationError, "finite float range"):
                load_records(path)


if __name__ == "__main__":
    unittest.main()
