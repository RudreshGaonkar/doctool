import re
from collections import defaultdict
from hashlib import sha256
from zipfile import ZipFile

from ..core.models import warning
from .base import Extraction


def _visible_rows(table):
    from docx.table import _Cell
    for row in table.rows:
        cells = [""] * row.grid_cols_before
        for cell in row._tr.tc_lst:
            continuation = cell.vMerge == "continue"
            text = "" if continuation else _Cell(cell, table).text
            cells.extend([text, *([""] * (cell.grid_span - 1))])
        cells.extend([""] * row.grid_cols_after)
        yield cells


def _list_number(paragraph, counters, document):
    from docx.oxml.ns import qn
    numbering = document.part.numbering_part.element
    props = paragraph._p.pPr
    style_props = paragraph.style.element.pPr if paragraph.style else None
    num = props.numPr if props is not None and props.numPr is not None else (
        style_props.numPr if style_props is not None else None)
    if num is None or num.numId is None or not num.numId.val:
        return None
    ident = num.numId.val
    level = num.ilvl.val if num.ilvl is not None else 0
    number = numbering.find(f"./w:num[@w:numId='{ident}']", namespaces=numbering.nsmap)
    if number is None:
        return None
    abstract_id = number.find(qn("w:abstractNumId")).get(qn("w:val"))
    abstract = numbering.find(f"./w:abstractNum[@w:abstractNumId='{abstract_id}']", namespaces=numbering.nsmap)
    if abstract is None:
        return None
    definition = abstract.find(f"./w:lvl[@w:ilvl='{level}']", namespaces=numbering.nsmap)
    override = number.find(f"./w:lvlOverride[@w:ilvl='{level}']", namespaces=numbering.nsmap)
    if override is not None and override.find(qn("w:lvl")) is not None:
        definition = override.find(qn("w:lvl"))
    if definition is None:
        return None
    number_format = definition.find(qn("w:numFmt"))
    if number_format is not None and number_format.get(qn("w:val")) == "bullet":
        return level, "-"
    start = override.find(qn("w:startOverride")) if override is not None else None
    if start is None:
        start = definition.find(qn("w:start"))
    values = counters[ident]
    values[level] = values.get(level, int(start.get(qn("w:val"))) - 1 if start is not None else 0) + 1
    for deeper in list(values):
        if deeper > level:
            del values[deeper]
    label = definition.find(qn("w:lvlText"))
    format_text = label.get(qn("w:val")) if label is not None else f"%{level + 1}."
    fmt = number_format.get(qn("w:val")) if number_format is not None else "decimal"
    return level, re.sub(r"%(\d+)", lambda match: _number_text(values.get(int(match[1]) - 1, 1), fmt),
                         format_text)


def _number_text(number, fmt):
    if fmt in {"lowerLetter", "upperLetter"} and 1 <= number <= 26:
        return chr(ord("A" if fmt == "upperLetter" else "a") + number - 1)
    if fmt in {"lowerRoman", "upperRoman"} and 0 < number < 4000:
        parts = []
        for value, numeral in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"),
                               (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"),
                               (5, "V"), (4, "IV"), (1, "I")):
            count, number = divmod(number, value)
            parts.append(numeral * count)
        label = "".join(parts)
        return label if fmt == "upperRoman" else label.lower()
    return str(number)


def _styled_text(paragraph):
    from docx.text.hyperlink import Hyperlink
    from urllib.parse import quote, urlsplit

    def run_text(run):
        text = run.text
        value = text.strip()
        if not value or not (run.bold or run.italic):
            return text
        marks = "*" * (2 * bool(run.bold) + bool(run.italic))
        start = len(text) - len(text.lstrip())
        end = len(text.rstrip())
        return text[:start] + marks + value + marks + text[end:]

    parts = []
    for item in paragraph.iter_inner_content():
        if isinstance(item, Hyperlink):
            name = item.text.replace("[", "\\[").replace("]", "\\]")
            url = item.url or ("#" + item.fragment if item.fragment else "")
            if url and urlsplit(url).scheme.lower() in {"", "http", "https", "mailto"}:
                parts.append(f"[{name}]({quote(url, safe='/:?&=#%+@')})")
            else:
                parts.append(item.text)
        else:
            parts.append(run_text(item))
    return "".join(parts)


