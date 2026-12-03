#!/bin/bash
set -euo pipefail

# Resolve script directory for reliable Python script paths
SCRIPT_DIR="$(cd "$(dirname "$0")/../../scripts" && pwd)"

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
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

echo "Extracting values for summary report...please wait"

echo "Reading capture overview (hostname, datapoint count, timestamps, interval)..."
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

echo -e "\n \033[1mESXTOP Batch Mode Summary Report\033[0m"
echo "=========================================="
echo   "🔹 Hostname                        : $overview_hostname"
printf "🔹 Data Point Count                : %d\n" "$overview_count"
printf "🔹 First Timestamp                 : %s\n" "$overview_first"
printf "🔹 Last  Timestamp                 : %s\n" "$overview_last"
printf "🕒 Time interval between timestamps: %s seconds\n"   "$interval_sec"
echo "=========================================="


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

echo -e "\n\n-- VM list that where on host during esxtop run"
{ grep -v scsi "$tmp_vdisk_raw" || true; } | uniq | nl

echo -e "\n\n-- scsiX:X (ONLY vmdk) list for each vm --"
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

echo -e "\n\nDo you wish to continue with summary table of average write latency at VM level? (y/n)\n"

read -rp "Your choice: " answer

case "$answer" in
  [Yy]* )
    echo "Continuing with script..."
    # place your script logic here
    ;;
  [Nn]* )
    echo "Exiting."
    exit 1
    ;;
  * )
    echo "Invalid input. Please enter y or n."
    exit 1
    ;;
esac

echo "Finding Average MilliSec/Write column indexes and SCSI names..."
vdisk_write_ids=$(mktemp)


python3 "$SCRIPT_DIR/find_column_idx.py" "$input_file" | grep -E "\Average MilliSec/Write" > "$vdisk_write_ids" || true

if [[ ! -s "$vdisk_write_ids" ]]; then
  rm -f "$vdisk_write_ids"
  die "no matching columns for 'Average MilliSec/Write' in '$input_file'"
fi

vdisk_avg_wr_ms_index_count=$(wc -l < "$vdisk_write_ids")
echo "Counting SCSI Write indexes..."
echo "Found SCSI Write index count: $vdisk_avg_wr_ms_index_count"


echo "Creating on disk datapiont files for each SCSI index..."

# Create arrays and mapping from column index to vmdk
declare -A vmdk_by_col
vdisk_wr_col_numbers=()
while IFS= read -r line; do
  col_idx=$(printf '%s\n' "$line" | awk '{print $2}')
  vmdk_name=$(printf '%s\n' "$line" | sed -n 's/.*Virtual Disk(\(.*\))\\Average.*/\1/p')
  if [ -n "$col_idx" ]; then
    vdisk_wr_col_numbers+=("$col_idx")
    if [ -n "$vmdk_name" ]; then
      vmdk_by_col["$col_idx"]="$vmdk_name"
    else
      vmdk_by_col["$col_idx"]="unknown_vmdk"
    fi
  fi
done < "$vdisk_write_ids"

echo -e "\n\n-- VMDK list aligned to column indices --"
for num in "${vdisk_wr_col_numbers[@]}"; do
  printf "Column %-8s  %s\n" "$num" "${vmdk_by_col[$num]}"
