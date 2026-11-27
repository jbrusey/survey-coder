"""Binary reference agreement with explicit coverage and nullable labels."""
from __future__ import annotations

import math
import numbers

import pandas as pd


def binary_labels(values, name: str) -> list[int | None]:
    labels = []
    for value in values:
        if pd.isna(value) or isinstance(value, str) and not value.strip():
            labels.append(None)
        elif isinstance(value, str) and value.strip() in ("0", "1"):
            labels.append(int(value.strip()))
        elif isinstance(value, numbers.Real) and math.isfinite(value) and value in (0, 1):
            labels.append(int(value))
        else:
            raise ValueError(f"Column {name!r} must contain only 0, 1 or blank cells.")
    return labels


def agreement(reference: list, predicted: list) -> dict:
    if len(reference) != len(predicted):
        raise ValueError("Reference and prediction lengths differ.")
    pairs = [(truth, prediction) for truth, prediction in zip(reference, predicted)
             if truth is not None and prediction is not None]
    tn = sum(truth == 0 and prediction == 0 for truth, prediction in pairs)
    fp = sum(truth == 0 and prediction == 1 for truth, prediction in pairs)
    fn = sum(truth == 1 and prediction == 0 for truth, prediction in pairs)
    tp = sum(truth == 1 and prediction == 1 for truth, prediction in pairs)
    n = len(pairs)
    accuracy = (tp + tn) / n if n else None
    expected = ((tp + fn) * (tp + fp) + (tn + fp) * (tn + fn)) / n**2 if n else None
    return {
        "total": len(reference), "reference_labels": sum(value is not None for value in reference),
        "prediction_labels": sum(value is not None for value in predicted),
        "compared": n, "excluded": len(reference) - n, "coverage": n / len(reference) if reference else None,
        "support": tp + fn, "negative_support": tn + fp,
        "tn": tn, "fp": fp, "fn": fn, "tp": tp, "accuracy": accuracy,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "kappa": (accuracy - expected) / (1 - expected) if expected is not None and expected < 1 else None,
    }


def evaluate_columns(frame: pd.DataFrame, mappings: list[tuple[str, str, str]]) -> dict:
    """Compare arbitrary (code, reference column, prediction column) mappings."""
    if not mappings or len({item[0] for item in mappings}) != len(mappings):
        raise ValueError("Choose at least one mapping with unique code names.")
    all_truth, all_predictions, codes = [], [], []
    for code, reference_column, prediction_column in mappings:
        if reference_column not in frame or prediction_column not in frame:
            raise ValueError(f"Mapped columns for {code!r} were not found.")
        truth = binary_labels(frame[reference_column], reference_column)
        predicted = binary_labels(frame[prediction_column], prediction_column)
        codes.append({"code": code, "reference_column": reference_column, "prediction_column": prediction_column,
                      **agreement(truth, predicted)})
        all_truth.extend(truth)
        all_predictions.extend(predicted)
    return {"per_code": codes, "pooled": agreement(all_truth, all_predictions),
            "definitions": {"coverage": "Compared nonmissing label pairs / (all run rows × mapped codes).",
                            "pooled": "All compared row/code pairs combined; not an average of per-code metrics.",
                            "support": "Reference-positive labels among compared pairs.",
                            "missing": "Missing reference or prediction labels are excluded, never filled with zero.",
                            "undefined": "Undefined metrics are null (shown as N/A)."}}
