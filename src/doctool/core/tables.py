import csv
import io
import re

from .errors import ToolError
from .lite.io import output_file
from .lite.reader import token_budget
from .tokens import estimate_tokens


def table_markdown(rows):
    if not rows or not rows[0]:
        return ""
    def line(row):
        return "| " + " | ".join(str(cell).replace("\\", "\\\\").replace("|", "\\|")
                                 .replace("\r", "").replace("\n", "<br>") for cell in row) + " |\n"
    return line(rows[0]) + line(["---"] * len(rows[0])) + "".join(line(row) for row in rows[1:])


def write_tables(out_dir, tables):
    if tables:
        (out_dir / "tables").mkdir()
    counts = {}
    for index, rows in enumerate(tables, 1):
        table_id = f"table_{index:03}"
        with (out_dir / "tables" / f"{table_id}.csv").open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(rows)
        (out_dir / "tables" / f"{table_id}.md").write_text(table_markdown(rows), encoding="utf-8")
        counts[table_id] = sum(map(len, rows))
    return counts


def get_table(out_dir, table_id, fmt="csv", max_rows=200, max_tokens=4000, cursor=0):
    token_budget(max_tokens)
    if not re.fullmatch(r"table_\d+", table_id) or fmt not in ("csv", "md") or not 1 <= max_rows <= 1000 or cursor < 0:
        raise ToolError("invalid_table_request", "Use table_NNN, csv or md, and a row limit from 1 to 1000.")
    path = output_file(out_dir, f"tables/{table_id}.csv")
    if not path.is_file():
        raise ToolError("table_not_found", f"Unknown table: {table_id}", "Check the outline for table IDs.")
    rows = []
    truncated = False
    with path.open(encoding="utf-8", newline="") as stream:
        source = csv.reader(stream)
        header = next(source, None)
        pending = [header] if header is not None else []
        from itertools import chain, islice
        for row in islice(chain(pending, source), cursor, None):
            rows.append(row)
            sized = sum(sum(len(cell.encode()) + 5 for cell in item) for item in rows)
            if len(rows) > max_rows or sized > max_tokens * 3:
                rows.pop()
                truncated = True
                break
    if not rows and truncated:
        raise ToolError("read_budget_too_small", "Increase max_tokens to fit this table row.")
    buffer = io.StringIO()
    if fmt == "csv":
        csv.writer(buffer).writerows(rows)
    text = buffer.getvalue() if fmt == "csv" else table_markdown(rows)
    return {"text": text, "location": {"table": table_id, "row_start": cursor + 1},
            "estimated_tokens": estimate_tokens(text), "truncated": truncated,
            "next_cursor": cursor + len(rows) if truncated else None}
