"""Unit tests. SoMark is mocked with httpx.MockTransport; the LLM with fakes. No network."""
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from invoice_reader.config import Settings
from invoice_reader.extractor import LLMExtractor, validate_invoice
from invoice_reader.parser import ParseError, SoMarkParser
from invoice_reader.pipeline import PARSE_ONLY_WARNING, Pipeline, discover
from invoice_reader.schemas import (
    InvoiceData,
    InvoiceExtractionResult,
    normalize_currency,
    normalize_date,
    to_decimal,
)

MARKDOWN = "# INVOICE\n\nAcme Pvt Ltd\n\n| Item | Qty | Amount |\n|---|---|---|\n| Widget | 2 | 100.00 |\n"
SOMARK_OK = {
    "code": 0,
    "message": "success",
    "data": {
        "task_id": "t1",
        "error": None,
        "result": {"file_name": "inv.pdf", "outputs": {"markdown": MARKDOWN, "json": {"pages": []}}},
        "metadata": {"page_num": 1},
    },
}


def settings(**kw) -> Settings:
    base = dict(_env_file=None, retry_backoff_s=0, max_retries=2, llm_api_key="")
    return Settings(**{**base, **kw})


def mock_parser(handler, **kw) -> SoMarkParser:
    return SoMarkParser(settings(**kw), client=httpx.Client(transport=httpx.MockTransport(handler)))


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    p = tmp_path / "inv.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    return p


class FakeExtractor:
    def __init__(self, data: dict):
        self.data = data

    def extract(self, markdown: str) -> InvoiceData:
        assert markdown == MARKDOWN
        return InvoiceData.model_validate(self.data)


def result(**fields) -> InvoiceExtractionResult:
    base = {
        "source_file": "x.pdf",
        "parsed_at": "2026-01-01T00:00:00Z",
        "vendor": {"name": "Acme"},
        "invoice_number": "INV-1",
        "invoice_date": "2026-01-05",
    }
    return InvoiceExtractionResult.model_validate({**base, **fields})


# --- parser --------------------------------------------------------------------------


def test_parser_sends_documented_payload_and_saves_raw(pdf, tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode("latin-1")
        return httpx.Response(200, json=SOMARK_OK)

    doc = mock_parser(handler).parse(pdf, tmp_path / "raw")
    assert seen["url"] == "https://free-oxr.somark.ai/api/v1/parse/sync"
    assert seen["body"].count('name="output_formats"') == 2
    assert "markdown" in seen["body"] and 'filename="inv.pdf"' in seen["body"]
    assert doc.markdown == MARKDOWN
    assert doc.markdown_path.read_text() == MARKDOWN
    assert json.loads(doc.json_path.read_text())["code"] == 0


def test_parser_retries_429_then_succeeds(pdf, tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, json={"code": 1133, "message": "busy"})
        return httpx.Response(200, json=SOMARK_OK)

    assert mock_parser(handler).parse(pdf, tmp_path).markdown == MARKDOWN
    assert len(calls) == 3


def test_parser_gives_up_after_max_retries(pdf, tmp_path):
    def handler(request):
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(ParseError, match="after 3 attempts"):
        mock_parser(handler).parse(pdf, tmp_path)


def test_parser_raises_on_nonzero_code_even_with_http_200(pdf, tmp_path):
    handler = lambda r: httpx.Response(200, json={"code": 1133, "message": "bad file", "data": None})
    with pytest.raises(ParseError, match="bad file"):
        mock_parser(handler).parse(pdf, tmp_path)


@pytest.mark.parametrize(
    "name, content, match",
    [("a.txt", b"x", "unsupported extension"), ("big.pdf", b"x" * 2048, "over the"), ("e.png", b"", "empty")],
)
def test_parser_validation(tmp_path, name, content, match):
    p = tmp_path / name
    p.write_bytes(content)
    parser = mock_parser(lambda r: pytest.fail("should not call API"), max_file_mb=0.001)
    with pytest.raises(ParseError, match=match):
        parser.parse(p, tmp_path)


def test_parser_missing_file(tmp_path):
    with pytest.raises(ParseError, match="not found"):
        mock_parser(lambda r: None).parse(tmp_path / "nope.pdf", tmp_path)


# --- normalisation -----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2026-03-04", "2026-03-04"),
        ("04/03/2026", "2026-03-04"),  # day-first
        ("04-03-2026", "2026-03-04"),
        ("4.3.2026", "2026-03-04"),
        ("4 Mar 2026", "2026-03-04"),
        ("March 4th, 2026", "2026-03-04"),
        ("04-Mar-26", "2026-03-04"),
        ("12/31/2026", "2026-12-31"),  # falls back to month-first when day-first is invalid
        (None, None),
        ("", None),
        ("sometime soon", "sometime soon"),  # kept, then flagged by the validator
    ],
)
def test_normalize_date(raw, expected):
    assert normalize_date(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [("₹", "INR"), ("Rs.", "INR"), ("inr", "INR"), ("$", "USD"), ("Euro", "EUR"), ("£", "GBP"), ("usd", "USD"),
     ("dollars", "USD"), ("???", None), (None, None)],
)
def test_normalize_currency(raw, expected):
    assert normalize_currency(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [("₹ 1,234.50", Decimal("1234.50")), (12.5, Decimal("12.5")), ("(10.00)", Decimal("-10.00")), ("", None),
     ("N/A", None), (7, Decimal("7"))],
)
def test_to_decimal(raw, expected):
    assert to_decimal(raw) == expected