done
total_data_point_files=${#vdisk_wr_col_numbers[@]}

#   Extract all columns in a single pass (efficient for large files) and
#   summarise them from the same pass. --no-save: a report-only run writes no
#   per-column col_*.data / col_*.meta files.
echo "Started extracting data points based on index list..."
echo "Extracting $total_data_point_files columns in a single pass (efficient)..."
tmp_stats=$(mktemp)
python3 "$SCRIPT_DIR/extract_columns_batch.py" --quiet --no-save --stats "$tmp_stats" \
  "$input_file" "${vdisk_wr_col_numbers[@]}"
echo "Extraction complete!"


echo "Creating vdisk average and max write latency ms table for each vmdk (sorted by average)..."
tmp_summary=$(mktemp)
while IFS=$'\t' read -r col_num sort_key min avg max samples; do
  [ -z "$col_num" ] && continue
  vmdk_name="${vmdk_by_col[$col_num]:-unknown_vmdk}"
  printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$sort_key" "$min" "$avg" "$max" "$col_num" "$vmdk_name" "$samples" \
    >> "$tmp_summary"
done < "$tmp_stats"
rm -f "$tmp_stats" "$vdisk_write_ids"

echo -e "\n\033[1mSCSI Write Latency Summary (Average MilliSec/Write)\033[0m"
echo "=========================================="
# Ascending by average, columns with no numeric samples last.
while IFS=$'\t' read -r _sort_key _min avg_disp max_disp col vmdk _samples; do
  printf "VMDK: %s  Column: %s  Average: %s  Max: %s\n" "$vmdk" "$col" "$avg_disp" "$max_disp"
  if [ "$avg_disp" = "n/a" ]; then
    printf "Warning: no numeric samples in column %s\n" "$col"
  fi
done < <(sort -k1,1n "$tmp_summary" | awk -F'\t' '$2 == "n/a" { late = late $0 "\n"; next } { print } END { printf "%s", late }')
python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" \
  --category "Average MilliSec/Write" --top "$report_top" "$tmp_summary" > /dev/null
rm -f "$tmp_summary"

# ============================================================
# SCSI READ LATENCY TABLE (Average MilliSec/Read)
# ============================================================
echo -e "\n\n=========================================="
echo "Creating SCSI Read Latency Table..."
echo "=========================================="

echo "Finding Average MilliSec/Read column indexes and SCSI names..."
vdisk_read_ids=$(mktemp)

python3 "$SCRIPT_DIR/find_column_idx.py" "$input_file" | grep -E "\Average MilliSec/Read" > "$vdisk_read_ids" || true

if [[ ! -s "$vdisk_read_ids" ]]; then
  rm -f "$vdisk_read_ids"
  die "no matching columns for 'Average MilliSec/Read' in '$input_file'"
fi

vdisk_avg_rd_ms_index_count=$(wc -l < "$vdisk_read_ids")
echo "Counting SCSI Read indexes..."
echo "Found SCSI Read index count: $vdisk_avg_rd_ms_index_count"

echo "Creating on disk datapoint files for each SCSI Read index..."

# Create arrays and mapping from column index to vmdk for READ
declare -A vmdk_by_col_read
vdisk_rd_col_numbers=()
while IFS= read -r line; do
  col_idx=$(printf '%s\n' "$line" | awk '{print $2}')
  vmdk_name=$(printf '%s\n' "$line" | sed -n 's/.*Virtual Disk(\(.*\))\\Average.*/\1/p')
  if [ -n "$col_idx" ]; then
    vdisk_rd_col_numbers+=("$col_idx")
    if [ -n "$vmdk_name" ]; then
      vmdk_by_col_read["$col_idx"]="$vmdk_name"
    else
      vmdk_by_col_read["$col_idx"]="unknown_vmdk"
    fi
  fi
done < "$vdisk_read_ids"

echo -e "\n\n-- VMDK list aligned to column indices (Read) --"
for num in "${vdisk_rd_col_numbers[@]}"; do
  printf "Column %-8s  %s\n" "$num" "${vmdk_by_col_read[$num]}"
done
total_data_point_files_read=${#vdisk_rd_col_numbers[@]}

# Extract all READ columns in a single pass (efficient for large files) and
# summarise them from the same pass. --no-save: no per-column files are written.
echo "Started extracting Read data points based on index list..."
echo "Extracting $total_data_point_files_read columns in a single pass (efficient)..."
tmp_stats_read=$(mktemp)
python3 "$SCRIPT_DIR/extract_columns_batch.py" --quiet --no-save --stats "$tmp_stats_read" \
  "$input_file" "${vdisk_rd_col_numbers[@]}"
echo "Read extraction complete!"

echo "Creating vdisk average and max read latency ms table for each vmdk (sorted by average)..."
tmp_summary_read=$(mktemp)
while IFS=$'\t' read -r col_num sort_key min avg max samples; do
  [ -z "$col_num" ] && continue
  vmdk_name="${vmdk_by_col_read[$col_num]:-unknown_vmdk}"
  printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$sort_key" "$min" "$avg" "$max" "$col_num" "$vmdk_name" "$samples" \
    >> "$tmp_summary_read"
done < "$tmp_stats_read"
rm -f "$tmp_stats_read" "$vdisk_read_ids"

echo -e "\n\033[1mSCSI Read Latency Summary (Average MilliSec/Read)\033[0m"
echo "=========================================="
# Ascending by average, columns with no numeric samples last.
while IFS=$'\t' read -r _sort_key _min avg_disp max_disp col vmdk _samples; do
  printf "VMDK: %s  Column: %s  Average: %s  Max: %s\n" "$vmdk" "$col" "$avg_disp" "$max_disp"
  if [ "$avg_disp" = "n/a" ]; then
    printf "Warning: no numeric samples in column %s\n" "$col"
  fi
done < <(sort -k1,1n "$tmp_summary_read" | awk -F'\t' '$2 == "n/a" { late = late $0 "\n"; next } { print } END { printf "%s", late }')
python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" \
  --category "Average MilliSec/Read" --top "$report_top" "$tmp_summary_read" > /dev/null
rm -f "$tmp_summary_read"

report_files=$(python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" --index --capture "$input_file")
printf '\nResults written to %s (%s files)\n' "$run_dir" "$report_files"
