from pathlib import Path

from .base import pandoc


def _field(paragraph, instruction):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    node = OxmlElement("w:fldSimple")
    node.set(qn("w:instr"), instruction)
    paragraph._p.append(node)


def render(ast, output, metadata, template, toc):
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt

    reference = Path(template) if template not in {"default", "srs"} else output.parent / "reference.docx"
    if template in {"default", "srs"}:
        with reference.open("wb") as stream:
            pandoc(["--print-default-data-file=reference.docx"], stdout=stream)
        model = Document(reference)
        normal = model.styles["Normal"]
        normal.font.name = "Calibri"
        normal.font.size = Pt(11)
        for level in range(1, 7):
            heading = model.styles[f"Heading {level}"]
            heading.font.name = "Calibri"
            heading.font.size = Pt(max(11, 20 - 2 * level))
            heading.paragraph_format.keep_with_next = True
        model.save(reference)
    args = ["--from=json", "--to=docx", "--standalone", f"--reference-doc={reference}", f"--output={output}"]
    if toc:
        args.extend(["--toc", "--toc-depth=6"])
    if template == "srs":
        args.append("--number-sections")
    pandoc(args, ast)
    document = Document(output)
    properties = document.core_properties
    for name in ("title", "subject", "author"):
        if metadata.get(name):
            setattr(properties, name, str(metadata[name]))
    for section in document.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
        margins = metadata.get("margins", {})
        for name in ("top", "bottom", "left", "right"):
            setattr(section, name + "_margin", Mm(float(margins.get(name, 22))))
        header = " · ".join(str(metadata[key]) for key in ("title", "version") if metadata.get(key))
        if header:
            section.header.paragraphs[0].text = header
        _field(section.footer.paragraphs[0], "PAGE")
    for table in document.tables:
        if table.rows:
            table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        table.autofit = True
    if toc:
        settings = document.settings.element
        update = OxmlElement("w:updateFields")
        update.set(qn("w:val"), "true")
        settings.append(update)
        header = next((paragraph for paragraph in document.paragraphs if paragraph.style.name == "Title"), None)
        if header is not None:
            heading = next((paragraph for paragraph in document.paragraphs
                            if paragraph.style.name.startswith("Heading ") and paragraph.text), None)
            if heading is not None:
                heading.paragraph_format.page_break_before = True
    document.save(output)
