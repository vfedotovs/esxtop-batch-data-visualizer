#!/bin/bash
set -euo pipefail

# Resolve script directory for reliable Python script paths
SCRIPT_DIR="$(cd "$(dirname "$0")/../../scripts" && pwd)"

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

# Render one discovered counter as a fixed-width table, worst first.
#
# Input is the tab-separated scratch file built by the caller:
#   sort_key <TAB> min <TAB> avg <TAB> max <TAB> column <TAB> name <TAB> samples
#
# Rows are sorted by average descending, so the disk that needs attention is
# the first thing read rather than the last. MIN sits beside AVG and MAX
# because an average alone hides the shape of a series: a disk that idles and
# then spikes and one that is steadily mediocre average the same. A capture
# mixes VM-level rollups with the per-VMDK counters underneath them, and the
# two are easy to confuse when the numbers repeat, so SCOPE labels which is
# which. Units are left to the counter name in the title: the counters
# discovered in a capture are not all milliseconds.
print_counter_table() {
  local title="$1"
  local data_file="$2"
  local rule="--------------------------------------------------------------------------------"

  echo
  echo -e "\033[1m${title}\033[0m"
  echo "$rule"
  printf "%-5s  %-30s  %9s  %9s  %9s  %8s\n" \
    "SCOPE" "VMDK" "MIN" "AVG" "MAX" "COLUMN"
  echo "$rule"

  local rows=0
  local idle=0
  local nodata=0
  while IFS=$'\t' read -r _sort_key min avg max col name samples; do
    [ -z "$name" ] && continue
    rows=$((rows + 1))

    # "vm1:scsi0:0" is a single virtual disk; "vm1" is the rollup across them.
    local scope="vm"
    case "$name" in
      *:scsi*) scope="vmdk" ;;
    esac

    printf "%-5s  %-30s  %9s  %9s  %9s  %8s\n" \
      "$scope" "$name" "$min" "$avg" "$max" "$col"

    if [ "$avg" = "n/a" ]; then
      nodata=$((nodata + 1))
    elif [ "$samples" != "0" ] && [ "$max" = "0.0000" ]; then
      idle=$((idle + 1))
    fi
  done < <(sort -k1,1nr "$data_file")

  echo "$rule"
  printf "  %s columns" "$rows"
  [ "$idle" -gt 0 ] && printf ", %s idle (nothing recorded)" "$idle"
  [ "$nodata" -gt 0 ] && printf ", %s with no numeric samples" "$nodata"
  printf "\n"
}

# Get the first argument passed to the script
input_file="${1:-}"

# Check if file exists
if [[ ! -f "$input_file" ]]; then
  die "esxtop batch capture csv file '$input_file' is required!"
fi

# Check if file is empty
if [[ ! -s "$input_file" ]]; then
  die "The file '$input_file' is empty!"
fi

# Check if file is readable
if [[ ! -r "$input_file" ]]; then
  die "The file '$input_file' is not readable!"
fi

# Per-run output directory (layout: src/esxtop_visualizer/report.py). Second
# argument, else $ESXTOP_RUN_DIR, else a fresh <capture>_report_<time> directory
# in the current directory (created on the first write). Nothing else is written
# outside it.
run_dir="${2:-${ESXTOP_RUN_DIR:-}}"
if [[ -z "$run_dir" ]]; then
  run_dir="$(basename "${input_file%.*}")_report_$(date +%Y%m%d-%H%M%S)"
fi
report_top="${ESXTOP_REPORT_TOP:-20}"

echo "Reading capture summary..."

# One Python pass over the header and timestamp column (esxtop_visualizer.summary)
# gives hostname(s), sample count, first/last timestamp and duration, with no
# dependence on GNU date or the host locale. Output is key<TAB>value lines.
overview_hostname=""
overview_count=""
overview_first=""
overview_last=""
interval_sec=""
overview=$(python3 "$SCRIPT_DIR/capture_overview.py" "$input_file") || exit 1
while IFS=$'\t' read -r key value; do
  case "$key" in
    hostnames)        overview_hostname="$value" ;;
    sample_count)     overview_count="$value" ;;
    first_text)       overview_first="$value" ;;
    last_text)        overview_last="$value" ;;
    duration_seconds) interval_sec="$value" ;;
  esac
done <<< "$overview"

# Print

# The overview values are already trimmed and unquoted. Emoji are deliberately
# absent from the block below: they render double-width in a monospace console
# and knock every following column out of alignment.

# Humanise the interval alongside the raw seconds.
if [ "$interval_sec" -ge 60 ] 2>/dev/null; then
  interval_human=$(printf '%dm %ds' $((interval_sec / 60)) $((interval_sec % 60)))
  interval_display="${interval_sec} seconds (${interval_human})"
else
  interval_display="${interval_sec} seconds"
fi

