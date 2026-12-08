"""CLI: python -m invoice_reader parse <file_or_folder> --out ./output [--parse-only]"""
import logging
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .config import get_settings
from .pipeline import PARSE_ONLY_WARNING, Pipeline, discover

app = typer.Typer(add_completion=False, help="Read invoices with SoMark OXR + an LLM.")
console = Console()


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging.")) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


@app.command()
def parse(
    path: Path = typer.Argument(..., exists=True, help="Invoice file or folder."),
    out: Optional[Path] = typer.Option(None, "--out", "-o", help="Output dir (default: OUTPUT_DIR)."),
    parse_only: bool = typer.Option(False, "--parse-only", help="Run SoMark only; skip LLM extraction."),
) -> None:
    settings = get_settings()
    out_dir = out or settings.output_dir
    files = discover(path)
    if not files:
        console.print(f"[yellow]No supported files in {path}[/]")
        raise typer.Exit(1)

    outcomes = Pipeline(settings).run(files, out_dir, parse_only)

    table = Table(title=f"{len(outcomes)} file(s) -> {out_dir}")
    for col in ("File", "Vendor", "Invoice #", "Total", "Time", "Status"):
        table.add_column(col, overflow="fold")
    for o in outcomes:
        r = o.result
        if r is None:
            status = f"[red]FAILED[/] {o.error}"
        elif r.validation_warnings == [PARSE_ONLY_WARNING]:
            status = "[cyan]parsed[/]"
        elif r.validation_warnings:
            status = "[yellow]" + "; ".join(r.validation_warnings) + "[/]"
        else:
            status = "[green]OK[/]"
        total = f"{r.grand_total} {r.currency or ''}".strip() if r and r.grand_total is not None else ""
        table.add_row(
            o.path.name,
            r.vendor.name if r and r.vendor else "",
            (r.invoice_number or "") if r else "",
            total,
            f"{o.elapsed_s:.1f}s",
            status,
        )
    console.print(table)
    if any(o.result is None for o in outcomes):
        raise typer.Exit(1)
