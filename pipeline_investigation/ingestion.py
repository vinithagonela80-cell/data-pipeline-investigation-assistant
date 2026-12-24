"""Read bounded UTF-8 CSV checkpoints without modifying their inputs."""

import csv
import io
import re
from dataclasses import dataclass
from typing import BinaryIO

from .models import Checkpoint, CheckpointSummary


@dataclass(frozen=True, slots=True)
class CsvLimits:
    max_bytes: int = 5 * 1024 * 1024
    max_rows: int = 25_000
    max_columns: int = 50
    max_cells: int = 1_000_000
    max_field_chars: int = 16_384

    def __post_init__(self) -> None:
        limits = (self.max_bytes, self.max_rows, self.max_columns, self.max_cells, self.max_field_chars)
        if any(type(limit) is not int for limit in limits):
            raise ValueError("CSV limits must be integers.")
        if min(limits) < 0:
            raise ValueError("CSV limits must be nonnegative.")


class CsvValidationError(ValueError):
    """A checkpoint could not be read as a supported CSV."""


# The standard reader accepts bare quotes within unquoted fields even in strict
# mode. Check the CSV quoting grammar for records that contain quotes.
_FIELD = r'(?:[^",\r\n]*|"[^"]*(?:""[^"]*)*")'
_QUOTED_RECORD = re.compile(rf"{_FIELD}(?:,{_FIELD})*(?:\r\n|\r|\n)?")


def read_checkpoint(
    name: str, source: BinaryIO, *, limits: CsvLimits = CsvLimits()
) -> Checkpoint:
    """Read a binary stream from its current position. Leave ownership to the caller."""
    try:
        raw = bytearray()
        while len(raw) <= limits.max_bytes:
            chunk = source.read(min(65_536, limits.max_bytes + 1 - len(raw)))
            if chunk is None:
                raise CsvValidationError(f"{name}: CSV input did not reach end of stream.")
            if not chunk:
                break
            raw.extend(chunk)
    except OSError:
        raise CsvValidationError(f"{name}: could not read the CSV input.") from None

    if len(raw) > limits.max_bytes:
        raise CsvValidationError(f"{name}: CSV exceeds the {limits.max_bytes}-byte limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvValidationError(f"{name}: CSV must be UTF-8, optionally with a BOM.") from exc
    if "\x00" in text:
        raise CsvValidationError(f"{name}: CSV contains a NUL character.")

    stream = io.StringIO(text, newline="")
    reader = csv.reader(stream, strict=True)
    position = 0
    field_limit = min(limits.max_field_chars, csv.field_size_limit())
    columns: tuple[str, ...] = ()
    rows: list[tuple[str, ...]] = []
    try:
        for record in reader:
            line = reader.line_num
            end = stream.tell()
            original = text[position:end]
            position = end
            if len(record) > limits.max_columns:
                raise CsvValidationError(
                    f"{name}: CSV exceeds the {limits.max_columns}-column limit at line {line}."
                )
            if '"' in original and not _QUOTED_RECORD.fullmatch(original):
                raise CsvValidationError(f"{name}: malformed CSV quoting at line {line}.")
            if any(len(value) > field_limit for value in record):
                raise CsvValidationError(
                    f"{name}: a field at line {line} exceeds {field_limit} characters."
                )

            if not columns:
                if not record or any(not column.strip() for column in record):
                    raise CsvValidationError(f"{name}: CSV requires a header with nonblank names.")
                if len(record) != len(set(record)):
                    raise CsvValidationError(f"{name}: CSV header contains duplicate names.")
                columns = tuple(record)
                continue

            if len(record) != len(columns):
                raise CsvValidationError(
                    f"{name}: row ending at line {line} has {len(record)} fields"
                    f" but the header has {len(columns)}."
                )
            if len(rows) >= limits.max_rows:
                raise CsvValidationError(f"{name}: CSV exceeds the {limits.max_rows}-row limit.")
            if (len(rows) + 1) * len(columns) > limits.max_cells:
                raise CsvValidationError(f"{name}: CSV exceeds the {limits.max_cells}-cell limit.")
            rows.append(tuple(record))
    except csv.Error as exc:
        if str(exc).startswith("field larger than field limit"):
            raise CsvValidationError(
                f"{name}: a field near line {reader.line_num} exceeds {field_limit} characters."
            ) from None
        raise CsvValidationError(f"{name}: malformed CSV near line {reader.line_num}: {exc}.") from None

    if not columns:
        raise CsvValidationError(f"{name}: CSV requires a header with nonblank names.")
    null_counts = {
        column: sum(row[index] == "" for row in rows) for index, column in enumerate(columns)
    }
    return Checkpoint(CheckpointSummary(name, columns, len(rows), null_counts, len(raw)), tuple(rows))
