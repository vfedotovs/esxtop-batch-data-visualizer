# Large-capture benchmark (issue #62, backlog D9)

The extract path streams the capture one line at a time, splits each row only
as far as the last requested column, and stores samples as 8-byte doubles in
one `array('d')` shared by every column of an extraction
(`src/esxtop_visualizer/reader.py`). Before #62 every row went through `csv`
in full and each sample was a dict entry holding a boxed float, so memory grew
at roughly 12-17x the file size whenever many columns were read.

## How to run it

```sh
# 1. A synthetic capture (seeded, so the same arguments give the same bytes).
#    1,500 VMs = 34,517 columns, the width of a busy host.
python benchmarks/gen_capture.py /tmp/c400.csv --vms 1500 --rows 1560      # ~406 MB
python benchmarks/gen_capture.py /tmp/c1g.csv  --vms 1500 --size-mb 1024   # ~1 GB
python benchmarks/gen_capture.py /tmp/c40.csv  --vms 20   --rows 10000     # ~36 MB, tall

# 2. Peak RSS and wall time of any command (uses wait4's ru_maxrss, the same
#    number /usr/bin/time -v reports, so GNU time is not needed).
python benchmarks/measure.py -- esxtop-viz stats /tmp/c400.csv /tmp/run --no-color
python benchmarks/measure.py --json -- esxtop-viz category /tmp/c1g.csv "Average MilliSec/Write" -o /tmp/cat
```

## Budget (nightly check)

`tests/test_large_capture_rss.py` generates a ~1 GB, 34,517-column capture and
asserts peak RSS under these budgets. It is skipped in normal `pytest` runs
and runs nightly from `.github/workflows/nightly-perf.yml` (also runnable by
hand from the Actions tab):

| Run on the 1 GB capture                              | Budget   | Measured at #62 |
|------------------------------------------------------|----------|-----------------|
| Filtered extract, 3 columns (library)                | 256 MiB  | ~35-43 MiB      |
| `esxtop-viz category ... "Average MilliSec/Write"` (4,500 columns, chart + table) | 1024 MiB | ~298 MiB |

Both sit well under the PRD ceiling of about 1.5 GB for a filtered 1 GB run.
Locally:

```sh
ESXTOP_NIGHTLY=1 pytest -m nightly -s                          # ~25 s, ~1 GB of /tmp
ESXTOP_NIGHTLY=1 ESXTOP_NIGHTLY_SIZE_MB=200 pytest -m nightly -s  # quick check
```

## Baseline: before and after #62

Measured 2026-12-03 on the dev box (8 vCPU, 16 GB, Python 3.13). "Before" is
`origin/feat/chart-and-stats` at `b7178df`; "after" is this branch. Each cell
is wall time / peak RSS. Every stdout, stderr and run-directory file
(including the PNGs) was byte-identical before and after.

Captures: **wide41** = 41 MB, 34,517 columns x 150 rows;
**tall40** = 36 MB, 477 columns x 10,000 rows;
**big400** = 406 MB, 34,517 columns x 1,560 rows;
**1 GB** = 1,074 MB, 34,517 columns x 4,136 rows.

| Command | wide41 before | wide41 after | tall40 before | tall40 after | big400 before | big400 after |
|---|---|---|---|---|---|---|
| `describe --yes` | 7.2 s / 239 MB | 1.2 s / 68 MB | 6.6 s / 180 MB | 0.9 s / 30 MB | 82.5 s / 2,420 MB | 9.6 s / 197 MB |
| `stats` (VM VMDK) | 20.1 s / 230 MB | 3.4 s / 62 MB | 18.4 s / 180 MB | 2.6 s / 30 MB | 229.6 s / 2,410 MB | 29.6 s / 189 MB |
| `all` | 21.1 s / 230 MB | 4.0 s / 63 MB | 19.6 s / 180 MB | 3.1 s / 30 MB | 296.2 s / 2,410 MB | 35.8 s / 189 MB |
| `category "Average MilliSec/Write"` | 5.2 s / 181 MB | 1.4 s / 87 MB | 6.6 s / 225 MB | 3.5 s / 151 MB | 46.7 s / 1,274 MB | 5.4 s / 162 MB |
| extract 3 columns | 0.3 s / 35 MB | 0.2 s / 35 MB | 0.4 s / 21 MB | 0.3 s / 20 MB | 2.7 s / 35 MB | 1.5 s / 35 MB |
| extract every column | 22.0 s / 575 MB | 9.6 s / 74 MB | 23.2 s / 505 MB | 8.9 s / 56 MB | 250.5 s / 6,845 MB | 102.5 s / 443 MB |

1 GB capture: 3-column extract 7.1 s / 35 MB before, 4.3 s / 35 MB after;
`category` 134.6 s / 2,848 MB before, 13.9 s / 298 MB after.

`stats` and `all` still read the file once per counter (nine passes); sharing
one load across counters is issue #63.

## Progress

A load that runs longer than `ESXTOP_PROGRESS_AFTER` seconds (default 2)
prints `Reading NAME: NN% (x/y MB, Ts)` on stderr -- redrawn in place on a
terminal, one line every 5 s otherwise (the web app's log). `ESXTOP_PROGRESS=0`
turns it off.
