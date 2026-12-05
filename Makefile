# esxtop-batch-data-visualizer Makefile
# Variables - can be overridden on command line
CSV_FILE ?= esxtop_batch_data.csv
# Host capture analysed by the containerised report. Defaults to the same file
# every other target uses; override it per run with CSV=/path/to/capture.csv.
CSV ?= $(CSV_FILE)
# Where the host capture appears inside the container, and the tag built for it.
CONTAINER_CSV = /data/capture.csv
IMAGE ?= esxtop-analyzer:local
# Host directory that `make docker-html` writes report.html to.
REPORT_DIR ?= report
# Host port of `make docker-serve`, on 127.0.0.1 only.
PORT ?= 8080
# Compose command of `make up` / `make down` (the v2 plugin by default).
COMPOSE ?= docker compose
COL_ID ?= 51446
SEARCH_PATTERN ?= scsi.*Write
DATA_FILE = $(basename $(CSV_FILE))_col_$(COL_ID).data
SCALE ?= 1.0
# Chart polish (issue #46 / D16). FORMAT is png or svg; size is inches.
FORMAT ?= png
WIDTH ?= 12
HEIGHT ?= 6
# Optional override: SIZE=12x6 is passed as --size instead of WIDTH/HEIGHT.
SIZE ?=
OUTPUT ?= esxtop_col_$(COL_ID).$(FORMAT)
# 1 (default) draws min/max/avg reference lines; 0 disables them.
REFLINES ?= 1
# Per-run output directory of describe / describe-pdisk. Empty means a fresh
# <capture>_report_<time> directory in the current directory.
RUN_DIR ?=
# Category (VM VMDK counter) charted and summarised by `make category`, and
# the directory its PNG and stats text go to.
CATEGORY ?= Average MilliSec/Write
OUT_DIR ?= .
VENV_DIR = .venv
PYTHON = $(VENV_DIR)/bin/python3

.PHONY: help category describe describe-pdisk docker-stats docker-html docker-serve up down summarize find-column extract plot plot-save all full-run clean venv clean-venv

# Default target
help:
	@echo "esxtop-batch-data-visualizer Makefile"
	@echo ""
	@echo "Usage:"
	@echo "  make venv                                   - Set up Python virtual environment"
	@echo "  make describe CSV_FILE=<file> [RUN_DIR=<dir>]"
	@echo "                                              - Describe esxtop CSV file; results go to RUN_DIR"
	@echo "  make describe-pdisk CSV_FILE=<file> [RUN_DIR=<dir>]"
	@echo "                                              - Analyze Physical Disk SCSI Devices (naa.*)"
	@echo "  make category CSV_FILE=<file> CATEGORY=<name> [OUT_DIR=<dir>]"
	@echo "                    [FORMAT=png|svg] [WIDTH=<n> HEIGHT=<n>|SIZE=WxH]"
	@echo "                                              - Chart + MIN/AVG/MAX for one category, in one run"
	@echo "  make full-run CSV_FILE=<file> [RUN_DIR=<dir>] [FORMAT=png|svg] [WIDTH=<n> HEIGHT=<n>|SIZE=WxH]"
	@echo "                                              - Stats and a chart for every category; failures are skipped, exit 1"
	@echo "  make docker-stats CSV=<file>               - VM VMDK text stats, in the container"
	@echo "  make docker-html CSV=<file> [REPORT_DIR=<dir>]"
	@echo "                                              - Interactive report.html in REPORT_DIR, from the container"
	@echo "  make docker-serve CSV=<file> [PORT=<n>]    - Interactive report on http://localhost:PORT, until Ctrl-C"
	@echo "  make up [CSV=<file>] [PORT=<n>]            - Upload site on http://localhost:5000, in the background;"
	@echo "                                              with CSV also that capture's report on http://localhost:PORT"
	@echo "  make down                                  - Stop what make up started"
	@echo "  make summarize CSV_FILE=<file>             - Summarize categories and counters"
	@echo "  make find-column CSV_FILE=<file> SEARCH_PATTERN=<pattern>"
	@echo "                                              - Find column index by pattern"
	@echo "  make extract CSV_FILE=<file> COL_ID=<id>   - Extract time series data"
	@echo "  make plot DATA_FILE=<file> [SCALE=<n>] [WIDTH=<n> HEIGHT=<n>|SIZE=WxH]"
	@echo "                                              - Plot time series data (interactive)"
	@echo "  make plot-save DATA_FILE=<file> [SCALE=<n>] [FORMAT=png|svg] [OUTPUT=<file>]"
	@echo "                   [WIDTH=<n> HEIGHT=<n>|SIZE=WxH] [REFLINES=0]"
	@echo "                                              - Save chart (PNG by default, SVG with FORMAT=svg)"
	@echo "  make all CSV_FILE=<file> COL_ID=<id>       - Run extract and plot"
	@echo "  make clean                                 - Remove generated files"
	@echo "  make clean-venv                            - Remove virtual environment"
	@echo ""
	@echo "Example workflow:"
	@echo "  0. make venv  (first time setup)"
	@echo "  1. make describe CSV_FILE=esxtop_batch_data.csv"
	@echo "  2. make find-column CSV_FILE=esxtop_batch_data.csv SEARCH_PATTERN='scsi.*Write'"
	@echo "  3. make extract CSV_FILE=esxtop_batch_data.csv COL_ID=51446"
	@echo "  4. make plot DATA_FILE=esxtop_batch_data_col_51446.data"
	@echo "  5. make plot-save DATA_FILE=esxtop_batch_data_col_51446.data FORMAT=svg SIZE=12x6"
	@echo "  Or simply: make all CSV_FILE=esxtop_batch_data.csv COL_ID=51446"
	@echo ""
	@echo "Current settings:"
	@echo "  CSV_FILE=$(CSV_FILE)"
	@echo "  CSV=$(CSV)"
	@echo "  IMAGE=$(IMAGE)"
	@echo "  REPORT_DIR=$(REPORT_DIR)"
	@echo "  PORT=$(PORT)"
	@echo "  COL_ID=$(COL_ID)"
	@echo "  SEARCH_PATTERN=$(SEARCH_PATTERN)"
	@echo "  DATA_FILE=$(DATA_FILE)"
	@echo "  RUN_DIR=$(RUN_DIR)"
	@echo "  FORMAT=$(FORMAT)"
	@echo "  OUTPUT=$(OUTPUT)"
	@echo "  WIDTH=$(WIDTH) HEIGHT=$(HEIGHT) SIZE=$(SIZE)"
	@echo "  REFLINES=$(REFLINES)"

