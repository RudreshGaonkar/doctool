# doctool: Project Spec

A standalone tool that converts PDF, DOCX, XLSX and PPTX files into a structured, token-efficient form that AI can read selectively, without losing data. It also works in the other direction: it renders Markdown files into finished PDF and DOCX documents. It runs as a CLI (manual use or AI via shell) and as an MCP server (AI calls tools directly). It is IDE-agnostic: it works in Antigravity, VS Code, or any terminal.

> Working name `doctool` is a placeholder. Rename freely.

---

## 1. Goals

1. Cut the tokens an AI spends on documents. The AI reads an outline first, then only the sections it needs.
2. No silent data loss. Every conversion is checked against the source and warnings are recorded.
3. One core library, two thin interfaces (CLI and MCP), so behavior never drifts.
4. Works offline by default. Optional features (OCR, image descriptions) are opt-in.
5. Two directions, one tool. Documents in (PDF/DOCX/XLSX/PPTX to structured Markdown) and documents out (Markdown to PDF/DOCX), so an AI can read cheaply and also produce polished deliverables from Markdown it writes.

## 2. Primary use cases

- SRS, BRD and PRD documents (DOCX/PDF): heading hierarchy, requirement IDs, tables, traceability matrices.
- Research papers (PDF): two-column layout, equations, tables, figure captions, references.
- Code docs (MD/HTML/PDF/DOCX): exact code blocks, API tables.
- Business files: DOCX, XLSX, PPTX with tables, charts, speaker notes.

## 3. Non-goals (v1)

- No editing or writing back to source documents (read-only on inputs). Rendering always writes new files and never overwrites an input.
- Rendering is not a full desktop-publishing engine: no pixel-perfect layout control, no WYSIWYG editing.
- No cloud services required.
- No GUI.
- No AI-generated image descriptions in v1 (hook left in place).

---

## 4. Architecture

```
doctool/
  pyproject.toml
  README.md
  src/doctool/
    __init__.py
    core/
      convert.py      # orchestrates extraction -> output folder
      outline.py      # build and load outline.json
      reader.py       # read_section, read_pages with token limits
      search.py       # keyword search with snippets and locations
      ids.py          # requirement ID detection and lookup
      tables.py       # table extraction, CSV export
      sheets.py       # xlsx summaries, SQLite store, query
      verify.py       # source vs output loss report
      render.py       # orchestrates Markdown -> DOCX / PDF
      tokens.py       # token estimation
      cache.py        # file-hash keyed cache
      models.py       # dataclasses / pydantic models for all JSON
      errors.py       # structured error types
    extractors/
      base.py         # Extractor interface
      docx.py
      pdf.py
      pptx.py
      xlsx.py
      md.py           # passthrough: chunk and index only
    renderers/
      base.py         # Renderer interface
      docx.py         # Markdown -> DOCX
      pdf.py          # Markdown -> PDF
      templates/      # reference.docx, pdf.css, default front matter
    cli.py            # Typer wrapper over core
    mcp_server.py     # MCP wrapper over core
  tests/
    fixtures/         # sample docx/pdf/pptx/xlsx
    test_*.py
```

Rule: `cli.py` and `mcp_server.py` contain no business logic. They parse arguments, call `core`, and format output.

### Extractor interface

```python
class Extractor(Protocol):
    def supports(self, path: Path) -> bool: ...
    def extract(self, path: Path, out_dir: Path, opts: ConvertOptions) -> ExtractResult: ...
```

`ExtractResult` holds: markdown text with location markers, list of tables, list of images, list of warnings, source statistics (for verify).

### Libraries (starting choices)

