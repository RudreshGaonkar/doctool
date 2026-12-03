import contextlib
import json
import os
import sys

from .errors import ToolError


def _limit_memory(megabytes):
    if not megabytes:
        return
    ceiling = int(megabytes) * 1024 * 1024
    if os.name != "nt":
        import resource
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            ceiling = min(ceiling, hard)
        resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
        return
    from .windows_job import limit_process_tree
    limit_process_tree(ceiling)


def run(method, args):
    from .config import load_config
    config, _ = load_config()
    _limit_memory(config.get("worker_memory_mb", 2048))
    if method == "convert_document":
        from .convert import convert
        from .models import ConvertOptions
        result = convert(args["path"], opts=ConvertOptions(ocr=args.get("ocr", False),
                         advanced_pdf=args.get("advanced_pdf", False)), restricted=True)
        return {key: result[key] for key in ("out_dir", "source", "stats", "verified", "warnings")}
    if method == "render_document":
        from .models import RenderOptions
        from .render import render
        result = render(args["md_path"], args["to"], args.get("out_path"),
                        RenderOptions(template=args.get("template"), toc=args.get("toc", False)), restricted=True)
        return {key: result[key] for key in ("out_path", "report_path", "page_count", "status", "warnings")}
    if method == "verify":
        from .config import check_path, document_path
        from .lite.io import load_json
        from .verify import verify
        doc = document_path(args["doc"])
        source = check_path(load_json(doc, "manifest.json")["source"]["path"], restricted=True)
        result = verify(source, doc)
        result["total_checks"] = len(result["checks"])
        result["checks"] = sorted(result["checks"], key=lambda check: check["status"] == "pass")[:24]
        return result
    from .service import read_tool
    return read_tool(method, args)


def main():
    request = json.load(sys.stdin)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = run(request["method"], request["arguments"])
        if isinstance(result, dict) and "warnings" in result:
            result["warning_count"] = len(result["warnings"])
            result["warnings"] = [{**item, "message": item["message"][:400]} for item in result["warnings"][:12]]
        if len(json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")) > 100_000:
            raise ToolError("result_too_large", "The result exceeds the MCP response limit.",
                            "Reduce the limit or use the CLI.")
    except ToolError as exc:
        result = exc.as_dict()
    except MemoryError:
        result = ToolError("worker_memory_limit", "Worker reached its memory limit.",
                           "Raise worker_memory_mb or use the CLI.", 2).as_dict()
    except Exception as exc:
        result = ToolError("worker_failed", str(exc)[:600], "Check the source and installed dependencies.", 2).as_dict()
    json.dump(result, sys.stdout, ensure_ascii=True, default=str)


if __name__ == "__main__":
    main()
