"""
Time series data extraction module for esxtop CSV files.

This module extracts time series performance data from specific columns
in PDH-CSV format esxtop batch exports.
"""

import re
import sys
from array import array
from collections import OrderedDict
from datetime import datetime
from typing import (
    Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, TextIO, Tuple,
    Union,
)

from .reader import ColumnScanner, Progress, SampleTable, progress_enabled

# Timestamp formats esxtop batch exports are seen in (see parse_timestamp()).
# US format, optional fractional seconds:   10/03/2025 12:00:00[.123]
# ISO 8601, 'T' or space separator, optional seconds, fractional seconds and
# UTC offset:                               2025-10-03T12:00:00.123Z
_US_TIMESTAMP = re.compile(
    r'(?P<month>\d{1,2})/(?P<day>\d{1,2})/(?P<year>\d{4})[ T]'
    r'(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})'
    r'(?:[.,](?P<fraction>\d+))?'
)
_ISO_TIMESTAMP = re.compile(
    r'(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})[T ]'
    r'(?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})'
    r'(?:[.,](?P<fraction>\d+))?)?'
    r'(?:\s?(?:Z|[+-]\d{2}(?::?\d{2})?))?'
)

SUPPORTED_TIMESTAMP_FORMATS = (
    "MM/DD/YYYY HH:MM:SS[.fff]",
    "YYYY-MM-DD[T ]HH:MM[:SS[.fff]][Z|+HH:MM]",
)


def parse_timestamp(text: str) -> Optional[datetime]:
    """Parse an esxtop timestamp cell into a naive :class:`datetime`.

    Accepts the US format ``MM/DD/YYYY HH:MM:SS`` with or without fractional
    seconds, and ISO 8601 (``YYYY-MM-DDTHH:MM:SS``, ``T`` or space separator,
    seconds and fractional seconds optional, optional ``Z`` / UTC offset).
    Surrounding whitespace and quotes are ignored. An ISO UTC offset is
    accepted but dropped: the wall-clock time as written is kept, as for the
    US format.

    Returns ``None`` when ``text`` is not a timestamp (or is an impossible
    date such as month 13).
    """
    text = text.strip().strip('"').strip()
    if not text:
        return None

    match = _US_TIMESTAMP.fullmatch(text) or _ISO_TIMESTAMP.fullmatch(text)
    if match is None:
        return None

    parts = match.groupdict()
    fraction = parts.get('fraction') or ''
    microsecond = int((fraction + '000000')[:6]) if fraction else 0
    try:
        return datetime(
            int(parts['year']), int(parts['month']), int(parts['day']),
            int(parts['hour']), int(parts['minute']),
            int(parts.get('second') or 0), microsecond,
        )
    except ValueError:
        return None


def format_timestamp(moment: datetime) -> str:
    """Format ``moment`` as ``MM/DD/YYYY HH:MM:SS``, plus ``.ffffff`` if needed.

    This is the form written to ``.data`` files; :func:`parse_timestamp`
    reads it back.
    """
    text = moment.strftime("%m/%d/%Y %H:%M:%S")
    if moment.microsecond:
        text += ".%06d" % moment.microsecond
    return text


class NoSamplesError(ValueError):
    """Raised when an extraction finds no timestamped rows at all."""


class ColumnIndexError(ValueError):
    """Raised when a requested column index is outside the CSV's columns."""


