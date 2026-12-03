import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing

from .tokens import estimate_tokens
from .lite.io import read_db

HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:[.)])?\s+")
MARKER = re.compile(r"^<!-- (p|s|sh):(.+?) -->\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
TABLE = re.compile(r"\[table:([^\]]+)\]")
DEFAULT_IDS = [r"FR-\d+", r"NFR-\d+", r"REQ-\d+(\.\d+)*", r"US-\d+"]
LOCATION_NAMES = {"p": "page", "s": "slide", "sh": "sheet"}


def get_outline(out_dir, max_depth=None, *, limit=10_000, cursor=0):
    from .errors import ToolError
    if max_depth is not None and not 1 <= max_depth <= 6:
        raise ToolError("invalid_depth", "Depth must be between 1 and 6.")
    if cursor < 0 or limit < 1:
        raise ToolError("invalid_cursor", "Use a non-negative cursor and positive limit.")
    with read_db(out_dir, "index.db") as db:
        title, tokens = db.execute("SELECT title, tokens FROM metadata LIMIT 1").fetchone()
        rows = db.execute("SELECT id, entry FROM sections WHERE level <= ? "
                          "ORDER BY rowid LIMIT ? OFFSET ?", (max_depth or 6, limit + 1, cursor)).fetchall()
    roots = []
    by_id = {}
    for section_id, entry in rows[:limit]:
        node = json.loads(entry)
        node["children"] = []
        parent = by_id.get(node["path"][-2]) if len(node["path"]) > 1 else None
        (parent["children"] if parent else roots).append(node)
        by_id[section_id] = node
    truncated = len(rows) > limit
    return {"schema_version": "1.0", "title": title, "total_estimated_tokens": tokens,
            "sections": roots, "truncated": truncated, "next_cursor": cursor + limit if truncated else None}


def make_index(out_dir, markdown, title, patterns, location_offsets=None):
    id_pattern = re.compile(r"(?<![\w-])(?:" + "|".join(patterns) + r")(?![\w-])") if patterns else None
    nodes, stack, locations, chunks = [], [], [], []
    ids, mentioned = {}, set()
    counters = defaultdict(int)
    seen = set()
    position = byte = 0
    location = {}
    content_location = {}
    fence = ""
    chunk = []
    chunk_location = {}
    chunk_section = None
    trusted_offsets = None if location_offsets is None else set(location_offsets)

    def flush():
        if chunk:
            chunks.append(("".join(chunk), chunk_section, json.dumps(chunk_location)))
            chunk.clear()

    def close_node(node):
        node["char_range"][1] = position
        node["byte_range"][1] = byte
        node["estimated_tokens"] = (byte - node["byte_range"][0] + 2) // 3
        for key in ("page", "slide"):
            if key in node["location"] and key in content_location:
                node["location"][key + "_end"] = content_location[key]

    for line in markdown.splitlines(keepends=True):
        marker = MARKER.match(line) if trusted_offsets is None or position in trusted_offsets else None
        match = FENCE.match(line)
        was_fenced = bool(fence)
        if match:
            run = match[1]
            if not fence:
                fence = run
            elif run.startswith(fence) and not line[match.end():].strip():
                fence = ""
        heading = HEADING.match(line) if not was_fenced and not match else None
        if marker or heading or not fence and not line.strip() and sum(map(len, chunk)) >= 3000:
            flush()
        next_location = None
        if marker:
            kind, label = marker.groups()
            if kind == "sh" or label.isdecimal():
                if locations:
                    locations[-1][3] = byte
                number = int(label) if kind != "sh" else None
                locations.append([kind, number, byte, None])
                next_location = {LOCATION_NAMES[kind]: number if number is not None else label}
        line_title = heading[2].strip().rstrip("#").rstrip() if heading else None
        if heading or (not nodes and line.strip() and not marker):
            level = len(heading[1]) if heading else 1
            while stack and stack[-1]["level"] >= level:
                close_node(stack.pop())
            parent_path = stack[-1]["path"] if stack else []
            key = tuple(parent_path)
            counters[key] += 1
            auto_id = f"{parent_path[-1]}.{counters[key]}" if parent_path else f"s{counters[key]}"
            own_number = NUMBERED.match(line_title or "")
            section_id = own_number[1] if own_number and own_number[1] not in seen else auto_id
            while section_id in seen:
                section_id += "_"
            seen.add(section_id)
            start_location = next_location or location
            section_location = dict(start_location)
            for name in ("page", "slide"):
                if name in start_location:
                    section_location.update({name + "_start": start_location[name], name + "_end": start_location[name]})
            node = {"id": section_id, "path": [*parent_path, section_id], "title": line_title or title,
                    "level": level, "location": section_location, "char_range": [position, None],
                    "byte_range": [byte, None], "table_ids": [], "requirement_ids": [], "children": []}
            if stack:
                stack[-1]["children"].append(node)
            stack.append(node)
            nodes.append(node)
        if next_location:
            location = next_location
        if not marker:
            if line.strip():
                content_location = location
            if not chunk:
                chunk_section = stack[-1]["id"] if stack else None
                chunk_location = dict(location)
            chunk.append(line)
        if id_pattern and not was_fenced and not match and not marker:
            matches = list(id_pattern.finditer(line))
            mentioned.update(item[0] for item in matches)
            if matches:
                first = matches[0]
                prefix = line[:first.start()].strip(" \t#*-+|`")
                suffix = line[first.end():].lstrip("*` \t")
                if not prefix and (heading or suffix.startswith((":","-","–","|","."))):
                    existing = ids.get(first[0])
                    if existing is None:
                        ids[first[0]] = {"section_id": stack[-1]["id"] if stack else None,
                                         "location": dict(location), "char_range": [position, position + len(line)],
                                         "text": suffix.lstrip(":-–|. ").strip() or line_title or first[0],
                                         "references": list(dict.fromkeys(item[0] for item in matches[1:] if item[0] != first[0]))}
                    for node in stack:
                        if first[0] not in node["requirement_ids"]:
                            node["requirement_ids"].append(first[0])
        if not was_fenced:
            for table in TABLE.findall(line):
                for node in stack:
                    if table not in node["table_ids"]:
                        node["table_ids"].append(table)
        position += len(line)
        byte += len(line.encode())
    flush()
    for node in reversed(stack):
        close_node(node)
    if locations:
        locations[-1][3] = byte
    roots = [node for node in nodes if len(node["path"]) == 1]
    document_title = next((node["title"] for node in roots if node["title"] != title), title)
    outline = {"schema_version": "1.0", "title": document_title, "total_estimated_tokens": estimate_tokens(markdown),
               "sections": roots}
    dangling = sorted(mentioned - ids.keys())
    with closing(sqlite3.connect(out_dir / "index.db")) as db, db:
        db.executescript("""
            CREATE VIRTUAL TABLE chunks USING fts5(body, section UNINDEXED, location UNINDEXED);
            CREATE TABLE sections (id TEXT UNIQUE, title TEXT, level INTEGER, byte_start INTEGER,
                                   byte_end INTEGER, location TEXT, entry TEXT);
            CREATE TABLE locations (kind TEXT, number INTEGER, byte_start INTEGER, byte_end INTEGER);
            CREATE TABLE metadata (title TEXT, tokens INTEGER);
            CREATE TABLE requirements (id TEXT PRIMARY KEY, entry TEXT);
        """)
        db.execute("INSERT INTO metadata VALUES (?, ?)", (document_title, outline["total_estimated_tokens"]))
        db.executemany("INSERT INTO locations VALUES (?, ?, ?, ?)", locations)
        db.executemany("INSERT INTO chunks VALUES (?, ?, ?)", chunks)
        db.executemany("INSERT INTO sections VALUES (?, ?, ?, ?, ?, ?, ?)", (
            (node["id"], node["title"], node["level"], *node["byte_range"], json.dumps(node["location"]),
             json.dumps({**node, "children": []})) for node in nodes))
        db.executemany("INSERT INTO requirements VALUES (?, ?)",
                       ((key, json.dumps(value)) for key, value in ids.items()))
    return outline, {"schema_version": "1.0", "patterns": patterns, "ids": ids,
                     "dangling_references": dangling}, len(nodes), locations
