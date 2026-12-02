import sqlite3
from contextlib import closing
from pathlib import Path

ROW_LIMIT = 10_000
TABLE_LIMIT = 30


def quote_identifier(name):
    return '"' + name.replace('"', '""') + '"'


def cell(value):
    if isinstance(value, bytes):
        return None
    return value


def run(request):
    uri = Path(request["path"]).resolve().as_uri() + "?mode=ro"
    tables, warnings = [], []
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        names = connection.execute(
            "SELECT name FROM pragma_table_list WHERE schema = 'main' AND type = 'table' "
            "AND name NOT GLOB 'sqlite_*' ORDER BY name LIMIT ?", (TABLE_LIMIT + 1,)
        ).fetchall()
        for (name,) in names[:TABLE_LIMIT]:
            cursor = connection.execute(f"SELECT * FROM {quote_identifier(name)} LIMIT ?", (ROW_LIMIT + 1,))
            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchall()
            if len(rows) > ROW_LIMIT:
                warnings.append(f"SQLite 表格 {name} 只載入前 {ROW_LIMIT} 筆資料")
            if any(isinstance(value, bytes) for row in rows[:ROW_LIMIT] for value in row):
                warnings.append(f"SQLite 表格 {name} 的二進位欄位以空值表示")
            tables.append({"source": f"SQLite 表格 {name}", "columns": columns,
                           "rows": [[cell(value) for value in row] for row in rows[:ROW_LIMIT]]})
    if len(names) > TABLE_LIMIT:
        warnings.append(f"只載入前 {TABLE_LIMIT} 個 SQLite 表格")
    return {"tables": tables, "text": [], "warnings": warnings}