class TimeSeriesData:
    """Represents extracted time series data with timestamp-value pairs.

    Samples are keyed by the *parsed* :class:`datetime`, so equivalent
    spellings of one instant (``12:00:00``, ``12:00:00.000``, ISO) share a key
    while distinct fractional-second samples stay distinct. Insertion order is
    kept. Iterating yields ``(timestamp_text, value)`` pairs, where the text is
    in the ``MM/DD/YYYY HH:MM:SS[.ffffff]`` form :func:`format_timestamp`
    writes.

    Storage is numeric (backlog D9): one column of a
    :class:`~esxtop_visualizer.reader.SampleTable`, i.e. 8-byte doubles over a
    timeline shared by every column of one extraction -- not a dict entry and a
    boxed float per sample. Missing samples read back as ``None``.

    Attributes:
        data: Ordered mapping of datetimes to values (built on access)
        duplicates: Number of points added whose timestamp was already present
            (the later value replaces the earlier one)
    """

    __slots__ = ("_table", "_column")

    def __init__(self, table: Optional[SampleTable] = None, column: int = 0):
        self._table = table if table is not None else SampleTable(1)
        self._column = column

    @property
    def duplicates(self) -> int:
        return self._table.duplicates

    def add_point(self, timestamp: Union[str, datetime],
                  value: Optional[float]) -> None:
        """Add a data point to the time series.

        Args:
            timestamp: A datetime, or a timestamp string in any format
                :func:`parse_timestamp` accepts
            value: Numeric value or None for missing data (a non-number,
                including a bool, is stored as missing)

        Raises:
            ValueError: If ``timestamp`` is a string that is not a timestamp
        """
        if isinstance(timestamp, str):
            parsed = parse_timestamp(timestamp)
            if parsed is None:
                raise ValueError(f"Unrecognised timestamp: {timestamp!r}")
            timestamp = parsed
        if self._table.width != 1:
            self._detach()
        self._table.add_values(timestamp, (value,))

    def _detach(self) -> None:
        """Copy this column out of a shared table before modifying it."""
        own = SampleTable(1)
        for moment, value in zip(self._table.timeline, self._values_or_none()):
            own.add_values(moment, (value,))
        own.duplicates = self._table.duplicates
        self._table, self._column = own, 0

    def timestamps(self) -> List[datetime]:
        """The timeline, in order (shared; do not modify)."""
        return self._table.timeline

    def values(self) -> array:
        """Samples as an ``array('d')`` in timeline order, NaN where missing."""
        return self._table.column_values(self._column)

    def _values_or_none(self) -> List[Optional[float]]:
        values = self.values().tolist()
        missing = self._table.column_missing(self._column)
        if missing is not None and any(missing):
            for pos, flag in enumerate(missing):
                if flag:
                    values[pos] = None
        return values

    def numeric_values(self) -> List[float]:
        """The present, non-NaN samples in order (see :func:`numeric_samples`)."""
        # A missing sample is stored as NaN, so dropping NaNs drops both.
        return [v for v in self.values().tolist() if v == v]

    @property
    def data(self) -> "OrderedDict[datetime, Optional[float]]":
        return OrderedDict(zip(self._table.timeline, self._values_or_none()))

    def __len__(self) -> int:
        """Return number of data points."""
        return len(self._table)

    def __iter__(self) -> Iterator[Tuple[str, Optional[float]]]:
        """Iterate over (timestamp text, value) pairs."""
        for moment, value in zip(self._table.timeline, self._values_or_none()):
            yield format_timestamp(moment), value

    def __repr__(self) -> str:
        return f"TimeSeriesData({len(self)} points)"


class SeriesStats(NamedTuple):
    """Minimum, maximum and mean of the numeric samples in a series."""

    minimum: float
    maximum: float
    average: float


def numeric_samples(series: Iterable[Any]) -> List[float]:
    """Return the numeric samples of ``series``, in order.

    Accepts a :class:`TimeSeriesData` (which iterates as ``(timestamp, value)``
    pairs), or any iterable of plain values. Missing samples -- the ``None``
    that :func:`extract_multiple_columns` yields for a blank or non-numeric
    cell -- are dropped rather than read as zero, as are NaNs and booleans.
    """
    if isinstance(series, TimeSeriesData):
        return series.numeric_values()

    values: List[float] = []

    for item in series:
        if isinstance(item, tuple) and len(item) == 2:
            item = item[1]
        # bool is an int subclass; a True in a sample column is not a 1.0.
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            continue
        value = float(item)
        if value != value:  # NaN
            continue
        values.append(value)

    return values


def series_stats(series: Iterable[Any]) -> Optional[SeriesStats]:
    """Compute min, max and average over the numeric samples of ``series``.

    Missing samples are excluded from all three statistics *and* from the
    sample count they are averaged over, so ``[None, 4.0, None, 6.0]`` reports
    min 4.0, max 6.0 and average 5.0 -- not 2.5, and not 0.0.

    Returns ``None`` for a series with no numeric samples at all, which callers
    report as "no data" rather than as a zero reading.

    Example:
        >>> series_stats([None, 4.0, None, 6.0])
        SeriesStats(minimum=4.0, maximum=6.0, average=5.0)
    """
    values = numeric_samples(series)
    if not values:
        return None

    return SeriesStats(min(values), max(values), sum(values) / len(values))


