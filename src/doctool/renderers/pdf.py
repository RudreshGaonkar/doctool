import logging
import os
from pathlib import Path
import shutil
import subprocess

from ..core.errors import ToolError
from ..core.models import warning
from .base import pandoc

TEMPLATES = Path(__file__).parent / "templates"


class RenderWarnings(logging.Handler):
    def __init__(self, warnings):
        super().__init__(logging.WARNING)
        self.warnings = warnings

    def emit(self, record):
        if len(self.warnings) < 100:
            self.warnings.append(warning("PDF_RENDER_WARNING", record.getMessage()[:500]))


def chromium_path():
    for name in ("chromium", "chromium-browser", "google-chrome", "msedge"):
        if command := shutil.which(name):
            return command
    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if base := os.environ.get(variable):
                for app in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                    path = Path(base) / app
                    if path.is_file():
                        return str(path)
    return None


def _chromium(markup, css, output, remote, template):
    import re
    binary = chromium_path()
    if binary is None:
        raise ToolError("chromium_unavailable", "No Chromium-compatible browser was found.",
                        "Install Edge, Chrome, or the WeasyPrint system dependencies.", 2)
    if template not in {"default", "srs"} and re.search(r"@import|url\s*\(|\\|</style", css, re.I):
        raise ToolError("unsafe_stylesheet", "Chromium custom stylesheets must be self-contained.",
                        "Use local CSS without imports or asset URLs.")
    html_path = output.parent / "print.html"
    policy = "default-src 'none'; style-src 'unsafe-inline'; img-src file: data:"
    if remote:
        policy += " https: http:"
    markup = markup.replace("<head>", f"<head><meta http-equiv=\"Content-Security-Policy\" content=\"{policy}\">", 1)
    markup = markup.replace("</head>", "<style>" + css + "</style></head>", 1)
    html_path.write_text(markup, encoding="utf-8")
    flags = ["--headless", "--disable-gpu", "--disable-background-networking", "--disable-extensions",
             "--disable-component-update", "--disable-sync", "--no-first-run", "--no-default-browser-check",
             "--no-pdf-header-footer", f"--user-data-dir={output.parent / 'browser-profile'}",
             f"--print-to-pdf={output}", html_path.as_uri()]
    try:
        result = subprocess.run([binary, *flags], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError("chromium_failed", str(exc), "Check the browser or configure WeasyPrint.", 2) from exc
    if result.returncode or not output.is_file():
        raise ToolError("chromium_failed", result.stderr.decode("utf-8", "replace")[-500:],
                        "Check the browser or configure WeasyPrint.", 2)
    return "chromium"


def render(ast, output, metadata, template, toc, engine, fetcher, warnings, remote=False):
    if engine == "latex":
        args = ["--from=json", "--standalone", "--pdf-engine=xelatex", "-V", "papersize:a4",
                "-V", "geometry:margin=22mm", f"--output={output}"]
        if toc:
            args.append("--toc")
        pandoc(args, ast)
        return "latex"
    args = ["--from=json", "--to=html5", "--standalone", "--section-divs", "--mathml", "--no-highlight"]
    if toc:
        args += ["--toc", "--toc-depth=6"]
    if template == "srs":
        args.append("--number-sections")
    markup = pandoc(args, ast).decode("utf-8")
    # Place custom print rules after Pandoc's template rules.
    css_path = TEMPLATES / "pdf.css" if template in {"default", "srs"} else Path(template)
    css = css_path.read_text(encoding="utf-8")
    if template == "srs":
        css += "\n" + (TEMPLATES / "srs.css").read_text(encoding="utf-8")
    running_title = " · ".join(str(metadata[key]) for key in ("title", "version") if metadata.get(key))
    safe_title = running_title.replace('"', "’").replace("\\", "").replace("\n", " ").replace("<", "")
    margins = metadata.get("margins", {})
    css_margins = " ".join(f"{float(margins.get(side, 22))}mm" for side in ("top", "right", "bottom", "left"))
    css += f'\n@page {{ margin: {css_margins}; @top-center {{ content: "{safe_title}"; }} }}'
    if toc:
        css += "\nheader#title-block-header { break-after: page; } nav#TOC { break-after: page; }"
    if engine == "chromium":
        return _chromium(markup, css, output, remote, template)
    try:
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from weasyprint import CSS, HTML
    except (ImportError, OSError) as exc:
        if chromium_path():
            warnings.append(warning("PDF_ENGINE_FALLBACK", "WeasyPrint/Pango unavailable. Used the local browser.",
                                    severity="low"))
            return _chromium(markup, css, output, remote, template)
        raise ToolError("weasyprint_unavailable", "WeasyPrint or its Pango libraries are unavailable.",
                        "Install doctool[render] and Pango, or use --engine latex with XeLaTeX.", 2) from exc
    logger = logging.getLogger("weasyprint")
    handler = RenderWarnings(warnings)
    logger.addHandler(handler)
    try:
        HTML(string=markup, url_fetcher=fetcher).write_pdf(output, stylesheets=[CSS(string=css, url_fetcher=fetcher)])
    except Exception as exc:
        raise ToolError("pdf_render_failed", str(exc), "Check the PDF renderer dependencies and assets.", 2) from exc
    finally:
        logger.removeHandler(handler)
    return "weasyprint"