def extract(path, out_dir, opts):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    from lxml import etree

    document = Document(path)
    body = document.element.body
    output = Extraction(out_dir)
    source_text = []
    code = []
    code_hashes = []
    headings = 0
    counters = defaultdict(dict)

    def flush_code():
        if code:
            block = "\n".join(code)
            fence = "`" * max(3, max((len(run) + 1 for run in re.findall(r"`+", block)), default=3))
            output.add(fence + "\n" + block + "\n" + fence)
            code_hashes.append(sha256(block.encode()).hexdigest())
            code.clear()

    if body.xpath(".//w:ins | .//w:del | .//w:moveTo | .//w:moveFrom"):
        output.result.warnings.append(warning("TRACKED_CHANGES", "The accepted revision state is shown."))
        for element in body.xpath(".//w:del | .//w:moveFrom"):
            element.getparent().remove(element)
        for element in reversed(body.xpath(".//w:ins | .//w:moveTo")):
            parent = element.getparent()
            for child in list(element):
                element.addprevious(child)
            parent.remove(element)
    if body.xpath(".//w:txbxContent | .//w:sdt | .//m:oMath"):
        output.result.warnings.append(warning("DOCX_COMPLEX_CONTENT",
            "Text boxes, structured controls or native equations may need review.", severity="high"))

    for item in document.iter_inner_content():
        if not isinstance(item, Paragraph):
            flush_code()
            if item._tbl.xpath(".//w:gridSpan | .//w:vMerge"):
                output.result.warnings.append(warning("MERGED_CELLS", "Merged grid cells were flattened.",
                    {"table": f"table_{len(output.result.tables) + 1:03}"}))
            if item._tbl.xpath(".//w:tbl | .//a:blip"):
                output.result.warnings.append(warning("DOCX_NESTED_TABLE_CONTENT",
                    "Nested tables or embedded images require source review.", severity="high"))
            output.table(list(_visible_rows(item)))
        else:
            text = item.text
            source_text.append(text)
            style = item.style.name if item.style else ""
            heading = re.fullmatch(r"Heading ([1-9])", style)
            if style.lower() in {"source code", "code", "code block"}:
                code.append(text)
            else:
                flush_code()
                if text.strip():
                    numbered = _list_number(item, counters, document)
                    if heading:
                        headings += 1
                        label = f"{numbered[1]} " if numbered and numbered[1] != "-" else ""
                        output.add("#" * min(int(heading[1]), 6) + " " + label + text)
                    elif numbered:
                        output.add("    " * numbered[0] + numbered[1] + " " + _styled_text(item))
                    else:
                        output.add(_styled_text(item))
        scope = item._p if isinstance(item, Paragraph) else item._tbl
        for blip in scope.xpath(".//a:blip"):
            relation = blip.get(qn("r:embed"))
            part = document.part.related_parts.get(relation)
            if part is None:
                output.result.warnings.append(warning("DOCX_LINKED_IMAGE", "An external or missing image was skipped."))
                continue
            drawing = next((ancestor for ancestor in blip.iterancestors() if ancestor.tag == qn("w:drawing")), None)
            metadata = drawing.xpath(".//wp:docPr") if drawing is not None else []
            caption = metadata[0].get("descr", "") if metadata else ""
            output.image(part.blob, part.partname.ext, caption)
    flush_code()
    with ZipFile(path) as archive:
        for name, title in (("footnotes", "Footnotes"), ("endnotes", "Endnotes"), ("comments", "Comments")):
            part = f"word/{name}.xml"
            if part not in archive.namelist():
                continue
            root = etree.fromstring(archive.read(part), parser=etree.XMLParser(resolve_entities=False, no_network=True))
            output.add(f"## {title}")
            headings += 1
            for entry in root:
                text = " ".join(entry.itertext()).strip()
                text = " ".join(value.text or "" for value in entry.iter(qn("w:t"))) or text
                if text:
                    source_text.append(text)
                    output.add(f"- [{entry.get(qn('w:id'), '')}] {text}")
    return output.finish(text="\n".join(source_text), headings=headings, tables=len(document.tables),
                         images=len(body.xpath(".//a:blip")), code_block_hashes=code_hashes)