def _check_columns(header: List[str], column_indices: Iterable[int]) -> None:
    """Raise ColumnIndexError for an index outside the header's columns."""
    width = len(header)
    for col_idx in column_indices:
        if not 0 <= col_idx < width:
            raise ColumnIndexError(
                f"Column index {col_idx} is out of range: the CSV has "
                f"{width} columns (valid indices are 0 to {width - 1})"
            )


def _no_samples_error(filename: str, first_data_row: Optional[List[str]]) -> NoSamplesError:
    message = (
        f"No data points extracted from '{filename}': no row has a "
        f"recognised timestamp. Supported formats: "
        f"{'; '.join(SUPPORTED_TIMESTAMP_FORMATS)}."
    )
    if first_data_row:
        message += f" First cell of the first data row: {first_data_row[0]!r}."
    return NoSamplesError(message)


def extract_column_data(filename: str, column_index: int) -> TimeSeriesData:
    """Extract time series data from a specific CSV column.

    Scans CSV rows looking for timestamp cells, then extracts the corresponding
    value from the specified column index. Timestamps may be US format
    (``MM/DD/YYYY HH:MM:SS``, optionally with fractional seconds) or ISO 8601;
    see :func:`parse_timestamp`.

    Args:
        filename: Path to CSV file
        column_index: Zero-based column index to extract

    Returns:
        TimeSeriesData object containing timestamp-value pairs

    Raises:
        FileNotFoundError: If CSV file doesn't exist
        ColumnIndexError: If column_index is outside the CSV's columns
        NoSamplesError: If no row has a recognised timestamp
        ValueError: If CSV cannot be parsed (the two errors above are
            ValueError subclasses)

    Example:
        >>> data = extract_column_data("esxtop_batch.csv", 100)
        >>> print(f"Extracted {len(data)} data points")
    """
    return extract_multiple_columns(filename, [column_index])[column_index]


def save_time_series(time_series: TimeSeriesData, output_file: str) -> None:
    """Save time series data to a .data file.

    Output format: One line per data point in "timestamp: value" format.
    Missing values are written as "NaN".

    Args:
        time_series: TimeSeriesData object
        output_file: Path to output file

    Example:
        >>> data = extract_column_data("esxtop_batch.csv", 100)
        >>> save_time_series(data, "col_100.data")
    """
    with open(output_file, 'w') as out:
        for timestamp, value in time_series:
            if value is not None:
                out.write(f"{timestamp}: {value}\n")
            else:
                out.write(f"{timestamp}: NaN\n")


def save_metadata(column_title: str, output_file: str) -> None:
    """Save column metadata to companion .meta file.

    Creates a .meta file alongside the .data file with the human-friendly title.

    Args:
        column_title: Human-friendly column title
        output_file: Path to the .data file (will create .meta with same base name)

    Example:
        >>> save_metadata("VM:scsi0:2 - Average Write Latency", "col_100.data")
        # Creates col_100.meta with the title
    """
    import os
    base = os.path.splitext(output_file)[0]
    meta_file = f"{base}.meta"

    with open(meta_file, 'w') as f:
        f.write(column_title)


def extract_and_save(
    filename: str,
    column_index: int,
    output_file: Optional[str] = None,
    column_title: Optional[str] = None
) -> str:
    """Extract column data and save to file in one operation.

    This is a convenience function that combines extraction and saving.
    Optionally saves metadata for better chart titles.

    Args:
        filename: Path to CSV file
        column_index: Column index to extract
        output_file: Optional output filename (defaults to col_{index}.data)
        column_title: Optional human-friendly title (saved to .meta file)

    Returns:
        Path to the created output file

    Raises:
        FileNotFoundError: If CSV file doesn't exist
        ValueError: If CSV cannot be parsed

    Example:
        >>> output = extract_and_save("esxtop_batch.csv", 100,
        ...                           column_title="VM:scsi0:2 - Write Latency")
        >>> print(f"Saved to {output}")
        Saved to col_100.data
    """
    if output_file is None:
        output_file = f"col_{column_index}.data"

    time_series = extract_column_data(filename, column_index)
    save_time_series(time_series, output_file)

    # Save metadata if title provided
    if column_title:
        save_metadata(column_title, output_file)

    return output_file


