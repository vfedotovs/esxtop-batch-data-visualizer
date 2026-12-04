#!/bin/bash
set -euo pipefail

# Physical Disk SCSI Device Analysis Script
# Extracts and analyzes Physical Disk SCSI Device (naa.*) metrics
# Creates tables for Average Driver MilliSec/Read and Average Driver MilliSec/Write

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

# Render a physical-disk latency summary as a fixed-width table, worst first.
# Input columns: sort_key <TAB> min <TAB> avg <TAB> max <TAB> column <TAB> device <TAB> samples
# (the min is kept for the per-run report files; the table does not show it)
print_pdisk_table() {
  local title="$1"
  local data_file="$2"
  local rule="-------------------------------------------------------------------"

  echo
  echo -e "\033[1m${title}\033[0m"
  echo "$rule"
  printf "%-38s  %9s  %9s  %8s\n" "DEVICE" "AVG ms" "MAX ms" "COLUMN"
  echo "$rule"

  local rows=0
  local nodata=0
  while IFS=$'\t' read -r _sort_key _min avg max col device _samples; do
    [ -z "$device" ] && continue
    rows=$((rows + 1))
    printf "%-38s  %9s  %9s  %8s\n" "$device" "$avg" "$max" "$col"
    [ "$avg" = "n/a" ] && nodata=$((nodata + 1))
  done < <(sort -k1,1nr "$data_file")

  echo "$rule"
  printf "  %s devices" "$rows"
  [ "$nodata" -gt 0 ] && printf ", %s with no numeric samples" "$nodata"
  printf "\n"
}

echo -e "\n\033[1mPhysical Disk SCSI Device Analysis (naa.*)\033[0m"
echo "=========================================="

# ============================================================
# List all Physical Disk SCSI Devices (naa.60050*)
# ============================================================
echo -e "\nExtracting Physical Disk SCSI Device list (naa.*)..."

# Get unique naa.* devices from header
pdisk_list=$(head -n 1 "$input_file" | \
  tr ',' '\n' | \
  { grep -i "Physical Disk SCSI Device" || true; } | \
  { grep -i "naa\." || true; } | \
  sed -n 's/.*Physical Disk SCSI Device(\([^)]*\)).*/\1/p' | \
  sort -u)

if [[ -z "$pdisk_list" ]]; then
  die "no physical disk SCSI devices (naa.*) found in '$input_file'"
fi

pdisk_count=$(printf '%s\n' "$pdisk_list" | grep -c .)

echo -e "\n\033[1mPhysical Disk SCSI Devices Found: $pdisk_count\033[0m"
echo "------------------------------------------"
printf '%s\n' "$pdisk_list" | nl
echo "------------------------------------------"

# ============================================================
# PHYSICAL DISK READ LATENCY TABLE (Average Driver MilliSec/Read)
# ============================================================
echo -e "\n\n=========================================="
echo "Creating Physical Disk Read Latency Table..."
echo "=========================================="

pdisk_read_ids=$(mktemp)

# Find columns matching Physical Disk SCSI Device with naa.* and Average Driver MilliSec/Read
python3 "$SCRIPT_DIR/find_column_idx.py" "$input_file" | \
  { grep -E "Physical Disk SCSI Device.*naa\." || true; } | \
  { grep -E "Average Driver MilliSec/Read" || true; } > "$pdisk_read_ids"

pdisk_avg_rd_ms_index_count=$(wc -l < "$pdisk_read_ids" | tr -d ' ')
printf "Found %s physical disk read latency columns.\n" "$pdisk_avg_rd_ms_index_count"

if [ "$pdisk_avg_rd_ms_index_count" -eq 0 ]; then
  rm -f "$pdisk_read_ids"
  die "no matching columns for Physical Disk SCSI Device (naa.*) 'Average Driver MilliSec/Read' in '$input_file'"
fi

# Create arrays and mapping from column index to device name for READ
declare -A pdisk_by_col_read
pdisk_rd_col_numbers=()
while IFS= read -r line; do
  col_idx=$(printf '%s\n' "$line" | awk '{print $2}')
  # Extract device name from "Physical Disk SCSI Device(naa.60050...)"
  device_name=$(printf '%s\n' "$line" | sed -n 's/.*Physical Disk SCSI Device(\([^)]*\))\\Average.*/\1/p')
  if [ -n "$col_idx" ]; then
    pdisk_rd_col_numbers+=("$col_idx")
    if [ -n "$device_name" ]; then
      pdisk_by_col_read["$col_idx"]="$device_name"
    else
      pdisk_by_col_read["$col_idx"]="unknown_device"
    fi
  fi
done < "$pdisk_read_ids"


