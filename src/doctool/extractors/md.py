from ..core.models import ExtractResult, warning


def extract(path, out_dir, opts):
    content = path.read_bytes().decode("utf-8-sig")
    warnings = []
    if path.suffix.lower() in (".html", ".htm"):
        warnings.append(warning("HTML_PASSTHROUGH", "HTML source is preserved verbatim. Markdown indexing rules apply."))
    return ExtractResult(markdown=content, warnings=warnings)