| Task | Library |
|---|---|
| DOCX | python-docx (structure), pandoc as optional fallback |
| PDF (text layer) | PyMuPDF + pymupdf4llm |
| PDF (hard layouts, papers) | Docling (optional extra) or Marker (optional extra) |
| PPTX | python-pptx |
| XLSX | openpyxl (formulas, hidden sheets, comments), pandas, sqlite3 |
| OCR (optional) | Tesseract via pytesseract, or PaddleOCR |
| Render: Markdown parsing | markdown-it-py (tables, footnotes, front matter plugins) |
| Render: MD to DOCX | pandoc with a `reference.docx` template (primary); python-docx for post-processing |
| Render: MD to PDF | Markdown to HTML (markdown-it-py + CSS) then WeasyPrint (primary, offline); pandoc + LaTeX as optional engine for math-heavy documents |
| CLI | Typer |
| MCP | official MCP Python SDK (FastMCP) |
| Models | pydantic |
| Tokens | tiktoken (approximate; document that it is an estimate) |

Heavy dependencies (Docling, Marker, OCR) go in optional extras: `pip install doctool[pdf-advanced]`, `doctool[ocr]`. Rendering lives in its own extra: `pip install doctool[render]`. Pandoc and WeasyPrint's system libraries are external to pip, so `doctool doctor` must check for them and print clear install instructions when missing.

---

## 5. Output layout

For each input `report.pdf`, create `report.out/`:

```
report.out/
  content.md         # full text with location markers
  outline.json       # heading tree, ranges, token estimates
  manifest.json      # stats, warnings, versions, source hash
  ids.json           # requirement ID index (if any IDs found)
  tables/            # table_001.csv, table_001.md, ...
  images/            # fig_001.png, ...
  sections/          # optional: one md per top-level section
  sheets.db          # xlsx only: SQLite store of sheet data
```

### Location markers in `content.md`

Use HTML comments so they are invisible when rendered and cheap in tokens:

```
<!-- p:12 -->        page 12 (PDF/DOCX where pages are known)
<!-- s:5 -->         slide 5 (PPTX)
<!-- sh:Budget -->   sheet name (XLSX)
```

Table and image references in the markdown:

```
[table:table_007]   -> tables/table_007.csv
![fig_003](images/fig_003.png)
```

---

## 6. Schemas

### 6.1 `manifest.json`

```json
{
  "schema_version": "1.0",
  "tool_version": "0.1.0",
  "source": {
    "path": "specs/srs_v3.docx",
    "sha256": "...",
    "format": "docx",
    "size_bytes": 123456
  },
  "created_at": "2026-11-17T12:00:00Z",
  "stats": {
    "pages": 84,
    "words": 31200,
    "headings": 142,
    "tables": 37,
    "images": 12,
    "ids_found": 210,
    "estimated_tokens": 46800
  },
  "source_stats": {
    "words": 31220,
    "tables": 37,
    "images": 12
  },
  "ocr": { "used": false, "pages": [] },
  "warnings": [
    {
      "code": "MERGED_CELLS",
      "severity": "medium",
      "location": { "page": 19, "table": "table_011" },
      "message": "Table has merged cells; flattened."
    }
  ],
  "verified": false
}
```

Warning severities: `low`, `medium`, `high`. Codes are stable strings (for example `LOW_TEXT_PAGE`, `MERGED_CELLS`, `EQUATION_DEGRADED`, `OCR_LOW_CONFIDENCE`, `READING_ORDER_UNCERTAIN`, `IMAGE_ONLY_CONTENT`, `HIDDEN_SHEET`).

### 6.2 `outline.json`

```json
{
  "schema_version": "1.0",
  "title": "Software Requirements Specification",
  "total_estimated_tokens": 46800,
  "sections": [
    {
      "id": "4",
      "path": ["4"],
      "title": "Functional Requirements",
      "level": 1,
      "location": { "page_start": 14, "page_end": 40 },
      "char_range": [20350, 61200],
      "estimated_tokens": 12400,
      "children": [
        {
          "id": "4.2",
          "path": ["4", "4.2"],
          "title": "User Management",
          "level": 2,
          "location": { "page_start": 18, "page_end": 22 },
          "char_range": [28100, 36800],
          "estimated_tokens": 2100,
          "children": [],
          "table_ids": ["table_005"],
          "requirement_ids": ["FR-010", "FR-011", "FR-012"]
        }
      ]
    }
  ]
}
```

