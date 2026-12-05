# esxtop Batch Data Analyzer
# Multi-stage build for smaller final image

FROM python:3.11-slim AS builder

WORKDIR /build

# The venv gets no pip or setuptools: the base image's pip installs into it
# (--python), so neither ends up in the runtime image (28 MB, and setuptools'
# distutils-precedence.pth hook would run at every interpreter start).
RUN python -m venv --without-pip /opt/venv

# Install Python dependencies (all deps ship wheels, so no compiler is needed)
COPY requirements.txt .
RUN pip --python /opt/venv/bin/python install --no-cache-dir \
        --disable-pip-version-check -r requirements.txt

# Drop what nothing in the image ever imports (about 85 MB with bytecode):
# - the test suites of numpy, matplotlib and plotly;
# - plotly's Python figure classes, validators, Jupyter extensions and sample
#   data. The HTML report uses only plotly.offline.get_plotlyjs() and
#   get_plotlyjs_version() (src/esxtop_visualizer/html_report.py), which read
#   package_data/plotly.min.js. Code that needs plotly.graph_objects or
#   plotly.express must remove the matching lines here.
# The last line fails the build if the bundled plotly.js is no longer readable.
RUN set -eux; \
    site=/opt/venv/lib/python3.11/site-packages; \
    find "$site" -depth -type d -name tests -exec rm -rf {} +; \
    rm -rf "$site/plotly/graph_objs" "$site/plotly/validators" \
        "$site/plotly/labextension" "$site/plotly/package_data/widgetbundle.js" \
        "$site/plotly/package_data/datasets"; \
    /opt/venv/bin/python -c "from plotly.offline import get_plotlyjs, get_plotlyjs_version; \
assert len(get_plotlyjs()) > 1000000 and get_plotlyjs_version()"


# Final stage
FROM python:3.11-slim

# bash and coreutils, which scripts/ need, are part of the base image; no
# script uses awk, so nothing is installed with apt.

# Copy virtual environment from builder
COPY --from=builder /opt/venv /opt/venv
# /app/scripts provides the `esxtop-viz` command. It finds the code relative to
# its own path, so it goes on PATH instead of being symlinked. It is last so
# that the scripts cannot shadow a system command.
ENV PATH="/opt/venv/bin:$PATH:/app/scripts"

# Set matplotlib to use non-interactive backend, with a writable config dir
# (the app user has no writable home, so the default ~/.config path fails)
ENV MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/matplotlib

# Run as an unprivileged user
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin esxtop

# Create the output directory owned by the app user. A named volume mounted
# here inherits this ownership on first use.
# The base image ships the standard library without bytecode, and the app user
# cannot write it, so every process, health probes included, compiled what it
# imported again. Importing the dependencies once here writes that bytecode
# (about 4 MB) and matplotlib's font list, which the first chart of every
# container would otherwise build.
RUN mkdir -p /tmp/esxtop_output /tmp/matplotlib \
    && python -c "import argparse, csv, decimal, http.server, urllib.request, \
concurrent.futures.process, multiprocessing.spawn, flask, gunicorn.app.wsgiapp, \
gunicorn.glogging, gunicorn.workers.sync, matplotlib.pyplot, plotly.offline" \
    && chown -R esxtop:esxtop /tmp/esxtop_output /tmp/matplotlib

# Create app directory
WORKDIR /app

# Copy application code
COPY app.py .
COPY templates/ templates/
COPY scripts/ scripts/
COPY src/ src/

# Make scripts executable, and compile the code to bytecode: the app user
# cannot write __pycache__ under /app, so every process would compile it again.
RUN chmod +x scripts/*.sh scripts/esxtop-viz \
    && python -m compileall -q -j 0 app.py src

USER esxtop

# Expose port
EXPOSE 5000

# Health check. During the start period it probes every second, so the
# container is healthy about a second after it answers, not five.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --start-interval=1s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:5000/health')" || exit 1

# Run the application under gunicorn. The reports run in-process and write to
# each upload's own directory by explicit path (no os.chdir), so requests do
# not share state. The worker timeout bounds a long analysis.
CMD ["gunicorn", \
     "--bind", "0.0.0.0:5000", \
     "--workers", "2", \
     "--timeout", "600", \
     "--graceful-timeout", "30", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "app:app"]
