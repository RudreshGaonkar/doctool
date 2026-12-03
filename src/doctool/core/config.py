import os
from pathlib import Path
import tomllib

from .errors import ToolError


def load_config():
    path = Path(os.environ.get("DOCTOOL_CONFIG", "doctool.toml")).resolve()
    try:
        with path.open("rb") as config_file:
            return tomllib.load(config_file), path.parent
    except FileNotFoundError:
        return {}, path.parent
    except (OSError, ValueError) as exc:
        raise ToolError("invalid_config", str(exc), "Check doctool.toml.") from exc


def allowed_roots():
    config, base = load_config()
    roots = config.get("allowed_roots")
    if roots is None:
        configured_root = os.environ.get("DOCTOOL_ROOT")
        return [Path(configured_root).resolve() if configured_root else base]
    return [(base / Path(root).expanduser()).resolve() for root in roots]


def check_path(path, *, restricted=False):
    candidate = Path(path).expanduser()
    if restricted and not candidate.is_absolute() and os.environ.get("DOCTOOL_ROOT"):
        candidate = Path(os.environ["DOCTOOL_ROOT"]) / candidate
    resolved = candidate.resolve()
    if (restricted or "allowed_roots" in load_config()[0]) and not any(
        resolved.is_relative_to(root) for root in allowed_roots()
    ):
        raise ToolError("path_denied", f"Path is outside allowed roots: {resolved}",
                        "Use a permitted workspace or update doctool.toml.")
    return resolved


def document_path(doc):
    path = Path(doc).expanduser()
    if path.is_absolute() or path.parent != Path("."):
        result = check_path(path, restricted=True)
        if (result / "manifest.json").is_file():
            return result
    else:
        for root in allowed_roots():
            for name in (path.name, path.name + ".out"):
                result = check_path(root / name, restricted=True)
                if (result / "manifest.json").is_file():
                    return result
    raise ToolError("document_not_found", f"Unknown document: {doc}", "Run convert_document first.")