Section `id` is the document's own numbering when present, otherwise a generated positional id (`s1`, `s1.2`). Always store `char_range` so reads are a cheap slice of `content.md`.

### 6.3 `ids.json`

```json
{
  "schema_version": "1.0",
  "patterns": ["FR-\\d+", "NFR-\\d+", "REQ-\\d+(\\.\\d+)*", "US-\\d+"],
  "ids": {
    "FR-012": {
      "section_id": "4.2",
      "location": { "page": 19 },
      "char_range": [30100, 30650],
      "text": "The system shall allow an administrator to deactivate a user account.",
      "references": ["NFR-004", "FR-009"]
    }
  },
  "dangling_references": ["FR-999"]
}
```

ID patterns are configurable per project (`doctool.toml`). `dangling_references` lists IDs that are mentioned but never defined.

### 6.4 Sheet summary (XLSX)

Written into `manifest.json` under `sheets`:

```json
{
  "sheets": [
    {
      "name": "Budget",
      "hidden": false,
      "rows": 1200,
      "columns": ["Item", "Q1", "Q2", "Q3", "Q4", "Total"],
      "dtypes": ["str", "float", "float", "float", "float", "float"],
      "has_formulas": true,
      "sample_rows": [["Hosting", 100, 100, 120, 120, 440]]
    }
  ]
}
```

Full data lives in `sheets.db` (one table per sheet). Formulas are stored in a parallel `<sheet>__formulas` table.

---

## 7. Core API (signatures)

```python
# convert.py
def convert(path: Path, out_dir: Path | None = None, opts: ConvertOptions | None = None) -> Manifest: ...

# outline.py
def get_outline(out_dir: Path, max_depth: int | None = None) -> Outline: ...

# reader.py
def read_section(out_dir: Path, section: str, max_tokens: int = 4000, cursor: int = 0) -> ReadResult: ...
def read_pages(out_dir: Path, start: int, end: int, max_tokens: int = 4000, cursor: int = 0) -> ReadResult: ...

# search.py
def search(out_dir: Path, query: str, limit: int = 10, snippet_chars: int = 200) -> list[SearchHit]: ...

# ids.py
def find_id(out_dir: Path, requirement_id: str) -> IdResult: ...
def list_dangling(out_dir: Path) -> list[str]: ...

# tables.py
def get_table(out_dir: Path, table_id: str, fmt: Literal["csv", "md"] = "csv", max_rows: int = 200) -> TableResult: ...

# sheets.py
def describe_sheet(out_dir: Path, sheet: str) -> SheetSummary: ...
def query_sheet(out_dir: Path, sheet: str, sql: str | None = None, filters: dict | None = None, limit: int = 100) -> QueryResult: ...

# verify.py
def verify(source: Path, out_dir: Path) -> VerifyReport: ...

# render.py
def render(md_path: Path, to: Literal["docx", "pdf"], out_path: Path | None = None, opts: RenderOptions | None = None) -> RenderResult: ...
def verify_render(md_path: Path, out_path: Path) -> VerifyReport: ...
```

```python
@dataclass
class ReadResult:
    text: str
    location: dict          # section id, pages
    estimated_tokens: int
    truncated: bool
    next_cursor: int | None
```

All read functions are bounded by `max_tokens` and return `truncated` and `next_cursor`.

---

## 8. CLI

