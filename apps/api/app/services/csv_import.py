"""CSV import with a dry-run mode.

Rows are validated with the same Pydantic models as the API, and matched to existing
records by their natural key (SKU or party code): existing rows are updated, new ones
created. If ANY row is invalid nothing is written, and the caller gets a per-row error
report to fix the file. Dry runs validate without writing.
"""

import csv
import io
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from app.schemas import ImportRowError

MAX_ROWS = 5000
TRUE = {"true", "yes", "y", "1"}
FALSE = {"false", "no", "n", "0"}


class CsvError(Exception):
    pass


def parse(raw: bytes) -> list[dict[str, str]]:
    try:
        content = raw.decode("utf-8-sig")  # Excel adds a BOM
    except UnicodeDecodeError:
        raise CsvError("File must be UTF-8 CSV (in Excel: Save As → CSV UTF-8)") from None
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise CsvError("The file is empty")
    rows = [
        {(k or "").strip().lower(): (val or "").strip() for k, val in row.items()} for row in reader
    ]
    if len(rows) > MAX_ROWS:
        raise CsvError(f"At most {MAX_ROWS} rows per import")
    return rows


def _coerce(row: dict[str, str], bool_fields: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, val in row.items():
        if val == "":
            continue
        if k in bool_fields and val.lower() in TRUE | FALSE:
            out[k] = val.lower() in TRUE
        else:
            out[k] = val
    return out


def validate_rows[M: BaseModel](
    rows: list[dict[str, str]],
    model: type[M],
    *,
    key: str,
    bool_fields: set[str],
) -> tuple[list[M], list[ImportRowError]]:
    valid: list[M] = []
    errors: list[ImportRowError] = []
    seen: dict[str, int] = {}
    for i, row in enumerate(rows, start=2):
        try:
            item = model.model_validate(_coerce(row, bool_fields))
        except ValidationError as e:
            errors.append(
                ImportRowError(
                    row=i,
                    key=row.get(key) or None,
                    errors=[
                        f"{'.'.join(str(p) for p in err['loc']) or 'row'}: {err['msg']}"
                        for err in e.errors()
                    ],
                )
            )
            continue
        k = str(getattr(item, key))
        if k in seen:
            errors.append(
                ImportRowError(row=i, key=k, errors=[f"duplicate {key}; also on row {seen[k]}"])
            )
            continue
        seen[k] = i
        valid.append(item)
    return valid, errors


def apply[M: BaseModel](
    items: list[M],
    *,
    key: str,
    existing: dict[str, Any],
    create: Callable[[M], None],
) -> tuple[int, int]:
    created = updated = 0
    for item in items:
        current = existing.get(str(getattr(item, key)))
        if current is None:
            create(item)
            created += 1
        else:
            for field, value in item.model_dump().items():
                setattr(current, field, value)
            if getattr(current, "deleted_at", None) is not None:
                current.deleted_at = None  # re-importing a deleted record restores it
            updated += 1
    return created, updated
