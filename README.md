# esxtop-batch-data-visualizer
Visualize performance data from esxtop batch mode CSV exports. This tool extracts, filters, and graphs key VM and host metrics (CPU, disk, memory, etc.) from large esxtop datasets, helping analyze performance trends over time.

## Quick Start

### Option 1: Docker, no clone (recommended)

Run the published image and open the upload site in your browser:

```sh
docker run -d --name esxtop-analyzer -p 127.0.0.1:5000:5000 --memory 2g --pids-limit 256 \
  -v esxtop_output:/tmp/esxtop_output \
  vfedotovsdocker/esxtop-analyzer:2026.12.6
```

Open http://localhost:5000, drop an esxtop CSV on the page and click **Analyze**.
With **Interactive HTML report** ticked (the default), **Open interactive report**
shows every category as a chart with zoom and hover. Stop it with
`docker rm -f esxtop-analyzer`; the `esxtop_output` volume keeps the results of
the last 24 hours.

The image is published on Docker Hub as
[`vfedotovsdocker/esxtop-analyzer`](https://hub.docker.com/r/vfedotovsdocker/esxtop-analyzer)
for `linux/amd64` and `linux/arm64`; Docker picks the matching one. Use a
version tag such as `2026.12.6` to stay on one version, or `latest` for the
newest:

```sh
docker pull vfedotovsdocker/esxtop-analyzer:2026.12.6
docker pull vfedotovsdocker/esxtop-analyzer:latest
```

#### Which container do I need?

One image, two commands. Each runs as its own container; they do not talk to
each other, and each listens on port 5000 inside its container, published on a
different host port.

| Container | Command | Host port | Use it when |
|---|---|---|---|
| Upload site | the image's default | 5000 | Almost always: upload any capture in the browser, get the text results, the files and the interactive report |
| Report server | `esxtop-viz serve` | 8080 | The capture is already on this machine and you do not want to upload it: for example larger than the 500 MB upload limit, or from a script. See [Using Docker (Interactive HTML Report)](#using-docker-interactive-html-report) |

### Option 2: from a clone (`make up`)

To build the image from the source, for example to try changes:

```sh
git clone https://github.com/vfedotovs/esxtop-batch-data-visualizer.git
cd esxtop-batch-data-visualizer

make up                                   # upload site on http://localhost:5000
make up CSV=/path/to/capture.csv          # ... and that capture's report on http://localhost:8080
make up CSV=/path/to/capture.csv PORT=9090
make down                                 # stop both
```

`make up` builds the image, starts the containers in the background and returns
once they are healthy. It runs these Compose commands, which you can also use
directly:

```sh
docker compose up -d --build              # upload site (docker-compose.yml)
ESXTOP_CSV=/path/to/capture.csv docker compose -f docker-compose.report.yml up -d --build
docker compose logs -f                    # follow the upload site's log
docker compose down
```

### Option 3: Python and the Makefile, no Docker

For working on the code or scripting single columns. Needs
[uv](https://docs.astral.sh/uv/):

```sh
# Set up virtual environment (first time only)
make venv

# Describe the CSV file
make describe CSV_FILE=esxtop_batch_data.csv

# Find column index
make find-column CSV_FILE=esxtop_batch_data.csv SEARCH_PATTERN="scsi.*Write"

# Extract and plot data
make extract CSV_FILE=esxtop_batch_data.csv COL_ID=51446
make plot DATA_FILE=esxtop_batch_data_col_51446.data SCALE=1.0

# Or save to PNG
make plot-save CSV_FILE=esxtop_batch_data.csv COL_ID=51446 SCALE=1.0

# SVG, a custom size (inches), or hide the min/max/avg reference lines
make plot-save DATA_FILE=esxtop_batch_data_col_51446.data FORMAT=svg SIZE=12x6
make plot-save DATA_FILE=esxtop_batch_data_col_51446.data REFLINES=0
```

### Web interface

**Web Interface Features:**
- Drag-and-drop CSV file upload (up to 500MB), with upload progress
- Select analysis type: VMDK only, Physical Disk only, or Both
- Optional interactive HTML report (on by default): **Open interactive report**
  opens it in a new tab, served from `/report/<id>` in a sandbox, so the page
  cannot act as the app
- View results directly in browser
- Download generated data files

> **Note:** the web interface has no authentication and accepts uploads up to
> 500MB. Bind it to localhost or run it on a trusted network — do not expose
> port 5000 to the internet.

`docker-compose.yml` binds the UI to `127.0.0.1:5000` and caps the container
at 2g of memory and 256 PIDs. The 2g memory cap leaves headroom for a ~1 GB
esxtop capture; a run that would exceed it is stopped by Docker instead of
OOM-killing the host. To change those defaults (for example to analyze
larger files, or to publish the port on a trusted network), create a
`docker-compose.override.yml` alongside the compose file (Compose loads it
automatically) or edit the values in `docker-compose.yml`:

```yaml
services:
  esxtop-analyzer:
    # Publish on all interfaces (only on a trusted network)
    ports:
      - "5000:5000"
    mem_limit: 4g
    pids_limit: 512
```

For `docker run`, the equivalent flags are `-p 127.0.0.1:5000:5000`,
`--memory 2g`, and `--pids-limit 256`.

The container serves the app with gunicorn and runs as the unprivileged user
`esxtop` (uid 10001). Two threaded workers each analyse one upload at a time,
so at most two analyses share the 2 GB memory limit and further uploads queue,
while the page, downloads and `/health` keep answering; an analysis
that runs longer than 10 minutes is ended (`gunicorn.conf.py`). Analysis output
is written to the `esxtop_output` volume under `/tmp/esxtop_output`.

**Container configuration:**

| Environment variable | Default | Purpose |
|---|---|---|
| `ESXTOP_OUTPUT_RETENTION_HOURS` | `24` | Analysis directories older than this are deleted on each upload. Set to `0` to keep everything (the volume then grows unbounded). |
| `ESXTOP_OUTPUT_FOLDER` | `/tmp/esxtop_output` | Where per-analysis output directories are created. |

### Using Docker (Text Report, No Web UI)

To analyse a capture that already lives on the host, without uploading it
through the browser, use the `docker-stats` target. It builds the image if
needed, bind-mounts the CSV **read-only** into the container, and prints the
VM VMDK stats report on stdout:

```sh
# Analyse a capture sitting anywhere on the host
make docker-stats CSV=/var/captures/esxtop_batch_data.csv

# With no override, the default capture in the current directory is used
make docker-stats
```

Nothing is copied into the image and the capture is never written to, so a
multi-gigabyte CSV costs no extra disk. The target runs entirely inside the
container — no `make venv` and no host-side matplotlib install — and fails
before starting the container if the CSV path does not exist.

### Using Docker (Interactive HTML Report)

This generates the [interactive HTML report](#interactive-html-report) from a
capture on the host, inside the container, and serves it to your browser. It
needs no Python on the host. The published image has it from 2026.12.6 on;
the `make` targets and the Compose command below build the image from this
checkout instead.

```sh
# Serve the report on http://localhost:8080; Ctrl-C stops it
make docker-serve CSV=/path/to/capture.csv

# The same in the background, next to the upload site; `make down` stops both
make up CSV=/path/to/capture.csv

# On another host port
make docker-serve CSV=/path/to/capture.csv PORT=9090

# Only write the file, to report/report.html or to REPORT_DIR/report.html
make docker-html CSV=/path/to/capture.csv
make docker-html CSV=/path/to/capture.csv REPORT_DIR=report-0155
```

The same server with plain Docker and the published image, without a clone
(or `docker build -t esxtop-analyzer .` and use `esxtop-analyzer` instead):

```sh
docker run --rm -p 127.0.0.1:8080:5000 --memory 2g --pids-limit 256 \
  -v /path/to/capture.csv:/data/capture.csv:ro \
  vfedotovsdocker/esxtop-analyzer:2026.12.6 \
  esxtop-viz serve /data/capture.csv /tmp/esxtop_output/report --host 0.0.0.0 --port 5000
```

Options of `esxtop-viz html`, such as `--top 0` or `--only vm=web01`, can be
added to the end of this command. The `make` targets have no variable for them.
For another host port, change `8080` in `-p`.

Or with Docker Compose:

```sh
ESXTOP_CSV=/path/to/capture.csv docker compose -f docker-compose.report.yml up --build

# On another host port
ESXTOP_CSV=/path/to/capture.csv ESXTOP_REPORT_PORT=9090 \
  docker compose -f docker-compose.report.yml up --build

# Remove the stopped container; ESXTOP_CSV must be set here too
ESXTOP_CSV=/path/to/capture.csv docker compose -f docker-compose.report.yml down
```

Use an absolute path for the capture with plain Docker and Compose. It is
mounted read-only and is not copied into the image.

The page is available once the log shows `Serving the report on ...`. The port
in that message is the one inside the container; open the host port (8080 by
default) instead. The server runs in the foreground until Ctrl-C or
`docker stop`. The served report is deleted with the container; use
`make docker-html` to keep a copy.

> **Note:** the report server has no authentication, and the report contains VM
> and host names. `--host 0.0.0.0` is needed because Docker cannot forward a
> published port to a server that listens only on the container's own loopback
> address. `-p 127.0.0.1:...` is what keeps the report private to your machine:
> without the `127.0.0.1:`, Docker publishes the port on every host interface.

### Manual Usage

1. **Collect esxtop batch data** as mentioned [here](https://knowledge.broadcom.com/external/article/370279/collecting-esxtop-batch-data-for-esxi-pe.html)

2. **Describe collected batch data** from CSV file
   ```sh
   ./scripts/describe_extop.sh esxtop_batch_data.csv [run_dir]   # or: make describe [RUN_DIR=<dir>]
   ```
   The script is a thin wrapper around the `esxtop-viz` CLI below; add
   `--yes` (or set `ESXTOP_NONINTERACTIVE=1`) to skip the prompt before the
   latency tables.

   Results go into one per-run directory (the optional second argument, or
   `$ESXTOP_RUN_DIR`, or a fresh `esxtop_batch_data_report_<time>/` in the
   current directory, created on the first write) instead of two files per
   column. A 34,000-column capture used to leave about 69,000 files; it now
   leaves a few hundred:
   ```
   run_dir/
   ├── index.md                           # summary: min/avg/max table and links
   ├── index.txt                          # files in this run
   ├── Average_MilliSec_Write.txt         # every instance, worst first (one per category)
   ├── <vm>/<vmdk>/<category>.txt         # the worst instances of each category
   ├── <vm>/<vmdk>/Average_MilliSec_{Read,Write}.png  # per-VMDK latency charts (`all`, #50)
   ├── <vm>/rollup/<category>.txt         # a VM-level rollup instance
   └── devices/<device>/<category>.txt    # physical disks (describe_physical_disk.sh)
   ```
   The per-category table always lists every column; the per-instance files are
   written for the 20 highest-average instances of each category
   (`ESXTOP_REPORT_TOP=<n>` or `--top <n>`, `0` for all). Path components are
   sanitised (anything but letters, digits, `.`, `_` and `-` becomes `_`). The
   web app and `make describe` / `make describe-pdisk RUN_DIR=<dir>` use the
   same layout, and none of them write `col_*.data` / `col_*.meta` files.
   Those are still what `extract_column.py`, `extract_columns_batch.py` and
   `esxtop-viz chart` produce when you ask for a column explicitly.

3. **List what the capture contains**, in a form other tools can consume
   ```sh
   python3 scripts/summarize_columns.py esxtop_batch_data.csv --list-categories
   ```
   One line per VM VMDK category, as `vm<TAB>vmdk<TAB>counter`, sorted by VM,
   then VMDK, then counter:
   ```
   EXAMPLE_VM	scsi3:0	Average MilliSec/Read
   EXAMPLE_VM	scsi3:0	Average MilliSec/Write
   ```
   Progress messages go to stderr, so `--list-categories > categories.txt`
   yields a file of nothing but category lines. Fields are tab separated, so
   `cut -f1 | sort -u` lists the VMs and `cut -f3 | sort -u` lists the counters
   available to chart. A VM-level rollup -- `Virtual Disk(vm1)`, with no disk
   part -- has an empty VMDK field and sorts to the head of its VM's block.

4. **Find column index** of interest
   ```sh
   python3 scripts/find_column_idx.py esxtop_batch_data.csv | grep -E -B 4 "scsi.*Write"
   ```
   Example output:
   ```
   Column 51446 RAW \\esx01.example.com\Virtual Disk(EXAMPLE_VM_NAME:scsi3:0)\Average MilliSec/Write
   ```

5. **Extract time series data** from the chosen column
   ```sh
   python3 scripts/extract_column.py esxtop_batch_data.csv 51446
   ```
   This generates `col_51446.data` with timestamped metric values.

6. **Visualize the data**
   ```sh
   # Interactive plot
   python3 scripts/visualize_data.py col_51446.data --scale 1.0

   # Save to PNG (min/max/avg reference lines are drawn by default)
   python3 scripts/visualize_data.py col_51446.data --scale 1.0 -o output.png --no-show

   # SVG, a custom size in inches, or no reference lines
   python3 scripts/visualize_data.py col_51446.data -o output.svg --format svg --size 12x6 --no-show
   python3 scripts/visualize_data.py col_51446.data -o output.png --no-reference-lines --no-show
   ```

   The y-axis is labelled with the counter name and its unit (taken from the
   companion `.meta` file, for example `Average MilliSec/Write (ms)`). The
   x-axis stays on the CSV timestamp. `--format` is `png` or `svg` (default:
   the suffix of `-o`, else png). `--size WIDTHxHEIGHT` or `--width`/`--height`
   set the figure size in inches (default 12x6). The same flags are accepted by
   `esxtop-viz chart` and by `make plot` / `make plot-save` as `FORMAT`,
   `OUTPUT`, `SIZE` or `WIDTH`/`HEIGHT`, and `REFLINES=0`.

![Example of visualized data](visualisation_example.png)

## Command Line (`esxtop-viz`)

The describe reports, the web app and the Makefile targets all run one Python
implementation (`esxtop_visualizer.describe`). Its CLI is installed as
`esxtop-viz` by `pip install -e .`, and runs from a checkout as
`./scripts/esxtop-viz` or `PYTHONPATH=src python3 -m esxtop_visualizer`:

| Command | What it prints | Was |
|---|---|---|
| `esxtop-viz describe CAPTURE.csv [RUN_DIR] [--yes]` | Capture summary, VM and VMDK lists, write and read latency tables | `scripts/describe_extop.sh` |
| `esxtop-viz stats CAPTURE.csv [RUN_DIR]` | MIN/AVG/MAX table for every VM VMDK counter in the header (the web report) | `scripts/describe_extop_web.sh` |
| `esxtop-viz stats CAPTURE.csv [RUN_DIR] --scope pdisk` | Physical disk (`naa.*`, `eui.*`, `t10.*`) driver read/write latency, MIN/AVG/MAX (set `ESXTOP_PDISK_PREFIXES=naa.,eui.,mpx.` to change the device prefixes; NVMe namespaces appear as `eui.*`/`t10.NVMe*`, and a `Physical Disk NVMe Device` category is accepted too; `mpx.*` is excluded by default) | `scripts/describe_physical_disk.sh` |
| `esxtop-viz list CAPTURE.csv [--pattern RE] [--categories]` | Header columns, or `vm<TAB>vmdk<TAB>counter` categories | `scripts/find_column_idx.py` |
| `esxtop-viz chart CAPTURE.csv COLUMN [--scale S] [--format png|svg] [--size WxH]` | Extracts one column and saves `esxtop_col_N.png` (or `.svg`). Min/max/avg reference lines are on by default (`--no-reference-lines` to hide). | `extract` + `plot-save` |
| `esxtop-viz category CAPTURE.csv NAME [-o DIR] [--lines N] [--format png|svg] [--size WxH]` | One run: `NAME.png` (or `.svg`) chart with a counter-and-unit y-axis (top `N` instances, default 10; no min/max/avg lines, since those would be 3 per instance and hide the data) **and** the MIN/AVG/MAX table, printed and saved as `NAME.txt`. Unknown `NAME` exits 2 with the closest names and writes nothing | `make category CATEGORY=...` |
| `esxtop-viz devices CAPTURE.csv [RUN_DIR] [--top N] [--lines N] [--format png|svg] [--size WxH]` | Full text and chart coverage for physical disks (`naa.*`, `eui.*`, `t10.*`, NVMe; `$ESXTOP_PDISK_PREFIXES`): for every latency (`MilliSec`), IOPS (`Commands/sec`, `Reads/sec`, `Writes/sec`) and throughput (`MBytes Read/sec`, `MBytes Written/sec`) counter in the capture, `devices/<category>.txt` + `.png` for all devices and `devices/<device>/<category>.txt` + `.png` for the `--top` busiest. Other prefixes (`mpx.*`) are reported as skipped. `all` writes the same files | n/a |
| `esxtop-viz iops CAPTURE.csv [RUN_DIR] [--top N] [--lines N]` | Only the VMDK IOPS family (`Commands/sec`, `Reads/sec`, `Writes/sec` and aliases): tables, charts and a missing-counter note. `all` covers it too | n/a |
| `esxtop-viz all CAPTURE.csv [RUN_DIR] [--no-charts] [--lines N] [--format png|svg] [--size WxH]` | Full run: `stats` for VMs, then for physical disks, then a chart for every VM VMDK category (`make full-run`). See [Full run](#full-run-esxtop-viz-all) | web "both" |
| `esxtop-viz html CAPTURE.csv [RUN_DIR] [--top N] [--lines N] [--html-points N] [--html-cdn] [--only ...] [--exclude ...]` | Only `report.html`, the interactive Plotly report (see [Interactive HTML report](#interactive-html-report)); refreshes `index.md` when the run directory has one | - |
| `esxtop-viz serve CAPTURE.csv [RUN_DIR] [--host H] [--port N] [html options]` | Writes `report.html` like `html`, then serves it on `http://127.0.0.1:8080/` until Ctrl-C (see [Interactive HTML report](#interactive-html-report)) | - |

`describe`, `stats` and `all` write the per-run directory described above
(`RUN_DIR`, else `$ESXTOP_RUN_DIR`, else `<capture>_report_<time>`; `--top N`
or `$ESXTOP_REPORT_TOP` per-instance files per category). `chart` writes
`col_N.data` and the chart (PNG by default, SVG with `--format svg`) into
`--output-dir DIR` (default: the current directory). `--size WxH` or
`--width`/`--height` set the figure size in inches (default 12x6). Min, max
and average are drawn as annotated reference lines unless
`--no-reference-lines` is given. `category` writes `<category>.<fmt>` and
`<category>.txt` into `--output-dir DIR` (default: the current directory),
honouring `--format` and `--size`/`--width`/`--height` too. The three `scripts/describe_*.sh` scripts
remain as one-line wrappers so existing commands and Makefile targets keep
working; the original bash is kept for reference, and for the parity tests,
in `legacy/bash/`.

### Full run (`esxtop-viz all`)

`esxtop-viz all CAPTURE.csv [RUN_DIR]` (or `make full-run CSV_FILE=... [RUN_DIR=...]`)
writes the MIN/AVG/MAX text for every VM VMDK category and a chart for it, into
one per-run directory:

    <run_dir>/<category>.txt / .png                  all instances (chart: top --lines, default 10)
    <run_dir>/<vm>/<vmdk>/<category>.txt / .png      one instance (the --top highest averages)
    <run_dir>/<vm>/rollup/<category>.txt / .png      the VM-level instance

Every counter the capture carries is a category (latency, commands/s, MBytes/s ...).
Physical disks get the same treatment for every latency, IOPS and throughput counter,
under `devices/` (`devices/<category>.txt / .png`, `devices/<device>/<category>.txt / .png`),
so a counter both have (`Commands/sec`) never overwrites the VMDK chart. Before the
charts, `all` prints a coverage note: VMDKs that have only one latency direction,
missing IOPS counters (`Commands/sec`, `Reads/sec`, `Writes/sec`), missing read or
write throughput, and which physical disks are covered or skipped. A missing family is
named, never silently left out.
`--no-charts` gives the text only; `--format`, `--size`, `--width`/`--height` style the
images as for `category`. A category that fails to extract or render is logged and
skipped, nothing is written for it, the rest of the run finishes, a failure summary
goes to stderr and the exit status is 1.

`--only KIND=PATTERN` / `--exclude KIND=PATTERN` (`KIND` is `vm`, `vmdk`, `device` or
`category`; globs, case-insensitive, repeatable) restrict the whole run -- tables,
charts and device files -- to a subset, e.g.
`esxtop-viz all cap.csv run --only vm=web01 --only category='*MilliSec*'`. A filter that
matches nothing exits 2 with the closest names. `index.md` at the root of the run
directory links every chart (VMDK and `devices/`) and stats block and rolls
min/avg/max (and p50/p95/p99 with `--percentiles`) up per category.

Charts are drawn by a bounded pool of `spawn` worker processes: `--workers N`, else
`$ESXTOP_CHART_WORKERS`, else `min(4, CPUs)`, capped at 16 and at the number of
charts; `--workers 1` draws in-process. Each job carries only the lines it plots,
and at most two jobs per worker are in flight, so the pool adds a fixed memory cost
(one matplotlib import per worker), not one per category. A worker that dies is
replaced (up to 3 times) and its charts are reported as failures.

### Interactive HTML report

`esxtop-viz all CAPTURE.csv RUN_DIR --html` also writes `RUN_DIR/report.html`, one
self-contained file that opens from disk in any browser (no server) and is linked from
`index.md`; `esxtop-viz html CAPTURE.csv RUN_DIR` writes only that file. The PNG/SVG
output is unchanged and is still the default. It needs the optional `html` extra
(`pip install 'esxtop-visualizer[html]'`; only plotly's bundled plotly.js is used) and
fails with that hint, before doing any work, when plotly is missing.

- **By category** lists every VMDK category and device counter. Each opens with a zoomable,
  hoverable chart (the `--lines` highest-average instances, default 10) beside a sortable
  MIN/AVG/MAX/samples table of *every* instance; tick rows to add or remove lines.
- **By VM / device** is a tree VM -> VMDK, plus devices, showing all categories of the
  chosen VM, disk or device together. Charts are drawn when opened, so a run with
  hundreds of categories stays responsive.
- Reuses the run's one load and job selection: `--only`/`--exclude` apply, and `--top N`
  (default 20, 0 = all) is how many instances per category carry chart data (the table
  still lists all of them, and the by-VM view only shows instances that do).
- Size: plotly.js is inlined once (about 4.8 MB; `--html-cdn` links it instead for a
  file of a few hundred KB that then needs internet). A series longer than
  `--html-points N` (default 400) is shown as a min/max envelope - the capture is cut into
  `N/2` buckets that each keep their minimum and maximum, so spikes survive - and the
  report header says so; the table figures always use every sample.

`esxtop-viz serve CAPTURE.csv RUN_DIR` takes the same options as `html`, writes the same
file, then serves it on `http://127.0.0.1:8080/` until Ctrl-C. `--port N` changes the port
(0 = any free port; the URL is printed) and `--host H` the address. Only the report and
`/health` are served, never the capture or other files in `RUN_DIR`. There is no
authentication and the report contains VM and host names, so it listens on this machine
only by default; use `--host 0.0.0.0` (every interface) only on a trusted network or in a
container. To run it without installing Python, see
[Using Docker (Interactive HTML Report)](#using-docker-interactive-html-report).

### Percentiles, latency flags and CSV/JSON export

`stats` and `all` print MIN/AVG/MAX by default. Three opt-in flags give the
fuller view (virtual disks and physical disks alike):

```bash
esxtop-viz stats capture.csv run --scope both --percentiles   # COUNT, MIN, AVG, P50, P95, P99, MAX
esxtop-viz stats capture.csv run --thresholds                 # + WARN/CRIT flags (> 20 ms / > 50 ms)
esxtop-viz all   capture.csv run --warn-ms 10 --crit-ms 30 --threshold-stat p99
esxtop-viz all   capture.csv run --export csv,json            # writes run/summary.csv and run/summary.json
```

Percentiles interpolate linearly between closest ranks (NumPy's default) over
the numeric samples only. Flags apply to millisecond counters, compare
`--threshold-stat` (`avg`, `p50`, `p95` default, `p99`, `max`) against the
limits and mark a row `WARN !` or `CRIT !!` when it is *above* one. Any of
`--thresholds`, `--warn-ms`, `--crit-ms` or `--export` implies `--percentiles`.
`summary.csv` has one line per column (`scope,category,instance,column,count,min,
avg,max,p50,p95,p99,flag`); `summary.json` holds `{"thresholds": ..., "rows": [...]}`
with the same fields and `null` where a column has no numeric samples.

### One read of the capture per run

Reading the CSV is the slow step, so each command reads it as few times as it
can: `category` makes its chart and its table from one read; `stats`,
`describe` and the web report read every category, and for `--scope both` /
`all` / the web "both" every report, in one read, not one per category.
To keep memory bounded a run holds at most `ESXTOP_LOAD_MAX_CELLS` cells
(columns x rows, default 64 000 000: series are stored as 8-byte doubles, so
that is about 0.5 GB of samples and under about 1 GB peak for a 1 GB capture),
so a capture with more than that is read in `ceil(cells / budget)` reads
instead of one -- a 400 MB capture (about 55 million cells) is read once, a
1 GB capture (about 143 million) three times; raise the value when memory
allows, or lower it for a small container. Set
`ESXTOP_DEBUG_LOAD=1` to print how many reads a run made
(`[load] 1 data pass over capture.csv: ...`) on stderr. The short pass that
finds the capture's timestamps for the summary block is not counted.

## Library Usage

The package can also be used as a Python library:

```python
from esxtop_visualizer import (
    parse_csv_header,
    find_columns_by_pattern,
    extract_and_save,
    visualize,
)

# Parse CSV headers
columns = parse_csv_header("esxtop_batch.csv")
print(f"Found {len(columns)} columns")

# Find specific columns
write_latency_cols = find_columns_by_pattern("esxtop_batch.csv", r"scsi.*Write")
for col in write_latency_cols:
    print(f"Column {col.index}: {col.counter}")

# Extract time series data
extract_and_save("esxtop_batch.csv", column_index=51446)

# Visualize
visualize("col_51446.data", scale=100.0, output_file="chart.png", show=True)
```

## Project Structure

```
esxtop-batch-data-visualizer/
├── src/esxtop_visualizer/   # Core library modules
│   ├── parser.py            # CSV parsing
│   ├── extractor.py         # Data extraction
│   ├── reader.py            # Streaming, column-pruned CSV reader
│   ├── summary.py           # Capture overview (host, samples, time range)
│   ├── describe.py          # Describe reports (console, web, physical disk)
│   ├── report.py            # Per-run output directory layout
│   ├── serve.py             # HTTP server for report.html
│   ├── cli.py               # esxtop-viz command line
│   └── visualizer.py        # Plotting
├── scripts/                 # CLI tools
│   ├── esxtop-viz           # Runs the CLI from a checkout
│   ├── find_column_idx.py
│   ├── extract_column.py
│   ├── capture_overview.py  # Capture overview; --json for tools
│   ├── visualize_data.py
│   ├── describe_extop.sh    # Thin wrappers around esxtop-viz
│   ├── describe_extop_web.sh
│   └── describe_physical_disk.sh
├── legacy/bash/             # The old bash/awk reports (reference, parity tests)
├── templates/               # Web UI templates
│   └── index.html
├── tests/                   # Test suite
├── benchmarks/              # Capture generator, RSS/time measure, budgets
├── app.py                   # Flask web application
├── Dockerfile               # Docker build configuration
├── docker-compose.yml       # Docker Compose configuration (web UI)
├── docker-compose.report.yml # Docker Compose configuration (HTML report)
├── Makefile                 # Build automation
└── pyproject.toml           # Package configuration
```

## Development

### Running Tests

```sh
# Install dev dependencies
pip install -e ".[dev]"   # includes flask, so the web tests run
# (or just the web UI dependencies: pip install -e ".[web]")

# Run tests
pytest tests/ -v

# With coverage
pytest tests/ --cov=esxtop_visualizer --cov-report=html

# Nightly ~1 GB peak-RSS budget check (skipped by default)
ESXTOP_NIGHTLY=1 pytest -m nightly -s
```

Large captures: the reader streams the file and parses only the requested
columns. Benchmarks, the memory budget and how to run them are in
[benchmarks/README.md](benchmarks/README.md). Loads longer than a couple of
seconds print a progress line on stderr (`ESXTOP_PROGRESS=0` turns it off).

### Installing in Development Mode

```sh
pip install -e .
```

This allows you to import the package from anywhere while making live edits.



## Feature Roadmap

**Completed:**
- [x] Parse large CSV files exported by esxtop in batch mode
- [x] Extract column metadata (host, category, counter)
- [x] Filter by specific performance metrics (e.g., virtualdisk latency, device latency)
- [x] Generate time series data from a selected metric
- [x] Plot data with time on the X-axis and metric values on the Y-axis
- [x] Export charts as PNG for reporting
- [x] Module structure for library usage
- [x] Comprehensive test suite foundation
- [x] Makefile automation
- [x] Docker containerization with web interface
- [x] Physical Disk SCSI Device analysis (naa.*)
- [x] VMDK Read/Write latency summary tables
- [x] VMDK Read/Write IOPS (Commands/sec, Reads/sec, Writes/sec) stats and charts
- [x] Interactive HTML report from Docker (`make docker-serve`, `make docker-html`, `esxtop-viz serve`)

**Planned:**
- [ ] Latency threshold alerting - Highlight VMDKs/devices exceeding thresholds (e.g., >20ms warning, >50ms critical) with color-coded output
- [ ] Percentile statistics (P50/P95/P99) - Add percentile latency metrics to summary tables for better tail latency analysis
- [ ] CSV/JSON export of summary tables - Export latency summaries for Excel analysis or monitoring tool integration
- [ ] Multi-file comparison - Compare metrics between two esxtop captures (before/after analysis)
- [x] Interactive HTML report (`esxtop-viz all --html`, `esxtop-viz html`) - Generate standalone HTML with embedded Plotly charts for easy sharing
- [ ] Throughput analysis - Add KB/sec / KBps metrics alongside latency and IOPS
- [ ] REST API endpoints - Expand web interface with API for automation/CI integration
- [ ] Support multiple column extraction and chart overlay
- [ ] Expand test coverage with fixtures