```
doctool convert <file> [-o OUT] [--ocr] [--advanced-pdf] [--json]
doctool outline <out_dir> [--depth N] [--json]
doctool read <out_dir> --section 4.2 [--max-tokens 4000] [--cursor N] [--json]
doctool read <out_dir> --pages 40-55 [--max-tokens 4000] [--json]
doctool search <out_dir> "payment terms" [--limit 10] [--json]
doctool find <out_dir> FR-012 [--json]
doctool table <out_dir> table_007 [--format csv|md] [--json]
doctool sheet <out_dir> Budget [--sql "SELECT ..."] [--limit 100] [--json]
doctool verify <file> <out_dir> [--json]
doctool info <out_dir> [--json]
doctool render <file.md> --to docx|pdf [-o OUT] [--template NAME_OR_PATH] [--toc] [--no-verify] [--json]
doctool doctor [--json]
```

`render` writes `<file stem>.docx` or `<file stem>.pdf` next to the Markdown file, or to the path given with `-o`. It refuses to overwrite an existing file unless `--force` is passed. `doctor` checks that pandoc, WeasyPrint's libraries, Tesseract and other external dependencies are present.

Rules:
- `--json` prints exactly one JSON document to stdout and nothing else. Logs and progress go to stderr.
- Exit codes: `0` ok, `1` user error (bad args, not found), `2` conversion/verification problem, `3` unexpected error.
- Error output (JSON mode): `{"error": "section_not_found", "message": "...", "hint": "run outline to list sections"}`.
- Default `convert` output folder: `<file stem>.out/` next to the source, or the path given with `-o`.

---

## 9. MCP server

Run: `doctool-mcp` (stdio transport first). Tools:

| Tool | Arguments | Notes |
|---|---|---|
| `convert_document` | `path`, `ocr?`, `advanced_pdf?` | Returns manifest summary and warnings, never full content |
| `get_outline` | `doc`, `max_depth?` | `doc` is an out folder or short document id |
| `read_section` | `doc`, `section`, `max_tokens?`, `cursor?` | Bounded |
| `read_pages` | `doc`, `start`, `end`, `max_tokens?`, `cursor?` | Bounded |
| `search` | `doc`, `query`, `limit?` | Snippets with locations |
| `find_id` | `doc`, `id` | Tiny result |
| `get_table` | `doc`, `table_id`, `format?`, `max_rows?` | Bounded |
| `query_sheet` | `doc`, `sheet`, `sql?`, `limit?` | Read-only SQL only |
| `verify` | `doc` | Loss report |
| `render_document` | `md_path`, `to` (`docx` or `pdf`), `out_path?`, `template?`, `toc?` | Returns output path, page count, warnings. Never returns the file content |
| `end_server` | none | Replies, flushes its confirmation, and terminates the current stdio process. The client can start a fresh instance when needed. |

Design rules:
1. Keep tool descriptions short. They cost tokens in every conversation.
2. Every read tool has a `max_tokens` default (4000) and returns `truncated` and `next_cursor`.
3. Every result includes locations (section id, page) so the AI can cite and follow up.
4. Errors are short structured objects with a `hint`.
5. No hidden session state. Documents are referenced by out folder path or short id.
6. Source files are read-only. Writes happen only inside the output folder.

### Security

- Allow-list of root folders in `doctool.toml` (`allowed_roots = [...]`). Reject anything outside, including path traversal.
- `query_sheet` accepts a single read-only `SELECT`. Open SQLite in read-only mode.
- Document content is untrusted. Return it as data only. Nothing in the server acts on text found inside a document.
- Do not follow external links or fetch remote resources found in documents.

### Resource budget: MCP server process at or under 20 MB RAM

Requirement: the always-running MCP server process stays at or under **20 MB resident memory (RSS), both idle and while answering requests**. (Assumed to mean 20 MB; confirm in section 19.)

A Python interpreter alone uses roughly 10 MB, and the official MCP SDK plus pydantic, pandas, PyMuPDF and similar libraries use far more, so this budget shapes the architecture.

**Two tiers**

