"""Minimal API: uvicorn invoice_reader.api:app"""
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile

from .config import get_settings
from .parser import ParseError
from .pipeline import Pipeline
from .schemas import InvoiceExtractionResult

app = FastAPI(title="Invoice Reader")


@app.get("/health")
def health() -> dict:
    s = get_settings()
    return {
        "status": "ok" if s.somark_ready else "misconfigured",
        "somark_base_url": s.somark_base_url,
        "llm_ready": s.llm_ready,
        "llm_model": s.llm_model if s.llm_ready else None,
    }


@app.post("/extract", response_model=InvoiceExtractionResult)
def extract(file: UploadFile = File(...), parse_only: bool = False) -> InvoiceExtractionResult:
    settings = get_settings()
    name = Path(file.filename or "upload").name
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        with path.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        try:
            return Pipeline(settings).process(path, settings.output_dir, parse_only)
        except ParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - surface LLM/upstream failures as 502
            raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc
