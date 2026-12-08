"""Main CLI entry point for Palimpsesto."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from palimpsesto.api.schemas import AskRequest
from palimpsesto.db.session import db

app = typer.Typer(
    name="palimpsesto",
    help="Base de conhecimento com memória temporal para documentos versionados",
    add_completion=True,
)

console = Console()


@app.command()
def ingest(
    path: Path = typer.Argument(..., help="Path to document file or folder"),
    doc: str = typer.Option(..., "--doc", "-d", help="Document title"),
    valid_from: date = typer.Option(
        ..., "--valid-from", help="Date when version becomes valid (YYYY-MM-DD)"
    ),
    valid_to: date | None = typer.Option(
        None, "--valid-to", help="Date when version stops being valid"
    ),
    source_uri: str | None = typer.Option(None, "--source-uri", help="Source URI"),
    version_no: int | None = typer.Option(
        None, "--version-no", help="Explicit version number (overrides auto)"
    ),
) -> None:
    """Ingest a document or folder of documents."""
    from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline

    console.print(f"[bold]Ingesting:[/bold] {path}")
    console.print(f"[bold]Document:[/bold] {doc}")
    console.print(f"[bold]Valid from:[/bold] {valid_from}")
    if valid_to:
        console.print(f"[bold]Valid to:[/bold] {valid_to}")

    is_directory = path.is_dir()  # blocking check done before the event loop

    async def run_ingest() -> None:
        """Async body of the `ingest` command."""
        async with db.session() as session:
            pipeline = IngestionPipeline(session)
            try:
                if is_directory:
                    versions = await pipeline.ingest_folder(
                        folder_path=path,
                        title=doc,
                        valid_from=valid_from,
                        valid_to=valid_to,
                        source_uri=source_uri,
                    )
                    console.print(f"[green]✓[/green] Ingested {len(versions)} version(s)")
                else:
                    version = await pipeline.ingest_document(
                        file_path=path,
                        title=doc,
                        valid_from=valid_from,
                        valid_to=valid_to,
                        source_uri=source_uri,
                        version_no=version_no,
                    )
                    console.print(f"[green]✓[/green] Ingested version {version.version_no}")
            except IngestionError as e:
                console.print(f"[red]✗[/red] Ingestion failed: {e}")
                raise typer.Exit(1) from None

    asyncio.run(run_ingest())


@app.command()
def ask(
    question: str = typer.Argument(..., help="Question to ask"),
    as_of: date | None = typer.Option(
        None, "--as-of", help="Date for temporal filtering (YYYY-MM-DD)"
    ),
) -> None:
    """Ask a question and get answer with sources."""
    console.print(f"[bold]Question:[/bold] {question}")
    if as_of:
        console.print(f"[bold]As of:[/bold] {as_of}")

    async def run_ask() -> None:
        """Async body of the `ask` command."""
        async with db.session() as session:
            from palimpsesto.api.routes.ask import ask as ask_endpoint

            request = AskRequest(
                question=question,
                as_of=as_of,
                confidence_threshold=None,
                known_as_of=None,
            )

            try:
                response = await ask_endpoint(request=request, db=session)
                display_ask_response(response)
            except Exception as e:
                console.print(f"[red]✗[/red] Ask failed: {e}")
                raise typer.Exit(1) from None

    asyncio.run(run_ask())


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query"),
    as_of: date | None = typer.Option(
        None, "--as-of", help="Date for temporal filtering (YYYY-MM-DD)"
    ),
    top_k: int = typer.Option(10, "--top-k", "-k", help="Number of results"),
    min_score: float = typer.Option(0.3, "--min-score", help="Minimum score"),
) -> None:
    """Search for relevant chunks."""
    console.print(f"[bold]Query:[/bold] {query}")
    if as_of:
        console.print(f"[bold]As of:[/bold] {as_of}")

    async def run_search() -> None:
        """Async body of the `search` command."""
        async with db.session() as session:
            from palimpsesto.api.routes.search import search as search_endpoint

            try:
                response = await search_endpoint(
                    q=query,
                    as_of=as_of,
                    top_k=top_k,
                    min_score=min_score,
                    db=session,
                )
                display_search_response(response)
            except Exception as e:
                console.print(f"[red]✗[/red] Search failed: {e}")
                raise typer.Exit(1) from None

    asyncio.run(run_search())


@app.command()
def diff(
    doc: str = typer.Argument(..., help="Document title"),
    from_version: int = typer.Option(..., "--from", help="From version number"),
    to_version: int = typer.Option(..., "--to", help="To version number"),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Show nli_ab/nli_ba/nli_score/similarity/summary"
    ),
) -> None:
    """Compare two document versions."""
    console.print(f"[bold]Document:[/bold] {doc}")
    console.print(f"[bold]From:[/bold] v{from_version} → [bold]To:[/bold] v{to_version}")

    async def run_diff() -> None:
        """Async body of the `diff` command."""
        async with db.session() as session:
            from sqlalchemy import select

            from palimpsesto.api.routes.diff import diff as diff_endpoint
            from palimpsesto.db.models import Document

            # Find document by title
            result = await session.execute(select(Document).where(Document.title == doc))
            document = result.scalar_one_or_none()

            if not document:
                console.print(f"[red]✗[/red] Document not found: {doc}")
                raise typer.Exit(1) from None

            try:
                response = await diff_endpoint(
                    doc=document.id,
                    from_version=from_version,
                    to_version=to_version,
                    db=session,
                )
                display_diff_response(response, verbose=verbose)
            except Exception as e:
                console.print(f"[red]✗[/red] Diff failed: {e}")
                raise typer.Exit(1) from None

    asyncio.run(run_diff())


@app.command()
def contradictions(
    action: str = typer.Argument(..., help="Action: list, confirm, reject"),
    contradiction_id: int | None = typer.Option(None, "--id", help="Contradiction ID"),
    status: str | None = typer.Option(None, "--status", help="Filter by status"),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Show nli_score, mode, signals, nli_status"
    ),
) -> None:
    """Manage contradictions."""
    from palimpsesto.api.schemas import ContradictionUpdate

    async def run_contradictions() -> None:
        """Async body of the `contradictions` command."""
        async with db.session() as session:
            from palimpsesto.api.routes.contradictions import (
                list_contradictions,
                update_contradiction,
            )

            if action == "list":
                try:
                    response = await list_contradictions(
                        status=status,
                        db=session,
                    )
                    display_contradictions(response, verbose=verbose)
                except Exception as e:
                    console.print(f"[red]✗[/red] List failed: {e}")
                    raise typer.Exit(1) from None

            elif action in ("confirm", "reject"):
                if not contradiction_id:
                    console.print("[red]✗[/red] --id required for confirm/reject")
                    raise typer.Exit(1) from None

                new_status = "confirmada" if action == "confirm" else "rejeitada"

                try:
                    await update_contradiction(
                        contradiction_id=contradiction_id,
                        update=ContradictionUpdate(status=new_status),
                        db=session,
                    )
                    console.print(f"[green]✓[/green] Contradiction {contradiction_id} {new_status}")
                except Exception as e:
                    console.print(f"[red]✗[/red] Update failed: {e}")
                    raise typer.Exit(1) from None

            else:
                console.print(f"[red]✗[/red] Unknown action: {action}")
                raise typer.Exit(1) from None

    asyncio.run(run_contradictions())


@app.command()
def health() -> None:
    """Check system health."""

    async def run_health() -> None:
        """Async body of the `health` command."""
        async with db.session() as session:
            from sqlalchemy import text

            try:
                await session.execute(text("SELECT 1"))
                console.print("[green]✓[/green] Database: connected")
            except Exception as e:
                # never swallow a failed DB health check: report AND exit
                # non-zero so `palimpsesto health` + callers/tests can rely
                # on it (no silent success when SELECT 1 fails).
                console.print(f"[red]✗[/red] Database: {e}")
                raise

            # Check Ollama
            from palimpsesto.llm.client import OllamaClient

            client = OllamaClient()
            try:
                healthy = await client.health_check()
                if healthy:
                    console.print("[green]✓[/green] Ollama: connected")
                else:
                    console.print("[yellow]![/yellow] Ollama: not responding")
            except Exception as e:
                console.print(f"[red]✗[/red] Ollama: {e}")

    asyncio.run(run_health())


def display_ask_response(response: Any) -> None:
    """Display ask response in a nice format."""
    console.print("\n[bold green]Answer:[/bold green]")
    console.print(response.answer)

    if response.confidence == "no_evidence":
        console.print("\n[yellow]No sufficient evidence found.[/yellow]")
        return

    console.print(f"\n[bold]Confidence:[/bold] {response.confidence}")
    console.print(f"[bold]As of:[/bold] {response.as_of}")

    if response.sources:
        console.print("\n[bold]Sources:[/bold]")
        table = Table(show_header=True, header_style="bold blue")
        table.add_column("Document")
        table.add_column("Version")
        table.add_column("Section")
        table.add_column("Valid from")

        for source in response.sources:
            table.add_row(
                source.document,
                str(source.version),
                source.section or "N/A",
                str(source.valid_from),
            )

        console.print(table)

    if response.warnings:
        console.print("\n[yellow]Warnings:[/yellow]")
        for warning in response.warnings:
            console.print(f"  • {warning.message}")


def display_search_response(response: Any) -> None:
    """Display search response in a nice format."""
    console.print(f"\n[bold]Found {response.total} results[/bold]")

    if not response.results:
        console.print("[yellow]No results found.[/yellow]")
        return

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("Score", justify="right")
    table.add_column("Document")
    table.add_column("Version")
    table.add_column("Section")
    table.add_column("Text")

    for result in response.results:
        text_preview = result.text[:80] + "..." if len(result.text) > 80 else result.text
        table.add_row(
            f"{result.score:.3f}",
            result.document_title,
            str(result.version_no),
            result.section or "N/A",
            text_preview,
        )

    console.print(table)


def display_diff_response(response: Any, verbose: bool = False) -> None:
    """Display diff response in a nice format."""
    console.print(
        f"\n[bold]Diff: v{response.version_a.version_no} → v{response.version_b.version_no}[/bold]"
    )
    console.print(f"[bold]Summary:[/bold] {response.summary}")

    if not response.changes:
        console.print("\n[green]No changes found.[/green]")
        return

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("Type")
    table.add_column("Section")
    table.add_column("Description")

    for change in response.changes:
        section = change.section_a or change.section_b or "N/A"
        table.add_row(
            change.change_type,
            section,
            change.description,
        )

    console.print(table)
    if verbose:
        _show_verbose(response)


def _show_verbose(response: Any) -> None:
    """Print verbose diagnostics to stderr."""
    console.print("\n[bold]Sinais (nli_ab, nli_ba, nli_score, similarity, summary):[/bold]")
    for change in response.changes:
        sim = change.similarity
        sc = change.nli_score
        console.print(
            f"  • [cyan]{change.section_b or change.section_a}[/cyan] {change.change_type} "
            f"nli_ab={change.nli_ab} nli_ba={change.nli_ba} "
            f"nli_score={sc if sc is not None else '—'} similarity={sim if sim is not None else '—'} "
            f"nli_available={change.nli_available} nli_status={change.nli_status} alignment={change.alignment_mode}"
        )
        console.print(f"    summary={change.summary or 'None'}")


def display_contradictions(response: Any, verbose: bool = False) -> None:
    """Display contradictions in a nice format."""
    console.print(f"\n[bold]Found {response.total} contradictions[/bold]")

    if not response.contradictions:
        console.print("[yellow]No contradictions found.[/yellow]")
        return

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("ID", justify="right")
    table.add_column("Score", justify="right")
    table.add_column("Status")
    table.add_column("Reviewed by")

    for c in response.contradictions:
        table.add_row(
            str(c.id),
            f"{c.nli_score:.3f}",
            c.status,
            c.reviewed_by or "N/A",
        )

    console.print(table)

    if verbose:
        console.print("\n[bold]Sinais:[/bold]")
        for c in response.contradictions:
            console.print(
                f"  • id={c.id} nli_score={c.nli_score} mode={c.nli_status or '—'}/{getattr(c, 'mode', None) or '—'} "
                f"nli_status={getattr(c, 'nli_status', None) or '—'} as_of={getattr(c, 'as_of', None) or '—'} "
                f"signals={getattr(c, 'signals', None)}"
            )




# --- Data lifecycle (export / erase / retention) -------------------------
data_app = typer.Typer(help="Ciclo de vida dos dados: exportar, eliminar, retenção")
app.add_typer(data_app, name="data")


def _run_lifecycle(coro_fn: Any) -> Any:
    """Run a lifecycle coroutine, mapping ValueError to a clean CLI error."""

    async def _wrap() -> Any:
        """Await the lifecycle coroutine."""
        return await coro_fn()

    try:
        return asyncio.run(_wrap())
    except ValueError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc


@data_app.command("export")
def data_export(
    tenant: str = typer.Option(..., "--tenant", help="Tenant to export"),
    out: Path = typer.Option(..., "--out", help="JSONL output file"),
) -> None:
    """Export a tenant's data as JSONL and print its manifest."""
    from palimpsesto.data_lifecycle import export_tenant

    async def _go() -> dict[str, Any]:
        """Run the export in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            with out.open("w", encoding="utf-8") as handle:
                return await export_tenant(session, tenant, handle)

    manifest = _run_lifecycle(_go)
    console.print_json(data=manifest)


@data_app.command("erase")
def data_erase(
    tenant: str = typer.Option(..., "--tenant"),
    document_id: int | None = typer.Option(None, "--document-id"),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirmation token"),
    apply: bool = typer.Option(False, "--apply", help="Apply (default: dry-run)"),
) -> None:
    """Erase a tenant or document (dry-run unless --apply + --confirm)."""
    from palimpsesto.data_lifecycle import erase_document, erase_tenant

    async def _go() -> dict[str, Any]:
        """Run the erasure in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            if document_id is not None:
                return await erase_document(
                    session, tenant, document_id, actor="cli", dry_run=not apply, confirm=confirm
                )
            return await erase_tenant(session, tenant, actor="cli", dry_run=not apply, confirm=confirm)

    console.print_json(data=_run_lifecycle(_go))