# Set up virtual environment using uv.
# find-column, extract, and plot depend on this target, and it is .PHONY, so
# it must be idempotent: a second `make venv` (or `make extract` after the
# first setup) must not fail just because $(VENV_DIR) already exists.
# `uv venv` without --allow-existing exits 1 in that case (uv 0.13+).
# When the venv is already present, skip creation so everyday targets stay
# offline and fast; `make venv` itself still refreshes dependencies.
venv:
	@if ! command -v uv >/dev/null 2>&1; then \
		echo "Error: uv is not installed. Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh"; \
		exit 1; \
	fi
	@if [ ! -x "$(PYTHON)" ]; then \
		echo "Setting up Python virtual environment using uv..."; \
		uv venv $(VENV_DIR); \
		uv pip install -r requirements.txt; \
		echo "Virtual environment created at $(VENV_DIR)"; \
		echo "Dependencies installed successfully!"; \
	elif [ "$(filter venv,$(MAKECMDGOALS))" = "venv" ]; then \
		echo "Refreshing dependencies in existing virtual environment at $(VENV_DIR)..."; \
		uv pip install -r requirements.txt; \
		echo "Dependencies installed successfully!"; \
	else \
		echo "Using existing virtual environment at $(VENV_DIR)"; \
	fi

# Step 2: Describe collected batch data from CSV file
describe:
	@echo "Describing esxtop batch data from $(CSV_FILE)..."
	./scripts/describe_extop.sh $(CSV_FILE) $(RUN_DIR)

# Analyze Physical Disk SCSI Devices (naa.*)
describe-pdisk: venv
	@echo "Analyzing Physical Disk SCSI Devices from $(CSV_FILE)..."
	./scripts/describe_physical_disk.sh $(CSV_FILE) $(RUN_DIR)

# One invocation: the time-series chart (<category>.png) and the MIN/AVG/MAX
# block (printed, and written to <category>.txt) for one VM VMDK category.
# `esxtop-viz list CAPTURE.csv --categories` shows the names.
category: venv
	@echo "Charting category '$(CATEGORY)' from $(CSV_FILE)..."
	./scripts/esxtop-viz category "$(CSV_FILE)" "$(CATEGORY)" --output-dir "$(OUT_DIR)" --format $(FORMAT) $(PLOT_SIZE_OPTS)

