import pandas as pd

from .evaluate_results import evaluate_predictions, parse_args
from .evaluation import binary_labels


def main():
    args = parse_args()
    df = pd.read_csv(args.input)

    mappings = {
        "LLM_A": "Imp_CONTENT_DEPTH_FOUNDATION",
    }
    predictions = []
    for concept, true_col, llm_col in (
        ("Concept A (Underloaded)", "Hand coded - A", "LLM_A"),
    ):
        source = mappings[llm_col]
        if source not in df:
            raise SystemExit(f"Expected LLM column '{source}' not found.")
        prediction = df[source]
        predictions.append((concept, true_col, prediction))

    parts = []
    for column in ("Imp_MODULE_PACING_TIMELINE", "Imp_TEACHING_MODEL_STRUCTURE"):
        if column not in df:
            raise SystemExit(f"Expected LLM column '{column}' not found.")
        parts.append(pd.Series(binary_labels(df[column], column), dtype="Int64").eq(1))
    # Nullable OR: a known positive wins; absent evidence is never a zero.
    prediction = (parts[0] | parts[1]).astype("Int64")
    predictions.append(("Concept B (Overloaded)", "Hand coded - B", prediction))

    evaluate_predictions(df, predictions, args.output)


if __name__ == "__main__":
    main()