1. **Reader server (the MCP process, always on).** Serves only read operations over already-converted output: `get_outline`, `read_section`, `read_pages`, `search`, `find_id`, `get_table`, `query_sheet`, `info`.
   - Standard library only: `json`, `sqlite3`, `pathlib`, `re`. No pandas, pydantic, tiktoken, PyMuPDF, python-docx or openpyxl inside this process.
   - Code lives in `core/lite/` and imports nothing heavy, even indirectly.
   - Prefer a small hand-written JSON-RPC stdio loop (`initialize`, `ping`, `tools/list`, `tools/call`) over the full MCP SDK if the SDK pushes the process over budget. Decide by measurement.
2. **Workers (short-lived).** `convert_document`, `render_document` and `verify` run as separate subprocesses (`doctool worker ...`) that exit when done, so their memory is released. The MCP tool spawns the worker, waits, and returns only a short summary. Workers are not counted in the 20 MB, but they are transient and get a timeout and a memory cap (configurable).

**Rules for the reader server**

- Never load `content.md` whole. Use `char_range` from the outline, seek to the offset and read only that slice.
- Search uses an on-disk SQLite FTS5 index (`index.db`) built at convert time. The server never builds an index and never holds one in memory.
- SQLite opened read-only, small page cache (`PRAGMA cache_size` of a few hundred KB), memory-mapping off, every query has a `LIMIT`.
- Load `outline.json` per call and release it. No unbounded caches. If a cache exists, it holds a small fixed number of entries.
- No threads, polling or file watchers. Idle means blocked on stdin.
- Every response is bounded by `max_tokens`, so no large strings are built.
- Tool schemas and descriptions stay small.

**Fallbacks if 20 MB cannot be met**

- Reimplement only the reader tier as a small Go or Rust binary that reads the same on-disk files (JSON, Markdown, SQLite). The output folder format is the contract between tiers, so this is possible without changing the rest.
- Or run in CLI-only mode: nothing runs in the background (zero idle memory) and the AI calls `doctool` in the terminal for each action.

**Honest limits**

- Converting or rendering a large document cannot fit in 20 MB. Page-by-page streaming lowers the peak, but PDF, DOCX and OCR libraries need far more while they run. That is why they live in workers.
- The advanced PDF engines (Docling, Marker) load ML models and need hundreds of MB to several GB. Always worker-only.

**Measuring**

- `doctool doctor --memory` starts the reader, runs a scripted session (list tools, outline, read, search, find_id) against a large fixture and prints peak and idle RSS.
- CI fails if the reader exceeds the budget (psutil is a test-only dependency).
- The Python implementation keeps the stdio process resident and dispatches read requests to short-lived standard-library workers as well. Loading SQLite and the indexing modules in-process exceeded the budget on the Windows test host.

---

## 10. Verification (no silent loss)

`verify` compares source and output and reports:

- Word count and number-token count (source vs `content.md`), with a tolerance.
- Table count and cell count per table.
- Page / slide / sheet count against the markers.
- Heading count against outline.
- Pages with very little extracted text (likely scanned or image-only).
- Image count extracted vs present in source.
- For XLSX: row and column counts per sheet, formula count.
- For code blocks: exact-match check of code content where the source has code styling.

Output is a `VerifyReport` with `status: pass | warn | fail`, a list of checks and the manifest warnings. `convert` runs a quick verify automatically and writes the result into `manifest.json`.

---

## 11. Per-format requirements

### DOCX
- Headings from paragraph styles (Heading 1..n), including numbering where the document uses auto-numbering. Resolve list numbering into explicit text so "4.2" is preserved.
- Tables to markdown plus CSV. Detect merged cells and add a warning.
- Lists (nested), bold/italic kept only where it carries meaning (keep it cheap).
- Headers, footers, footnotes, comments: include footnotes and comments in a clearly marked block, drop repeating headers and footers.
- Tracked changes: default to accepted state, record a warning if present.
- Images extracted to `images/`; alt text kept as the caption.
- Page numbers are not stored in DOCX. Estimate via a PDF render only if the optional renderer is available, otherwise omit page markers and use section ids.

