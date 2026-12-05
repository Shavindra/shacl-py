"""Bounded, read-only previews for local delimited text files."""

import codecs
import csv
import io
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

BYTE_LIMIT = 256 * 1024
ROW_LIMIT = 250
COLUMN_LIMIT = 256
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


@dataclass
class Column:
    label: str
    index: int
    empty: bool
    constant: bool
    numeric: bool
    value: str


def cell_url(label, value):
    if label.casefold() == "doi" and re.fullmatch(r"10\.\d{4,9}/\S+", value):
        return "https://doi.org/" + value
    try:
        parts = urlsplit(value)
        if parts.scheme in ("https", "http") and parts.hostname:
            return value
    except ValueError:
        pass
    return None


def table_preview(path, base):
    suffix = path.suffix.casefold()
    if suffix not in (".csv", ".tsv") or not path.resolve().is_relative_to(base):
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(BYTE_LIMIT + 1)
        clipped = len(data) > BYTE_LIMIT
        raw = codecs.getincrementaldecoder("utf-8-sig")().decode(
            data[:BYTE_LIMIT], final=not clipped
        )
    except OSError, UnicodeError:
        return None
    if "\x00" in raw:
        return None
    result = {
        "raw": raw,
        "clipped": clipped,
        "partial": clipped,
        "rows": [],
        "columns": [],
    }
    stream = io.StringIO(raw, newline="")
    reader = csv.reader(
        stream, delimiter="\t" if suffix == ".tsv" else ",", strict=True
    )
    header = []
    rows = result["rows"]
    try:
        for row in reader:
            if clipped and stream.tell() == len(raw) and not raw.endswith(("\r", "\n")):
                break
            if not row:
                continue
            if not header:
                header = row
                if len(header) > COLUMN_LIMIT:
                    result["message"] = (
                        f"Table preview supports up to {COLUMN_LIMIT} columns."
                    )
                    return result
                continue
            if len(rows) == ROW_LIMIT:
                result["partial"] = True
                break
            if len(row) > len(header):
                result["message"] = (
                    "A row contains more fields than the header. Open Raw to inspect the file."
                )
                return result
            rows.append(row + [""] * (len(header) - len(row)))
    except csv.Error:
        if not (clipped and stream.tell() == len(raw)):
            result["message"] = (
                "Could not parse this table. Open Raw to inspect the file."
            )
            return result
    for i, label in enumerate(header):
        values = [r[i] for r in rows]
        populated = [v for v in values if v]
        result["columns"].append(
            Column(
                label or f"Column {i + 1}",
                i,
                bool(rows) and not populated,
                bool(populated) and len(set(values)) == 1,
                bool(populated) and all(NUMBER.fullmatch(v) for v in populated),
                populated[0] if populated else "",
            )
        )
    return result