echo
echo -e "\033[1mESXTOP BATCH MODE SUMMARY\033[0m"
echo "==================================================================="
printf "  %-18s : %s\n" "Hostname"        "$overview_hostname"
printf "  %-18s : %s\n" "Data points"     "$overview_count"
printf "  %-18s : %s\n" "First timestamp" "$overview_first"
printf "  %-18s : %s\n" "Last timestamp"  "$overview_last"
printf "  %-18s : %s\n" "Duration"        "$interval_display"
echo "==================================================================="


# Fail only when the header has no Virtual Disk columns at all. A capture
# may have per-VMDK scsi columns without VM-level rollups (or the reverse);
# an empty one of those two lists is not an error.
tmp_vdisk_raw=$(mktemp)
head -n 1 "$input_file" | \
  tr ',' '\n' | \
  nl | \
  tr -d " " | \
  awk -F "\\" '{print $4}' | \
  { grep VirtualDisk || true; } > "$tmp_vdisk_raw"
if [[ ! -s "$tmp_vdisk_raw" ]]; then
  rm -f "$tmp_vdisk_raw"
  die "no virtual machines found in '$input_file'"
fi

echo -e "\n\nVIRTUAL MACHINES ON HOST DURING CAPTURE\n-------------------------------------------------------------------"
{ grep -v scsi "$tmp_vdisk_raw" || true; } | uniq | nl

echo -e "\n\nVIRTUAL DISKS PER VM  (vm:scsiC:T)\n-------------------------------------------------------------------"
{ grep scsi "$tmp_vdisk_raw" || true; } | uniq | nl
rm -f "$tmp_vdisk_raw"


# echo "-- Extract naa/nvme/ etc/ devices on host"
# head -n 1 "$input_file" | \
#    tr ',' '\n' | \
#    nl | \
#    tr -d " " | \
#    awk -F "\\" '{print $4}' | \
#    grep PhysicalDiskSCSIDevice | \
#    uniq | \
#    nl

# Non-interactive web version - automatically continue with analysis

# ============================================================
# VM VMDK STAT CATEGORIES
#
# The counter set is whatever the capture's header carries: discovery walks
# every "Virtual Disk(<vm>[:<scsiC:T>])\<counter>" column and reports one
# table per distinct counter, so a capture with N counters gets N tables.
# ============================================================
categories_file=$(mktemp)
python3 "$SCRIPT_DIR/find_column_idx.py" "$input_file" --vmdk-categories > "$categories_file"

if [ ! -s "$categories_file" ]; then
  rm -f "$categories_file"
  printf 'Error: no VM VMDK categories found in '\''%s'\''.\n' "$input_file" >&2
  exit 1
fi

category_count=$(cut -f1 "$categories_file" | sort -u | wc -l | tr -d ' ')
printf "\n\nFound %s VM VMDK stat categories.\n" "$category_count"

while IFS= read -r counter; do
  # Column index -> instance name, for the counter being reported on.
  unset vmdk_by_col
  declare -A vmdk_by_col
  col_numbers=()
  while IFS=$'\t' read -r vmdk_name col_idx; do
    [ -z "$col_idx" ] && continue
    col_numbers+=("$col_idx")
    vmdk_by_col["$col_idx"]="${vmdk_name:-unknown_vmdk}"
  done < <(awk -F'\t' -v counter="$counter" '$1 == counter { print $2 "\t" $3 }' "$categories_file")

  if [ "${#col_numbers[@]}" -eq 0 ]; then
    rm -f "$categories_file"
    die "no matching columns for '$counter' in '$input_file'"
  fi

  # Extract all columns of this counter in a single pass (efficient for large
  # files) and summarise them from the same pass. The statistics come from
  # series_stats() in esxtop_visualizer.extractor, so the report and the Python
  # API agree on what a missing sample means: skipped, never read as zero.
  printf "\nExtracting %s %s columns in a single pass...\n" "${#col_numbers[@]}" "$counter"
  tmp_stats=$(mktemp)
  python3 "$SCRIPT_DIR/extract_columns_batch.py" --quiet --no-save --stats "$tmp_stats" \
    "$input_file" "${col_numbers[@]}"

  # Attach the instance name, which only this loop knows, to each column's row.
  tmp_summary=$(mktemp)
  while IFS=$'\t' read -r col_num sort_key min avg max samples; do
    [ -z "$col_num" ] && continue
    vmdk_name="${vmdk_by_col[$col_num]:-unknown_vmdk}"
    printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
      "$sort_key" "$min" "$avg" "$max" "$col_num" "$vmdk_name" "$samples" \
      >> "$tmp_summary"
  done < "$tmp_stats"
  rm -f "$tmp_stats"

  print_counter_table "$counter" "$tmp_summary"
  python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" \
    --category "$counter" --top "$report_top" "$tmp_summary" > /dev/null
  rm -f "$tmp_summary"
done < <(cut -f1 "$categories_file" | sort -u)

rm -f "$categories_file"

report_files=$(python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" --index --capture "$input_file")
printf '\nResults written to %s (%s files)\n' "$run_dir" "$report_files"