### PDF
- Text-layer path: pymupdf4llm for markdown, with headings inferred from font size and the PDF outline if present.
- Strip repeated headers, footers and page numbers.
- Tables: detect and export; warn on low confidence.
- Two-column papers and equations: use the advanced path (Docling or Marker) when `--advanced-pdf` is set, or auto-suggest it when reading order looks wrong.
- Scanned pages: detect by low text per page, warn, and OCR only if `--ocr` is set.
- Keep figure captions attached to the figure reference.
- For papers: extract abstract, headings, references as separate outline entries.

### PPTX
- One section per slide: `<!-- s:N -->`, slide title as the heading.
- Text in reading order (not layout order), tables, speaker notes (always included, marked as notes), alt text for images.
- Charts: export underlying data as CSV where available, otherwise extract the image and add a warning.

### XLSX
- No full dump into markdown by default. Produce per-sheet summaries in the manifest, full data in `sheets.db`.
- Keep formulas and values both. Record hidden sheets, named ranges, comments, merged cells.
- Provide `query_sheet` for filtering instead of reading cells.
- Optional `--as-markdown` for small sheets only (row limit, default 200).

### MD / HTML / code docs
- Passthrough: no conversion, but still produce outline, ids, search index.
- Code blocks must never be reflowed or modified.

---

## 11A. Rendering: Markdown to DOCX and PDF

Purpose: let an AI (or you) write a document as Markdown, which is cheap and easy to edit, and turn it into a finished PDF or Word file with one command.

### Input

- A single `.md` file with optional YAML front matter:

```yaml
---
title: Software Requirements Specification
subtitle: Payments Service
author: Your Name
date: 2026-12-03
version: 1.2
toc: true
template: srs
---
```

- Relative image and link paths resolve against the Markdown file's folder.
- Location markers from `convert` (`<!-- p:12 -->` and similar) are stripped, never rendered.

### What must render correctly

- Headings (levels 1 to 6) mapped to real Word heading styles in DOCX, so the document has working navigation and an auto-generated table of contents. In PDF, headings become bookmarks and the outline panel.
- Paragraphs, bold, italic, inline code, links, block quotes, horizontal rules.
- Ordered and unordered lists, nested, with correct numbering. Preserve explicit numbers like "4.2" when headings carry them.
- Tables (GFM pipe tables): header row, column alignment, repeated header row across page breaks, cell wrapping. Wide tables must not run off the page. In DOCX they become native Word tables, not images.
- Fenced code blocks: monospace font, exact whitespace and indentation, no reflow, optional syntax highlighting. Long lines wrap or scroll, never truncate.
- Images: embedded, scaled to page width, with captions from alt text.
- Footnotes, task lists, definition lists where the parser supports them.
- Math (`$...$`, `$$...$$`): native equations in DOCX through pandoc, and rendered math in PDF (via the LaTeX engine option).
- Unicode text, including Indian scripts (Devanagari and others). The PDF engine must be configured with fonts that cover them. If a glyph is missing, add a warning rather than printing blank boxes silently.
- Page setup: A4 by default, configurable margins, page numbers in the footer, title and version in the header.
- Cover page and table of contents when `toc: true` or `--toc`.
- Mermaid or other diagram code blocks: v1 renders them as code with a warning. Optional later: render to image if a renderer is installed.

### Templates

- DOCX: a `reference.docx` that defines styles (Heading 1..6, Normal, Table, Code, Caption). Users can edit it in Word to change fonts, colors and spacing. Ship `default` and `srs` templates (the `srs` one with numbered headings and a revision history table).
- PDF: a CSS file (`pdf.css`) with print rules (`@page`, margins, headers, footers, page breaks before level-1 headings). Ship `default` and `srs` variants.
- `--template` accepts a built-in name or a path.

### Pipeline

