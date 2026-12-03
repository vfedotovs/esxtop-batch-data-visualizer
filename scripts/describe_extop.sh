#!/bin/bash
set -euo pipefail

# Resolve script directory for reliable Python script paths
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Timestamp cells, as one ERE: US "MM/DD/YYYY HH:MM:SS[.fff]" or ISO 8601
# "YYYY-MM-DD[T ]HH:MM[:SS[.fff]][Z|+HH:MM]", optionally quoted. Keep in step
# with parse_timestamp() in src/esxtop_visualizer/extractor.py.
TS_GREP_RE='^"?([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}[ T][0-9]{1,2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?|[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?[ ]?(Z|[+-][0-9]{2}(:?[0-9]{2})?)?)"?[[:space:]]*$'

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

# Prefer the active venv (VIRTUAL_ENV) or a repo-local .venv, matching
# Makefile $(PYTHON), so Docker and host venvs agree.
if [[ -n "${VIRTUAL_ENV:-}" && -x "${VIRTUAL_ENV}/bin/python3" ]]; then
  PYTHON="${VIRTUAL_ENV}/bin/python3"
elif [[ -x "$SCRIPT_DIR/../.venv/bin/python3" ]]; then
  PYTHON="$SCRIPT_DIR/../.venv/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  die "python3 is required"
fi

