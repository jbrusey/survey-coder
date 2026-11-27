"""Fixed metric fixtures independent of web transport and provider behavior."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from survey_coder.evaluation import agreement, binary_labels, evaluate_columns
from survey_coder.evaluate_results import evaluate_predictions, main


class EvaluationTests(unittest.TestCase):
    def test_fixed_per_code_and_pooled_counts(self):
        frame = pd.DataFrame({
            "human_a": [1, 1, 0, 0, None, 1], "ai_a": [1, 0, 1, 0, 1, None],
            "human_b": [1, 1, None, 0, 0, None], "ai_b": [1, 1, 0, 0, None, None],
        })
        before = frame.copy(deep=True)
        report = evaluate_columns(frame, [("Alpha", "human_a", "ai_a"), ("Beta", "human_b", "ai_b")])
        pd.testing.assert_frame_equal(frame, before)
        a, b = report["per_code"]
        self.assertEqual([a[key] for key in ("tn", "fp", "fn", "tp")], [1, 1, 1, 1])
        self.assertEqual([a[key] for key in ("accuracy", "precision", "recall", "f1", "kappa")], [.5, .5, .5, .5, 0])
        self.assertEqual(a["coverage"], 4 / 6)
        self.assertEqual(a["support"], 2)
        self.assertEqual(b["compared"], 3)
        self.assertEqual(b["kappa"], 1)
        pooled = report["pooled"]
        self.assertEqual([pooled[key] for key in ("tn", "fp", "fn", "tp")], [2, 1, 1, 3])
        self.assertEqual(pooled["compared"], 7)
        self.assertEqual(pooled["coverage"], 7 / 12)
        self.assertEqual(pooled["f1"], .75)
        self.assertAlmostEqual(pooled["kappa"], 5 / 12)
        json.dumps(report, allow_nan=False)

    def test_missing_undefined_and_invalid_labels(self):
        self.assertEqual(binary_labels([None, pd.NA, float('nan'), ' ', 0, 1.0, ' 1 ', '0'], 'labels'),
                         [None, None, None, None, 0, 1, 1, 0])
        for value in ('yes', 'NA', 2, -1, float('inf'), '0.5'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                binary_labels([value], 'labels')
        zero = agreement([0, 0], [0, 0])
        self.assertEqual(zero['accuracy'], 1)
        for key in ('kappa', 'precision', 'recall', 'f1'):
            self.assertIsNone(zero[key])
        empty = agreement([None, 1], [0, None])
        self.assertEqual(empty['compared'], 0)
        self.assertEqual(empty['coverage'], 0)
        self.assertIsNone(empty['accuracy'])
        self.assertIsNone(empty['kappa'])
        frame = pd.DataFrame({'human': [None], 'ai': [1]})
        with self.assertRaises(ValueError):
            evaluate_columns(frame, [('Code', 'human', 'missing')])
        with self.assertRaises(ValueError):
            evaluate_columns(frame, [])

    def test_compatibility_adapter_and_cli_do_not_fill_missing_labels(self):
        frame = pd.DataFrame({'custom_reference': [1, None, 0]})
        with redirect_stdout(StringIO()):
            report = evaluate_predictions(frame, [('Custom', 'custom_reference', [1, 0, None])])
        self.assertEqual(report['pooled']['compared'], 1)
        self.assertTrue(pd.isna(frame.iloc[1, 0]))
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'input.csv', Path(directory) / 'report.json'
            source.write_text('ref,pred\n1,1\n,0\n0,\n', encoding='utf-8')
            with patch('sys.argv', ['evaluate-results', '--input', str(source), '--output', str(output),
                                    '--mapping', 'Custom', 'ref', 'pred']), redirect_stdout(StringIO()):
                main()
            self.assertEqual(json.loads(output.read_text())['pooled']['compared'], 1)


if __name__ == '__main__':
    unittest.main()
