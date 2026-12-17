import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from eval_toolkit.cli import main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
CASES = str(EXAMPLES / "cases.jsonl")
PREDICTIONS = str(EXAMPLES / "predictions.jsonl")


def run_cli(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_markdown_report_from_examples(self):
        code, out, _ = run_cli([CASES, PREDICTIONS,
                                "--input-price-per-1k", "0.15",
                                "--output-price-per-1k", "0.60"])
        self.assertEqual(code, 0)
        self.assertIn("# Agent Evaluation Report", out)
        self.assertIn("Offline deterministic scoring of recorded outputs", out)
        self.assertIn("Required-keyword coverage", out)
        self.assertIn("Estimated cost (complete)", out)
        self.assertIn("p95 is the maximum because fewer than 20", out)

    def test_json_report_from_examples(self):
        code, out, _ = run_cli([CASES, PREDICTIONS, "--format", "json"])
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(report["predictions"], 7)
        self.assertEqual(report["schema_version"], 2)
        self.assertIsNone(report["estimated_cost_usd"])  # unpriced, not zero
        self.assertEqual(report["cost"]["state"], "unavailable")

    def test_missing_file_returns_error_code(self):
        code, _, err = run_cli(["nope.jsonl", PREDICTIONS])
        self.assertEqual(code, 2)
        self.assertIn("file not found", err)


class CliGateAndFormatTests(unittest.TestCase):
    def _run(self, extra):
        return run_cli([CASES, PREDICTIONS] + extra)

    def test_csv_format(self):
        code, out, _ = self._run(["--format", "csv"])
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertTrue(lines[0].startswith("id,status,runs,"))
        self.assertIn("required_keyword_coverage", lines[0])
        self.assertEqual(len(lines), 5)  # header plus 4 cases
        self.assertIn("fencing-weapon,scored,1,0.0,0.0,,1", out)
        # Unpriced cost is an empty cell, never 0.
        header = lines[0].split(",")
        for row in lines[1:]:
            values = row.split(",")
            self.assertEqual(values[header.index("cost_state")], "unavailable")
            self.assertEqual(values[header.index("estimated_cost_usd")], "")

    def test_threshold_pass_and_fail_exit_codes(self):
        code, out, _ = self._run(["--min-normalized-exact-match", "0.5",
                                  "--min-case-coverage", "1.0",
                                  "--max-p95-latency-ms", "1000"])
        self.assertEqual(code, 0)
        self.assertIn("PASS", out)
        code, out, err = self._run(["--min-normalized-exact-match", "0.9"])
        self.assertEqual(code, 1)  # report still printed, gate failed
        self.assertIn("FAIL", out)
        self.assertIn("normalized_exact_match_accuracy", err)

    def test_keyword_coverage_and_repeatability_gates(self):
        code, out, _ = self._run(["--min-required-keyword-coverage", "0.8",
                                  "--min-repeatability", "0.5"])
        self.assertEqual(code, 0)
        self.assertIn("required_keyword_coverage", out)

    def test_cost_gate_without_both_prices_is_usage_error(self):
        code, _, err = self._run(["--max-cost-usd", "1.00"])
        self.assertEqual(code, 2)
        self.assertIn("both prices", err)
        code, _, _ = self._run(["--max-cost-usd", "1.00",
                                "--input-price-per-1k", "0.15"])
        self.assertEqual(code, 2)
        code, _, _ = self._run(["--max-cost-usd", "1.00",
                                "--input-price-per-1k", "0.15",
                                "--output-price-per-1k", "0.60"])
        self.assertEqual(code, 0)
        # Explicitly free on both sides is specified pricing, not missing.
        code, _, _ = self._run(["--max-cost-usd", "0",
                                "--input-price-per-1k", "0",
                                "--output-price-per-1k", "0"])
        self.assertEqual(code, 0)

    def test_percent_style_threshold_rejected(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main([CASES, PREDICTIONS,
                      "--min-normalized-exact-match", "90"])
        self.assertEqual(ctx.exception.code, 2)

    def test_strict_exact_match_flag(self):
        code, out, _ = self._run(["--strict-exact-match", "--format", "json"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["exact_match_mode"], "strict")
        # "Paris." no longer matches "Paris" under strict comparison.
        self.assertLess(report["normalized_exact_match_accuracy"], 0.6)

    def test_compare_against_baseline_report(self):
        code, baseline_json, _ = self._run(["--format", "json"])
        self.assertEqual(code, 0)
        with tempfile.TemporaryDirectory() as tmp:
            baseline_path = Path(tmp) / "baseline.json"
            baseline_path.write_text(baseline_json)
            code, out, _ = self._run(["--compare", str(baseline_path)])
        self.assertEqual(code, 0)
        self.assertIn("Comparison vs baseline", out)
        self.assertIn("normalized_exact_match_accuracy", out)
        # Unpriced on both sides: cost delta is not comparable, not zero.
        self.assertIn("n/a (not comparable)", out)

    def test_fabricated_baseline_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_path = Path(tmp) / "baseline.json"
            baseline_path.write_text(json.dumps(
                {"normalized_exact_match_accuracy": 0.9,
                 "required_keyword_coverage": 0.9}))
            code, _, err = self._run(["--compare", str(baseline_path)])
        self.assertEqual(code, 2)
        self.assertIn("baseline", err)

    def test_malformed_predictions_file_exit_2_with_physical_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad.jsonl"
            bad_path.write_text('\n\n{"id": "math-sum", "output": "42"}\n'
                                'not json\n')
            code, _, err = run_cli([CASES, str(bad_path)])
        self.assertEqual(code, 2)
        self.assertIn("line 4", err)


class CliOutputProtectionTests(unittest.TestCase):
    """A02: --output cannot overwrite inputs; writes are atomic."""

    def _inputs(self, tmp):
        cases = Path(tmp) / "cases.jsonl"
        predictions = Path(tmp) / "predictions.jsonl"
        cases.write_text('{"id": "a", "expected": "x"}\n')
        predictions.write_text('{"id": "a", "output": "x"}\n')
        return cases, predictions

    def test_output_cannot_overwrite_cases_or_predictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._inputs(tmp)
            original_cases = cases.read_text()
            original_predictions = predictions.read_text()
            for target in (cases, predictions):
                code, _, err = run_cli([str(cases), str(predictions),
                                        "--output", str(target)])
                self.assertEqual(code, 2, msg=str(target))
                self.assertIn("would overwrite", err)
            self.assertEqual(cases.read_text(), original_cases)
            self.assertEqual(predictions.read_text(), original_predictions)

    def test_output_alias_spellings_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._inputs(tmp)
            alias = Path(tmp) / "." / "cases.jsonl"
            code, _, err = run_cli([str(cases), str(predictions),
                                    "--output", str(alias)])
            self.assertEqual(code, 2)
            self.assertIn("would overwrite", err)
            link = Path(tmp) / "link.jsonl"
            try:
                link.symlink_to(cases)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            code, _, err = run_cli([str(cases), str(predictions),
                                    "--output", str(link)])
            self.assertEqual(code, 2)
            self.assertIn("would overwrite", err)
            self.assertEqual(cases.read_text(),
                             '{"id": "a", "expected": "x"}\n')

    def test_output_cannot_overwrite_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._inputs(tmp)
            code, baseline_json, _ = run_cli(
                [str(cases), str(predictions), "--format", "json"])
            self.assertEqual(code, 0)
            baseline = Path(tmp) / "baseline.json"
            baseline.write_text(baseline_json)
            code, _, err = run_cli([str(cases), str(predictions),
                                    "--compare", str(baseline),
                                    "--output", str(baseline)])
            self.assertEqual(code, 2)
            self.assertIn("baseline", err)
            self.assertEqual(baseline.read_text(), baseline_json)

    def test_output_file_written_atomically_without_temp_leftovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._inputs(tmp)
            target = Path(tmp) / "report.md"
            target.write_text("previous report\n")
            code, _, _ = run_cli([str(cases), str(predictions),
                                  "--output", str(target)])
            self.assertEqual(code, 0)
            self.assertIn("Agent Evaluation Report", target.read_text())
            leftovers = [p.name for p in Path(tmp).iterdir()
                         if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_unwritable_output_is_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._inputs(tmp)
            code, _, err = run_cli(
                [str(cases), str(predictions),
                 "--output", str(Path(tmp) / "nope" / "report.md")])
            self.assertEqual(code, 2)
            self.assertIn("cannot write", err)
            code, _, err = run_cli([str(cases), str(predictions),
                                    "--output", tmp])
            self.assertEqual(code, 2)
            self.assertIn("directory", err)


class CliGateCompletenessTests(unittest.TestCase):
    """A01 and A06 at the CLI: incomplete telemetry exits 1, not 0."""

    def _write_pair(self, tmp, prediction):
        cases = Path(tmp) / "cases.jsonl"
        predictions = Path(tmp) / "predictions.jsonl"
        cases.write_text('{"id": "a", "expected": "x"}\n')
        predictions.write_text(json.dumps(prediction) + "\n")
        return str(cases), str(predictions)

    def test_cost_gate_indeterminate_when_tokens_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._write_pair(
                tmp, {"id": "a", "output": "x", "input_tokens": 10})
            code, out, err = run_cli(
                [cases, predictions, "--input-price-per-1k", "0.15",
                 "--output-price-per-1k", "0.60", "--max-cost-usd", "100"])
        self.assertEqual(code, 1)
        self.assertIn("INDETERMINATE", out)
        self.assertIn("indeterminate", err)

    def test_latency_gate_partial_then_explicit_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp) / "cases.jsonl"
            predictions = Path(tmp) / "predictions.jsonl"
            cases.write_text('{"id": "a", "expected": "x"}\n')
            predictions.write_text(
                '{"id": "a", "output": "x", "latency_ms": 50}\n'
                '{"id": "a", "output": "x"}\n')
            code, out, _ = run_cli([str(cases), str(predictions),
                                    "--max-p95-latency-ms", "100"])
            self.assertEqual(code, 1)
            self.assertIn("INDETERMINATE", out)
            code, out, _ = run_cli([str(cases), str(predictions),
                                    "--max-p95-latency-ms", "100",
                                    "--min-latency-coverage", "0.5"])
            self.assertEqual(code, 0)
            self.assertIn("PASS", out)
            code, _, err = run_cli([str(cases), str(predictions),
                                    "--min-latency-coverage", "0.5"])
            self.assertEqual(code, 2)
            self.assertIn("--max-p95-latency-ms", err)

    def test_latency_gate_raw_value_not_rounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases, predictions = self._write_pair(
                tmp, {"id": "a", "output": "x", "latency_ms": 100.04})
            code, out, _ = run_cli([cases, predictions,
                                    "--max-p95-latency-ms", "100"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)


if __name__ == "__main__":
    unittest.main()
