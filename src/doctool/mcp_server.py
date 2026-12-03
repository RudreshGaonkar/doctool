"""Small, line-delimited stdio MCP transport."""
import json
import sys

from . import __version__

VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
TOOLS = {
    "convert_document": ("Convert a file and return its manifest summary.", "path", "ocr:bool advanced_pdf:bool"),
    "get_outline": ("Read a paged heading tree first.", "doc", "max_depth:int"),
    "read_section": ("Read a section by ID or title.", "doc section", ""),
    "read_pages": ("Read an inclusive PDF page range.", "doc start:int end:int", ""),
    "search": ("Find a phrase with locations.", "doc query", "limit:int"),
    "find_id": ("Find a requirement definition.", "doc id", ""),
    "get_table": ("Read bounded CSV or Markdown rows.", "doc table_id", "format:format max_rows:int"),
    "query_sheet": ("Read a worksheet with a single SELECT or filters.", "doc sheet", "sql filters:obj limit:int"),
    "verify": ("Check the source and saved conversion.", "doc", ""),
    "info": ("Read a conversion summary.", "doc", ""),
    "render_document": ("Render Markdown and return output paths and warnings.", "md_path to:output",
                        "out_path template toc:bool"),
    "end_server": ("End this MCP process after replying. Reconnect through the client when needed.", "", ""),
}
CURSOR_TOOLS = {"get_outline", "read_section", "read_pages", "get_table", "query_sheet"}
TYPE_SCHEMAS = {"int": {"type": "integer"}, "bool": {"type": "boolean"}, "obj": {"type": "object"},
                "format": {"type": "string", "enum": ["csv", "md"]},
                "output": {"type": "string", "enum": ["docx", "pdf"]}}


def schema(name):
    description, required, optional = TOOLS[name]
    if name in CURSOR_TOOLS:
        optional += " max_tokens:int cursor:int"
    fields = [field.partition(":") for field in (required + " " + optional).split()]
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {
                field: TYPE_SCHEMAS.get(kind, {"type": "string"}) for field, _, kind in fields},
                            "required": [field.split(":")[0] for field in required.split()],
                            "additionalProperties": False}}


def validate(name, args):
    from .core.errors import ToolError
    schema_data = schema(name)["inputSchema"]
    props = schema_data["properties"]
    if not isinstance(args, dict) or set(args) - props.keys() or set(schema_data["required"]) - args.keys():
        raise ToolError("invalid_arguments", "Check the required and supported arguments for this tool.")
    types = {"integer": int, "boolean": bool, "object": dict, "string": str}
    for key, value in args.items():
        field = props[key]
        if type(value) is not types[field["type"]] or ("enum" in field and value not in field["enum"]):
            raise ToolError("invalid_argument", f"Invalid value for {key}.")
    if not 1 <= args.get("max_tokens", 4000) <= 20_000 or args.get("cursor", 0) < 0:
        raise ToolError("invalid_limit", "Use 1–20000 max_tokens and a non-negative cursor.")
    if not 1 <= args.get("limit", 10) <= 1000:
        raise ToolError("invalid_limit", "Use a limit from 1 to 1000.")


def reply(payload):
    sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=True,
                                       separators=(",", ":"), default=str).encode() + b"\n")
    sys.stdout.buffer.flush()


def error(request_id, code, message):
    reply({"id": request_id, "error": {"code": code, "message": message}})


def tool_call(request_id, params):
    from .core.errors import ToolError
    name = params.get("name")
    args = params.get("arguments", {})
    ending = False
    try:
        if not isinstance(name, str) or name not in TOOLS:
            raise ToolError("unknown_tool", "Tool not registered.")
        validate(name, args)
        if name == "end_server":
            value = {"status": "ending", "restart": "Start or reconnect doctool in the MCP client, or run doctool-mcp."}
            ending = True
        else:
            from .core.service import dispatch
            value = dispatch(name, args)
        is_error = isinstance(value, dict) and "error" in value
        serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(serialized.encode("utf-8")) > 100_000:
            raise ToolError("result_too_large", "The result exceeds the MCP response limit.",
                            "Reduce the limit or use the CLI.")
    except (OSError, ValueError, ToolError) as exc:
        value = exc.as_dict() if isinstance(exc, ToolError) else {"error": "request_failed", "message": str(exc)[:400],
                                                               "hint": "Check the arguments and conversion output."}
        is_error = True
        serialized = json.dumps(value, ensure_ascii=False)
    except Exception:
        value = {"error": "request_failed", "message": "The request could not be completed.",
                 "hint": "Run the CLI to see details."}
        is_error = True
        serialized = json.dumps(value)
    reply({"id": request_id, "result": {"content": [{"type": "text", "text": serialized}], "isError": is_error}})
    return ending


def main():
    stream = sys.stdin.buffer
    initialized = False
    while line := stream.readline(65_537):
        if len(line) > 65_536:
            while line and not line.endswith(b"\n"):
                line = stream.readline(65_537)
            error(None, -32600, "Request is too large.")
            continue
        try:
            request = json.loads(line)
        except (ValueError, RecursionError):
            error(None, -32700, "Invalid JSON.")
            continue
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            error(None, -32600, "Invalid request.")
            continue
        if "id" not in request:
            continue
        request_id, method, params = request["id"], request["method"], request.get("params", {})
        if not isinstance(params, dict):
            error(request_id, -32602, "Invalid params.")
        elif method == "initialize":
            proposed = params.get("protocolVersion")
            version = proposed if isinstance(proposed, str) and proposed in VERSIONS else "2025-11-25"
            reply({"id": request_id, "result": {"protocolVersion": version, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "doctool", "version": __version__},
                  "instructions": "Convert, read the outline, then read only needed sections. Review warnings. "
                                  "When finished, call end_server. Reconnect via the client when needed."}})
            initialized = True
        elif method == "ping":
            reply({"id": request_id, "result": {}})
        elif not initialized:
            error(request_id, -32002, "Initialize the MCP session first.")
        elif method == "tools/list":
            reply({"id": request_id, "result": {"tools": [schema(name) for name in TOOLS]}})
        elif method == "tools/call":
            if tool_call(request_id, params):
                return
        else:
            error(request_id, -32601, "Method not found.")


if __name__ == "__main__":
    main()
