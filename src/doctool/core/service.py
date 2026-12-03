from .errors import ToolError


def dispatch(method, args):
    import json
    import os
    import signal
    import subprocess
    import sys
    import tomllib
    config_path = os.environ.get("DOCTOOL_CONFIG", "doctool.toml")
    try:
        with open(config_path, "rb") as stream:
            timeout = tomllib.load(stream).get("worker_timeout_seconds", 300)
    except FileNotFoundError:
        timeout = 300
    options = {"start_new_session": True} if os.name != "nt" else {}
    with subprocess.Popen([sys.executable, "-m", "doctool.core.worker"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **options) as process:
        try:
            stdout, _ = process.communicate(json.dumps({"method": method, "arguments": args}).encode(),
                                            timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if os.name == "nt":
                process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.communicate()
            raise ToolError("worker_timeout", "Worker exceeded its time limit.",
                            "Raise worker_timeout_seconds or use the CLI.") from exc
    try:
        if process.returncode != 0:
            raise ValueError(process.returncode)
        return json.loads(stdout)
    except ValueError as exc:
        raise ToolError("worker_failed", "Worker exited without a result.",
                        "Check worker limits or run the CLI for diagnostics.") from exc


def read_tool(name, args):
    from .config import document_path, load_config
    doc = document_path(args["doc"])
    config, _ = load_config()
    budget = args.get("max_tokens", config.get("default_max_tokens", 4000))
    cursor = args.get("cursor", 0)
    if name == "get_outline":
        from .outline import get_outline
        return get_outline(doc, args.get("max_depth"), limit=min(40, max(1, budget // 130)), cursor=cursor)
    if name == "read_section":
        from .reader import read_section
        return read_section(doc, args["section"], budget, cursor)
    if name == "read_pages":
        from .reader import read_pages
        return read_pages(doc, args["start"], args["end"], budget, cursor)
    if name == "search":
        from .search import search
        return search(doc, args["query"], min(args.get("limit", 10), max(1, budget // 120)))
    if name == "find_id":
        from .ids import find_id
        result = find_id(doc, args["id"])
        result["text"] = result["text"][:2400]
        result["references"] = result["references"][:30]
        return result
    if name == "get_table":
        from .tables import get_table
        return get_table(doc, args["table_id"], args.get("format", "csv"), args.get("max_rows", 200), budget, cursor)
    if name == "query_sheet":
        from .sheets import query_sheet
        return query_sheet(doc, args["sheet"], args.get("sql"), args.get("filters"),
                           args.get("limit", 100), budget, cursor)
    if name == "info":
        from .lite.io import load_json
        manifest = load_json(doc, "summary.json", 128_000)
        manifest["warnings"] = manifest["warnings"][:12]
        return manifest
    raise ToolError("unknown_tool", f"Unknown tool: {name}")