total_pdisk_read_files=${#pdisk_rd_col_numbers[@]}

# Extract all READ columns in a single pass and summarise them from the same
# pass. --no-save: a report-only run writes no per-column files.
echo "Extracting $total_pdisk_read_files columns in a single pass..."
tmp_stats_pdisk_read=$(mktemp)
python3 "$SCRIPT_DIR/extract_columns_batch.py" --quiet --no-save \
  --stats "$tmp_stats_pdisk_read" "$input_file" "${pdisk_rd_col_numbers[@]}"

# Attach the device name, which only this script knows, to each column's row.
tmp_summary_pdisk_read=$(mktemp)
while IFS=$'\t' read -r col_num sort_key min avg max samples; do
  [ -z "$col_num" ] && continue
  device_name="${pdisk_by_col_read[$col_num]:-unknown_device}"
  printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$sort_key" "$min" "$avg" "$max" "$col_num" "$device_name" "$samples" \
    >> "$tmp_summary_pdisk_read"
done < "$tmp_stats_pdisk_read"
rm -f "$tmp_stats_pdisk_read" "$pdisk_read_ids"

print_pdisk_table "PHYSICAL DISK READ LATENCY  (Average Driver MilliSec/Read)" "$tmp_summary_pdisk_read"
python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" \
  --kind device --category "Average Driver MilliSec/Read" --top "$report_top" \
  "$tmp_summary_pdisk_read" > /dev/null
rm -f "$tmp_summary_pdisk_read"

# ============================================================
# PHYSICAL DISK WRITE LATENCY TABLE (Average Driver MilliSec/Write)
# ============================================================
echo -e "\n\n=========================================="
echo "Creating Physical Disk Write Latency Table..."
echo "=========================================="

pdisk_write_ids=$(mktemp)

# Find columns matching Physical Disk SCSI Device with naa.* and Average Driver MilliSec/Write
python3 "$SCRIPT_DIR/find_column_idx.py" "$input_file" | \
  { grep -E "Physical Disk SCSI Device.*naa\." || true; } | \
  { grep -E "Average Driver MilliSec/Write" || true; } > "$pdisk_write_ids"

pdisk_avg_wr_ms_index_count=$(wc -l < "$pdisk_write_ids" | tr -d ' ')
printf "Found %s physical disk write latency columns.\n" "$pdisk_avg_wr_ms_index_count"

if [ "$pdisk_avg_wr_ms_index_count" -eq 0 ]; then
  rm -f "$pdisk_write_ids"
  die "no matching columns for Physical Disk SCSI Device (naa.*) 'Average Driver MilliSec/Write' in '$input_file'"
fi

# Create arrays and mapping from column index to device name for WRITE
declare -A pdisk_by_col_write
pdisk_wr_col_numbers=()
while IFS= read -r line; do
  col_idx=$(printf '%s\n' "$line" | awk '{print $2}')
  # Extract device name from "Physical Disk SCSI Device(naa.60050...)"
  device_name=$(printf '%s\n' "$line" | sed -n 's/.*Physical Disk SCSI Device(\([^)]*\))\\Average.*/\1/p')
  if [ -n "$col_idx" ]; then
    pdisk_wr_col_numbers+=("$col_idx")
    if [ -n "$device_name" ]; then
      pdisk_by_col_write["$col_idx"]="$device_name"
    else
      pdisk_by_col_write["$col_idx"]="unknown_device"
    fi
  fi
done < "$pdisk_write_ids"


total_pdisk_write_files=${#pdisk_wr_col_numbers[@]}

# Extract all WRITE columns in a single pass and summarise them from the same
# pass. --no-save: a report-only run writes no per-column files.
echo "Extracting $total_pdisk_write_files columns in a single pass..."
tmp_stats_pdisk_write=$(mktemp)
python3 "$SCRIPT_DIR/extract_columns_batch.py" --quiet --no-save \
  --stats "$tmp_stats_pdisk_write" "$input_file" "${pdisk_wr_col_numbers[@]}"

# Attach the device name, which only this script knows, to each column's row.
tmp_summary_pdisk_write=$(mktemp)
while IFS=$'\t' read -r col_num sort_key min avg max samples; do
  [ -z "$col_num" ] && continue
  device_name="${pdisk_by_col_write[$col_num]:-unknown_device}"
  printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$sort_key" "$min" "$avg" "$max" "$col_num" "$device_name" "$samples" \
    >> "$tmp_summary_pdisk_write"
done < "$tmp_stats_pdisk_write"
rm -f "$tmp_stats_pdisk_write" "$pdisk_write_ids"

print_pdisk_table "PHYSICAL DISK WRITE LATENCY  (Average Driver MilliSec/Write)" "$tmp_summary_pdisk_write"
python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" \
  --kind device --category "Average Driver MilliSec/Write" --top "$report_top" \
  "$tmp_summary_pdisk_write" > /dev/null
rm -f "$tmp_summary_pdisk_write"

echo -e "\n\033[1mPhysical Disk Analysis Complete!\033[0m"

report_files=$(python3 "$SCRIPT_DIR/write_category_report.py" --run-dir "$run_dir" --index --capture "$input_file")
printf '\nResults written to %s (%s files)\n' "$run_dir" "$report_files"
