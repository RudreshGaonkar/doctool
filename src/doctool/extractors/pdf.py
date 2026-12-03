import re
from collections import Counter

from ..core.errors import ToolError
from ..core.models import warning
from .base import Extraction


def _margin_lines(page):
    for block in page.get_text("blocks"):
        if len(block) >= 7 and block[6] == 0 and (block[1] < page.rect.height * .09 or block[3] > page.rect.height * .91):
            yield from (line.strip() for line in block[4].splitlines() if line.strip())


def extract(path, out_dir, opts):
    import pymupdf
    import pymupdf4llm

    output = Extraction(out_dir)
    advanced_pages = {}
    if opts.advanced_pdf:
        try:
            from docling.document_converter import DocumentConverter
        except ImportError as exc:
            raise ToolError("advanced_pdf_unavailable", "Docling is unavailable.", "Install doctool[pdf-advanced].") from exc
        document = DocumentConverter().convert(path).document
        advanced_pages = {number: document.export_to_markdown(page_no=number) for number in document.pages}
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise ToolError("encrypted_pdf", "PDF requires a password.", "Provide an unlocked copy.")
        repeated = Counter(line for page in pdf for line in set(_margin_lines(page)) if not line.isdecimal())
        outlines = {}
        for depth, title, number in pdf.get_toc():
            if number > 0:
                outlines.setdefault(number, []).append((min(depth, 6), title))
        word_source = []
        images = tables = 0
        for page in pdf:
            number = page.number + 1
            location = {"page": number}
            output.marker("p", number)
            margin = set(_margin_lines(page))
            remove = {line for line in margin if line.isdecimal() or repeated[line] >= 3}
            original = page.get_text(sort=True)
            plain = "\n".join(line for line in original.splitlines() if line.strip() not in remove)
            word_source.append(plain)
            if len(plain.strip()) < 30:
                output.result.warnings.append(warning("LOW_TEXT_PAGE", "Page has very little extractable text.", location))
                if opts.ocr:
                    try:
                        import pytesseract
                        from PIL import Image
                        pix = page.get_pixmap(dpi=250, colorspace=pymupdf.csRGB)
                        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                        recognized = pytesseract.image_to_string(image, timeout=90)
                    except (ImportError, RuntimeError, OSError) as exc:
                        raise ToolError("ocr_unavailable", str(exc),
                                        "Install doctool[ocr] and place Tesseract on PATH.", 2) from exc
                    if recognized.strip():
                        plain = recognized
                        output.result.ocr_pages.append(number)
                        output.result.warnings.append(warning("OCR_REVIEW", "Review OCR against the source page.", location))
                    else:
                        output.result.warnings.append(warning("OCR_LOW_CONFIDENCE", "OCR returned no text.", location, "high"))
            try:
                if number in advanced_pages:
                    markdown = advanced_pages[number]
                elif number in output.result.ocr_pages:
                    markdown = plain
                else:
                    markdown = pymupdf4llm.to_markdown(pdf, pages=[page.number], show_progress=False,
                                                       ignore_images=True, ignore_graphics=True)
            except Exception as exc:
                markdown = plain
                output.result.warnings.append(warning("PDF_LAYOUT_FALLBACK", f"Using text-layer order: {exc}", location))
            markdown = "\n".join(line for line in markdown.splitlines()
                                 if line.strip(" *#\t") not in remove).strip()
            for depth, title in outlines.get(number, []):
                if not re.search(r"^#+\s+" + re.escape(title) + r"\s*$", markdown, re.M | re.I):
                    output.add("#" * depth + " " + title.replace("\n", " "))
            if markdown:
                output.add(markdown)
            if not opts.advanced_pdf and (
                re.search(r"[∫∑√∏]", original) or
                any(block[0] > page.rect.width * .48 for block in page.get_text("blocks"))
                and any(block[2] < page.rect.width * .52 for block in page.get_text("blocks"))
            ):
                output.result.warnings.append(warning("READING_ORDER_UNCERTAIN",
                    "Review equations or column order. Try --advanced-pdf.", location))
            try:
                detected = page.find_tables().tables
                tables += len(detected)
                for table in detected:
                    rows = [[cell if cell is not None else "" for cell in row] for row in table.extract()]
                    if not rows or any(not any(row) for row in rows):
                        output.result.warnings.append(warning("TABLE_LOW_CONFIDENCE", "Review table detection.", location))
                    output.table(rows)
            except Exception:
                output.result.warnings.append(warning("TABLE_DETECTION_FAILED", "Table detection failed on this page.", location))
            for info in page.get_image_info(xrefs=True):
                images += 1
                asset = pdf.extract_image(info["xref"]) if info["xref"] else None
                if asset is not None:
                    x0, _, x1, bottom = info["bbox"]
                    nearby = page.get_textbox(pymupdf.Rect(x0, bottom, x1, min(page.rect.height, bottom + 30)))
                    caption = nearby.strip() if re.match(r"\s*(?:Fig(?:ure)?\.?|Plate)\s*\d", nearby, re.I) else ""
                    output.image(asset["image"], asset["ext"], caption)
                else:
                    try:
                        rect = pymupdf.Rect(info["bbox"]) & page.rect
                        output.image(page.get_pixmap(clip=rect).tobytes("png"), "png")
                    except (ValueError, RuntimeError):
                        output.result.warnings.append(warning("IMAGE_ONLY_CONTENT", "An inline image could not be saved.", location))
        return output.finish(text="\n".join(word_source), pages=len(pdf), images=images, tables=tables)
