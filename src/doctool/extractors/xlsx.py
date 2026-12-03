import json
import sqlite3
from contextlib import closing
from datetime import date, time, timedelta

from ..core.models import warning
from ..core.sheets import quote
from ..core.tables import table_markdown
from .base import Extraction


def _value(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return value


def _unique(value, used):
    name = value
    number = 2
    while name.casefold() in used:
        name = f"{value}_{number}"
        number += 1
    used.add(name.casefold())
    return name


def extract(path, out_dir, opts):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    output = Extraction(out_dir)
    book = load_workbook(path, data_only=False, keep_links=False)
    values = load_workbook(path, data_only=True, keep_links=False)
    formulas = 0
    sheet_stats = {}
    used_tables = {"_doctool_sheets"}
    with closing(sqlite3.connect(out_dir / "sheets.db")) as db, db:
        db.execute("CREATE TABLE _doctool_sheets (name TEXT PRIMARY KEY, summary TEXT)")
        for sheet in book.worksheets:
            output.marker("sh", sheet.title)
            output.add(f"# {sheet.title}")
            location = {"sheet": sheet.title}
            hidden = sheet.sheet_state != "visible"
            if hidden:
                output.result.warnings.append(warning("HIDDEN_SHEET", f"Sheet is {sheet.sheet_state}.", location, "low"))
            merges = sorted(map(str, sheet.merged_cells.ranges))
            if merges:
                output.result.warnings.append(warning("MERGED_CELLS", "Merged cell ranges are recorded.", location))
            used_columns = {"_row"}
            width = sheet.max_column
            # SQLite defaults to 2000 columns. Wide sheets use a coordinate table.
            wide = width > 1999
            columns = [_unique(str(sheet.cell(1, index).value or get_column_letter(index)), used_columns)
                       for index in range(1, width + 1)]
            names = {"sql_table": _unique(sheet.title, used_tables)}
            names["formulas_table"] = _unique(sheet.title + "__formulas", used_tables)
            columns_sql = ", ".join(map(quote, columns))
            schema = "_row INTEGER, column_number INTEGER, value" if wide else f"_row INTEGER PRIMARY KEY, {columns_sql}"
            for name in names.values():
                db.execute(f"CREATE TABLE {quote(name)} ({schema})")
            insert = ", ".join("?" for _ in range(3 if wide else width + 1))
            value_sql = f"INSERT INTO {quote(names['sql_table'])} VALUES ({insert})"
            formula_sql = f"INSERT INTO {quote(names['formulas_table'])} VALUES ({insert})"
            samples, comments, types = [], {}, [set() for _ in columns]
            sheet_formulas = missing = 0
            rows = 0 if sheet.max_row == 1 and all(sheet.cell(1, column).value is None for column in range(1, width + 1)) else sheet.max_row
            for row_number, row in enumerate(sheet.iter_rows(max_row=max(rows, 1)), 1):
                if not rows:
                    break
                row_values, row_formulas = [], []
                for index, cell in enumerate(row, 1):
                    if cell.comment:
                        comments[cell.coordinate] = {"author": cell.comment.author, "text": cell.comment.text}
                    formula = cell.value if cell.data_type == "f" else None
                    if formula is not None and not isinstance(formula, str):
                        formula = getattr(formula, "text", None) or json.dumps(vars(formula), default=str)
                    raw = values[sheet.title].cell(row_number, index).value if formula is not None else cell.value
                    if formula is not None:
                        sheet_formulas += 1
                        missing += raw is None
                    value = _value(raw)
                    if row_number > 1 and value is not None:
                        types[index - 1].add(type(value).__name__)
                    row_values.append(value)
                    row_formulas.append(formula)
                if wide:
                    db.executemany(value_sql, ((row_number, col, val) for col, val in enumerate(row_values, 1) if val is not None))
                    db.executemany(formula_sql, ((row_number, col, val) for col, val in enumerate(row_formulas, 1) if val is not None))
                else:
                    db.execute(value_sql, [row_number, *row_values])
                    if any(row_formulas):
                        db.execute(formula_sql, [row_number, *row_formulas])
                if len(samples) < (opts.sheet_row_limit + 1 if opts.as_markdown else 6):
                    samples.append(row_values)
            if wide:
                output.result.warnings.append(warning("WIDE_SHEET", "Data uses coordinate rows in SQLite.", location))
            if missing:
                output.result.warnings.append(warning("UNCACHED_FORMULAS", f"{missing} formulas have no cached value.", location))
            formulas += sheet_formulas
            sheet_stats[sheet.title] = {"rows": rows, "columns": width, "formulas": sheet_formulas}
            summary = {"name": sheet.title, "hidden": hidden, "visibility": sheet.sheet_state, "rows": rows,
                       "columns": columns, "dtypes": ["|".join(sorted(kinds)) or "null" for kinds in types],
                       "has_formulas": bool(sheet_formulas), "formula_count": sheet_formulas,
                       "sample_rows": samples[1:6], "merged_ranges": merges, "comments": comments,
                       "named_ranges": {name: definition.attr_text for name, definition in sheet.defined_names.items()},
                       **names}
            output.result.sheets.append(summary)
            db.execute("INSERT INTO _doctool_sheets VALUES (?, ?)", (sheet.title, json.dumps(summary, default=str)))
            output.add(f"{rows} rows, {width} columns, {sheet_formulas} formulas.")
            if opts.as_markdown:
                if rows <= opts.sheet_row_limit and not wide:
                    output.add(table_markdown([columns, *[[value if value is not None else "" for value in row]
                                                         for row in samples[1:]]]))
                else:
                    output.result.warnings.append(warning("SHEET_MARKDOWN_LIMIT",
                        "Sheet is too large for inline Markdown. Query SQLite instead.", location))
    if book.defined_names:
        output.add("## Workbook named ranges\n\n" + "\n".join(
            f"- {name}: {definition.attr_text}" for name, definition in book.defined_names.items()))
    chart_sheets = len(book.chartsheets)
    if chart_sheets:
        output.result.warnings.append(warning("CHART_SHEETS",
            f"{chart_sheets} chart-only sheets require a review in the source workbook."))
    book.close()
    values.close()
    return output.finish(sheets=len(sheet_stats) + chart_sheets, sheet_stats=sheet_stats, formulas=formulas)
