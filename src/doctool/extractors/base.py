from pathlib import Path
from typing import Protocol

from ..core.models import ConvertOptions, ExtractResult


class Extractor(Protocol):
    def supports(self, path: Path) -> bool: ...
    def extract(self, path: Path, out_dir: Path, opts: ConvertOptions) -> ExtractResult: ...


class Extraction:
    def __init__(self, out_dir):
        self.out_dir = out_dir
        self.result = ExtractResult()
        self.parts = []
        self.offset = 0

    def add(self, text):
        part = text + "\n\n"
        self.parts.append(part)
        self.offset += len(part)

    def marker(self, kind, label):
        self.result.location_offsets.append(self.offset)
        self.add(f"<!-- {kind}:{str(label).replace('--', '—').replace(chr(10), ' ')} -->")

    def table(self, rows):
        self.result.tables.append(rows)
        self.add(f"[table:table_{len(self.result.tables):03}]")

    def image(self, data, extension, caption=""):
        image_dir = self.out_dir / "images"
        image_dir.mkdir(exist_ok=True)
        name = f"fig_{len(self.result.images) + 1:03}.{extension}"
        (image_dir / name).write_bytes(data)
        self.result.images.append(name)
        alt = " ".join(caption.split()).replace("[", "").replace("]", "") or Path(name).stem
        self.add(f"![{alt}](images/{name})")

    def finish(self, **source_stats):
        self.result.markdown = "".join(self.parts)
        self.result.source_stats = source_stats
        return self.result
