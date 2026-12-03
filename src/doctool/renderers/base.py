import json
import shutil
import subprocess
from pathlib import Path

from ..core.errors import ToolError


def pandoc_path():
    command = shutil.which("pandoc")
    if command:
        return command
    try:
        import pypandoc
        for directory in pypandoc.__path__:
            for name in ("pandoc.exe", "pandoc"):
                binary = Path(directory) / "files" / name
                if binary.is_file():
                    return str(binary)
    except ImportError:
        pass
    raise ToolError("pandoc_missing", "Pandoc is unavailable.", "Install doctool[render] or put pandoc on PATH.", 2)


def pandoc(args, data=None, *, stdout=subprocess.PIPE):
    if isinstance(data, dict):
        data = json.dumps(data, ensure_ascii=False).encode("utf-8")
    try:
        result = subprocess.run([pandoc_path(), *args], input=data, stdout=stdout, stderr=subprocess.PIPE,
                                timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError("pandoc_failed", str(exc), "Check the template or renderer installation.", 2) from exc
    if result.returncode:
        raise ToolError("pandoc_failed", result.stderr.decode("utf-8", "replace")[:1000],
                        "Check the Markdown and renderer installation.", 2)
    return result.stdout


def walk(node):
    if isinstance(node, dict):
        if "t" in node:
            yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)
