#!/usr/bin/env python3
"""
Flask web application for esxtop batch data analysis.
Provides a web interface to upload CSV files and run analysis.
"""

import ast
import os
import secrets
import sys
import shutil
import time
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_file, redirect, url_for
from werkzeug.utils import secure_filename

# The container copies src/ next to app.py without installing the package.
sys.path.insert(0, str(Path(__file__).parent / 'src'))

from esxtop_visualizer.describe import plan_report_columns, run_report  # noqa: E402
from esxtop_visualizer.load import CaptureLoad  # noqa: E402

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500MB max upload
app.config['OUTPUT_FOLDER'] = os.environ.get('ESXTOP_OUTPUT_FOLDER', '/tmp/esxtop_output')
# Uploads land in a per-analysis directory under OUTPUT_FOLDER, and are removed
# with it. 0 disables pruning and lets the output directory grow unbounded.
app.config['OUTPUT_RETENTION_HOURS'] = float(
    os.environ.get('ESXTOP_OUTPUT_RETENTION_HOURS', '24')
)

ALLOWED_EXTENSIONS = {'csv'}
ALLOWED_ANALYSIS_TYPES = frozenset({'describe', 'describe-pdisk', 'both'})

# The describe reports write their results into this directory inside each
# upload's output directory, in the same <vm>/<vmdk>/<category>.txt layout the
# CLI uses (src/esxtop_visualizer/report.py). No per-column files are written.
RUN_DIR_NAME = 'report'
RESULT_EXTENSIONS = ('.png', '.txt')

# Reports run for each analysis_type, in order, with the heading shown above
# each. 'both' runs every entry.
ANALYSES = (
    ('describe', 'VMDK ANALYSIS (Virtual Disk)'),
    ('describe-pdisk', 'PHYSICAL DISK ANALYSIS'),
)


def read_version():
    """
    Read __version__ from the package without importing it.

    src/esxtop_visualizer/__init__.py is the single source of truth (see
    [tool.setuptools.dynamic] in pyproject.toml). Parsing the AST rather than
    importing keeps matplotlib out of the web app's import path, and matches
    how setuptools resolves the same value at build time.
    """
    init_py = Path(__file__).parent / 'src' / 'esxtop_visualizer' / '__init__.py'
    try:
        tree = ast.parse(init_py.read_text(encoding='utf-8'))
    except (OSError, SyntaxError):
        return 'unknown'

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == '__version__':
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    return node.value.value
    return 'unknown'


VERSION = read_version()


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def sanitize_basename(name):
    """Return a traversal-safe basename, or '' if the name is unusable."""
    if not name:
        return ''
    safe = secure_filename(name)
    if not safe or safe in {'.', '..'}:
        return ''
    return safe


