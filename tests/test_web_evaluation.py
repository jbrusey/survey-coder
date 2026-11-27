"""Reference import, alignment, immutable reports and ownership boundaries."""
from io import BytesIO
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    import python_multipart  # noqa: F401
except ImportError as exc:
    raise unittest.SkipTest('Install the web extra') from exc

from openpyxl import Workbook
import pandas as pd

from survey_coder.web import create_app
from survey_coder.web_coding import make_spec
from survey_coder.web_worker import work_once


def reference_workbook(rows, second_sheet=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Reference'
    if second_sheet:
        sheet.title = 'Other'
        sheet.append(['Unused'])
        sheet = workbook.create_sheet('Reference')
    for row in rows:
        sheet.append(row)
    content = BytesIO()
    workbook.save(content)
    return content.getvalue()


class WebEvaluationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        env = patch.dict('os.environ', {'OPENAI_API_KEY': 'test-private-key'})
        env.start()
        self.addCleanup(env.stop)
        self.database = self.directory / 'web.sqlite3'
        self.app = create_app(self.database, origin='http://testserver', secure_cookie=False,
                              base_path='/survey-coder')
        self.store = self.app.state.store
        self.alice = self.store.add_user('alice', 'alice-password-123')
        self.bob = self.store.add_user('bob', 'bob-password-456')
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.csrf = self.login(self.client, 'alice', 'alice-password-123')
        self.prefix = '/survey-coder'
        frame = pd.DataFrame({'ID': ['001', '002', '003', '004', '005'],
                              'Comment': ['Alpha', 'Failed', None, 'None', 'Alpha']})
        spec = make_spec(frame, sheet='Source', column='Comment', id_column='ID', question='Question?',
                         codebook='## Alpha\n## Beta', codes=['Alpha', 'Beta'],
                         config={'provider': 'openai', 'model': 'fixture', 'batch_size': 5,
                                 'context': '', 'prompts': {'system': '', 'batch': '{comments}'},
                                 'json_mode': True, 'temperature': 0, 'base_url': None,
                                 'max_output_tokens': None, 'think': None})
        spec.update(source_sha256='source', codebook_sha256='codebook')
        self.run_id = self.store.draft(self.alice, 'Run', b'source', b'codebook')
        self.store.submit(self.alice, self.run_id, spec)
        # Complete a persisted run with one failed prediction and one blank source row.
        job = self.store.claim('fixture-worker')
        self.store.checkpoint(self.run_id, 'fixture-worker', [
            (0, 'coded', ['Alpha'], None), (1, 'failed', None, 'Model omitted this response ID.'),
            (3, 'coded', [], None), (4, 'coded', ['Alpha'], None),
        ])
        from survey_coder.web_worker import execute_job
        execute_job(self.store, job, 'fixture-worker', call=lambda *args: self.fail('Unexpected provider call'))

    @staticmethod
    def login(client, username, password):
        client.get('/survey-coder/login')
        client.post('/survey-coder/login', data={'username': username, 'password': password,
                    'csrf': client.cookies.get('survey_login_csrf')})
        return re.search(r'name="csrf" value="([^"]+)"', client.get('/survey-coder/').text).group(1)

    def upload(self, rows=None, client=None, csrf=None, second_sheet=False):
        rows = rows or [['Human ID', 'Human Alpha', 'Human Beta'],
                        ['005', 0, 0], ['002', 1, None], ['001', 1, 0], ['003', 0, 1]]
        return (client or self.client).post(f'{self.prefix}/runs/{self.run_id}/evaluate',
            data={'csrf': csrf or self.csrf}, files={'reference': ('reference.xlsx', reference_workbook(rows, second_sheet))},
            follow_redirects=False)

    def calculate(self, location, **overrides):
        return self.client.post(location, data={'csrf': self.csrf, 'sheet': 'Reference',
            'reference_id': 'Human ID', 'run_id_column': 'ID', 'code_0': 'Human Alpha',
            'code_1': 'Human Beta', **overrides}, follow_redirects=False)

    def test_full_workflow_reordered_partial_reference_and_saved_report(self):
        status = self.client.get(f'{self.prefix}/runs/{self.run_id}')
        self.assertIn('Compare with reference labels', status.text)
        upload_page = self.client.get(f'{self.prefix}/runs/{self.run_id}/evaluate')
        self.assertIn('10 MiB', upload_page.text)
        response = self.upload(second_sheet=True)
        self.assertEqual(response.status_code, 303, response.text)
        location = response.headers['location']
        self.assertIn('Worksheet', self.client.get(location).text)
        preview = self.client.get(location + '?sheet=Reference')
        self.assertIn('Human Alpha', preview.text)
        self.assertIn('Do not evaluate this code', preview.text)
        response = self.calculate(location)
        self.assertEqual(response.status_code, 303, response.text)
        report_page = self.client.get(location)
        overall = re.search(r'<section aria-labelledby="overall-agreement">(.*?)</section>', report_page.text, re.S).group(1)
        self.assertIn('Overall Cohen’s κ (pooled)', overall)
        # Pooled kappa is .5 even though the individual code kappas are 0 and undefined.
        self.assertIn('0.5000', overall)
        self.assertIn('75.0%', overall)
        self.assertIn('40.0%', overall)
        self.assertIn('4 of 10 response/code pairs', overall)
        self.assertIn('<summary>Optional downloads</summary>', report_page.text)
        self.assertLess(report_page.text.index('Overall agreement'), report_page.text.index('Optional downloads'))
        for text in ('Reference agreement', 'Pooled', 'Positive support', 'Kappa', 'N/A', '4 matched reference rows of 5'):
            self.assertIn(text, report_page.text)
        evaluation_id = location.rsplit('/', 1)[1]
        evaluation = self.store.evaluation(self.alice, evaluation_id)
        report_bytes = self.store.file(self.alice, evaluation['report_id'])['content']
        report = json.loads(report_bytes)
        # Matching by ID: 001 true positive; 005 false positive; 002 failed; 003 blank; 004 no reference.
        alpha, beta = report['per_code']
        self.assertEqual([alpha[key] for key in ('tn', 'fp', 'fn', 'tp')], [0, 1, 0, 1])
        self.assertEqual(alpha['coverage'], 2 / 5)
        self.assertEqual(beta['compared'], 2)
        self.assertEqual(report['pooled']['compared'], 4)
        self.assertEqual(report['reference_rows'], 4)
        self.assertEqual(report['unmatched_run_rows'], 1)
        self.assertEqual(report['run_id'], self.run_id)
        self.assertIn('reference_sha256', report)
        self.assertNotIn('test-private-key', report_bytes.decode())
        self.assertIn(location, self.client.get(f'{self.prefix}/runs/{self.run_id}').text)
        # Repeated submissions never replace a saved report with new mappings.
        self.calculate(location, code_1='')
        self.assertEqual(self.store.file(self.alice, evaluation['report_id'])['content'], report_bytes)
        self.assertEqual(self.client.get(f'{self.prefix}/api/files/{evaluation["report_id"]}').content, report_bytes)
        # A retry creates a new coded-result artifact; saved evaluation keeps the previous one.
        self.assertTrue(self.store.retry_failed(self.alice, self.run_id))
        work_once(self.store, call=lambda *args: json.dumps({'results': [{'id': 'R000002', 'codes': ['Alpha']}]}))
        self.assertEqual(self.store.job(self.alice, self.run_id)['status'], 'completed')
        self.assertNotEqual(self.store.job(self.alice, self.run_id)['result_id'], evaluation['result_id'])
        self.assertEqual(self.client.get(location).status_code, 200)
        self.assertEqual(self.store.file(self.alice, evaluation['report_id'])['content'], report_bytes)
        restarted = create_app(self.database, origin='http://testserver', secure_cookie=False)
        self.assertEqual(restarted.state.store.evaluation(self.alice, evaluation_id)['report_id'], evaluation['report_id'])
        from survey_coder.web_operations import copy_database
        from survey_coder.web_store import Store
        backup, restored = self.directory / 'backup.sqlite3', self.directory / 'restored.sqlite3'
        copy_database(self.database, backup)
        copy_database(backup, restored, restore=True)
        recovered = Store(restored)
        self.assertEqual(recovered.evaluation(self.alice, evaluation_id)['report_id'], evaluation['report_id'])
        self.assertEqual(recovered.file(self.alice, evaluation['report_id'])['content'], report_bytes)
        self.assertIsNone(recovered.evaluation(self.bob, evaluation_id))

    def test_invalid_ids_mappings_and_labels_are_rejected(self):
        invalid = [
            ([['Human ID', 'Human Alpha', 'Human Beta'], ['001', 1, 0], ['001', 0, 0]], 'unique IDs'),
            ([['Human ID', 'Human Alpha', 'Human Beta'], [None, 1, 0]], 'nonblank'),
            ([['Human ID', 'Human Alpha', 'Human Beta'], ['unknown', 1, 0]], 'do not match'),
            ([['Human ID', 'Human Alpha', 'Human Beta'], ['002', 'yes', 0]], 'only 0, 1 or blank'),
            ([['Human ID', 'Human Alpha', 'Human Beta'], [1, 1, 0]], 'leading zeros'),
        ]
        for rows, message in invalid:
            with self.subTest(message=message):
                location = self.upload(rows).headers['location']
                response = self.calculate(location)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn(message, response.text)
                self.assertIsNone(self.store.evaluation(self.alice, location.rsplit('/', 1)[1])['report_id'])
        location = self.upload().headers['location']
        for overrides in ({'code_1': 'Human Alpha'}, {'code_0': 'Human ID'}, {'code_0': '', 'code_1': ''},
                          {'reference_id': 'missing'}, {'run_id_column': 'Comment'}, {'sheet': 'Unknown'}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.calculate(location, **overrides).status_code, 422)

    @staticmethod
    def selected_column(html, field):
        from html import unescape
        select = re.search(r'<select[^>]*name="' + field + r'"[^>]*>(.*?)</select>', html, re.S).group(1)
        selected = re.search(r'<option value="([^"]*)"[^>]*\bselected\b', select)
        return unescape(selected.group(1)) if selected else re.search(r'<option value="([^"]*)"', select).group(1)

    def test_exact_column_matches_are_preselected_and_can_be_changed(self):
        location = self.upload([['ID', 'Alpha', 'Beta', 'Alternative'], ['001', 1, 0, 0]], second_sheet=True).headers['location']
        preview = self.client.get(location + '?sheet=Reference').text
        for field, column in (('reference_id', 'ID'), ('run_id_column', 'ID'), ('code_0', 'Alpha'), ('code_1', 'Beta')):
            self.assertEqual(self.selected_column(preview, field), column)
        self.assertEqual(self.selected_column(preview, 'blank_reference'), 'zero')
        # An error must preserve both a deliberate opt-out and a manual override.
        response = self.calculate(location, reference_id='', code_0='', code_1='Alternative')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.selected_column(response.text, 'code_0'), '')
        self.assertEqual(self.selected_column(response.text, 'code_1'), 'Alternative')
        self.assertEqual(self.calculate(location, reference_id='ID', code_0='', code_1='Alternative').status_code, 303)
        evaluation = self.store.evaluation(self.alice, location.rsplit('/', 1)[1])
        report = json.loads(self.store.file(self.alice, evaluation['report_id'])['content'])
        self.assertEqual(report['mappings'], {'Beta': 'Alternative'})

    def test_matching_is_exact_and_prefers_generated_ids_when_available(self):
        location = self.upload([['ID', 'Survey_Row_ID', 'alpha', 'Beta extra'], ['001', 'R000001', 1, 0]]).headers['location']
        preview = self.client.get(location).text
        self.assertEqual(self.selected_column(preview, 'reference_id'), 'Survey_Row_ID')
        self.assertEqual(self.selected_column(preview, 'run_id_column'), 'Survey_Row_ID')
        self.assertEqual(self.selected_column(preview, 'code_0'), '')
        self.assertEqual(self.selected_column(preview, 'code_1'), '')

    def test_reference_blanks_as_zero_count_negatives_but_not_missing_predictions_or_rows(self):
        rows = [['Human ID', 'Human Alpha', 'Human Beta'],
                ['001', None, None], ['002', None, None], ['003', None, None], ['004', None, None]]
        location = self.upload(rows).headers['location']
        response = self.calculate(location, blank_reference='zero')
        self.assertEqual(response.status_code, 303, response.text)
        evaluation = self.store.evaluation(self.alice, location.rsplit('/', 1)[1])
        report = json.loads(self.store.file(self.alice, evaluation['report_id'])['content'])
        self.assertEqual(report['blank_reference_policy'], 'zero')
        self.assertEqual(report['blank_reference_cells_as_zero'], 8)
        self.assertEqual([report['pooled'][key] for key in ('tn', 'fp', 'fn', 'tp')], [3, 1, 0, 0])
        self.assertEqual(report['pooled']['compared'], 4)
        self.assertEqual(report['pooled']['reference_labels'], 8)
        self.assertEqual(report['pooled']['excluded'], 6)
        self.assertEqual(report['unmatched_run_rows'], 1)
        self.assertIn('8 blank cells were interpreted as zero', self.client.get(location).text)
        # The same workbook can instead represent genuinely unreviewed cells.
        missing_location = self.upload(rows).headers['location']
        self.assertEqual(self.calculate(missing_location, blank_reference='missing').status_code, 303)
        missing = self.store.evaluation(self.alice, missing_location.rsplit('/', 1)[1])
        missing_report = json.loads(self.store.file(self.alice, missing['report_id'])['content'])
        self.assertEqual(missing_report['pooled']['compared'], 0)
        self.assertEqual(missing_report['blank_reference_cells_as_zero'], 0)
        self.assertIn('mean unknown', self.client.get(missing_location).text)
        invalid_location = self.upload(rows).headers['location']
        self.assertEqual(self.calculate(invalid_location, blank_reference='invalid').status_code, 422)

    def test_generated_ids_and_unmapped_codes_and_no_comparable_labels(self):
        location = self.upload([['Human ID', 'Human Alpha', 'Human Beta'], ['R000002', None, 1]]).headers['location']
        self.assertEqual(self.calculate(location, run_id_column='Survey_Row_ID', code_1='').status_code, 303)
        evaluation = self.store.evaluation(self.alice, location.rsplit('/', 1)[1])
        report = json.loads(self.store.file(self.alice, evaluation['report_id'])['content'])
        self.assertEqual(report['unmapped_codes'], ['Beta'])
        self.assertEqual(report['pooled']['compared'], 0)
        self.assertIsNone(report['pooled']['accuracy'])
        self.assertIn('N/A', self.client.get(location).text)
        self.assertIn('No comparable label pairs', self.client.get(location).text)

    def test_positive_only_reference_report_explains_why_overall_kappa_is_uninformative(self):
        location = self.upload([['Human ID', 'Human Alpha', 'Human Beta'], ['001', 1, None], ['004', 1, None]]).headers['location']
        self.assertEqual(self.calculate(location, code_1='').status_code, 303)
        html = self.client.get(location).text
        overall = re.search(r'<section aria-labelledby="overall-agreement">(.*?)</section>', html, re.S).group(1)
        self.assertIn('0.0000', overall)
        self.assertIn('No negative reference labels were compared', overall)
        self.assertIn('blanks treated as zero', overall)

    def test_owner_csrf_and_origin_protect_every_evaluation_operation(self):
        location = self.upload().headers['location']
        self.calculate(location)
        evaluation = self.store.evaluation(self.alice, location.rsplit('/', 1)[1])
        for client, username, password in ((TestClient(self.app), 'bob', 'bob-password-456'),
                                           (TestClient(self.app), None, None)):
            with client:
                csrf = self.login(client, username, password) if username else ''
                expected = 404 if username else 401
                for path in (location, f'{self.prefix}/runs/{self.run_id}/evaluate',
                             *[f'{self.prefix}/api/files/{evaluation[key]}' for key in ('reference_id', 'report_id', 'result_id', 'manifest_id')]):
                    self.assertEqual(client.get(path).status_code, expected)
                self.assertEqual(client.post(location, data={'csrf': csrf}).status_code, expected)
                self.assertEqual(self.upload(client=client, csrf=csrf or 'anonymous').status_code, expected)
        self.assertEqual(self.calculate(location, csrf='wrong').status_code, 403)
        self.assertEqual(self.client.post(location, data={'csrf': self.csrf}, headers={'origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.upload(csrf='wrong').status_code, 403)
        self.assertEqual(self.client.post(f'{self.prefix}/runs/{self.run_id}/evaluate', headers={'origin': 'https://evil.example'}).status_code, 403)

    def test_invalid_and_oversized_upload_and_unfinished_run(self):
        response = self.client.post(f'{self.prefix}/runs/{self.run_id}/evaluate', data={'csrf': self.csrf},
                                   files={'reference': ('reference.xlsx', b'not a workbook')})
        self.assertEqual(response.status_code, 422)
        with patch('survey_coder.web_evaluation_routes.MAX_WORKBOOK_BYTES', 1):
            self.assertEqual(self.client.post(f'{self.prefix}/runs/{self.run_id}/evaluate',
                             content=b'x' * 70000, headers={'content-type': 'multipart/form-data; boundary=test'}).status_code, 413)
        draft = self.store.draft(self.alice, 'Draft', b'source', b'codebook')
        self.assertEqual(self.client.get(f'{self.prefix}/runs/{draft}/evaluate').status_code, 409)
        with self.store.connect() as db:
            count = db.execute('SELECT COUNT(*) FROM evaluations').fetchone()[0]
        self.assertEqual(count, 0)


if __name__ == '__main__':
    unittest.main()
