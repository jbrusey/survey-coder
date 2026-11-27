"""CLI and compatibility adapter for general binary-label agreement."""
import argparse
import json
from pathlib import Path

import pandas as pd

from .evaluation import evaluate_columns


def parse_args():
    parser = argparse.ArgumentParser(description="Evaluate coding against nullable binary reference labels.")
    parser.add_argument("--input", required=True, help="Path to the coded CSV file")
    parser.add_argument("--output", help="Path to save the evaluation report (JSON)")
    parser.add_argument("--mapping", nargs=3, action="append", metavar=("CODE", "REFERENCE", "PREDICTION"),
                        help="Explicit code and column names; repeat for each code")
    return parser.parse_args()


def evaluate_predictions(df: pd.DataFrame, predictions, output=None):
    # Preserve callers using prediction series without changing their input frame.
    frame = df.copy()
    mappings = []
    for index, (concept, true_col, predicted) in enumerate(predictions):
        name = f"__prediction_{index}"
        while name in frame:
            name += "_"
        if len(predicted) != len(frame):
            raise ValueError("Reference and prediction lengths differ.")
        frame[name] = list(predicted)
        mappings.append((concept, true_col, name))
    result = evaluate_columns(frame, mappings)
    text = json.dumps(result, indent=2, allow_nan=False)
    print(text)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")
    return result


def main():
    args = parse_args()
    try:
        df = pd.read_csv(args.input, keep_default_na=False)
        mappings = args.mapping or [
            ("Concept A (Underloaded)", "Hand coded - A", "LLM_A"),
            ("Concept B (Overloaded)", "Hand coded - B", "LLM_B"),
        ]
        result = evaluate_columns(df, mappings)
        text = json.dumps(result, indent=2, allow_nan=False)
        print(text)
        if args.output:
            Path(args.output).write_text(text + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
