import re
from datetime import date, time
from math import isfinite

def clean(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float) and not isfinite(value):
        return None
    if not isinstance(value, str):
        return value
    value = value.strip()
    if not value:
        return None
    if re.fullmatch(r"-?(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d+)?%?", value):
        number = float(value.rstrip("%").replace(",", ""))
        if isfinite(number):
            return number / 100 if value.endswith("%") else number
    return value

def add_table(tables, rows, source):
    rows = list(rows)
    while rows and not any(value not in (None, "") for value in rows[0]):
        rows.pop(0)
    if len(rows) < 2:
        return
    size = max(map(len, rows))
    columns = []
    for i in range(size):
        label = str(rows[0][i] or "").strip() if i < len(rows[0]) else ""
        label = label or f"欄 {i+1}"
        unique = label
        n = 2
        while unique in columns:
            unique = f"{label} ({n})"
            n += 1
        columns.append(unique)
    tables.append({"columns": columns, "source": source,
                   "rows": [[clean(value) for value in row] + [None]*(size-len(row))
                            for row in rows[1:] if any(value not in (None, "") for value in row)]})
