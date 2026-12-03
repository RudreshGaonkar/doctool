import csv
from hashlib import sha256
import re
from pathlib import Path

from .cache import file_hash
from .lite.io import load_json, output_file, read_db


def word_counts(text):
    return {"words": len(re.findall(r"\b[^\W\d_]+\b", text)),
            "number_tokens": len(re.findall(r"\b\d+(?:[.,]\d+)*\b", text))}


def comparison(name, expected, actual, tolerance=0, severity="fail", location=None):
    ok = abs(expected - actual) <= tolerance
    return {"check": name, "expected": expected, "actual": actual, "tolerance": tolerance,
            "status": "pass" if ok else severity, "location": location or {}}


def report(checks, warnings):
    status = "pass"
    if any(check["status"] == "fail" for check in checks):
        status = "fail"
    elif warnings or any(check["status"] == "warn" for check in checks):
        status = "warn"
    return {"status": status, "checks": checks, "warnings": warnings}


def verify_output(out_dir, manifest):
    content = output_file(out_dir, "content.md").read_bytes().decode("utf-8")
    source = manifest["source_stats"]
    recorded = manifest["stats"]
    checks = []
    table_paths = sorted(output_file(out_dir, "tables").glob("table_*.csv"))
    image_paths = list(output_file(out_dir, "images").glob("fig_*"))
    if "tables" in source:
        checks.append(comparison("tables", source["tables"], len(table_paths)))
    if "images" in source:
        checks.append(comparison("images", source["images"], len(image_paths), severity="warn"))
    for table_id, count in source.get("table_cells", {}).items():
        table = output_file(out_dir, f"tables/{table_id}.csv")
        actual = 0
        if table.is_file():
            with table.open(encoding="utf-8", newline="") as stream:
                actual = sum(len(row) for row in csv.reader(stream))
        checks.append(comparison("table_cells", count, actual, location={"table": table_id}))
    with read_db(out_dir, "index.db") as db:
        for kind, name in (("p", "pages"), ("s", "slides"), ("sh", "sheets")):
            if name in source:
                count = db.execute("SELECT COUNT(*) FROM locations WHERE kind = ? LIMIT 1", (kind,)).fetchone()[0]
                marker_count = sum(1 for line in content.splitlines() if line.startswith(f"<!-- {kind}:"))
                checks.append(comparison(name, source[name], min(count, marker_count)))
        headings = db.execute("SELECT COUNT(*) FROM sections LIMIT 1").fetchone()[0]
        checks.append(comparison("outline_headings", recorded["headings"], headings))
        if "headings" in source and headings < source["headings"]:
            checks.append(comparison("source_headings", source["headings"], headings))
    if "sheet_stats" in source:
        from .sheets import quote
        with read_db(out_dir, "sheets.db") as db:
            for summary in manifest.get("sheets", []):
                name = summary["name"]
                original = source["sheet_stats"][name]
                for table_key, check in (("sql_table", "rows"), ("formulas_table", "formulas")):
                    table = quote(summary[table_key])
                    if check == "rows" and len(summary["columns"]) > 1999:
                        continue  # Sparse coordinate representation omits empty rows.
                    if check == "formulas" and len(summary["columns"]) <= 1999:
                        count = sum(db.execute(f"SELECT COUNT({quote(column)}) FROM {table}", ()).fetchone()[0]
                                    for column in summary["columns"])
                    else:
                        count = db.execute(f"SELECT COUNT(*) FROM {table}", ()).fetchone()[0]
                    checks.append(comparison(f"sheet_{check}", original[check], count, location={"sheet": name}))
                columns = db.execute(f"PRAGMA table_info({quote(summary['sql_table'])})").fetchall()
                if len(summary["columns"]) <= 1999:
                    checks.append(comparison("sheet_columns", original["columns"], len(columns) - 1,
                                             location={"sheet": name}))
    cleaned = re.sub(r"^<!-- (?:p|s|sh):.*? -->\s*$|\[table:table_\d+\]", "", content, flags=re.M)
    content_counts = word_counts(cleaned)
    for key, actual in content_counts.items():
        if key in source:
            tolerance = max(3, int(source[key] * .12))
            checks.append(comparison(key, source[key], actual, tolerance, "warn"))
    if source.get("code_block_hashes"):
        fences = re.compile(r"^(`{3,}|~{3,})[^\n]*\n(.*?)\n\1[ \t]*$", re.M | re.S)
        observed = [sha256(match[2].encode()).hexdigest() for match in fences.finditer(content)]
        expected = source["code_block_hashes"]
        checks.append(comparison("exact_code_blocks", len(expected),
                                 sum(value in observed for value in expected)))
    checks.append(comparison("content_sha256", int(manifest["content_sha256"], 16),
                             int(file_hash(output_file(out_dir, "content.md")), 16)))
    return report(checks, manifest["warnings"])


def verify(source, out_dir):
    manifest = load_json(out_dir, "manifest.json")
    source = Path(source)
    result = verify_output(out_dir, manifest)
    same_source = source.is_file() and file_hash(source) == manifest["source"]["sha256"]
    result["checks"].insert(0, comparison("source_sha256", 1, int(same_source)))
    return report(result["checks"], result["warnings"])
