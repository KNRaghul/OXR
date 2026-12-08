"""Orchestrates parse -> extract -> validate for one file or a batch. Shared by the CLI and API."""
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Settings
from .extractor import Extractor, LLMExtractor, validate_invoice
from .parser import SUPPORTED_EXTENSIONS, SoMarkParser
from .schemas import InvoiceExtractionResult

log = logging.getLogger(__name__)

PARSE_ONLY_WARNING = "parse-only: LLM extraction skipped, see raw_markdown_path"


@dataclass
class FileOutcome:
    path: Path
    result: Optional[InvoiceExtractionResult]
    error: Optional[str]
    elapsed_s: float


def discover(path: Path) -> list[Path]:
    """A single file, or every supported file under a directory (recursive)."""
    path = Path(path).expanduser()
    if path.is_file():
        return [path]
    return sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS)


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        parser: Optional[SoMarkParser] = None,
        extractor: Optional[Extractor] = None,
    ):
        self.settings = settings
        self.parser = parser or SoMarkParser(settings)
        self._extractor = extractor

    @property
    def extractor(self) -> Extractor:
        if self._extractor is None:
            self._extractor = LLMExtractor(self.settings)
        return self._extractor

    def can_extract(self) -> bool:
        return self._extractor is not None or self.settings.llm_ready

    def process(self, path: Path, out_dir: Path, parse_only: bool = False) -> InvoiceExtractionResult:
        doc = self.parser.parse(Path(path), out_dir / "raw")
        meta = {
            "source_file": str(path),
            "parsed_at": datetime.now(timezone.utc),
            "raw_markdown_path": str(doc.markdown_path),
        }
        if parse_only or not self.can_extract():
            return InvoiceExtractionResult(**meta, validation_warnings=[PARSE_ONLY_WARNING])

        data = self.extractor.extract(doc.markdown)
        result = InvoiceExtractionResult(**data.model_dump(), **meta)
        result.validation_warnings = validate_invoice(result, self.settings.math_tolerance)
        return result

    def run(self, paths: list[Path], out_dir: Path, parse_only: bool = False) -> list[FileOutcome]:
        """Process every file; one failure is logged and recorded, never raised."""
        out_dir.mkdir(parents=True, exist_ok=True)
        if not parse_only and not self.can_extract():
            log.warning("LLM_API_KEY not set: running parse-only (SoMark Markdown/JSON only)")
        outcomes = []
        for path in paths:
            started = time.perf_counter()
            try:
                result = self.process(path, out_dir, parse_only)
                (out_dir / f"{path.name}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
                outcomes.append(FileOutcome(path, result, None, time.perf_counter() - started))
            except Exception as exc:  # noqa: BLE001 - batch must survive any single file
                log.error("failed %s: %s", path.name, exc)
                outcomes.append(FileOutcome(path, None, f"{type(exc).__name__}: {exc}", time.perf_counter() - started))
        return outcomes