# Full run: stats and a chart for every VM VMDK category (plus physical-disk
# stats) in one per-run directory. A failing category is skipped and the
# target exits non-zero.
full-run: venv
	@echo "Full run of $(CSV_FILE)..."
	./scripts/esxtop-viz all "$(CSV_FILE)" $(RUN_DIR) --format $(FORMAT) $(PLOT_SIZE_OPTS)

# Run the container's VM VMDK text-stats report against a capture on the host.
#
# The CSV is bind-mounted read-only rather than copied into the image or pushed
# through the web UI, so a multi-gigabyte capture is never duplicated and the
# container cannot write back to it. Everything else runs inside the image, so
# this target works from a clean checkout with no `make venv` and no host-side
# matplotlib. The container's working directory is the writable scratch dir the
# image already creates: the report writes its per-run directory there, and
# /app is owned by root while the process runs as the unprivileged app user.
docker-stats:
	@test -f "$(CSV)" || { \
		echo "Error: esxtop capture '$(CSV)' does not exist on the host." >&2; \
		echo "Usage: make docker-stats CSV=/path/to/$(CSV_FILE)" >&2; \
		exit 1; \
	}
	docker build -t $(IMAGE) .
	docker run --rm \
		-v "$(abspath $(CSV)):$(CONTAINER_CSV):ro" \
		-w /tmp/esxtop_output \
		$(IMAGE) \
		bash /app/scripts/describe_extop_web.sh $(CONTAINER_CSV)