def test_schema_normalises_llm_output():
    data = InvoiceData.model_validate(
        {"vendor": {"name": "A"}, "invoice_date": "05/01/2026", "currency": "₹", "grand_total": "1,180.00",
         "line_items": [{"description": "x", "quantity": "2", "line_total": "500"}]}
    )
    assert data.invoice_date == "2026-01-05"
    assert data.currency == "INR"
    assert data.grand_total == Decimal("1180.00")
    assert data.line_items[0].quantity == Decimal("2")


# --- validation ----------------------------------------------------------------------


def test_math_ok_within_tolerance():
    r = result(
        line_items=[{"line_total": "100.00"}, {"line_total": "200.01"}],
        subtotal="300.00", tax_total="54.00", discount_total="4.00", grand_total="350.00",
    )
    assert validate_invoice(r, Decimal("0.02")) == []


def test_math_flags_line_item_mismatch():
    r = result(line_items=[{"line_total": "100"}, {"line_total": "150"}], subtotal="300", grand_total="300")
    assert validate_invoice(r, Decimal("0.02")) == ["line items sum 250 != subtotal 300"]


def test_math_flags_grand_total_mismatch():
    r = result(subtotal="1000", tax_total="180", grand_total="1200")
    (warning,) = validate_invoice(r, Decimal("0.02"))
    assert "1180" in warning and "1200" in warning


def test_math_skips_when_a_line_total_is_missing():
    r = result(line_items=[{"line_total": "100"}, {"line_total": None}], subtotal="300", grand_total="300")
    assert validate_invoice(r, Decimal("0.02")) == []


def test_missing_fields_warn_not_crash():
    r = InvoiceExtractionResult(source_file="x.pdf", parsed_at="2026-01-01T00:00:00Z", invoice_date="soon")
    warnings = validate_invoice(r, Decimal("0.02"))
    assert "missing field: vendor" in warnings
    assert "missing field: invoice_number" in warnings
    assert "missing field: grand_total" in warnings
    assert any("not normalised" in w for w in warnings)


# --- LLM extractor (fake OpenAI client) ---------------------------------------------


def test_llm_extractor_strips_fences_and_validates():
    payload = {"vendor": {"name": "Acme"}, "invoice_date": "2026/01/05", "currency": "usd", "grand_total": 10}
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f"```json\n{json.dumps(payload)}\n```"))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: reply)))
    data = LLMExtractor(settings(llm_api_key="k"), client=client).extract(MARKDOWN)
    assert data.vendor.name == "Acme" and data.invoice_date == "2026-01-05" and data.currency == "USD"


# --- pipeline ------------------------------------------------------------------------


def test_pipeline_full_run_writes_json(pdf, tmp_path):
    parser = mock_parser(lambda r: httpx.Response(200, json=SOMARK_OK))
    extractor = FakeExtractor({
        "vendor": {"name": "Acme Pvt Ltd"}, "invoice_number": "INV-7", "invoice_date": "05-01-2026",
        "currency": "Rs", "line_items": [{"description": "Widget", "line_total": "100.00"}],
        "subtotal": "100", "tax_total": "18", "grand_total": "118",
    })
    out = tmp_path / "out"
    (o,) = Pipeline(settings(), parser, extractor).run([pdf], out)
    assert o.error is None and o.result.validation_warnings == []
    saved = json.loads((out / "inv.pdf.json").read_text())
    assert saved["invoice_date"] == "2026-01-05" and saved["currency"] == "INR" and saved["grand_total"] == "118"
    assert Path(saved["raw_markdown_path"]).read_text() == MARKDOWN


def test_pipeline_parse_only_when_no_llm_key(pdf, tmp_path):
    parser = mock_parser(lambda r: httpx.Response(200, json=SOMARK_OK))
    (o,) = Pipeline(settings(), parser).run([pdf], tmp_path)  # no extractor, no LLM key
    assert o.result.validation_warnings == [PARSE_ONLY_WARNING]
    assert o.result.vendor is None


def test_pipeline_one_bad_file_does_not_stop_batch(pdf, tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"")
    parser = mock_parser(lambda r: httpx.Response(200, json=SOMARK_OK))
    outcomes = Pipeline(settings(), parser).run([bad, pdf], tmp_path / "out", parse_only=True)
    assert [o.error is None for o in outcomes] == [False, True]
    assert "empty" in outcomes[0].error


def test_discover_filters_extensions(tmp_path):
    for name in ("a.pdf", "b.PNG", "c.txt", "sub/d.webp"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in discover(tmp_path)] == ["a.pdf", "b.PNG", "d.webp"]
