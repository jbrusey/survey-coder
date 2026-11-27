"""Align reference labels by explicit IDs against an immutable run result."""
from __future__ import annotations

from io import BytesIO
import hashlib
import json
import time

import pandas as pd

from .evaluation import binary_labels, evaluate_columns
from .web_coding import ROW_ID, STATUS


def identifiers(values) -> list[str]:
    result = ["" if pd.isna(value) else str(value).strip() for value in values]
    if any(not value for value in result) or len(result) != len(set(result)):
        raise ValueError("The chosen ID column must contain nonblank unique IDs. IDs are matched as trimmed, case-sensitive text.")
    return result


def reference_report(reference: pd.DataFrame, result_bytes: bytes, manifest_bytes: bytes, *,
                     reference_id: str, run_id_column: str, mappings: dict[str, str], sheet: str,
                     reference_bytes: bytes, blank_reference_policy: str = "missing") -> dict:
    if blank_reference_policy not in ("zero", "missing"):
        raise ValueError("Choose whether blank reference cells mean code absent or unknown.")
    manifest = json.loads(manifest_bytes)
    allowed_ids = [ROW_ID] + ([manifest["id_column"]] if manifest.get("id_column") else [])
    if reference_id not in reference or run_id_column not in allowed_ids:
        raise ValueError("Select an ID column from each file.")
    if not mappings or any(code not in manifest["codes"] for code in mappings):
        raise ValueError("Map at least one code from this run's codebook.")
    if (any(column not in reference or column == reference_id for column in mappings.values())
            or len(set(mappings.values())) != len(mappings)):
        raise ValueError("Choose a different reference label column for each mapped code, separate from the ID column.")
    result = pd.read_csv(BytesIO(result_bytes), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    reference_ids = identifiers(reference[reference_id])
    result_ids = identifiers(result[run_id_column])
    unknown = set(reference_ids) - set(result_ids)
    if unknown:
        raise ValueError(f"{len(unknown)} reference IDs do not match this run. Check ID columns and preserve leading zeros.")
    frame = pd.DataFrame(index=range(len(result)))
    column_mappings = []
    converted_blanks = {}
    for index, (code, column) in enumerate(mappings.items()):
        # Validate every imported value, including labels without a prediction.
        labels = binary_labels(reference[column], column)
        converted_blanks[code] = labels.count(None) if blank_reference_policy == "zero" else 0
        truth = pd.Series(labels, index=reference_ids, dtype="Int64")
        if blank_reference_policy == "zero":
            # Fill only cells in supplied reference rows, before aligning to the run.
            truth = truth.fillna(0)
        truth_column, prediction_column = f"reference_{index}", f"prediction_{index}"
        frame[truth_column] = list(truth.reindex(result_ids))
        # Failed, blank and non-response rows are never scored as negative predictions.
        frame[prediction_column] = result[f"AI_{code}"].where(result[STATUS].eq("coded"), None)
        column_mappings.append((code, truth_column, prediction_column))
    report = evaluate_columns(frame, column_mappings)
    for item in report["per_code"]:
        item.update(reference_column=mappings[item["code"]], prediction_column=f"AI_{item['code']}",
                    blank_reference_cells_as_zero=converted_blanks[item["code"]])
    if blank_reference_policy == "zero":
        report["definitions"]["missing"] = ("Blank cells in supplied reference rows mean code absent (0). "
                                            "Rows without a reference record and missing predictions remain excluded.")
    report.update(schema_version=1, created_unix=time.time(), run_id=manifest["run_id"],
                  reference_sheet=sheet, reference_id_column=reference_id, run_id_column=run_id_column,
                  mappings=mappings, run_rows=len(result), reference_rows=len(reference),
                  matched_rows=len(reference_ids), unmatched_run_rows=len(result) - len(reference_ids),
                  blank_reference_policy=blank_reference_policy,
                  blank_reference_cells_as_zero=sum(converted_blanks.values()),
                  unmapped_codes=[code for code in manifest["codes"] if code not in mappings],
                  reference_sha256=hashlib.sha256(reference_bytes).hexdigest(),
                  result_sha256=hashlib.sha256(result_bytes).hexdigest(),
                  run_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest())
    return report