def path_inside_root(root, *parts):
    """
    Join ``parts`` under ``root`` and return the resolved Path if it stays
    inside ``root``. Returns None on empty or unsafe components, on any
    component sanitize_basename would change, or if the resolved path would
    escape ``root``.
    """
    root = Path(root).resolve()
    for part in parts:
        # Strict: a component must already be in the form sanitize_basename
        # leaves unchanged. Rewriting it instead ("_x_" -> "x") pointed
        # requests at a different file or directory than the one asked for,
        # which made uploads whose directory name ended in "_" undownloadable.
        #
        # This rejects nothing the app lists: every result name comes from
        # report.safe_component, which keeps only A-Za-z0-9._- and strips
        # leading/trailing "." and "_" -- exactly what secure_filename leaves
        # alone (tests/test_per_run_output_dir.py locks that), so names such
        # as "naa.6005", "a..b" or "VM-01_x" pass. Output directory names are
        # hex (new_output_dir) and the upload is saved under its sanitised
        # name. "..", ".", "", separators and absolute paths all still fail.
        if not part or sanitize_basename(part) != part:
            return None
    candidate = root.joinpath(*parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def new_output_dir(parent):
    """
    Create and return a fresh, private (0700) analysis directory under ``parent``.

    The name is 32 hex characters, which sanitize_basename leaves unchanged, so
    /download/<output_dir>/... finds it. tempfile.mkdtemp names may end in "_",
    which secure_filename strips, so about 1 upload in 37 could not be
    downloaded.
    """
    while True:
        path = os.path.join(parent, secrets.token_hex(16))
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            continue
        return path


def ensure_dirs():
    """Ensure the output directory exists."""
    os.makedirs(app.config['OUTPUT_FOLDER'], exist_ok=True)


def prune_old_outputs():
    """
    Delete analysis directories older than OUTPUT_RETENTION_HOURS.

    Without this the output volume grows by one directory per upload and is
    never reclaimed. Errors are swallowed: another worker may be pruning the
    same directory concurrently, and a failed cleanup must not fail the upload.
    """
    retention_hours = app.config['OUTPUT_RETENTION_HOURS']
    if retention_hours <= 0:
        return

    cutoff = time.time() - retention_hours * 3600
    output_folder = app.config['OUTPUT_FOLDER']

    try:
        entries = os.listdir(output_folder)
    except OSError:
        return

    for name in entries:
        path = os.path.join(output_folder, name)
        try:
            if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


def list_result_files(output_dir, run_dir):
    """Relative paths of the charts and text results under ``run_dir``, sorted."""
    found = []
    for root, _dirs, names in os.walk(run_dir):
        for name in names:
            if name.endswith(RESULT_EXTENSIONS):
                found.append(os.path.relpath(os.path.join(root, name), output_dir))
    return sorted(found)


def run_analysis(csv_path, analysis_type, output_dir):
    """
    Run the describe reports on an uploaded capture, in-process.

    The reports are library calls (esxtop_visualizer.describe), not bash
    subprocesses, and every file they write goes to ``<output_dir>/report`` by
    explicit path: the process working directory is never changed, so
    concurrent requests cannot write into each other's directories.

    Args:
        csv_path: Path to the uploaded CSV file
        analysis_type: 'describe', 'describe-pdisk', or 'both'
        output_dir: Directory for output files

    Returns:
        dict with 'output' (text), 'success' (bool), 'files' (list of generated
        files) and 'errors' (list of error messages)
    """
    results = {
        'output': '',
        'success': True,
        'files': [],
        'errors': []
    }

    run_dir = os.path.join(output_dir, RUN_DIR_NAME)

    try:
        # One load for every report of this upload: 'both' parses the capture
        # once, not once per report and category.
        wanted = [r for r, _title in ANALYSES if analysis_type in (r, 'both')]
        load = CaptureLoad(str(csv_path))
        plan_report_columns(load, wanted)
        for report, title in ANALYSES:
            if analysis_type not in (report, 'both'):
                continue
            result = run_report(report, str(csv_path), run_dir, load=load)
            results['output'] += f"\n{'='*60}\n{title}\n{'='*60}\n"
            results['output'] += result.output
            if not result.success:
                results['errors'].append(result.error or f'Unknown error in {report}')

        # Collect the run directory's results, as paths relative to the
        # upload's output directory (what /download/<output_dir>/<path> takes).
        results['files'] = list_result_files(output_dir, run_dir)

        results['success'] = len(results['errors']) == 0

    except Exception as e:
        results['success'] = False
        results['errors'].append(str(e))

    return results


@app.route('/')
def index():
    """Render the main upload page."""
    return render_template('index.html', version=VERSION)


@app.route('/upload', methods=['POST'])
def upload_file():
    """Handle CSV file upload and run analysis."""
    ensure_dirs()
    prune_old_outputs()

    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400

    if not allowed_file(file.filename):
        return jsonify({'error': 'Only CSV files are allowed'}), 400

    filename = sanitize_basename(file.filename)
    if not filename or not allowed_file(filename):
        return jsonify({'error': 'Invalid filename'}), 400

    analysis_type = request.form.get('analysis_type', 'both')
    if analysis_type not in ALLOWED_ANALYSIS_TYPES:
        allowed = ', '.join(sorted(ALLOWED_ANALYSIS_TYPES))
        return jsonify({
            'error': f'Invalid analysis_type. Allowed values: {allowed}'
        }), 400

    # Create unique output directory for this analysis
    output_dir = new_output_dir(app.config['OUTPUT_FOLDER'])

    csv_path = path_inside_root(output_dir, filename)
    if csv_path is None:
        shutil.rmtree(output_dir, ignore_errors=True)
        return jsonify({'error': 'Invalid filename'}), 400
    file.save(str(csv_path))

    # Run analysis
    results = run_analysis(csv_path, analysis_type, output_dir)

    # Store output_dir in session or return it for file downloads
    results['output_dir'] = os.path.basename(output_dir)
    results['filename'] = filename

    return jsonify(results)


@app.route('/download/<output_dir>/<path:filename>')
def download_file(output_dir, filename):
    """Download a generated file; ``filename`` may be nested (``report/VM1/...``)."""
    # Security: every path component must be one secure_filename leaves
    # unchanged (anything else is a 404, never rewritten), so neither "..", an
    # absolute path nor a separator gets through, and the resolved path must
    # stay inside the output folder (symlinks included).
    file_path = path_inside_root(
        app.config['OUTPUT_FOLDER'], output_dir, *filename.split('/'))
    if file_path is None:
        return jsonify({'error': 'File not found'}), 404
    if file_path.is_file():
        return send_file(file_path, as_attachment=True)
    return jsonify({'error': 'File not found'}), 404


@app.route('/health')
def health():
    """Health check endpoint."""
    return jsonify({'status': 'healthy'})


# Run at import so the directory exists under gunicorn, which never executes
# the __main__ block below.
ensure_dirs()


if __name__ == '__main__':
    # Development entry point only. The container runs gunicorn (see Dockerfile).
    app.run(host='0.0.0.0', port=5000, debug=False)
