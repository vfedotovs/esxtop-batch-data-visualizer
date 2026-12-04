"""
Capture overview for PDH-CSV esxtop batch exports.

``capture_overview(path)`` answers the questions the describe reports open
with: which host(s) the capture came from, how many samples it holds, when it
starts and ends, and how long it spans. It replaces four full-file
``cat | tr | grep/awk`` passes (plus GNU ``date`` arithmetic) in the describe
shell scripts with a single pass in Python.

Only the header and the timestamp column are read. Timestamps are parsed by
:func:`esxtop_visualizer.extractor.parse_timestamp`, so the overview accepts
exactly the formats the extractor does (US, fractional seconds, ISO 8601), and
all arithmetic is done on :class:`datetime` values: nothing depends on GNU
``date`` or the host locale, so ``08/12/2024`` is always 12 August.
"""

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .extractor import (
    NoSamplesError,
    SUPPORTED_TIMESTAMP_FORMATS,
    format_timestamp,
    parse_timestamp,
)


@dataclass
class CaptureOverview:
    """Headline facts about one esxtop batch capture.

    Attributes:
        hostnames: ESXi hostnames named in the header, in header order, each
            listed once (whitespace removed, as the old shell report did)
        sample_count: Number of data rows that carry a recognised timestamp
        first_timestamp: Timestamp of the first sample in the file
        last_timestamp: Timestamp of the last sample in the file
        first_text: ``first_timestamp`` as written in the file (unquoted)
        last_text: ``last_timestamp`` as written in the file (unquoted)
    """
    hostnames: List[str]
    sample_count: int
    first_timestamp: datetime
    last_timestamp: datetime
    first_text: str
    last_text: str

    @property
    def duration(self) -> timedelta:
        """Time from the first sample to the last."""
        return self.last_timestamp - self.first_timestamp

    @property
    def duration_seconds(self) -> float:
        """:attr:`duration` in seconds (fractional if the samples are)."""
        return self.duration.total_seconds()

    @property
    def sample_interval_seconds(self) -> Optional[float]:
        """Mean spacing between samples, or ``None`` with fewer than two."""
        if self.sample_count < 2:
            return None
        return self.duration_seconds / (self.sample_count - 1)

    def as_dict(self) -> Dict[str, Any]:
        """JSON-friendly view (timestamps in ``MM/DD/YYYY HH:MM:SS`` form)."""
        return {
            "hostnames": list(self.hostnames),
            "sample_count": self.sample_count,
            "first_timestamp": format_timestamp(self.first_timestamp),
            "last_timestamp": format_timestamp(self.last_timestamp),
            "first_text": self.first_text,
            "last_text": self.last_text,
            "duration_seconds": self.duration_seconds,
            "sample_interval_seconds": self.sample_interval_seconds,
        }


def _clean(cell: str) -> str:
    return cell.strip().strip('"').strip()


def _header_hostnames(header: List[str]) -> List[str]:
    """Distinct hostnames from ``\\\\host\\category\\counter`` header cells."""
    hosts: List[str] = []
    for cell in header:
        cell = _clean(cell)
        if not cell.startswith("\\\\"):
            continue
        host = "".join(cell.split("\\")[2].split())
        if host and host not in hosts:
            hosts.append(host)
    return hosts


def _row_timestamp(row: List[str]) -> Optional[datetime]:
    for cell in row:
        moment = parse_timestamp(cell)
        if moment is not None:
            return moment
    return None


def capture_overview(path: str) -> CaptureOverview:
    """Summarise an esxtop batch capture in one pass.

    Reads the header row for hostnames, then walks the data rows reading only
    the timestamp column. The timestamp column is located from the first row
    that has a recognised timestamp; a later row whose cell in that column is
    not a timestamp is still searched cell by cell, as the extractor does.

    Args:
        path: Path to the CSV file

    Returns:
        A :class:`CaptureOverview`

    Raises:
        FileNotFoundError: If the file doesn't exist
        ValueError: If the file is empty (no header row)
        NoSamplesError: If no row has a recognised timestamp (a ValueError)
    """
    try:
        handle = open(path, newline="", encoding="utf-8-sig")
    except FileNotFoundError:
        raise FileNotFoundError(f"CSV file '{path}' not found")

    with handle:
        header_line = handle.readline()
        if not header_line.strip():
            raise ValueError(f"'{path}' is empty: no header row found")
        header = next(csv.reader([header_line]))
        hostnames = _header_hostnames(header)

        ts_col: Optional[int] = None
        count = 0
        first: Optional[datetime] = None
        last: Optional[datetime] = None
        first_text = last_text = ""
        first_data_row: Optional[List[str]] = None

        for line in handle:
            if not line.strip():
                continue
            moment = None
            text = ""
            if ts_col is not None:
                # Fast path: split only as far as the timestamp column.
                cells = line.split(",", ts_col + 1)
                if len(cells) > ts_col:
                    text = _clean(cells[ts_col])
                    moment = parse_timestamp(text)
            if moment is None:
                row = next(csv.reader([line]))
                if first_data_row is None:
                    first_data_row = row
                for col, cell in enumerate(row):
                    moment = parse_timestamp(cell)
                    if moment is not None:
                        text = _clean(cell)
                        if ts_col is None:
                            ts_col = col
                        break
            if moment is None:
                continue

            count += 1
            if first is None:
                first, first_text = moment, text
            last, last_text = moment, text

    if first is None or last is None:
        message = (
            f"No data points found in '{path}': no row has a recognised "
            f"timestamp. Supported formats: "
            f"{'; '.join(SUPPORTED_TIMESTAMP_FORMATS)}."
        )
        if first_data_row:
            message += f" First cell of the first data row: {first_data_row[0]!r}."
        raise NoSamplesError(message)

    return CaptureOverview(hostnames, count, first, last, first_text, last_text)