1. Parse front matter and Markdown (markdown-it-py).
2. Resolve and validate local assets (images, includes). Missing asset: warning, placeholder, continue.
3. DOCX: call pandoc with the `reference.docx`, then post-process with python-docx (table style, header and footer, page numbers, repeat table header rows, core properties).
4. PDF: Markdown to HTML with CSS, then WeasyPrint. Optional `--engine latex` uses pandoc with a LaTeX engine for math-heavy documents.
5. Run `verify_render` unless `--no-verify` is set. Write results to a sidecar `<output>.render.json` (warnings, page count, engine and version, source hash).

### Verification for rendering

`verify_render` converts the produced DOCX or PDF back with the normal extractors and compares it with the source Markdown:

- Heading count and heading text.
- Table count and cell count.
- Code block count and exact code text.
- Image count.
- Word and number counts within tolerance.
- No leftover Markdown syntax in the output (stray `|---|`, `**`, backticks, `<!--`).
- Fonts and glyph coverage warnings (missing characters).

A render that fails verification still produces the file, but the result has `status: warn` or `fail` with the reasons, so an AI knows not to hand it over blindly.

### Security

- Output paths must be inside `allowed_roots`. Never write outside them and never overwrite the input `.md`.
- Do not fetch remote images or URLs by default. A `--allow-remote-assets` flag is required, off by default.
- Raw HTML inside Markdown is stripped or escaped by default. No scripts, iframes or external resources end up in the PDF.
- Treat the Markdown as untrusted when it comes from an AI or a third party: nothing in it is executed.

---

## 12. Chunking and indexing

- Split by headings, never mid-requirement. Keep a requirement together with its acceptance criteria.
- Each chunk carries its heading path (`4 > 4.2 > FR-012`) as metadata.
- Search v1: simple full-text (SQLite FTS5) over chunks, no embeddings required. Leave a hook for optional embedding search later.

## 13. Cache

- Key: SHA-256 of source file plus tool version plus options.
- If the cache is valid, `convert` returns immediately.
- `--force` rebuilds.

## 14. Config (`doctool.toml`, optional)

```toml
allowed_roots = ["~/projects", "~/docs"]
id_patterns = ["FR-\\d+", "NFR-\\d+", "REQ-\\d+(\\.\\d+)*", "US-\\d+"]
default_max_tokens = 4000
ocr_engine = "tesseract"
default_template = "default"
pdf_engine = "weasyprint"        # or "latex"
page_size = "A4"
allow_remote_assets = false
```

---

## 15. Using it in MCP clients and terminals

The tool is not an IDE extension, so it works anywhere:

- **Terminal:** run `doctool ...` in the integrated terminal of Antigravity or VS Code. An AI agent with terminal access can call the CLI with `--json`.
- **MCP:** register `doctool-mcp` as an MCP server in the IDE's MCP configuration (stdio command). Each IDE has its own config file location and format, so check the current docs for Antigravity and for VS Code before wiring it.
- **One-command setup:** run `python install.py` and choose your client. Pass `--client` to select Antigravity, Claude Code, Codex, Cursor, Gemini CLI, or VS Code directly. The generic option prints a local stdio configuration or updates a JSON config supplied with `--config`.
- **Agent instructions:** add a short note to the project's agent rules file telling the AI to run `get_outline` first, read only needed sections, and never read whole converted files.

Suggested agent rule text:

```
For PDF, DOCX, XLSX or PPTX files, do not read them directly.
Use doctool: convert once, call get_outline, then read_section / find_id / search.
Check manifest warnings before trusting a section. Run verify for important documents.

To produce a PDF or DOCX, write the content as Markdown first, then run
`doctool render file.md --to pdf` (or docx). Read the render result and fix any
warnings before giving the file to the user.

After the last doctool call, call end_server to terminate the MCP process.
To use doctool again, start or reconnect it through the MCP client.
```

---

## 16. Build order

