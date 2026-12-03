import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .errors import ToolError


def doctor(memory=False):
    from ..renderers.base import pandoc_path
    checks = {}
    try:
        checks["pandoc"] = {"available": True, "path": pandoc_path()}
    except ToolError as exc:
        checks["pandoc"] = {"available": False, "hint": exc.hint}
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            import weasyprint
        checks["weasyprint"] = {"available": True, "version": weasyprint.__version__}
    except (ImportError, OSError):
        checks["weasyprint"] = {"available": False,
                               "hint": "Install doctool[render] and Pango. On Windows, set WEASYPRINT_DLL_DIRECTORIES."}
    for name in ("tesseract", "xelatex"):
        path = shutil.which(name)
        checks[name] = {"available": bool(path), "path": path}
    from ..renderers.pdf import chromium_path
    browser = chromium_path()
    checks["chromium"] = {"available": bool(browser), "path": browser}
    if memory:
        checks["memory"] = measure_memory()
    return checks


def measure_memory():
    try:
        import psutil
    except ImportError as exc:
        raise ToolError("psutil_missing", "RSS measurement requires psutil.", "Install doctool[test].") from exc
    from .outline import DEFAULT_IDS, make_index

    with TemporaryDirectory(prefix="doctool-rss-") as temporary:
        root = Path(temporary)
        output = root / "sample.out"
        output.mkdir()
        paragraphs = []
        locations = []
        offset = 0
        for page in range(1, 1001):
            content = (f"<!-- p:{page} -->\n\n# {page} Requirements\n\nFR-{page:04}: Verify payment terms.\n\n"
                       + ("The payment terms apply to recurring invoices and renewals. " * 12) + "\n\n")
            paragraphs.append(content)
            locations.append(offset)
            offset += len(content)
        markdown = "".join(paragraphs)
        (output / "content.md").write_bytes(markdown.encode())
        (output / "manifest.json").write_text("{}")
        make_index(output, markdown, "Sample", DEFAULT_IDS, locations)
        env = {**os.environ, "DOCTOOL_ROOT": str(root), "DOCTOOL_CONFIG": str(root / "doctool.toml")}
        with subprocess.Popen([sys.executable, "-m", "doctool.mcp_server"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env) as process:
            reader = psutil.Process(process.pid)
            request_id = 0

            def call(method, params=None):
                nonlocal request_id
                request_id += 1
                process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id,
                                               "method": method, "params": params or {}}) + "\n")
                process.stdin.flush()
                response = json.loads(process.stdout.readline())
                if "error" in response or response.get("result", {}).get("isError"):
                    raise RuntimeError(response)
                return response

            try:
                call("initialize")
                children = reader.children()
                if os.name == "nt" and len(children) == 1:
                    # A Windows virtual environment can use an executable redirector.
                    reader = children[0]
                idle = reader.memory_info().rss
                peak = idle
                call("tools/list")
                for name, args in (
                    ("get_outline", {"max_depth": 1}),
                    ("read_section", {"section": "500"}),
                    ("read_pages", {"start": 1, "end": 1000}),
                    ("search", {"query": "payment terms"}),
                    ("find_id", {"id": "FR-0500"}),
                ):
                    call("tools/call", {"name": name, "arguments": {"doc": "sample", **args}})
                    memory = reader.memory_info()
                    peak = max(peak, memory.rss, getattr(memory, "peak_wset", 0))
                    linux_status = Path(f"/proc/{reader.pid}/status")
                    if linux_status.is_file():
                        high = next((line.split()[1] for line in linux_status.read_text().splitlines()
                                     if line.startswith("VmHWM:")), "0")
                        peak = max(peak, int(high) * 1024)
                call("tools/call", {"name": "end_server"})
                process.wait(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
    budget = 20_000_000
    return {"idle_rss_bytes": idle, "peak_rss_bytes": peak, "budget_bytes": budget,
            "within_budget": peak <= budget, "pages": 1000}