@data_app.command("retention")
def data_retention(
    tenant: str = typer.Option(..., "--tenant"),
    older_than_days: int = typer.Option(365, "--older-than-days", min=0),
    confirm: str | None = typer.Option(None, "--confirm"),
    apply: bool = typer.Option(False, "--apply", help="Apply (default: dry-run)"),
) -> None:
    """Retire fully expired documents beyond the retention window."""
    from palimpsesto.data_lifecycle import apply_retention

    async def _go() -> dict[str, Any]:
        """Run the retention pass in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            return await apply_retention(
                session, tenant, older_than_days, actor="cli", dry_run=not apply, confirm=confirm
            )

    console.print_json(data=_run_lifecycle(_go))

# --- External source sync (SharePoint/Graph) -----------------------------
sync_app = typer.Typer(help="Sincronização de fontes externas (SharePoint/Graph)")
app.add_typer(sync_app, name="sync")


@sync_app.command("sharepoint")
def sync_sharepoint_cmd(
    site_id: str = typer.Option(..., envvar="PALIMPSESTO_GRAPH_SITE_ID"),
    drive_id: str = typer.Option(..., envvar="PALIMPSESTO_GRAPH_DRIVE_ID"),
    tenant: str = typer.Option("default", "--tenant", envvar="PALIMPSESTO_TENANT_ID"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Listar sem escrever"),
) -> None:
    """Sincroniza uma biblioteca SharePoint via Graph para a ingestão normal."""
    import os

    from palimpsesto.connectors.graph import GraphClient
    from palimpsesto.connectors.sharepoint import DbSyncState, SharePointDeltaSource
    from palimpsesto.ingest.pipeline import IngestionPipeline
    from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

    token = os.environ.get("PALIMPSESTO_GRAPH_TOKEN")
    if not token:
        console.print(
            "[yellow]Falta o token Graph.[/yellow] Define PALIMPSESTO_GRAPH_TOKEN "
            "(ver docs/ops/sharepoint-graph.md). Nada foi feito."
        )
        raise typer.Exit(2)

    async def _go() -> Any:
        """Run one delta sync page in a tenant-scoped session."""
        async with GraphClient(token) as client:
            source = SharePointDeltaSource(
                client, site_id=site_id, drive_id=drive_id, tenant_id=tenant
            )
            async with db.session(tenant_id=tenant) as session:
                state = DbSyncState(session)
                pipeline = IngestionPipeline(session)

                async def fetch(item: Any, version: Any) -> bytes:
                    """Download one item version's content from Graph."""
                    url = (
                        f"{source.base_url}/items/{item.item_id}"
                        f"/versions/{version.version_id}/content"
                    )
                    return await client.get_bytes(url)

                report = await sync_sharepoint(source, state, pipeline, fetch, dry_run=dry_run)
                await session.commit()
                return report

    console.print(asyncio.run(_go()))


if __name__ == "__main__":
    app()
