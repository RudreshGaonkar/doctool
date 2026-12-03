# doctool | Local MCP Server and CLI for PDF, Word, Excel, and PowerPoint

Doctool is a local Model Context Protocol (MCP) server and command-line tool for reading business documents with AI agents. Convert PDF, Word (DOCX), Excel (XLSX), and PowerPoint (PPTX) files into searchable Markdown and structured data. Read an outline first, then fetch only the relevant sections, pages, tables, or spreadsheet rows to reduce the document text sent to an AI model. Doctool also converts Markdown to PDF and Word.

Use the same server with Antigravity IDE, Claude Code, Codex, Cursor, Gemini CLI, VS Code, and other clients that support local stdio MCP. Doctool processes files locally. Your AI client may send the excerpts it reads to its model provider.

[Install](#install-the-doctool-mcp-server) · [Antigravity IDE setup](#antigravity-ide-mcp-setup) · [Stop and restart](#stop-and-restart-the-mcp-server) · [CLI examples](#document-conversion-and-search-cli-examples) · [Configuration](#configure-local-document-access-and-rendering)

## Install the doctool MCP server

Run this from the project folder with Python 3.11 or later and choose your MCP client when prompted.

```powershell
python install.py
```

For unattended setup, pass `--client` with your choice, for example `python install.py --client claude-code`.

| Client | `--client` | Registration |
| --- | --- | --- |
| Antigravity | `antigravity` | Workspace `.agents/mcp_config.json`. [Antigravity MCP](https://antigravity.google/docs/ide-mcp) |
| Claude Code | `claude-code` | Workspace `.mcp.json`. Claude Code may prompt for approval when you open the workspace. [Claude Code MCP](https://code.claude.com/docs/en/mcp) |
| Codex | `codex` | Runs `codex mcp add` with the Codex CLI on PATH. The user registration points to the selected workspace. |
| Cursor | `cursor` | Workspace `.cursor/mcp.json`. [Cursor MCP](https://cursor.com/guides/coding-agent-mcp) |
| Gemini CLI | `gemini-cli` | Workspace `.gemini/settings.json`. [Gemini CLI MCP](https://geminicli.com/docs/tools/mcp-server/) |
| VS Code | `vscode` | Workspace `.vscode/mcp.json`. [VS Code MCP](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) |
| Other local stdio client | `generic` | Prints the server JSON with its launch command, arguments, and environment. |
| CLI only | `none` | Installs the CLI. |

For other local stdio clients, use `python install.py --client generic` and paste the generated settings into your client. If your client uses a JSON server map, update it directly with `python install.py --client generic --config path/to/settings.json`. Use `--config-key servers` or the key your client expects in place of the default `mcpServers`. Without a terminal or an explicit client choice, the installer prints the portable configuration.

The installer creates `.venv` and preserves other entries in existing standard JSON configuration files. Use `--workspace PATH` to point doctool at your document workspace. Generated entries contain machine-local absolute paths. Installation downloads packages. Routine document processing uses local files.

### Antigravity IDE MCP setup

Open an Antigravity terminal in the workspace that contains your documents. Run the installer using the path to your doctool checkout.

```powershell
python "C:\path\to\doctool\install.py" --client antigravity
```

Run this once per workspace. Each workspace gets its own `.agents/mcp_config.json`, and registrations from the same doctool checkout share its Python environment. Open the MCP panel in Antigravity to start or reconnect doctool. [Antigravity MCP setup](https://antigravity.google/docs/ide-mcp)

## Stop and restart the MCP server

Tell the AI to call **`end_server`** after its last doctool operation. The server sends a confirmation and exits. When you need it again, use your MCP client's **Start**, **Restart**, or **Reconnect** action to launch a fresh process from the saved registration. Clients with automatic startup or restart enabled may launch a fresh process themselves.

For a terminal-managed connection, launch a fresh process with `doctool-mcp` or `doctool mcp`. Closing stdin also ends the process.

Suggested project agent instruction:

> Convert the file, get its outline, then read only the sections or pages needed. Check conversion and render warnings before relying on results. When finished, call `end_server`. If another document task needs MCP, start or reconnect doctool through the client. Use the CLI if your session has shell access and the client cannot reconnect.

## Document conversion and search CLI examples

Activate the environment or use `.venv/Scripts/doctool.exe` on Windows and `.venv/bin/doctool` on macOS/Linux. If Windows application control blocks generated launchers, use `.venv/Scripts/python -m doctool.cli` with the same arguments.

```text
doctool convert specs.docx --json
doctool outline specs.out --depth 2 --json
doctool read specs.out --section 4.2 --max-tokens 1200 --json
doctool search specs.out "payment terms" --json
doctool find specs.out FR-012 --json
doctool table specs.out table_001 --format md --json
doctool sheet budget.out Budget --sql "SELECT Item, Total FROM Budget WHERE Total > 100" --json
doctool verify specs.docx specs.out --json
doctool render writeup.md --to docx --toc --json
doctool render writeup.md --to pdf --json
doctool doctor --json
```

Repeat a bounded request with the returned `next_cursor` to continue. The offline token estimator uses approximately three UTF-8 bytes per token. Conversion caches by source SHA-256, configuration, options, and tool version. Use `--force` to rebuild. Each render creates a `.render.json` report alongside the document.

## Configure local document access and rendering

Place `doctool.toml` at the workspace root. Without an allow-list, MCP can access the registered workspace and its descendants. Paths outside the configured roots are rejected. Standalone CLI operations apply the allow-list when configured.

```toml
allowed_roots = ["."]
default_max_tokens = 4000
worker_timeout_seconds = 300
worker_memory_mb = 2048
default_template = "default"
pdf_engine = "weasyprint"
```

PDF and Word ship with `default` and `srs` styles. PDF uses WeasyPrint when its native Pango libraries are present. A local Chromium-compatible browser can render offline where Pango is unavailable. `--engine latex` requires XeLaTeX. For Devanagari, install a font such as Noto Sans Devanagari and review the render report. Use `doctool doctor` to check your local engines.

Optional English OCR requires the `ocr` extra and Tesseract on PATH. The `pdf-advanced` extra uses Docling with `--advanced-pdf`. Docling may fetch models on its first use. Cache them before working offline. Rendering blocks remote image fetches by default. The CLI's `--allow-remote-assets` opts in.

## Document verification and memory limits

Read the manifest and render warnings. PDF tables, cross-column reading order, OCR, and equations can require source review. Word page ranges are unavailable without pagination. Workbook formulas that have no cached value still appear in the formulas table. Unsupported chart and Word elements are flagged when detected. `doctool doctor --memory --json` runs the reader against a 1,000-page fixture and checks the resident MCP process against the 20 MB RSS target. Each request uses a short-lived worker. Read workers use byte ranges and read-only SQLite. Install the `test` extra for the memory check and test suite.
