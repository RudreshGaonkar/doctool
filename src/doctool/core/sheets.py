import json
import re
import sqlite3

from .errors import ToolError
from .lite.io import read_db
from .lite.reader import token_budget
from .tokens import estimate_tokens


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def sheet_entry(db, sheet):
    row = db.execute("SELECT summary FROM _doctool_sheets WHERE name = ? LIMIT 1", (sheet,)).fetchone()
    if row is None:
        raise ToolError("sheet_not_found", f"Unknown sheet: {sheet}", "Check info for available sheets.")
    return json.loads(row[0])


def describe_sheet(out_dir, sheet):
    with read_db(out_dir, "sheets.db") as db:
        return sheet_entry(db, sheet)


def query_sheet(out_dir, sheet, sql=None, filters=None, limit=100, max_tokens=4000, cursor=0):
    token_budget(max_tokens)
    if not 1 <= limit <= 1000 or not 0 <= cursor <= 1_000_000_000:
        raise ToolError("invalid_limit", "Use a row limit from 1 to 1000 and a valid cursor.")
    if sql and (not re.match(r"\s*SELECT\b", sql, re.I) or len(sql) > 8000 or filters):
        raise ToolError("invalid_sql", "Provide one SELECT statement or a filters object.")
    with read_db(out_dir, "sheets.db") as db:
        entry = sheet_entry(db, sheet)
        table, formulas = entry["sql_table"], entry["formulas_table"]
        columns = {column for other in (table, formulas)
                   for _, column, *_ in db.execute(f"PRAGMA table_info({quote(other)})")}
        values = []
        if sql is None:
            where = []
            for column, value in (filters or {}).items():
                if column not in columns or not isinstance(value, (str, int, float, type(None))):
                    raise ToolError("invalid_filter", f"Invalid filter for {column}.")
                where.append(f"{quote(column)} IS ?")
                values.append(value)
            sql = f"SELECT * FROM {quote(table)}" + (" WHERE " + " AND ".join(where) if where else "")
        elif sql.rstrip().endswith(";"):
            sql = sql.rstrip()[:-1]
        functions = {"abs", "avg", "coalesce", "count", "glob", "ifnull", "instr", "length", "like",
                     "lower", "ltrim", "max", "min", "nullif", "round", "rtrim", "substr", "sum",
                     "total", "trim", "typeof", "upper", "date", "datetime", "strftime"}

        def authorize(action, first, second, database, trigger):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ and database == "main" and first in (table, formulas):
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_FUNCTION and second in functions:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        db.set_authorizer(authorize)
        try:
            result = db.execute("SELECT * FROM (\n" + sql + "\n) LIMIT ? OFFSET ?",
                                [*values, limit + 1, cursor])
            headings = [column[0] for column in result.description]
            output = []
            size = estimate_tokens(json.dumps(headings, ensure_ascii=False))
            truncated = False
            if size > max_tokens:
                raise ToolError("read_budget_too_small", "Increase max_tokens to fit the column names.")
            for row in result:
                size += estimate_tokens(json.dumps(row, ensure_ascii=False, default=str)) + 1
                if len(output) == limit or size > max_tokens:
                    truncated = True
                    break
                output.append(row)
        except sqlite3.Error as exc:
            raise ToolError("invalid_sql", str(exc), "Use a bounded SELECT on the requested sheet.") from exc
    if not output and truncated:
        raise ToolError("read_budget_too_small", "Increase max_tokens to fit the next row.")
    return {"columns": headings, "rows": output, "location": {"sheet": sheet, "row_offset": cursor},
            "truncated": truncated, "next_cursor": cursor + len(output) if truncated else None}