1. Project skeleton, models, errors, token estimator, cache, CLI and MCP shells.
2. DOCX extractor + outline + read_section + search. Test on a real SRS/BRD.
3. ID extraction (`ids.py`, `find`) + tables export.
4. `verify` and manifest warnings.
5. PDF text-layer extractor (pymupdf4llm), header/footer stripping.
6. Rendering, part 1: Markdown to DOCX (pandoc + reference.docx), `render` command, `doctor` command. Reuse the DOCX extractor in `verify_render`.
7. Rendering, part 2: Markdown to PDF (WeasyPrint + CSS), templates, Unicode and font checks.
8. PPTX extractor.
9. XLSX extractor, `sheets.db`, `query_sheet`.
10. MCP server wiring (including `render_document`) and security allow-list.
11. Advanced PDF path (Docling/Marker) for papers.
12. Packaging, README, CI.

Each step ships with tests and fixture files.

## 17. Testing

- Fixtures: a real-looking SRS (DOCX), a BRD (PDF), a two-column paper (PDF), a deck with notes (PPTX), a workbook with formulas, hidden sheet and merged cells (XLSX).
- Golden tests: expected outline and ids for each fixture.
- Round-trip checks through `verify`.
- Token budget tests: assert that `get_outline` and `find_id` outputs stay under fixed sizes.
- Security tests: path traversal, SQL write attempts, prompt-injection text inside a fixture document is returned as plain data.
- Render fixtures: a Markdown file covering every feature in section 11A (nested lists, wide table, long code block with odd indentation, image, footnote, math, Devanagari text, front matter).
- Render golden tests: render to DOCX and PDF, run `verify_render`, assert pass. Also assert the DOCX has real heading styles and native tables.
- Round trip: Markdown to DOCX/PDF and back through `convert` should preserve headings, tables and code blocks.
- Memory budget tests: start the reader server, run a scripted session against output from a 1000-page document, assert peak and idle RSS stay at or under 20 MB. Assert the reader process never imports pandas, pydantic, PyMuPDF, python-docx or openpyxl.
- Render security tests: output outside `allowed_roots` is rejected, input file is never overwritten, remote images are not fetched, raw `<script>` in Markdown does not reach the output.

## 18. Definition of done (v1)

- Converts DOCX, PDF (text layer), PPTX, XLSX with outline, tables and verify report.
- `get_outline`, `read_section`, `find_id`, `search`, `get_table`, `query_sheet` work from both CLI and MCP.
- `render` produces a correct DOCX and PDF from Markdown (headings, tables, code, images, TOC, Unicode) and reports verification results, from both CLI and MCP.
- The MCP reader server stays at or under 20 MB RSS idle and active; heavy work runs in short-lived workers.
- A 1000-page document can be explored with under ~10K tokens of AI reads for a typical question.
- Known limits are written to manifest warnings, not hidden.

## 19. Open decisions (confirm before coding)

- Final project name and license.
- Minimum Python version (suggest 3.10+).
- Whether Docling or Marker is the default advanced PDF engine (test both on your papers).
- Whether to add image descriptions later (needs a model, breaks offline-by-default).
- Whether page markers for DOCX are worth the extra renderer dependency.
- Whether pandoc is a hard requirement for DOCX rendering, or whether to also ship a pure-Python python-docx fallback for machines without pandoc.
- PDF engine default: WeasyPrint (easy, offline, but needs system libraries and has weaker math) versus a headless Chromium route (best CSS fidelity, heavy) versus pandoc + LaTeX (best math, heavy install). Test on a sample SRS and a math-heavy college note.
- Which built-in templates to ship first (suggest `default` and `srs`), and whether DOCX output should carry a revision history table automatically.
- Whether Mermaid diagrams should be rendered to images in v1 or left as code blocks.
- Confirm the memory budget: 20 MB RSS for the always-on MCP process (idle and active). Is it a hard limit or a target?
- Reader tier implementation: stdlib-only Python with a hand-written JSON-RPC loop (try first), or a Go/Rust binary if Python cannot stay within budget.
- Whether to also keep the full MCP SDK version as an optional "convenience" server (higher memory) for users without the budget limit.
