import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ..errors import ToolError


def output_file(out_dir, name):
    root = Path(out_dir).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ToolError("path_denied", "Output contains a link outside its folder.")
    return path


def load_json(out_dir, name, max_bytes=None):
    try:
        with output_file(out_dir, name).open("rb") as stream:
            raw = stream.read() if max_bytes is None else stream.read(max_bytes + 1)
        if max_bytes is not None and len(raw) > max_bytes:
            raise ToolError("index_too_large", f"{name} exceeds the MCP read limit.",
                            "Use the CLI for this index.")
        return json.loads(raw)
    except (OSError, ValueError) as exc:
        raise ToolError("index_unavailable", f"Cannot read {name}.", "Run convert again.") from exc


@contextmanager
def read_db(out_dir, name):
    try:
        db = sqlite3.connect(output_file(out_dir, name).as_uri() + "?mode=ro&immutable=1", uri=True)
    except sqlite3.Error as exc:
        raise ToolError("index_unavailable", f"Cannot open {name}.", "Run convert again.") from exc
    try:
        db.execute("PRAGMA cache_size = -128")
        db.execute("PRAGMA mmap_size = 0")
        db.execute("PRAGMA temp_store = FILE")
        db.execute("PRAGMA trusted_schema = OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
        calls = 0

        def budget():
            nonlocal calls
            calls += 1
            return int(calls > 1000)

        db.set_progress_handler(budget, 1000)
        yield db
    finally:
        db.close()