# Shell code shared by docker-html and docker-serve: sets csv to the absolute
# path of the capture and data to its path in the container, which keeps the
# file name because the report title shows it. This is done in the shell because
# $(abspath) and $(notdir) split a path at its spaces. The recipes use --mount
# because -v splits a path at its colons, as in a name with a time of day.
RESOLVE_CSV = csv="$(CSV)"; \
	case "$$csv" in /*) ;; *) csv="$$PWD/$$csv" ;; esac; \
	data="/data/$$(basename "$$csv")"

# Write the interactive report of a capture to REPORT_DIR/report.html.
#
# The container runs as the host user, so on Linux the file belongs to whoever
# ran make. REPORT_DIR is created here for the same reason.
docker-html:
	@test -f "$(CSV)" || { \
		echo "Error: esxtop capture '$(CSV)' does not exist on the host." >&2; \
		echo "Usage: make docker-html CSV=/path/to/$(CSV_FILE) [REPORT_DIR=report]" >&2; \
		exit 1; \
	}
	docker build -t $(IMAGE) .
	@mkdir -p -- "$(REPORT_DIR)"
	@$(RESOLVE_CSV); \
	out="$(REPORT_DIR)"; \
	case "$$out" in /*) ;; *) out="$$PWD/$$out" ;; esac; \
	docker run --rm \
		--user "$$(id -u):$$(id -g)" \
		--mount "type=bind,source=$$csv,target=$$data,readonly" \
		--mount "type=bind,source=$$out,target=/report" \
		$(IMAGE) \
		esxtop-viz html "$$data" /report
	@echo "Report: $(REPORT_DIR)/report.html"

# Generate the interactive report in the container and serve it until Ctrl-C.
#
# The server has no authentication, so it is published on loopback only. It
# listens on port 5000 in the container, where the image HEALTHCHECK looks.
# --init: without it the command is PID 1, which ignores the SIGTERM of
# `docker stop` while the report is still being generated (the server handles
# it later). exec: a SIGTERM sent to make reaches docker, not a shell that
# would leave the container running.
docker-serve:
	@test -f "$(CSV)" || { \
		echo "Error: esxtop capture '$(CSV)' does not exist on the host." >&2; \
		echo "Usage: make docker-serve CSV=/path/to/$(CSV_FILE) [PORT=8080]" >&2; \
		exit 1; \
	}
	docker build -t $(IMAGE) .
	@echo "Open http://localhost:$(PORT) once the report is generated (Ctrl-C to stop)."
	@$(RESOLVE_CSV); \
	exec docker run --rm --init \
		--memory 2g \
		--pids-limit 256 \
		-p "127.0.0.1:$(PORT):5000" \
		--mount "type=bind,source=$$csv,target=$$data,readonly" \
		$(IMAGE) \
		esxtop-viz serve "$$data" /tmp/esxtop_output/report --host 0.0.0.0 --port 5000

# Start the upload site (docker-compose.yml) in the background, built from this
# checkout, and wait until it is healthy. With CSV= on the command line (or in
# the environment) also serve that capture's interactive report
# (docker-compose.report.yml) on PORT. Both publish on 127.0.0.1 only. The
# default CSV of the other targets does not start the report server, so a plain
# `make up` needs no capture.
ifneq ($(filter command line environment environment override,$(origin CSV)),)
UP_REPORT = 1
endif

up:
ifdef UP_REPORT
	@test -f "$(CSV)" || { \
		echo "Error: esxtop capture '$(CSV)' does not exist on the host." >&2; \
		echo "Usage: make up [CSV=/path/to/$(CSV_FILE)] [PORT=8080]" >&2; \
		exit 1; \
	}
endif
	$(COMPOSE) up -d --build --wait
	@echo "Upload site: http://localhost:5000"
ifdef UP_REPORT
	@csv="$(CSV)"; case "$$csv" in /*) ;; *) csv="$$PWD/$$csv" ;; esac; \
	ESXTOP_CSV="$$csv" ESXTOP_REPORT_PORT="$(PORT)" \
		$(COMPOSE) -f docker-compose.report.yml up -d --build --wait
	@echo "Report of $(CSV): http://localhost:$(PORT)"
endif
	@echo "Stop with: make down"

# Stop and remove the containers of `make up`. The report server is stopped too
# when it runs; its compose file requires ESXTOP_CSV even for `down`, which
# does not read the file, so any path will do.
down:
	$(COMPOSE) down
	ESXTOP_CSV=/dev/null $(COMPOSE) -f docker-compose.report.yml down

# Summarize categories and counters
summarize: venv
	@echo "Summarizing categories and counters in $(CSV_FILE)..."
	$(PYTHON) ./scripts/summarize_columns.py $(CSV_FILE)

# Step 3: Extract data column index id of interest
find-column: venv
	@echo "Finding column index matching pattern: $(SEARCH_PATTERN)"
	$(PYTHON) ./scripts/find_column_idx.py $(CSV_FILE) | grep -E -B 4 "$(SEARCH_PATTERN)"

# Step 4: Extract time series data from the chosen column
extract: venv
	@echo "Extracting time series data from column $(COL_ID)..."
	$(PYTHON) scripts/extract_column.py $(CSV_FILE) $(COL_ID) $(DATA_FILE)
	@echo "Data saved to $(DATA_FILE)"

# Flags shared by plot / plot-save. SIZE, when set, overrides WIDTH/HEIGHT.
ifneq ($(SIZE),)
PLOT_SIZE_OPTS = --size $(SIZE)
else
PLOT_SIZE_OPTS = --width $(WIDTH) --height $(HEIGHT)
endif
ifeq ($(REFLINES),0)
PLOT_REF_OPTS = --no-reference-lines
else
PLOT_REF_OPTS =
endif

# Step 5: Plot the time series data (interactive)
plot: venv
	@echo "Plotting time series data from $(DATA_FILE)..."
	$(PYTHON) scripts/visualize_data.py $(DATA_FILE) --scale $(SCALE) $(PLOT_SIZE_OPTS) $(PLOT_REF_OPTS)

# Step 5 (alt): Save chart to PNG or SVG
plot-save: venv
	@echo "Saving chart from $(DATA_FILE) to $(OUTPUT) ($(FORMAT))..."
	$(PYTHON) scripts/visualize_data.py $(DATA_FILE) --scale $(SCALE) --output $(OUTPUT) --format $(FORMAT) --no-show $(PLOT_SIZE_OPTS) $(PLOT_REF_OPTS)

# Run extract and plot together
all: extract plot

# Cleanup generated files
clean:
	@echo "Cleaning up generated files..."
	@find . -maxdepth 1 -name "*.data" -type f -exec rm -v {} \;
	@find . -maxdepth 1 -name "*_col_*.png" -type f -exec rm -v {} \;
	@find . -maxdepth 1 -name "*_col_*.svg" -type f -exec rm -v {} \;
	@echo "Cleanup complete!"

# Remove virtual environment
clean-venv:
	@echo "Removing virtual environment..."
	@rm -rf $(VENV_DIR)
	@echo "Virtual environment removed!"
