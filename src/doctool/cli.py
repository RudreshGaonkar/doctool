import argparse
import json
from pathlib import Path
import sys

from .core.errors import ToolError


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ToolError("invalid_arguments", message, "Run doctool --help.")


def parser():
    root = Parser(prog="doctool", description="Convert, inspect and render local documents.")
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, *positionals):
        item = commands.add_parser(name)
        for positional in positionals:
            item.add_argument(positional, type=Path if positional in {"file", "out_dir"} else str)
        item.add_argument("--json", action="store_true", help="Emit one JSON document.")
        return item

    convert = command("convert", "file")
    convert.add_argument("-o", "--output", type=Path)
    for option in ("ocr", "advanced-pdf", "as-markdown", "sections", "force"):
        convert.add_argument("--" + option, action="store_true")
    convert.add_argument("--sheet-row-limit", type=int, default=200)
    outline = command("outline", "out_dir")
    outline.add_argument("--depth", type=int)
    outline.add_argument("--limit", type=int, default=10_000)
    outline.add_argument("--cursor", type=int, default=0)
    read = command("read", "out_dir")
    selection = read.add_mutually_exclusive_group(required=True)
    selection.add_argument("--section")
    selection.add_argument("--pages")
    read.add_argument("--max-tokens", type=int)
    read.add_argument("--cursor", type=int, default=0)
    search = command("search", "out_dir", "query")
    search.add_argument("--limit", type=int, default=10)
    command("find", "out_dir", "id")
    table = command("table", "out_dir", "table_id")
    table.add_argument("--format", choices=("csv", "md"), default="csv")
    table.add_argument("--max-rows", type=int, default=200)
    table.add_argument("--max-tokens", type=int)
    table.add_argument("--cursor", type=int, default=0)
    sheet = command("sheet", "out_dir", "sheet")
    sheet.add_argument("--sql")
    sheet.add_argument("--filters", type=json.loads)
    sheet.add_argument("--limit", type=int, default=100)
    sheet.add_argument("--max-tokens", type=int)
    sheet.add_argument("--cursor", type=int, default=0)
    sheet.add_argument("--describe", action="store_true")
    command("verify", "file", "out_dir")
    command("info", "out_dir")
    render = command("render", "file")
    render.add_argument("--to", choices=("docx", "pdf"), required=True)
    render.add_argument("-o", "--output", type=Path)
    render.add_argument("--template")
    render.add_argument("--engine", choices=("weasyprint", "latex", "chromium"))
    for option in ("toc", "no-verify", "force", "allow-remote-assets"):
        render.add_argument("--" + option, action="store_true")
    command("doctor").add_argument("--memory", action="store_true")
    commands.add_parser("mcp", help="Start a fresh doctool MCP server on stdio.")
    return root


def execute(args):
    from .core.config import check_path, load_config
    command = args.command
    out_dir = check_path(args.out_dir) if hasattr(args, "out_dir") else None
    config, _ = load_config()
    budget = getattr(args, "max_tokens", None)
    if budget is None:
        budget = config.get("default_max_tokens", 4000)
    if command == "convert":
        from .core.convert import convert
        from .core.models import ConvertOptions
        return convert(args.file, args.output, ConvertOptions(ocr=args.ocr, advanced_pdf=args.advanced_pdf,
                       as_markdown=args.as_markdown, sections=args.sections, force=args.force,
                       sheet_row_limit=args.sheet_row_limit))
    if command == "outline":
        from .core.outline import get_outline
        return get_outline(out_dir, args.depth, limit=args.limit, cursor=args.cursor)
    if command == "read":
        from .core.reader import read_pages, read_section
        if args.section is not None:
            return read_section(out_dir, args.section, budget, args.cursor)
        try:
            start, end = map(int, args.pages.split("-"))
        except ValueError as exc:
            raise ToolError("invalid_pages", "Use --pages START-END.") from exc
        return read_pages(out_dir, start, end, budget, args.cursor)
    if command == "search":
        from .core.search import search
        return search(out_dir, args.query, args.limit)
    if command == "find":
        from .core.ids import find_id
        return find_id(out_dir, args.id)
    if command == "table":
        from .core.tables import get_table
        return get_table(out_dir, args.table_id, args.format, args.max_rows, budget, args.cursor)
    if command == "sheet":
        from .core.sheets import describe_sheet, query_sheet
        if args.describe:
            return describe_sheet(out_dir, args.sheet)
        if args.filters is not None and not isinstance(args.filters, dict):
            raise ToolError("invalid_filters", "Filters must be a JSON object.")
        return query_sheet(out_dir, args.sheet, args.sql, args.filters, args.limit, budget, args.cursor)
    if command == "verify":
        from .core.verify import verify
        return verify(check_path(args.file), out_dir)
    if command == "info":
        from .core.lite.io import load_json
        return load_json(out_dir, "manifest.json")
    if command == "render":
        from .core.models import RenderOptions
        from .core.render import render
        return render(args.file, args.to, args.output, RenderOptions(template=args.template, toc=args.toc,
                      verify=not args.no_verify, force=args.force, engine=args.engine,
                      allow_remote_assets=args.allow_remote_assets))
    if command == "doctor":
        from .core.doctor import doctor
        return doctor(args.memory)
    raise ToolError("unknown_command", f"Unknown command: {command}")


def main(argv=None):
    import contextlib
    from json import dumps

    argv = sys.argv[1:] if argv is None else argv
    json_mode = "--json" in argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        args = parser().parse_args(argv)
        if args.command == "mcp":
            from .mcp_server import main as serve
            serve()
            return 0
        with contextlib.redirect_stdout(sys.stderr):
            result = execute(args)
        if json_mode or not isinstance(result, dict) or "text" not in result:
            print(dumps(result, ensure_ascii=False, indent=None if json_mode else 2, default=str))
        else:
            print(result["text"], end="" if result["text"].endswith("\n") else "\n")
            if result.get("truncated"):
                print(f"Continue with --cursor {result['next_cursor']}", file=sys.stderr)
        failed = isinstance(result, dict) and (
            result.get("status") == "fail" or result.get("verification", {}).get("status") == "fail"
            or result.get("memory", {}).get("within_budget") is False
        )
        return 2 if failed else 0
    except ToolError as exc:
        print(dumps(exc.as_dict(), ensure_ascii=False) if json_mode else f"{exc}: {exc.hint}",
              file=sys.stdout if json_mode else sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        failure = {"error": "unexpected_error", "message": str(exc), "hint": "Check the input and installed dependencies."}
        print(dumps(failure, ensure_ascii=False) if json_mode else str(exc),
              file=sys.stdout if json_mode else sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
