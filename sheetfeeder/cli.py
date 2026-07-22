"""SheetFeeder CLI: run scrapers, validate configs, inspect run history."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from sheetfeeder.cleaning import clean_and_validate
from sheetfeeder.config import SOURCES_DIR, SourceConfig, load_all_sources, load_source
from sheetfeeder.crawler import crawl_source
from sheetfeeder.engines import get_engine
from sheetfeeder.sheets import OUT_DIR, get_writer, meta_row
from sheetfeeder.state import DEFAULT_DB_PATH, StateDB

load_dotenv()

app = typer.Typer(help="SheetFeeder: config-driven scraping pipeline -> Google Sheets / CSV.")
console = Console()

REJECTED_DIR = OUT_DIR / "rejected"


def _run_one_source(source: SourceConfig, state: StateDB, writer) -> dict:
    run_id = state.start_run(source.name)
    console.rule(f"[bold]{source.name}[/bold] ({source.engine})")

    try:
        engine = get_engine(source.engine, source)
        try:
            raw_rows = crawl_source(engine, source)
        finally:
            engine.close()

        result = clean_and_validate(raw_rows, source)

        REJECTED_DIR.mkdir(parents=True, exist_ok=True)
        rejected_path = REJECTED_DIR / f"{source.name}_rejected.csv"
        if not result.rejected_df.empty:
            result.rejected_df.to_csv(rejected_path, index=False)
        elif rejected_path.exists():
            rejected_path.unlink()

        key_hashes = [
            (row["_key_hash"], "|".join(str(row.get(k, "")) for k in source.natural_key))
            for row in result.valid_df.to_dict(orient="records")
        ]
        state.classify_and_record(source.name, key_hashes)

        added, updated = writer.upsert(source.sheet_tab, result.valid_df, source.natural_key)
        meta = meta_row(source.name, source.sheet_tab, result.stats, added, updated, "success")
        writer.write_meta(meta)

        state.finish_run(
            run_id,
            rows_scraped=result.stats["scraped"],
            rows_added=added,
            rows_updated=updated,
            rows_rejected=result.stats["rejected"],
            duplicates_in_batch=result.stats["duplicates_in_batch"],
            output_target=source.sheet_tab,
            status="success",
        )
        return meta

    except Exception as exc:  # noqa: BLE001
        console.print(f"[bold red]FAILED[/bold red] {source.name}: {exc}")
        state.finish_run(
            run_id,
            rows_scraped=0,
            rows_added=0,
            rows_updated=0,
            rows_rejected=0,
            duplicates_in_batch=0,
            output_target=source.sheet_tab,
            status="failed",
            error=str(exc),
        )
        writer.write_meta(meta_row(source.name, source.sheet_tab, {}, 0, 0, "failed"))
        raise


def _print_summary(summaries: list[dict]) -> None:
    table = Table(title="SheetFeeder run summary")
    for col in ["source", "sheet_tab", "rows_scraped", "rows_added", "rows_updated", "rows_rejected", "status"]:
        table.add_column(col)
    for s in summaries:
        style = "red" if s.get("status") != "success" else None
        table.add_row(
            str(s.get("source", "")),
            str(s.get("sheet_tab", "")),
            str(s.get("rows_scraped", 0)),
            str(s.get("rows_added", 0)),
            str(s.get("rows_updated", 0)),
            str(s.get("rows_rejected", 0)),
            str(s.get("status", "")),
            style=style,
        )
    console.print(table)


@app.command()
def run(
    source: Optional[str] = typer.Option(None, "--source", help="Name of a single source to run."),
    all: bool = typer.Option(False, "--all", help="Run every source in sources/."),
):
    """Run one source (--source NAME) or every configured source (--all)."""
    if not source and not all:
        console.print("[red]Specify --source NAME or --all.[/red]")
        raise typer.Exit(code=1)

    configs = load_all_sources()
    if all:
        targets = list(configs.values())
    else:
        if source not in configs:
            console.print(f"[red]Unknown source '{source}'. Available: {', '.join(configs)}[/red]")
            raise typer.Exit(code=1)
        targets = [configs[source]]

    state = StateDB(DEFAULT_DB_PATH)
    writer = get_writer(OUT_DIR)
    summaries = []
    had_failure = False
    try:
        for cfg in targets:
            try:
                summaries.append(_run_one_source(cfg, state, writer))
            except Exception:  # noqa: BLE001
                had_failure = True
                summaries.append({"source": cfg.name, "sheet_tab": cfg.sheet_tab, "status": "failed"})
    finally:
        writer.close()
        state.close()

    _print_summary(summaries)
    if had_failure:
        raise typer.Exit(code=1)


@app.command(name="validate-config")
def validate_config():
    """Validate every YAML file in sources/ without scraping anything."""
    paths = sorted(SOURCES_DIR.glob("*.yaml"))
    if not paths:
        console.print(f"[yellow]No source YAML files found in {SOURCES_DIR}[/yellow]")
        raise typer.Exit(code=1)

    table = Table(title="Source config validation")
    table.add_column("file")
    table.add_column("status")
    table.add_column("detail")

    ok = True
    for path in paths:
        try:
            from sheetfeeder.config import load_source_file

            cfg = load_source_file(path)
            table.add_row(path.name, "[green]OK[/green]", f"{cfg.name} -> tab '{cfg.sheet_tab}'")
        except Exception as exc:  # noqa: BLE001
            ok = False
            table.add_row(path.name, "[red]FAIL[/red]", str(exc))

    console.print(table)
    if not ok:
        raise typer.Exit(code=1)


@app.command()
def history(limit: int = typer.Option(20, help="Number of past runs to show.")):
    """Show past runs recorded in the local SQLite state database."""
    state = StateDB(DEFAULT_DB_PATH)
    try:
        rows = state.get_history(limit=limit)
    finally:
        state.close()

    if not rows:
        console.print("[dim]No runs recorded yet. Run `sheetfeeder run --all` first.[/dim]")
        return

    table = Table(title=f"Last {len(rows)} run(s)")
    for col in [
        "id",
        "source",
        "started_at",
        "status",
        "rows_scraped",
        "rows_added",
        "rows_updated",
        "rows_rejected",
    ]:
        table.add_column(col)
    for r in rows:
        style = "red" if r["status"] != "success" else None
        table.add_row(
            str(r["id"]),
            r["source"],
            r["started_at"],
            r["status"],
            str(r["rows_scraped"]),
            str(r["rows_added"]),
            str(r["rows_updated"]),
            str(r["rows_rejected"]),
            style=style,
        )
    console.print(table)


@app.command()
def scheduler(
    interval_minutes: int = typer.Option(60, help="Minutes between runs."),
    source: Optional[str] = typer.Option(None, "--source", help="Run only this source each cycle."),
):
    """Built-in scheduler: run --all (or --source) on a fixed interval, forever.
    Equivalent to (and an alternative to) a cron entry."""
    console.print(
        f"[bold]SheetFeeder scheduler[/bold]: running every {interval_minutes} min. Ctrl+C to stop."
    )
    try:
        while True:
            if source:
                run(source=source, all=False)
            else:
                run(source=None, all=True)
            console.print(f"[dim]Sleeping {interval_minutes} min until next run...[/dim]")
            time.sleep(interval_minutes * 60)
    except KeyboardInterrupt:
        console.print("[yellow]Scheduler stopped.[/yellow]")


if __name__ == "__main__":
    app()
