"""Stage 2: Markdown -> InvoiceData (LLM), then deterministic math/field validation."""
import json
import logging
import re
from decimal import Decimal
from typing import Optional, Protocol

from openai import OpenAI

from .config import Settings
from .schemas import InvoiceData, InvoiceExtractionResult

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract structured data from invoices.
The invoice was converted to Markdown by an OCR/layout engine; tables may be HTML.
Return ONLY one JSON object that matches this JSON Schema - no prose, no code fences:

{schema}

Rules:
- Copy values exactly as printed; use null when a field is not present. Never invent values.
- Dates as YYYY-MM-DD. Currency as an ISO 4217 code (INR, USD, EUR, ...).
- Numbers as plain decimals without currency symbols or thousands separators.
- line_total is the line amount before tax; tax_rate is a percent (18 means 18%).
- tax_total is the sum of all taxes (e.g. CGST + SGST + IGST, VAT, sales tax)."""


class Extractor(Protocol):
    def extract(self, markdown: str) -> InvoiceData: ...


class LLMExtractor:
    """Any OpenAI-compatible chat endpoint: OpenAI, Claude, Ollama, vLLM."""

    def __init__(self, settings: Settings, client: Optional[OpenAI] = None):
        self.model = settings.llm_model
        self.client = client or OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=settings.http_timeout_s,
            max_retries=settings.max_retries,  # the openai client backs off exponentially itself
        )
        self.system_prompt = SYSTEM_PROMPT.format(schema=json.dumps(InvoiceData.model_json_schema()))

    def extract(self, markdown: str) -> InvoiceData:
        resp = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            messages=[
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": markdown},
            ],
        )
        content = resp.choices[0].message.content or ""
        return InvoiceData.model_validate_json(_strip_fences(content))


def _strip_fences(text: str) -> str:
    """Some models wrap JSON in ```json ... ``` despite instructions."""
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    return (match.group(1) if match else text).strip()


def validate_invoice(result: InvoiceExtractionResult, tolerance: Decimal) -> list[str]:
    """Flag missing fields and arithmetic mismatches. Never raises."""
    warnings: list[str] = []

    for field in ("vendor", "invoice_number", "invoice_date", "grand_total"):
        if getattr(result, field) is None:
            warnings.append(f"missing field: {field}")
    for field in ("invoice_date", "due_date"):
        value = getattr(result, field)
        if value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            warnings.append(f"{field} not normalised to YYYY-MM-DD: {value!r}")

    totals = [item.line_total for item in result.line_items]
    if result.subtotal is not None and totals and all(t is not None for t in totals):
        line_sum = sum(totals, Decimal(0))
        if abs(line_sum - result.subtotal) > tolerance:
            warnings.append(f"line items sum {line_sum} != subtotal {result.subtotal}")

    if result.subtotal is not None and result.grand_total is not None:
        expected = result.subtotal + (result.tax_total or 0) - (result.discount_total or 0)
        if abs(expected - result.grand_total) > tolerance:
            warnings.append(
                f"subtotal + tax - discount = {expected} != grand_total {result.grand_total}"
            )
    return warnings
