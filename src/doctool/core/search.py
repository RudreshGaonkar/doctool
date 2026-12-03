import json
import re

from .errors import ToolError
from .lite.io import read_db


def search(out_dir, query, limit=10, snippet_chars=200):
    if not 1 <= limit <= 100 or not 1 <= snippet_chars <= 1000:
        raise ToolError("invalid_limit", "Search limits are 100 hits and 1000 characters per snippet.")
    words = re.findall(r"\w+", query[:500])
    if not words:
        raise ToolError("invalid_query", "Provide a word or phrase to search for.")
    phrase = '"' + " ".join(words) + '"'
    with read_db(out_dir, "index.db") as db:
        hits = db.execute("SELECT section, location, snippet(chunks, 0, '', '', ' … ', 32) "
                          "FROM chunks WHERE chunks MATCH ? ORDER BY rank LIMIT ?", (phrase, limit))
        return [{"location": {"section_id": section, **json.loads(location)}, "snippet": text[:snippet_chars]}
                for section, location, text in hits]
