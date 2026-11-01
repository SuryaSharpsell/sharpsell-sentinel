"""CSV export: the Test cases sheet only, UTF-8 with a BOM so Excel opens it with the right encoding."""
from __future__ import annotations

import csv
import io
from typing import Any

from app.exporters.columns import COLUMNS, row


def to_csv(cases: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([h for h, _ in COLUMNS])
    for c in cases:
        w.writerow(row(c))
    return buf.getvalue().encode("utf-8-sig")
