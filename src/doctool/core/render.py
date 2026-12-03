import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from .cache import file_hash
from .config import check_path, load_config
from .convert import write_json
from .errors import ToolError
from .models import RenderOptions, warning
from .verify import comparison, report, word_counts
from ..renderers.base import pandoc, walk

PANDOC_MARKDOWN = "markdown-raw_html-raw_tex-raw_attribute"
MARKER = re.compile(r"^\s*<!-- (?:p|s|sh):.*? -->\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _read_markdown(path):
    try:
        import yaml
    except ImportError as exc:
        raise ToolError("render_dependencies_missing", "YAML parser is unavailable.", "Install doctool[render].", 2) from exc
    text = path.read_text(encoding="utf-8-sig")
    metadata = {}
    boundary = re.match(r"\A---[ \t]*\n(.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|$)", text, re.S)
    if boundary:
        try:
            metadata = yaml.safe_load(boundary[1]) or {}
        except yaml.YAMLError as exc:
            raise ToolError("invalid_front_matter", "Markdown front matter is invalid YAML.") from exc
        if not isinstance(metadata, dict):
            raise ToolError("invalid_front_matter", "Markdown front matter must be a mapping.")
        text = text[boundary.end():]
    margins = metadata.get("margins", {})
    if not isinstance(margins, dict) or any(
        not isinstance(value, (float, int)) or not 5 <= value <= 60 for value in margins.values()
    ):
        raise ToolError("invalid_margins", "Use margins in millimeters between 5 and 60.")
    lines = []
    fence = ""
    for line in text.splitlines(keepends=True):
        match = FENCE.match(line)
        if match:
            run = match[1]
            if not fence:
                fence = run
            elif run.startswith(fence) and not line[match.end():].strip():
                fence = ""
        if fence or not MARKER.match(line):
            lines.append(line)
    return metadata, "".join(lines)


def _ast(path, metadata, markdown, remote, restricted, warnings):
    ast = json.loads(pandoc([f"--from={PANDOC_MARKDOWN}", "--to=json"],
                            markdown.encode("utf-8")))
    for key in ("title", "subtitle", "author", "date", "version"):
        if key in metadata:
            ast["meta"][key] = {"t": "MetaString", "c": str(metadata[key])}
    for node in list(walk(ast["blocks"])):
        kind = node["t"]
        if kind == "CodeBlock" and "mermaid" in node["c"][0][1]:
            warnings.append(warning("DIAGRAM_AS_CODE", "Mermaid was rendered as code.", severity="low"))
        if kind in {"CodeBlock", "Div", "Header", "Span", "Image", "Link"}:
            attrs = node["c"][1] if kind == "Header" else node["c"][0]
            attrs[2][:] = [pair for pair in attrs[2] if pair[0] in {"width", "height"}
                          and re.fullmatch(r"\d+(?:\.\d+)?(?:%|px|cm|mm|in)?", pair[1])]
        if kind == "Link" and urlsplit(node["c"][2][0]).scheme.lower() not in ("", "http", "https", "mailto"):
            node.update(t="Span", c=[["", [], []], node["c"][1]])
        if kind != "Image":
            continue
        reference = node["c"][2][0]
        location = urlsplit(reference)
        asset = None
        if location.scheme in ("http", "https") and remote:
            continue
        if not location.scheme and not location.netloc:
            candidate = (path.parent / unquote(location.path)).resolve()
            try:
                asset = check_path(candidate, restricted=restricted)
                if not asset.is_relative_to(path.parent) or not asset.is_file():
                    asset = None
            except ToolError:
                pass
        if asset:
            node["c"][2][0] = asset.as_uri()
        else:
            warnings.append(warning("ASSET_UNAVAILABLE", f"Image omitted: {reference[:200]}"))
            node.update(t="Span", c=[["", [], []], [{"t": "Str", "c": "[Image unavailable]"}, *node["c"][1]]])
    return ast


def _safe_fetcher(md_path, remote, restricted):
    def fetch(url):
        try:
            from weasyprint.urls import default_url_fetcher
        except ImportError:
            from weasyprint.urls import URLFetcher
            default_url_fetcher = URLFetcher()
        parts = urlsplit(url)
        if parts.scheme == "file" and parts.netloc in {"", "localhost"}:
            asset = check_path(url2pathname(parts.path), restricted=restricted)
            if asset.is_relative_to(md_path.parent) and asset.is_file():
                return default_url_fetcher(url)
        if remote and parts.scheme in ("https", "http"):
            return default_url_fetcher(url)
        raise ValueError("External asset access is disabled")

    return fetch


def _text(nodes):
    result = []
    for node in walk(nodes):
        if node["t"] == "Str":
            result.append(node["c"])
        elif node["t"] in ("Space", "SoftBreak", "LineBreak"):
            result.append(" ")
        elif node["t"] in ("Code", "Math"):
            result.append(node["c"][-1])
        elif node["t"] == "CodeBlock":
            result.append("\n" + node["c"][-1] + "\n")
    return "".join(result)


def _with_pdf_bookmarks(path, ast, toc, warnings):
    import pymupdf
    heads = [(node["c"][0], _text(node["c"][-1])) for node in walk(ast["blocks"]) if node["t"] == "Header"]
    if not heads:
        return
    with pymupdf.open(path) as document:
        if document.get_toc():
            return
        bookmarks = []
        current_page = min(2, len(document) - 1) if toc else 0
        for level, title in heads:
            for index in range(current_page, len(document)):
                rectangles = document[index].search_for(title)
                if rectangles:
                    previous = bookmarks[-1][0] if bookmarks else 0
                    bookmarks.append([min(level, previous + 1), title, index + 1, rectangles[0].y0])
                    current_page = index
                    break
        if bookmarks:
            document.set_toc(bookmarks)
            document.saveIncr()
        if len(bookmarks) != len(heads):
            warnings.append(warning("PDF_BOOKMARK_REVIEW", "Some headings could not be matched to PDF bookmarks."))


def _srs_revision_block(metadata, markdown):
    history = metadata.get("revision_history")
    if history is None:
        history = [{"version": metadata.get("version", "1.0"), "date": metadata.get("date", ""),
                    "author": metadata.get("author", ""), "changes": "Initial version"}]
    if not isinstance(history, list) or any(not isinstance(item, dict) for item in history):
        raise ToolError("invalid_revision_history", "Use a list of revision mappings in front matter.")
    if not history:
        return markdown
    from .tables import table_markdown
    columns = ("version", "date", "author", "changes")
    return ("# Revision history\n\n" + table_markdown(
        [[name.title() for name in columns], *[[entry.get(name, "") for name in columns] for entry in history]]
    ) + "\n" + markdown)


def verify_render(md_path, out_path, *, ast=None, warnings=None):
    from ..extractors import docx, pdf
    from .models import ConvertOptions
    md_path, out_path = Path(md_path), Path(out_path)
    warnings = [] if warnings is None else warnings
    if ast is None:
        metadata, markdown = _read_markdown(md_path)
        if metadata.get("template") == "srs":
            markdown = _srs_revision_block(metadata, markdown)
        ast = _ast(md_path, metadata, markdown, False, False, warnings)
    expected = list(walk(ast["blocks"]))
    expected_headings = [_text(node["c"][-1]) for node in expected if node["t"] == "Header"]
    expected_text = "\n".join(_text(block) for block in ast["blocks"])
    is_pdf = out_path.suffix.lower() == ".pdf"
    with TemporaryDirectory(prefix="doctool-verify-") as temporary:
        extracted = (pdf if is_pdf else docx).extract(out_path, Path(temporary), ConvertOptions())
    actual = extracted.markdown
    warnings.extend(item for item in extracted.warnings if item["code"] != "LOW_TEXT_PAGE")
    checks = []
    normalized = lambda value: re.sub(r"\s+", "", value).casefold()
    actual_normal = normalized(actual).replace("\u00ad", "")
    headings_found = sum(normalized(title) in actual_normal for title in expected_headings)
    checks.append(comparison("heading_text", len(expected_headings), headings_found, severity="warn"))
    expected_images = sum(node["t"] == "Image" for node in expected)
    checks.append(comparison("images", expected_images, len(extracted.images), severity="warn"))
    expected_tables = sum(node["t"] == "Table" for node in expected)
    expected_cells = sum(node["t"] == "Cell" for node in expected)
    # Pandoc's row/cell objects lack type tags in its JSON representation.
    if expected_tables and not expected_cells:
        for node in expected:
            if node["t"] == "Table":
                _, _, _, head, bodies, foot = node["c"]
                for row in [*head[1], *foot[1], *(row for body in bodies for row in [*body[2], *body[3]])]:
                    expected_cells += len(row[1])
    checks.append(comparison("tables", expected_tables, len(extracted.tables), severity="warn"))
    checks.append(comparison("table_cells", expected_cells, sum(len(row) for table in extracted.tables for row in table),
                             severity="warn"))
    code = [node["c"][-1] for node in expected if node["t"] == "CodeBlock"]
    found = sum(block in actual for block in code)
    checks.append(comparison("exact_code_blocks", len(code), found, severity="warn"))
    for key, value in word_counts(expected_text).items():
        body = re.sub(r"^<!-- .*? -->\s*$|\[table:table_\d+\]|!\[[^\]]*\]\(images/[^)]*\)", "", actual, flags=re.M)
        body += "\n" + " ".join(str(cell) for table in extracted.tables for row in table for cell in row)
        checks.append(comparison(key, value, word_counts(body)[key], max(5, int(value * .20)), "warn"))
    if is_pdf:
        import pymupdf
        with pymupdf.open(out_path) as document:
            printed = "\n".join(page.get_text() for page in document)
            if "\ufffd" in printed or "\u25a1" in printed and "\u25a1" not in expected_text:
                warnings.append(warning("PDF_GLYPH_REVIEW", "PDF text includes replacement or missing-glyph characters."))
            count = len(document)
            expected_indic = set(re.findall(r"[\u0900-\u0dff]+", expected_text))
            if any(fragment not in printed for fragment in expected_indic):
                warnings.append(warning("PDF_GLYPH_REVIEW",
                    "Review Indic text. The PDF text layer did not preserve all source character sequences."))
    else:
        from docx import Document
        printed = "\n".join(paragraph.text for paragraph in Document(out_path).paragraphs)
        count = None
    for syntax in ("|---|", "**", "```", "<!--"):
        if syntax in printed and syntax not in expected_text:
            warnings.append(warning("LEFTOVER_MARKDOWN", f"Unexpected Markdown syntax in output: {syntax}"))
    return {**report(checks, warnings), "page_count": count}


def render(md_path, to, out_path=None, opts=None, *, restricted=False):
    opts = opts or RenderOptions()
    source = check_path(md_path, restricted=restricted)
    if not source.is_file():
        raise ToolError("source_not_found", f"File not found: {source}")
    if to not in {"docx", "pdf"}:
        raise ToolError("invalid_format", "Use docx or pdf.")
    if source.suffix.lower() not in {".md", ".markdown"}:
        raise ToolError("invalid_markdown", "Use a .md or .markdown source file.")
    output = check_path(out_path if out_path is not None else source.with_suffix(f".{to}"), restricted=restricted)
    sidecar = check_path(output.with_suffix(output.suffix + ".render.json"), restricted=restricted)
    if output == source or sidecar == source or output.suffix.lower() != f".{to}":
        raise ToolError("invalid_output", f"Choose a new .{to} output path.")
    if not opts.force and (output.exists() or sidecar.exists()):
        raise ToolError("output_exists", f"Output or render report already exists: {output}", "Use --force to overwrite.")
    config, _ = load_config()
    metadata, markdown = _read_markdown(source)
    template = opts.template or metadata.get("template") or config.get("default_template", "default")
    if not isinstance(template, str):
        raise ToolError("invalid_template", "Use a template name or local file path.")
    if template not in {"default", "srs"}:
        template_path = Path(template)
        if not template_path.is_absolute():
            template_path = source.parent / template_path
        template_path = check_path(template_path, restricted=restricted)
        if not template_path.is_file() or template_path.suffix.lower() != (".docx" if to == "docx" else ".css"):
            raise ToolError("invalid_template", "Use default, srs, or an existing template of the requested type.")
        template = str(template_path)
    engine = "pandoc" if to == "docx" else opts.engine or config.get("pdf_engine", "weasyprint")
    if engine not in {"pandoc", "weasyprint", "latex", "chromium"} or (to == "pdf" and engine == "pandoc"):
        raise ToolError("invalid_engine", "PDF engines are weasyprint, chromium and latex.")
    toc = opts.toc or metadata.get("toc") is True
    if toc:
        metadata.setdefault("title", source.stem)
    remote = not restricted and (opts.allow_remote_assets or config.get("allow_remote_assets", False))
    warnings = []
    if template == "srs":
        markdown = _srs_revision_block(metadata, markdown)
    ast = _ast(source, metadata, markdown, remote, restricted, warnings)
    digest = file_hash(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".doctool-render-", dir=output.parent) as temporary:
        stage = Path(temporary) / output.name
        if to == "pdf":
            from ..renderers.pdf import render as render_pdf
            engine = render_pdf(ast, stage, metadata, template, toc, engine,
                                _safe_fetcher(source, remote, restricted), warnings, remote)
            _with_pdf_bookmarks(stage, ast, toc, warnings)
        else:
            from ..renderers.docx import render as render_docx
            render_docx(ast, stage, metadata, template, toc)
        if opts.verify:
            try:
                verification = verify_render(source, stage, ast=ast, warnings=warnings)
            except Exception as exc:
                warnings.append(warning("RENDER_VERIFY_FAILED", f"Verification could not complete: {str(exc)[:300]}",
                                        severity="high"))
                verification = {"status": "fail", "checks": [], "warnings": warnings, "page_count": None}
        else:
            pages = None
            if to == "pdf":
                import pymupdf
                with pymupdf.open(stage) as document:
                    pages = len(document)
            verification = {"status": "unchecked", "checks": [], "warnings": warnings, "page_count": pages}
        version = pandoc(["--version"]).decode("utf-8", "replace").splitlines()[0]
        if engine == "weasyprint":
            from weasyprint import __version__ as version
        if engine == "chromium":
            import pymupdf
            with pymupdf.open(stage) as document:
                version = document.metadata.get("producer") or "Chromium"
        result = {"out_path": str(output), "report_path": str(sidecar), "format": to, "engine": engine,
                  "engine_version": version, "source_sha256": digest, **verification}
        staged_report = Path(temporary) / "report.json"
        write_json(staged_report, result)
        if opts.force:
            os.replace(stage, output)
            os.replace(staged_report, sidecar)
        else:
            try:
                os.link(stage, output)
                try:
                    os.link(staged_report, sidecar)
                except OSError:
                    output.unlink()
                    raise
            except FileExistsError as exc:
                raise ToolError("output_exists", f"Output or render report already exists: {output}") from exc
    return result
