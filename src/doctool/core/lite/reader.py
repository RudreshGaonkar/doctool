from ..errors import ToolError
from ..tokens import estimate_tokens
from .io import output_file, read_db


def token_budget(max_tokens):
    if not isinstance(max_tokens, int) or not 1 <= max_tokens <= 20_000:
        raise ToolError("invalid_limit", "max_tokens must be between 1 and 20000.")
    return max_tokens


def read_range(out_dir, start, end, location, max_tokens, cursor):
    token_budget(max_tokens)
    if not 0 <= cursor <= end - start:
        raise ToolError("invalid_cursor", "Cursor is outside the requested range.")
    # Cursors are UTF-8 byte offsets relative to the start of the range.
    with output_file(out_dir, "content.md").open("rb") as stream:
        stream.seek(start + cursor)
        raw = stream.read(min(end - start - cursor, max_tokens * 3))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.reason != "unexpected end of data":
            raise ToolError("invalid_cursor", "Use a cursor returned by doctool.") from exc
        raw = raw[:exc.start]
        text = raw.decode("utf-8")
    if not raw and start + cursor < end:
        raise ToolError("read_budget_too_small", "Increase max_tokens to read the next character.")
    following = cursor + len(raw)
    truncated = start + following < end
    return {"text": text, "location": location, "estimated_tokens": estimate_tokens(text),
            "truncated": truncated, "next_cursor": following if truncated else None}


def read_section(out_dir, section, max_tokens=4000, cursor=0):
    with read_db(out_dir, "index.db") as db:
        entry = db.execute(
            "SELECT id, byte_start, byte_end, location FROM sections WHERE id = ? OR title = ? "
            "ORDER BY id != ? LIMIT 1", (section, section, section)).fetchone()
    if entry is None:
        raise ToolError("section_not_found", f"Unknown section: {section}", "Run outline to list sections.")
    import json
    section_id, start, end, location = entry
    return read_range(out_dir, start, end, {"section_id": section_id, **json.loads(location)},
                      max_tokens, cursor)


def read_pages(out_dir, start, end, max_tokens=4000, cursor=0):
    if not 1 <= start <= end:
        raise ToolError("invalid_pages", "Use a positive page range in ascending order.")
    with read_db(out_dir, "index.db") as db:
        span = db.execute(
            "SELECT MIN(byte_start), MAX(byte_end), COUNT(*) FROM locations "
            "WHERE kind = 'p' AND number BETWEEN ? AND ? LIMIT 1", (start, end)).fetchone()
    if span[2] != end - start + 1:
        raise ToolError("pages_not_found", "Page range is unavailable.", "Use outline and read_section.")
    return read_range(out_dir, span[0], span[1], {"page_start": start, "page_end": end},
                      max_tokens, cursor)
