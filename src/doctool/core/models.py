from dataclasses import dataclass, field


@dataclass(frozen=True)
class ConvertOptions:
    ocr: bool = False
    advanced_pdf: bool = False
    as_markdown: bool = False
    sections: bool = False
    force: bool = False
    sheet_row_limit: int = 200


@dataclass(frozen=True)
class RenderOptions:
    template: str | None = None
    toc: bool = False
    verify: bool = True
    force: bool = False
    engine: str | None = None
    allow_remote_assets: bool = False


@dataclass
class ExtractResult:
    markdown: str = ""
    tables: list = field(default_factory=list)
    images: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source_stats: dict = field(default_factory=dict)
    location_offsets: list = field(default_factory=list)
    sheets: list = field(default_factory=list)
    ocr_pages: list = field(default_factory=list)


def warning(code, message, location=None, severity="medium"):
    return {"code": code, "severity": severity, "location": location or {}, "message": message}
