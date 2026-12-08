"""Stage 1: SoMark / OXR document parsing over the documented REST API (httpx, no SDK).

Endpoint and payload follow docs.somark.ai/en/open-source-tools/oxr/sync.md:
    POST {base_url}/parse/sync   multipart: file, api_key, output_formats=markdown, output_formats=json
    -> {"code": 0, "message": ..., "data": {"result": {"outputs": {"markdown": str, "json": {...}}}}}
"""
import json
import logging
import mimetypes
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import Settings

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
RETRY_STATUS = {429, 500, 502, 503, 504}  # 429 = "a task is already in progress" on the Free API


class ParseError(Exception):
    """File rejected or SoMark returned an error; the batch records it and moves on."""


@dataclass
class ParsedDocument:
    source: Path
    markdown: str
    layout: Optional[dict[str, Any]]
    markdown_path: Path
    json_path: Path
    elapsed_s: float


class SoMarkParser:
    def __init__(self, settings: Settings, client: Optional[httpx.Client] = None):
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.http_timeout_s)

    def validate(self, path: Path) -> None:
        if not path.is_file():
            raise ParseError(f"file not found: {path}")
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ParseError(f"unsupported extension {path.suffix!r} (allowed: {sorted(SUPPORTED_EXTENSIONS)})")
        size_mb = path.stat().st_size / (1024 * 1024)
        if size_mb > self.settings.max_file_mb:
            raise ParseError(f"file is {size_mb:.1f} MB, over the {self.settings.max_file_mb} MB limit")
        if size_mb == 0:
            raise ParseError("file is empty")

    def parse(self, path: Path, raw_dir: Path) -> ParsedDocument:
        """Parse one file and save the raw SoMark response (<name>.md, <name>.somark.json) to raw_dir."""
        path = Path(path)
        self.validate(path)
        started = time.perf_counter()
        body = self._post_sync(path)
        elapsed = time.perf_counter() - started

        outputs = ((body.get("data") or {}).get("result") or {}).get("outputs") or {}
        markdown = outputs.get("markdown") or ""
        if not markdown.strip():
            raise ParseError("SoMark returned no markdown")

        raw_dir.mkdir(parents=True, exist_ok=True)
        md_path = raw_dir / f"{path.name}.md"
        json_path = raw_dir / f"{path.name}.somark.json"
        md_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("parsed %s in %.1fs (%d chars markdown)", path.name, elapsed, len(markdown))
        return ParsedDocument(path, markdown, outputs.get("json"), md_path, json_path, elapsed)

    def _post_sync(self, path: Path) -> dict[str, Any]:
        url = self.settings.somark_base_url.rstrip("/") + "/parse/sync"
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        # Repeated output_formats fields, as in the documented curl example.
        data = {"api_key": self.settings.somark_api_key, "output_formats": ["markdown", "json"]}

        for attempt in range(self.settings.max_retries + 1):
            try:
                with path.open("rb") as fh:
                    resp = self.client.post(url, data=data, files={"file": (path.name, fh, mime)})
                if resp.status_code in RETRY_STATUS:
                    raise _Retryable(f"HTTP {resp.status_code}: {resp.text[:200]}")
            except (httpx.TimeoutException, httpx.TransportError, _Retryable) as exc:
                if attempt == self.settings.max_retries:
                    raise ParseError(f"SoMark unreachable after {attempt + 1} attempts: {exc}") from exc
                delay = self.settings.retry_backoff_s * 2**attempt
                log.warning("SoMark %s (attempt %d), retrying in %.0fs", exc, attempt + 1, delay)
                time.sleep(delay)
                continue

            try:
                body = resp.json()
            except ValueError as exc:
                raise ParseError(f"HTTP {resp.status_code}, non-JSON response: {resp.text[:200]}") from exc
            # The docs say to check `code` even on HTTP 200.
            if resp.status_code >= 400 or body.get("code") != 0:
                raise ParseError(f"HTTP {resp.status_code}, code {body.get('code')}: {body.get('message')}")
            return body
        raise AssertionError("unreachable")


class _Retryable(Exception):
    pass
