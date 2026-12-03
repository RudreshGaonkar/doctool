import json

from .errors import ToolError
from .lite.io import load_json, read_db


def find_id(out_dir, requirement_id):
    with read_db(out_dir, "index.db") as db:
        match = db.execute("SELECT entry FROM requirements WHERE id = ? LIMIT 1", (requirement_id,)).fetchone()
    if match is None:
        raise ToolError("id_not_found", f"No definition for {requirement_id}.", "Try search for mentions.")
    return {"id": requirement_id, **json.loads(match[0])}


def list_dangling(out_dir):
    return load_json(out_dir, "ids.json")["dangling_references"]