def extract_multiple_columns(
    filename: str,
    column_indices: List[int],
    progress: Union[None, bool, TextIO] = None,
) -> Dict[int, TimeSeriesData]:
    """Extract time series data from multiple CSV columns in a single pass.

    This is much more efficient than calling extract_column_data multiple times
    for large files, as it only reads the CSV file once. The file is streamed
    line by line and only the requested columns are parsed (see
    :mod:`esxtop_visualizer.reader`), so memory grows with the samples asked
    for, not with the file.

    Args:
        filename: Path to CSV file
        column_indices: List of zero-based column indices to extract
        progress: Stream for the progress line shown once a load runs past
            ``$ESXTOP_PROGRESS_AFTER`` seconds (default 2); ``None`` = stderr
            unless ``ESXTOP_PROGRESS=0``; ``False`` = never

    Returns:
        Dictionary mapping column index to TimeSeriesData object

    Raises:
        FileNotFoundError: If CSV file doesn't exist
        ValueError: If CSV cannot be parsed

    Example:
        >>> results = extract_multiple_columns("esxtop_batch.csv", [100, 200, 300])
        >>> print(f"Extracted data for {len(results)} columns")
        >>> for col_idx, data in results.items():
        ...     print(f"Column {col_idx}: {len(data)} points")
    """
    wanted = list(OrderedDict.fromkeys(column_indices))
    table = SampleTable(len(wanted))
    if progress is None:
        progress = progress_enabled()
    reporter = None
    if progress:
        reporter = Progress(filename, stream=progress if progress is not True else None)
    scanner = ColumnScanner(
        filename, wanted, parse_timestamp,
        on_header=lambda header: _check_columns(header, wanted),
        progress=reporter,
    )

    try:
        for moment, cells in scanner:
            table.add_row(moment, cells)
    except FileNotFoundError:
        raise FileNotFoundError(f"CSV file '{filename}' not found")
    except ColumnIndexError:
        raise
    except Exception as e:
        raise ValueError(f"Error extracting data: {e}")

    if scanner.samples == 0:
        first = None if scanner.first_data_cell is None else [scanner.first_data_cell]
        raise _no_samples_error(filename, first)

    if scanner.short_rows and scanner.header:
        print(
            f"Warning: {scanner.short_rows} data row(s) in '{filename}' are shorter "
            f"than the header ({len(scanner.header)} columns); missing cells were "
            f"recorded as missing values.",
            file=sys.stderr,
        )

    return {idx: TimeSeriesData(table, j) for j, idx in enumerate(wanted)}


def save_extracted_columns(
    results: Dict[int, TimeSeriesData],
    output_dir: str = ".",
    column_titles: Optional[Dict[int, str]] = None
) -> List[str]:
    """Save already-extracted columns to ``col_{index}.data`` files.

    Split out of :func:`extract_and_save_batch` so a caller that also needs the
    samples -- to summarise them, say -- can read the CSV once and then save.

    Args:
        results: Mapping of column index to TimeSeriesData, as returned by
            :func:`extract_multiple_columns`
        output_dir: Directory to save output files (default: current directory)
        column_titles: Optional dict mapping column index to human-friendly title

    Returns:
        List of created output file paths
    """
    import os

    output_files = []
    for col_idx, time_series in results.items():
        output_file = os.path.join(output_dir, f"col_{col_idx}.data")
        save_time_series(time_series, output_file)
        output_files.append(output_file)

        # Save metadata if title provided
        if column_titles and col_idx in column_titles:
            save_metadata(column_titles[col_idx], output_file)

    return output_files


def extract_and_save_batch(
    filename: str,
    column_indices: List[int],
    output_dir: str = ".",
    column_titles: Optional[Dict[int, str]] = None
) -> List[str]:
    """Extract multiple columns and save each to a separate .data file.

    This function reads the CSV file once and extracts all specified columns,
    then saves each to col_{index}.data. Much more efficient than multiple
    individual extractions for large files.

    Args:
        filename: Path to CSV file
        column_indices: List of column indices to extract
        output_dir: Directory to save output files (default: current directory)
        column_titles: Optional dict mapping column index to human-friendly title

    Returns:
        List of created output file paths

    Raises:
        FileNotFoundError: If CSV file doesn't exist
        ValueError: If CSV cannot be parsed

    Example:
        >>> titles = {100: "VM1 - Write Latency", 200: "VM2 - Write Latency"}
        >>> files = extract_and_save_batch("esxtop_batch.csv", [100, 200], column_titles=titles)
        >>> print(f"Created {len(files)} files: {files}")
        Created 2 files: ['col_100.data', 'col_200.data']
    """
    results = extract_multiple_columns(filename, column_indices)
    return save_extracted_columns(results, output_dir, column_titles)
