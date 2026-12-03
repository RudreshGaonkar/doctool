from datetime import datetime, timezone
from importlib import import_module
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from doctool import __version__

from .cache import cache_key, file_hash
from .config import check_path, load_config
from .errors import ToolError
from .lite.io import load_json
from .models import ConvertOptions
from .outline import DEFAULT_IDS, make_index
from .tables import write_tables
from .verify import verify_output, word_counts

EXTRACTORS = {"docx": "docx", "pdf": "pdf", "pptx": "pptx", "xlsx": "xlsx",
              "md": "md", "markdown": "md", "html": "md", "htm": "md", "txt": "md"}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8", newline="\n")


def convert(path, out_dir=None, opts=None, *, restricted=False):
    from .models import warning
    config, _ = load_config()
    opts = opts or ConvertOptions()
    if not 1 <= opts.sheet_row_limit <= 1000:
        raise ToolError("invalid_limit", "Sheet row limit must be between 1 and 1000.")
    path = check_path(path, restricted=restricted)
    if not path.is_file():
        raise ToolError("source_not_found", f"File not found: {path}")
    kind = path.suffix.lower().lstrip(".")
    if kind not in EXTRACTORS:
        raise ToolError("unsupported_format", f"Unsupported input extension: .{kind}")
    output = check_path(out_dir if out_dir is not None else path.with_suffix(".out"), restricted=restricted)
    if path.is_relative_to(output):
        raise ToolError("invalid_output", "Output cannot contain the source file.")
    if restricted and output.parent != path.parent:
        raise ToolError("invalid_output", "MCP conversion writes alongside its source.")
    digest = file_hash(path)
    key = cache_key(digest, opts, config)
    if output.exists():
        existing = load_json(output, "manifest.json")
        if existing.get("source", {}).get("path") != str(path):
            raise ToolError("output_exists", f"Output belongs to another source: {output}", "Choose -o.")
        if not opts.force and existing.get("cache_key") == key and all(
            (output / name).is_file() for name in ("content.md", "outline.json", "index.db", "summary.json")
        ):
            return existing
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".doctool-", dir=output.parent) as temporary:
        stage = Path(temporary) / "output"
        stage.mkdir()
        extractor = import_module(f"doctool.extractors.{EXTRACTORS[kind]}")
        try:
            extracted = extractor.extract(path, stage, opts)
        except ToolError:
            raise
        except ImportError as exc:
            raise ToolError("dependency_missing", str(exc), "Reinstall doctool with its format dependencies.", 2) from exc
        except Exception as exc:
            raise ToolError("extraction_failed", str(exc), "Check that the input is a valid, readable document.", 2) from exc
        if file_hash(path) != digest:
            raise ToolError("source_changed", "Source changed during conversion.", "Retry once writes finish.", 2)
        markdown = extracted.markdown
        content_path = stage / "content.md"
        content_path.write_bytes(markdown.encode("utf-8"))
        patterns = config.get("id_patterns", DEFAULT_IDS)
        try:
            outline, ids, headings, locations = make_index(stage, markdown, path.stem, patterns,
                                                           extracted.location_offsets)
        except re.error as exc:
            raise ToolError("invalid_id_patterns", str(exc), "Check id_patterns in doctool.toml.") from exc
        write_json(stage / "outline.json", outline)
        if ids["ids"] or ids["dangling_references"]:
            write_json(stage / "ids.json", ids)
        counts = write_tables(stage, extracted.tables)
        if opts.sections:
            section_dir = stage / "sections"
            section_dir.mkdir()
            for index, section in enumerate(outline["sections"], 1):
                start, end = section["char_range"]
                (section_dir / f"section_{index:03}.md").write_bytes(markdown[start:end].encode())
        source_stats = extracted.source_stats
        original_text = source_stats.pop("text", markdown if kind in {"md", "markdown", "html", "htm", "txt"} else None)
        if original_text is not None:
            source_stats.update(word_counts(original_text))
        source_stats["table_cells"] = counts
        if kind in {"md", "markdown", "txt"}:
            source_stats["passthrough"] = True
        stats = {**word_counts(markdown), "headings": headings, "tables": len(counts),
                 "images": len(extracted.images), "ids_found": len(ids["ids"]),
                 "estimated_tokens": outline["total_estimated_tokens"]}
        for kind_key, field in (("p", "pages"), ("s", "slides"), ("sh", "sheets")):
            if field in source_stats:
                stats[field] = sum(entry[0] == kind_key for entry in locations)
        manifest = {"schema_version": "1.0", "tool_version": __version__, "out_dir": str(output),
                    "source": {"path": str(path), "sha256": digest, "format": kind, "size_bytes": path.stat().st_size},
                    "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "stats": stats, "source_stats": source_stats, "cache_key": key,
                    "content_sha256": file_hash(content_path),
                    "ocr": {"used": bool(extracted.ocr_pages), "pages": extracted.ocr_pages},
                    "warnings": extracted.warnings}
        if extracted.sheets:
            manifest["sheets"] = extracted.sheets
        verification = verify_output(stage, manifest)
        for check in verification["checks"]:
            if check["status"] != "pass":
                manifest["warnings"].append(warning("VERIFY_MISMATCH",
                    f"{check['check']}: expected {check['expected']}, found {check['actual']}.",
                    check["location"], "high" if check["status"] == "fail" else "medium"))
        manifest["verification"] = verification
        manifest["verified"] = verification["status"] == "pass"
        write_json(stage / "manifest.json", manifest)
        write_json(stage / "summary.json", {
            **{key: manifest[key] for key in ("out_dir", "source", "stats", "verified")},
            "warning_count": len(manifest["warnings"]), "warnings": manifest["warnings"][:12],
            "sheets": [{"name": sheet["name"], "rows": sheet["rows"], "hidden": sheet["hidden"]}
                       for sheet in manifest.get("sheets", [])[:100]],
        })
        backup = Path(temporary) / "previous"
        if output.exists():
            previous = load_json(output, "manifest.json")
            if previous.get("source", {}).get("path") != str(path):
                raise ToolError("output_exists", f"Output belongs to another source: {output}")
            output.rename(backup)
        try:
            stage.rename(output)
        except OSError:
            if backup.exists() and not output.exists():
                backup.rename(output)
            raise
    return manifest
