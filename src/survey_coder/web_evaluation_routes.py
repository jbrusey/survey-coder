"""Owner-scoped reference import, explicit mappings and saved agreement reports."""
from __future__ import annotations

from html import escape as e
import json

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .web_coding import MAX_WORKBOOK_BYTES, ROW_ID, read_sheet, sheets
from .web_evaluation import reference_report


def register_evaluation_routes(app, store, current_user, check_csrf, check_origin, form, page, base_path):
    def owned_evaluation(user, evaluation_id):
        evaluation = store.evaluation(user["id"], evaluation_id)
        if evaluation is None:
            raise HTTPException(404, "Evaluation not found.")
        return evaluation

    def hidden(user):
        return f'<input type="hidden" name="csrf" value="{user["csrf"]}">'

    @app.get("/runs/{run_id}/evaluate")
    def upload_page(run_id: str, user=Depends(current_user)):
        job = store.job(user["id"], run_id)
        if job is None:
            raise HTTPException(404, "Run not found.")
        if not job["result_id"]:
            raise HTTPException(409, "Wait for a coded CSV before importing reference labels.")
        return page("Import reference labels", f'''<section class="card">
<p><a href="{base_path}/runs/{run_id}">← Run results</a></p><h1>Import reference labels</h1>
<p>Upload a workbook containing row IDs and human-coded label columns. Use 1 for present and 0 for absent. On the mapping page, choose whether blank reference cells mean code absent (0) or unknown.</p>
<p>Rows will be matched by the run's generated Survey_Row_ID or its chosen source ID column. Preserve leading zeros and use unique IDs; row order may differ. A subset of rows is allowed.</p>
<form action="{base_path}/runs/{run_id}/evaluate" method="post" enctype="multipart/form-data">{hidden(user)}
<label for="reference">Reference workbook (.xlsx)</label><input type="file" id="reference" name="reference" accept=".xlsx" required>
<p class="muted">Up to 10 MiB; selected sheet up to 10,000 rows, 200 columns and 20 MiB of decoded cell text. First row contains column names. Entirely empty unnamed columns are ignored.</p>
<p><button type="submit">Upload and map labels</button></p></form></section>''')

    @app.post("/runs/{run_id}/evaluate")
    async def upload(run_id: str, request: Request, user=Depends(current_user)):
        check_origin(request)
        if store.job(user["id"], run_id) is None:
            raise HTTPException(404, "Run not found.")
        if not request.headers.get("content-type", "").startswith("multipart/form-data;"):
            raise HTTPException(415, "Use the reference workbook upload form.")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_WORKBOOK_BYTES + 65536:
                raise HTTPException(413, "Reference workbook limit: 10 MiB.")

        async def receive():
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        parsed = Request(request.scope, receive)
        async with parsed.form(max_files=1, max_fields=1, max_part_size=4096) as values:
            if any(len(values.getlist(key)) != 1 for key in values):
                raise HTTPException(400, "Duplicate form fields.")
            csrf = values.get("csrf", "")
            if not isinstance(csrf, str):
                raise HTTPException(400, "Invalid form.")
            check_csrf(user["csrf"], csrf)
            reference = values.get("reference")
            if not isinstance(reference, UploadFile) or not (reference.filename or "").lower().endswith(".xlsx"):
                raise HTTPException(422, "Choose an XLSX reference workbook.")
            content = await reference.read(MAX_WORKBOOK_BYTES + 1)
            try:
                await run_in_threadpool(sheets, content)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            evaluation_id = store.new_evaluation(user["id"], run_id, content)
        if evaluation_id is None:
            raise HTTPException(409, "Wait for a coded CSV before importing reference labels.")
        return RedirectResponse(f"{base_path}/evaluations/{evaluation_id}", status_code=303)

    def mapping_page(user, evaluation, sheet=None, error="", selected=None):
        auto_match = selected is None
        selected = selected or {}
        content = store.file(user["id"], evaluation["reference_id"])["content"]
        manifest = json.loads(store.file(user["id"], evaluation["manifest_id"])["content"])
        names = sheets(content)
        sheet = sheet if sheet in names else names[0]
        options = "".join(f'<option value="{e(name)}" {"selected" if name == sheet else ""}>{e(name)}</option>' for name in names)
        warning = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        try:
            reference = read_sheet(content, sheet)
        except ValueError as exc:
            reference = None
            warning = f'<p class="error" role="alert">{e(str(exc))}</p>'

        def columns(chosen=""):
            return "".join(f'<option value="{e(column)}" {"selected" if column == chosen else ""}>{e(column)}</option>' for column in reference.columns)

        mapping = ""
        if reference is not None:
            selected.setdefault("blank_reference", "zero" if auto_match else "missing")
            ids = [ROW_ID] + ([manifest["id_column"]] if manifest.get("id_column") else [])
            if auto_match:
                matched_id = next((column for column in ids if column in reference.columns), "")
                selected["run_id_column"] = matched_id or ids[0]
                selected["reference_id"] = matched_id
                for index, code in enumerate(manifest["codes"]):
                    if code in reference.columns and code != matched_id:
                        selected[f"code_{index}"] = code
            id_options = "".join(f'<option value="{e(column)}" {"selected" if column == selected.get("run_id_column") else ""}>{e(column)}</option>' for column in ids)
            code_options = "".join(f'''<label for="code-{index}">{e(code)}</label>
<select id="code-{index}" name="code_{index}"><option value="">Do not evaluate this code</option>{columns(selected.get(f'code_{index}', ''))}</select>'''
                                   for index, code in enumerate(manifest["codes"]))
            mapping = f'''<p>{len(reference)} reference rows. Only explicitly mapped codes will be evaluated.</p>
<div class="table-scroll" tabindex="0" role="region" aria-label="Reference preview">{reference.head(5).fillna('').to_html(index=False, escape=True)}</div>
<form method="post">{hidden(user)}<input type="hidden" name="sheet" value="{e(sheet)}">
<label for="run-id">Match to run IDs in</label><select id="run-id" name="run_id_column">{id_options}</select>
<label for="reference-id">Reference ID column</label><select id="reference-id" name="reference_id" required><option value="">Choose an ID column</option>{columns(selected.get('reference_id', ''))}</select>
<label for="blank-reference">Blank reference cells mean</label><select id="blank-reference" name="blank_reference">
<option value="zero" {"selected" if selected['blank_reference'] == 'zero' else ''}>Code does not apply (same as 0)</option>
<option value="missing" {"selected" if selected['blank_reference'] == 'missing' else ''}>Unknown or not reviewed (exclude from comparison)</option></select>
<p>This applies only to cells in supplied reference rows. Rows without a reference record and missing or failed AI predictions remain excluded.</p>
<h2>Reference label columns</h2><p>Columns with exactly matching code names are preselected. Review or change the mappings below. Use 0, 1 or blank cells and a distinct column for each code.</p>{code_options}
<p><button type="submit">Calculate and save agreement</button></p></form>'''
        response = page("Map reference labels", f'''<section class="card"><p><a href="{base_path}/runs/{evaluation['run_id']}">← Run results</a></p>
<h1>Map reference labels</h1><p>This evaluation uses the coded-result snapshot saved when you uploaded the reference workbook. Later retries do not change it.</p>{warning}
<form method="get"><label for="sheet">Worksheet</label><select id="sheet" name="sheet">{options}</select><p><button type="submit">Preview worksheet</button></p></form>{mapping}</section>''')
        if error:
            response.status_code = 422
        return response

    def report_page(user, evaluation):
        report = json.loads(store.file(user["id"], evaluation["report_id"])["content"])
        metrics = [("total", "Possible pairs"), ("reference_labels", "Reference labels"), ("prediction_labels", "Prediction labels"),
                   ("compared", "Compared"), ("excluded", "Excluded"), ("coverage", "Coverage"),
                   ("support", "Positive support"), ("negative_support", "Negative support"),
                   ("tn", "TN"), ("fp", "FP"), ("fn", "FN"), ("tp", "TP"),
                   ("accuracy", "Agreement"), ("precision", "Precision"), ("recall", "Recall"), ("f1", "F1"), ("kappa", "Kappa")]
        def display(value):
            return "N/A" if value is None else f"{value:.4f}" if isinstance(value, float) else str(value)
        def percent(value):
            return "N/A" if value is None else f"{value:.1%}"

        pooled = report["pooled"]
        notice = ""
        if not pooled["compared"]:
            notice = '<p class="error" role="status">No comparable label pairs. Check the ID matches, reference labels and available AI predictions.</p>'
        elif not pooled["negative_support"]:
            notice = '<p class="error" role="status">No negative reference labels were compared. If blank reference cells mean code absent, create a new evaluation with blanks treated as zero before interpreting this score.</p>'
        elif not pooled["support"]:
            notice = '<p class="error" role="status">No positive reference labels were compared. This sample cannot show how well the model recognises codes that apply.</p>'
        if pooled["kappa"] is None and pooled["compared"]:
            notice += '<p>Kappa is N/A because there is no label variation in the compared data.</p>'
        summary = f'''<section aria-labelledby="overall-agreement"><h2 id="overall-agreement">Overall agreement</h2>
<dl class="counts"><div><dt>Overall Cohen’s κ (pooled)</dt><dd>{display(pooled['kappa'])}</dd></div>
<div><dt>Matching labels</dt><dd>{percent(pooled['accuracy'])}</dd></div>
<div><dt>Comparison coverage</dt><dd>{percent(pooled['coverage'])}</dd></div></dl>
<p>{pooled['compared']:,} of {pooled['total']:,} response/code pairs compared across {len(report['per_code'])} mapped codes; {pooled['excluded']:,} pairs excluded.</p>
<p>The overall kappa combines all compared response/code pairs. It is not an average of the individual code kappas. Kappa is not a percentage: 1 means perfect agreement, 0 means agreement expected by chance from the observed label frequencies, and negative values mean less agreement than that.</p>{notice}</section>'''
        code_rows = "".join(f'''<tr><th scope="row">{e(item['code'])}</th><td>{display(item['kappa'])}</td>
<td>{percent(item['accuracy'])}</td><td>{percent(item['coverage'])}</td><td>{item['compared']:,}</td></tr>'''
                            for item in report["per_code"])
        headings = "".join(f'<th scope="col">{label}</th>' for _, label in metrics)
        rows = "".join('<tr><th scope="row">' + e(item["code"]) + '</th>' +
                       "".join(f'<td>{display(item[key])}</td>' for key, _ in metrics) + '</tr>'
                       for item in [{"code": "Pooled", **report["pooled"]}, *report["per_code"]])
        definitions = "".join(f'<li>{e(value)}</li>' for value in report["definitions"].values())
        mappings = "".join(f'<li>{e(code)} ← {e(column)}</li>' for code, column in report["mappings"].items())
        unmapped = ", ".join(report["unmapped_codes"]) or "None"
        blank_policy = (f"Blank reference cells mean code absent (0). {report.get('blank_reference_cells_as_zero', 0)} blank cells were interpreted as zero."
                        if report.get("blank_reference_policy") == "zero" else
                        "Blank reference cells mean unknown and are excluded from comparison.")
        return page("Reference agreement", f'''<section class="card"><p><a href="{base_path}/runs/{evaluation['run_id']}">← Run results</a></p>
<h1>Reference agreement</h1>{summary}
<h2>Agreement by code</h2><div class="table-scroll" tabindex="0" role="region" aria-label="Agreement by code">
<table><thead><tr><th scope="col">Code</th><th scope="col">Kappa</th><th scope="col">Matching labels</th><th scope="col">Coverage</th><th scope="col">Compared pairs</th></tr></thead><tbody>{code_rows}</tbody></table></div>
<details><summary>Reference data and mappings</summary><p>{report['matched_rows']} matched reference rows of {report['run_rows']} run rows; {report['unmatched_run_rows']} run rows have no reference row.</p>
<p>Worksheet: {e(report['reference_sheet'])}. Match {e(report['reference_id_column'])} to {e(report['run_id_column'])}.</p>
<p>{blank_policy}</p>
<p>Saved result snapshot: <a href="{base_path}/api/files/{evaluation['result_id']}">coded CSV used for this report</a>. Later retries do not change this report.</p>
<h2>Code mappings</h2><ul>{mappings}</ul><p>Codes not evaluated: {e(unmapped)}.</p></details>
<details><summary>Detailed counts and metrics</summary>
<div class="table-scroll" tabindex="0" role="region" aria-label="Agreement metrics"><table><thead><tr><th scope="col">Code</th>{headings}</tr></thead><tbody>{rows}</tbody></table></div>
<ul>{definitions}</ul><p>TN/FP/FN/TP compare human reference (actual) with AI prediction. Agreement is the fraction of compared pairs with matching labels. Coverage uses all run rows for mapped codes, including rows without predictions.</p></details>
<p>These results describe the supplied reference sample; they do not establish accuracy on other data.</p>
<details><summary>Optional downloads</summary><p><a href="{base_path}/api/files/{evaluation['report_id']}">Download agreement report (JSON)</a></p>
<p><a href="{base_path}/api/files/{evaluation['reference_id']}">Download reference workbook</a></p></details></section>''')

    @app.get("/evaluations/{evaluation_id}")
    def show(evaluation_id: str, sheet: str | None = None, user=Depends(current_user)):
        evaluation = owned_evaluation(user, evaluation_id)
        if evaluation["report_id"]:
            return report_page(user, evaluation)
        return mapping_page(user, evaluation, sheet)

    @app.post("/evaluations/{evaluation_id}")
    async def calculate(evaluation_id: str, request: Request, user=Depends(current_user)):
        evaluation = owned_evaluation(user, evaluation_id)
        manifest_bytes = store.file(user["id"], evaluation["manifest_id"])["content"]
        manifest = json.loads(manifest_bytes)
        values = await form(request, max_fields=len(manifest["codes"]) + 5, max_bytes=131072)
        check_csrf(user["csrf"], values.get("csrf", ""))
        if evaluation["report_id"]:
            return RedirectResponse(f"{base_path}/evaluations/{evaluation_id}", status_code=303)
        reference_bytes = store.file(user["id"], evaluation["reference_id"])["content"]
        try:
            sheet = values.get("sheet", "")
            reference = await run_in_threadpool(read_sheet, reference_bytes, sheet)
            mappings = {code: values[f"code_{index}"] for index, code in enumerate(manifest["codes"])
                        if values.get(f"code_{index}")}
            report = await run_in_threadpool(reference_report, reference,
                store.file(user["id"], evaluation["result_id"])["content"], manifest_bytes,
                reference_id=values.get("reference_id", ""), run_id_column=values.get("run_id_column", ""),
                mappings=mappings, sheet=sheet, reference_bytes=reference_bytes,
                blank_reference_policy=values.get("blank_reference", "missing"))
        except ValueError as exc:
            return mapping_page(user, evaluation, values.get("sheet"), str(exc), values)
        report.update(evaluation_id=evaluation_id, result_file_id=evaluation["result_id"],
                      manifest_file_id=evaluation["manifest_id"], reference_file_id=evaluation["reference_id"])
        if not store.save_evaluation(user["id"], evaluation_id, report):
            raise HTTPException(404, "Evaluation not found.")
        return RedirectResponse(f"{base_path}/evaluations/{evaluation_id}", status_code=303)
