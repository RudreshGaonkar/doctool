from ..core.models import warning
from .base import Extraction


def extract(path, out_dir, opts):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.oxml.ns import qn

    output = Extraction(out_dir)
    presentation = Presentation(path)
    images = tables = 0
    source_text = []

    def visit(shapes, title, number):
        nonlocal images, tables
        for shape in sorted(shapes, key=lambda item: (item.top, item.left)):
            if title is not None and shape.shape_id == title.shape_id:
                continue
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                visit(shape.shapes, None, number)
            elif shape.has_table:
                tables += 1
                rows = [[cell.text if not cell.is_spanned else "" for cell in row.cells] for row in shape.table.rows]
                if any(cell.is_merge_origin for row in shape.table.rows for cell in row.cells):
                    output.result.warnings.append(warning("MERGED_CELLS", "Merged grid cells were flattened.", {"slide": number}))
                output.table(rows)
            elif shape.has_chart:
                try:
                    chart = shape.chart
                    categories = [str(entry.label) for entry in chart.plots[0].categories]
                    series = [(entry.name, list(entry.values)) for entry in chart.series]
                    count = max(len(categories), *(len(values) for _, values in series))
                    rows = [["Category", *(name for name, _ in series)]]
                    for index in range(count):
                        rows.append([categories[index] if index < len(categories) else index + 1,
                                     *(values[index] if index < len(values) else "" for _, values in series)])
                    output.table(rows)
                    tables += 1
                except (AttributeError, IndexError, TypeError, ValueError):
                    workbook = shape.chart.part.chart_workbook.xlsx_part
                    if workbook is not None:
                        assets = out_dir / "images"
                        assets.mkdir(exist_ok=True)
                        name = f"chart_{number}_{shape.shape_id}.xlsx"
                        (assets / name).write_bytes(workbook.blob)
                        output.add(f"[Chart source data](images/{name})")
                    output.result.warnings.append(warning("CHART_DATA_UNAVAILABLE",
                        "Chart could not be flattened to CSV. Review the chart or its embedded workbook.",
                        {"slide": number}))
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                images += 1
                caption = next((entry.get("descr") for entry in shape.element.iter(qn("p:cNvPr"))
                                if entry.get("descr")), "")
                output.image(shape.image.blob, shape.image.ext, caption)
            elif shape.has_text_frame and shape.text.strip():
                source_text.append(shape.text)
                output.add(shape.text)
            elif shape.shape_type not in (MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.LINE, MSO_SHAPE_TYPE.PLACEHOLDER):
                output.result.warnings.append(warning("UNSUPPORTED_SLIDE_SHAPE",
                    f"Review slide shape {shape.shape_type}.", {"slide": number}))

    for number, slide in enumerate(presentation.slides, 1):
        output.marker("s", number)
        title = slide.shapes.title
        heading = title.text.replace("\n", " ").strip() if title is not None else ""
        if heading:
            source_text.append(heading)
        output.add(f"# {heading or f'Slide {number}'}")
        visit(slide.shapes, title, number)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text
            if notes.strip():
                source_text.append(notes)
                output.add("**Speaker notes**\n\n" + notes)
    return output.finish(text="\n".join(source_text), slides=len(presentation.slides), tables=tables,
                         images=images, headings=len(presentation.slides))