# Unix time of a timestamp cell, parsed by the same code the extractor uses so
# every accepted format works on Linux and macOS alike.
timestamp_epoch() {
  PYTHONPATH="$SCRIPT_DIR/../src${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON" -c '
import sys
from datetime import datetime
from esxtop_visualizer.extractor import parse_timestamp
moment = parse_timestamp(sys.argv[1])
if moment is None:
    sys.exit(1)
print(int((moment - datetime(1970, 1, 1)).total_seconds()))
' "$1"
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

echo "Extracting values for summary report...please wait"

echo "Extracting hostname..."
# echo "-- esxtop batch capture was run on ESXi hostname: --"
hostname=$(tr ',' '\n' < "$input_file" | tr -d " "  | awk -F "\\" '{print $3}' | uniq | tr '\n' ' ')


echo "Extracting datapoint count..."
# echo "-- Extract batchmode collected datapoint iteration count --"
timestamps=$(tr ',' '\n' < "$input_file" | grep -E "$TS_GREP_RE" || true)
if [[ -z "$timestamps" ]]; then
  die "no data points found in '$input_file': no cell is a recognised timestamp (MM/DD/YYYY HH:MM:SS[.fff] or ISO 8601)."
fi
iteration_count=$(printf '%s\n' "$timestamps" | wc -l)

echo "Extracting first timestamp..."
# echo "-- Extract batchmode range interval first 3 data points --"
# Parameter expansion, not `head`: with pipefail, `printf | head -n 1` exits
# 141 (SIGPIPE) once the timestamp list no longer fits in the pipe buffer.
first_ts="${timestamps%%$'\n'*}"

echo "Extracting last timestamp..."
# echo "-- Extract batchmode range interval last  3 data points --"
last_ts="${timestamps##*$'\n'}"

echo "Calculating time interval between first and last timestamps..."
clean_first_ts=$(echo "$first_ts" | tr -d '"')
clean_last_ts=$(echo "$last_ts" | tr -d '"')


# Convert to Unix timestamps
first_epoch=$(timestamp_epoch "$clean_first_ts")
last_epoch=$(timestamp_epoch "$clean_last_ts")


# Calculate the difference
interval_sec=$((last_epoch - first_epoch))

# Print

echo -e "\n \033[1mESXTOP Batch Mode Summary Report\033[0m"
echo "=========================================="
echo   "🔹 Hostname                        : $hostname"
printf "🔹 Data Point Count                : %d\n" "$iteration_count"
printf "🔹 First Timestamp                 : %s\n" "$first_ts"
printf "🔹 Last  Timestamp                 : %s\n" "$last_ts"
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

echo "Creating file vdisk_avg_ms_write__all_col_ids with indexes and SCSI names..."
rm -f "vdisk_avg_ms_write__all_col_ids"


"$PYTHON" "$SCRIPT_DIR/find_column_idx.py" "$input_file" | grep -E "\Average MilliSec/Write" > vdisk_avg_ms_write__all_col_ids || true

if [[ ! -s "vdisk_avg_ms_write__all_col_ids" ]]; then
  die "no matching columns for 'Average MilliSec/Write' in '$input_file'"
fi

vdisk_avg_wr_ms_index_count=$(wc -l < "vdisk_avg_ms_write__all_col_ids")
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
done < vdisk_avg_ms_write__all_col_ids

echo -e "\n\n-- VMDK list aligned to column indices --"
for num in "${vdisk_wr_col_numbers[@]}"; do
  printf "Column %-8s  %s\n" "$num" "${vmdk_by_col[$num]}"
done
total_data_point_files=${#vdisk_wr_col_numbers[@]}
generated_files=()

#   Extract all columns in a single pass (efficient for large files)
echo "Started extracting data points based on index list..."
echo "Extracting $total_data_point_files columns in a single pass (efficient)..."
"$PYTHON" "$SCRIPT_DIR/extract_columns_batch.py" "$input_file" "${vdisk_wr_col_numbers[@]}"

# Build generated_files array
for num in "${vdisk_wr_col_numbers[@]}"; do
  generated_files+=("col_${num}.data")
done
echo "Extraction complete!"


echo "Creating vdisk average and max write latency ms table for each vmdk (sorted by average)..."
tmp_summary=$(mktemp)
for file in "${generated_files[@]}"; do
  col_num=$(printf '%s\n' "$file" | sed -n 's/.*col_\([0-9][0-9]*\)\.data/\1/p')
  vmdk_name="${vmdk_by_col[$col_num]:-unknown_vmdk}"
  awk '
    $3 ~ /^-?[0-9]+(\.[0-9]+)?$/ {
      sum += $3
      if (!seen || $3 > max) { max = $3; seen = 1 }
      n++
    }
    END {
      if (n > 0) {
        avg = sum/n
        printf "%.10f\t%.4f\t%.4f\t%s\t%s\n", avg, avg, max, FILENAME, vmdk
      } else {
        printf "9999999999\tNaN\tNaN\t%s\t%s\n", FILENAME, vmdk
      }
    }
  ' vmdk="$vmdk_name" "$file" >> "$tmp_summary"
done

echo -e "\n\033[1mSCSI Write Latency Summary (Average MilliSec/Write)\033[0m"
echo "=========================================="
while IFS=$'\t' read -r _avg_num avg_disp max_disp file vmdk; do
  printf "VMDK: %s  File: %s  Average: %s  Max: %s\n" "$vmdk" "$file" "$avg_disp" "$max_disp"
  if [ "$avg_disp" = "NaN" ]; then
    printf "Warning: no numeric samples in %s\n" "$file"
  fi
done < <(sort -k1,1n "$tmp_summary")
rm -f "$tmp_summary"

# ============================================================
# SCSI READ LATENCY TABLE (Average MilliSec/Read)
# ============================================================
echo -e "\n\n=========================================="
echo "Creating SCSI Read Latency Table..."
echo "=========================================="

echo "Creating file vdisk_avg_ms_read__all_col_ids with indexes and SCSI names..."
rm -f "vdisk_avg_ms_read__all_col_ids"

"$PYTHON" "$SCRIPT_DIR/find_column_idx.py" "$input_file" | grep -E "\Average MilliSec/Read" > vdisk_avg_ms_read__all_col_ids || true

if [[ ! -s "vdisk_avg_ms_read__all_col_ids" ]]; then
  die "no matching columns for 'Average MilliSec/Read' in '$input_file'"
fi

vdisk_avg_rd_ms_index_count=$(wc -l < "vdisk_avg_ms_read__all_col_ids")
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
done < vdisk_avg_ms_read__all_col_ids

echo -e "\n\n-- VMDK list aligned to column indices (Read) --"
for num in "${vdisk_rd_col_numbers[@]}"; do
  printf "Column %-8s  %s\n" "$num" "${vmdk_by_col_read[$num]}"
done
total_data_point_files_read=${#vdisk_rd_col_numbers[@]}
generated_files_read=()

# Extract all READ columns in a single pass (efficient for large files)
echo "Started extracting Read data points based on index list..."
echo "Extracting $total_data_point_files_read columns in a single pass (efficient)..."
"$PYTHON" "$SCRIPT_DIR/extract_columns_batch.py" "$input_file" "${vdisk_rd_col_numbers[@]}"

# Build generated_files_read array
for num in "${vdisk_rd_col_numbers[@]}"; do
  generated_files_read+=("col_${num}.data")
done
echo "Read extraction complete!"

echo "Creating vdisk average and max read latency ms table for each vmdk (sorted by average)..."
tmp_summary_read=$(mktemp)
for file in "${generated_files_read[@]}"; do
  col_num=$(printf '%s\n' "$file" | sed -n 's/.*col_\([0-9][0-9]*\)\.data/\1/p')
  vmdk_name="${vmdk_by_col_read[$col_num]:-unknown_vmdk}"
  awk '
    $3 ~ /^-?[0-9]+(\.[0-9]+)?$/ {
      sum += $3
      if (!seen || $3 > max) { max = $3; seen = 1 }
      n++
    }
    END {
      if (n > 0) {
        avg = sum/n
        printf "%.10f\t%.4f\t%.4f\t%s\t%s\n", avg, avg, max, FILENAME, vmdk
      } else {
        printf "9999999999\tNaN\tNaN\t%s\t%s\n", FILENAME, vmdk
      }
    }
  ' vmdk="$vmdk_name" "$file" >> "$tmp_summary_read"
done

echo -e "\n\033[1mSCSI Read Latency Summary (Average MilliSec/Read)\033[0m"
echo "=========================================="
while IFS=$'\t' read -r _avg_num avg_disp max_disp file vmdk; do
  printf "VMDK: %s  File: %s  Average: %s  Max: %s\n" "$vmdk" "$file" "$avg_disp" "$max_disp"
  if [ "$avg_disp" = "NaN" ]; then
    printf "Warning: no numeric samples in %s\n" "$file"
  fi
done < <(sort -k1,1n "$tmp_summary_read")
rm -f "$tmp_summary_read"
