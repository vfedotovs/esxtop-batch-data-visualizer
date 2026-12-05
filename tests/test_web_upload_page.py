"""
Static checks of the upload page (templates/index.html).

The page's behaviour runs in the browser, so these tests read the rendered
template: the interactive HTML report checkbox, the guarded "Open interactive
report" link, upload progress through XMLHttpRequest, readable errors for
non-JSON responses, and that the page loads nothing from the network.
"""

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app as webapp  # noqa: E402

TEMPLATE = REPO_ROOT / 'templates' / 'index.html'


class _Elements(HTMLParser):
    """Collects every start tag as (tag, attrs dict), in document order."""

    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def _elements(html):
    parser = _Elements()
    parser.feed(html)
    return parser.elements


def _by_id(html, element_id):
    for tag, attrs in _elements(html):
        if attrs.get('id') == element_id:
            return tag, attrs
    raise AssertionError(f'no element with id={element_id!r}')


def _script(html):
    """The page's inline JavaScript, concatenated."""
    return '\n'.join(re.findall(r'<script>(.*?)</script>', html, re.S))


def _function(js, name):
    """Source of ``function <name>(...) {...}`` up to the next top-level function."""
    match = re.search(
        rf'function {name}\(.*?(?=\n        (?:function |//|const |let |analyzeBtn\.)|\Z)',
        js, re.S)
    assert match, f'function {name} not found'
    return match.group(0)


@pytest.fixture
def client(tmp_path, monkeypatch):
    output = tmp_path / 'output'
    output.mkdir()
    monkeypatch.setitem(webapp.app.config, 'OUTPUT_FOLDER', str(output))
    monkeypatch.setitem(webapp.app.config, 'TESTING', True)
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture
def page(client):
    response = client.get('/')
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_index_renders_with_version(client):
    response = client.get('/')
    assert response.status_code == 200
    assert response.mimetype == 'text/html'
    html = response.get_data(as_text=True)
    assert f'v{webapp.VERSION}' in html
    assert '{{' not in html


def test_html_report_checkbox_is_checked_by_default(page):
    tag, attrs = _by_id(page, 'htmlReport')
    assert tag == 'input'
    assert attrs.get('type') == 'checkbox'
    assert attrs.get('name') == 'html_report'
    assert attrs.get('value') == '1'
    assert 'checked' in attrs


def test_html_report_checkbox_is_labelled_under_analysis_type(page):
    label = re.search(r'<label for="htmlReport">(.*?)</label>', page, re.S)
    assert label, 'checkbox has no <label for="htmlReport">'
    text = label.group(1)
    assert 'Interactive HTML report' in text
    assert 'Plotly' in text
    assert 'zoom' in text and 'hover' in text
    # Inside the options block, after the analysis type radios.
    assert page.index('Analysis Type:') < page.index('id="htmlReport"')
    assert page.index('value="describe-pdisk"') < page.index('id="htmlReport"')
    assert page.index('id="htmlReport"') < page.index('id="analyzeBtn"')


def test_upload_sends_html_report_one_or_zero(page):
    js = _script(page)
    assert "formData.append('html_report', htmlReport.checked ? '1' : '0')" in js


def test_report_link_box_is_hidden_and_precedes_the_file_list(page):
    tag, attrs = _by_id(page, 'reportLinkBox')
    assert tag == 'div'
    assert 'hidden' in attrs
    assert page.index('id="reportLinkBox"') < page.index('id="filesList"')


def test_report_url_is_accepted_only_under_report_prefix(page):
    js = _script(page)
    guard = _function(js, 'isReportUrl')
    assert "typeof url === 'string'" in guard
    assert "url.startsWith('/report/')" in guard

    render = _function(js, 'renderReportLink')
    # The guard runs first and hides the link when it fails.
    assert render.index('if (!isReportUrl(url))') < render.index('innerHTML')
    assert 'hideReportLink()' in render
    # The URL is escaped like every other server-provided string.
    assert 'href="${escapeHtml(url)}"' in render
    assert '${url}' not in render
    assert 'Open interactive report' in render


def test_report_opens_in_a_new_tab_not_an_iframe(page):
    render = _function(_script(page), 'renderReportLink')
    assert 'target="_blank"' in render
    assert 'rel="noopener"' in render
    assert '<iframe' not in page.lower()


def test_report_link_is_rendered_from_the_response(page):
    js = _script(page)
    assert 'renderReportLink(data.report_url)' in js
    # Hidden on a new upload and on any error.
    click = js[js.index("analyzeBtn.addEventListener('click'"):]
    assert click.index('hideReportLink()') < click.index('sendUpload(formData)')
    assert 'hideReportLink()' in _function(js, 'showError')


def test_upload_uses_xmlhttprequest_with_progress(page):
    js = _script(page)
    assert 'new XMLHttpRequest()' in js
    assert "xhr.upload.addEventListener('progress'" in js
    assert "xhr.upload.addEventListener('load', showAnalyzing)" in js
    assert 'fetch(' not in js.replace('fetch() has no upload progress', '')
    assert "'Analyzing...'" in _function(js, 'showAnalyzing')

    tag, attrs = _by_id(page, 'uploadProgress')
    assert tag == 'progress'
    assert attrs.get('max') == '100'
    assert attrs.get('aria-label')


def test_upload_status_is_announced(page):
    _tag, attrs = _by_id(page, 'loadingStatus')
    assert attrs.get('aria-live') == 'polite'
    assert attrs.get('role') == 'status'
    _tag, attrs = _by_id(page, 'errorDiv')
    assert attrs.get('role') == 'alert'


def test_non_json_and_network_failures_give_readable_messages(page):
    js = _script(page)
    parse = _function(js, 'parseUploadResponse')
    # JSON.parse is guarded, so an HTML 413/502/504 page never surfaces as a
    # parse error.
    assert re.search(r'try\s*{\s*data = JSON\.parse\(res\.text\);', parse)
    assert 'describeHttpFailure(res.status, res.statusText)' in parse
    assert 'response.json()' not in js

    describe = _function(js, 'describeHttpFailure')
    for status in ('413', '502', '504'):
        assert f'status === {status}' in describe

    send = _function(js, 'sendUpload')
    for event in ('error', 'abort', 'timeout'):
        assert f"xhr.addEventListener('{event}'" in send
    assert 'Failed to connect to server' in send


def test_page_loads_nothing_from_the_network():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert not re.search(r'https?://', html), 'absolute URL in the template'
    assert not re.search(r'''(?:src|href)\s*=\s*["']//''', html), 'protocol-relative URL'
    assert '<link' not in html
    assert not re.search(r'<script[^>]*\ssrc=', html)
    assert '@import' not in html
    assert 'url(' not in html


def test_server_strings_are_not_injected_unescaped(page):
    js = _script(page)
    # Messages and output go through textContent; file names and the report
    # URL through escapeHtml.
    assert 'errorDiv.textContent = message' in _function(js, 'showError')
    assert 'output.textContent = data.output' in js
    assert 'errorDiv.innerHTML' not in js
    assert 'output.innerHTML' not in js
