# invoice-reader

Invoice PDFs/images → validated JSON.

1. **Parse** with SoMark OXR (layout, reading order, tables, OCR) → Markdown + layout JSON
2. **Extract** fields with any OpenAI-compatible LLM into a Pydantic v2 schema
3. **Validate** arithmetic and required fields → `validation_warnings` (never crashes)

## Quickstart

```bash
cd OXR
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'     # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'
cp .env.example .env                                        # works as-is with the Free OXR API

.venv/bin/python -m pytest -q                               # unit tests (no network)

# Stage 1 only — no LLM key needed; inspect output/raw/<file>.md and <file>.somark.json
.venv/bin/python -m invoice_reader parse ./samples/invoice.pdf --out ./output --parse-only

# Full pipeline — set LLM_API_KEY (and LLM_BASE_URL / LLM_MODEL) in .env first
.venv/bin/python -m invoice_reader parse ./samples/ --out ./output

# API
.venv/bin/uvicorn invoice_reader.api:app --port 8080
curl localhost:8080/health
curl -F 'file=@samples/invoice.pdf' 'localhost:8080/extract'            # add ?parse_only=true to skip the LLM
```

Without `LLM_API_KEY`, the CLI and API fall back to parse-only automatically and log a warning.

## Outputs (`--out`, default `OUTPUT_DIR`)

| File | Contents |
|---|---|
| `<filename>.json` | `InvoiceExtractionResult` (e.g. `inv.pdf.json`) |
| `raw/<filename>.md` | SoMark Markdown |
| `raw/<filename>.somark.json` | Full SoMark response, incl. layout blocks with bboxes |

## Backends

| | `SOMARK_BASE_URL` | `SOMARK_API_KEY` |
|---|---|---|
| Free OXR API (testing only, 10 MB / 20 pages) | `https://free-oxr.somark.ai/api/v1` | `dummy` |
| Self-hosted OXR-1.0 | `http://localhost:8000/v1` | `dummy` |
| SoMark Cloud | your endpoint | your key |

The parser calls `POST {SOMARK_BASE_URL}/parse/sync` as documented at
docs.somark.ai/en/open-source-tools/oxr/sync.md. Files over `MAX_FILE_MB` (default 10) are rejected per-file.

## Files

```
src/invoice_reader/
  config.py     settings from .env
  schemas.py    InvoiceExtractionResult + date/currency/money normalisers
  parser.py     SoMarkParser (httpx, retries 429/5xx/timeouts with exponential backoff)
  extractor.py  LLMExtractor + validate_invoice (math + missing fields)
  pipeline.py   parse → extract → validate; batch survives per-file errors
  cli.py        typer + rich summary table
  api.py        FastAPI: POST /extract, GET /health
tests/test_pipeline.py
```
