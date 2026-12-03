"""
Security tests for the Flask web UI in app.py.

These cover the analysis_type allow-list, upload/download path sanitization,
and HTML escaping of file names in the results template. Analysis itself is
stubbed so the suite does not depend on scripts/*.sh.
"""

import io
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app as webapp  # noqa: E402


OK_RESULT = {
    'output': 'analysis ok',
    'success': True,
    'files': ['report.png', 'col_1.data'],
    'errors': [],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    output = tmp_path / 'output'
    output.mkdir()
    monkeypatch.setitem(webapp.app.config, 'OUTPUT_FOLDER', str(output))
    monkeypatch.setitem(webapp.app.config, 'TESTING', True)
    webapp.ensure_dirs()
    monkeypatch.setattr(webapp, 'run_analysis', lambda *args, **kwargs: dict(OK_RESULT))
    with webapp.app.test_client() as test_client:
        yield test_client, output


def _csv_upload(filename='capture.csv', analysis_type='both'):
    data = {
        'file': (io.BytesIO(b'col1,col2\n1,2\n'), filename),
    }
    if analysis_type is not None:
        data['analysis_type'] = analysis_type
    return data


def test_unknown_analysis_type_is_rejected(client):
    test_client, _output = client
    response = test_client.post('/upload', data=_csv_upload(analysis_type='bogus'))
    assert response.status_code == 400
    body = response.get_json()
    assert 'analysis_type' in body['error']
    assert 'describe' in body['error']


@pytest.mark.parametrize('analysis_type', ['describe', 'describe-pdisk', 'both'])
def test_allowed_analysis_types_are_accepted(client, analysis_type):
    test_client, _output = client
    response = test_client.post('/upload', data=_csv_upload(analysis_type=analysis_type))
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['filename'] == 'capture.csv'
    assert body['files'] == ['report.png', 'col_1.data']


def test_omitted_analysis_type_defaults_to_both(client, monkeypatch):
    test_client, _output = client
    seen = {}

    def capture(csv_path, analysis_type, output_dir):
        seen['analysis_type'] = analysis_type
        return dict(OK_RESULT)

    monkeypatch.setattr(webapp, 'run_analysis', capture)
    response = test_client.post('/upload', data=_csv_upload(analysis_type=None))
    assert response.status_code == 200
    assert seen['analysis_type'] == 'both'


def test_upload_sanitizes_traversal_in_filename(client, tmp_path):
    test_client, output = client
    response = test_client.post(
        '/upload',
        data=_csv_upload(filename='../etc/passwd.csv'),
    )
    assert response.status_code == 200
    body = response.get_json()
    assert '/' not in body['filename']
    assert '\\' not in body['filename']
    assert '..' not in body['filename']
    assert body['filename'].endswith('.csv')

    # The saved file must live under the per-analysis output directory,
    # never as a sibling of OUTPUT_FOLDER or anywhere else in tmp_path.
    saved = list(output.rglob('*.csv'))
    assert len(saved) == 1
    assert output in saved[0].parents
    assert (tmp_path / 'etc').exists() is False


def test_upload_rejects_filename_that_sanitizes_to_non_csv(client):
    test_client, _output = client
    # secure_filename('.csv') becomes 'csv' (leading dot stripped), which
    # is no longer a CSV name.
    response = test_client.post('/upload', data=_csv_upload(filename='.csv'))
    assert response.status_code == 400
    assert 'filename' in response.get_json()['error'].lower()


def test_download_serves_file_inside_output_dir(client):
    test_client, output = client
    job = output / 'tmpjob1'
    job.mkdir()
    target = job / 'report.png'
    target.write_bytes(b'png-bytes')

    response = test_client.get('/download/tmpjob1/report.png')
    assert response.status_code == 200
    assert response.data == b'png-bytes'


def test_download_rejects_path_traversal(client, tmp_path):
    test_client, output = client
    secret = tmp_path / 'secret.txt'
    secret.write_text('should-not-be-served')

    # Encoded ".." path segments must not escape OUTPUT_FOLDER.
    response = test_client.get('/download/%2e%2e/secret.txt')
    assert response.status_code in (400, 404)
    if response.data:
        assert b'should-not-be-served' not in response.data

    response = test_client.get('/download/tmpjob1/%2e%2e%2f%2e%2e%2fsecret.txt')
    assert response.status_code in (400, 404)
    if response.data:
        assert b'should-not-be-served' not in response.data

    # A sibling of the output folder must stay unreachable.
    assert not (output / 'secret.txt').exists()


def test_download_rejects_empty_or_dot_components(client):
    test_client, _output = client
    response = test_client.get('/download/../secret.txt')
    # Werkzeug may normalize this URL before the view runs; either a
    # rejected download or a routing miss is acceptable, never a 200.
    assert response.status_code != 200


def test_index_escapes_file_names_in_template(client):
    test_client, _output = client
    response = test_client.get('/')
    assert response.status_code == 200
    html = response.get_data(as_text=True)

    assert '|safe' not in html
    assert 'function escapeHtml(' in html
    assert '${escapeHtml(name)}' in html
    assert '${name}</a>' not in html
    # Selected-file display already uses textContent, not innerHTML.
    assert 'fileName.textContent' in html
