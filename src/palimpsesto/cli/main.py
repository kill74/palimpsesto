"""Main CLI entry point for Palimpsesto (`palimpsesto` Typer app).

Commands: `ingest`, `ask`, `search`, `diff`, `contradictions`,
`health`, plus sub-apps `versions` (revoke/reactivate), `documents`
(list/show/timeline), `data`
(export/erase/retention) and `sync` (SharePoint/Graph). Most commands call the API route functions
directly with a shared async session — no HTTP round-trip — and print
Rich tables via the `display_*` helpers.

Tenant/session usage: `ingest`/`ask`/`search`/`diff`/`contradictions`/
`documents`/`health` open `db.session()` with no explicit tenant, i.e. the
configured default tenant (and the session commits on success,
rolls back and re-raises on error). The mutating maintenance commands
— `data export|erase|retention` and `sync sharepoint` — open
`db.session(tenant_id=tenant)` scoped to the `--tenant` value.

Exit codes: 0 on success; 1 on operational failure (ingestion/ask/
search/diff/contradiction errors, document not found, missing
`--id`, unknown contradiction action, lifecycle `ValueError` such as
a wrong confirmation token); 2 on usage errors (Typer/Click:
missing required option) and when `sync sharepoint` finds no Graph
token (nothing is attempted in that case). `health` is the exception
to the tidy scheme: a failed DB probe re-raises (traceback, non-zero
exit) so callers never see silent success, while an unhealthy
Ollama is only a warning and still exits 0.

Dry-run defaults differ by command family — read before running:
`data erase` and `data retention` default to dry-run (`--apply`
off; applying additionally requires the exact `--confirm` token —
`ERASE <tenant> [document_id]` / `RETENTION <tenant> <days>` —
enforced by `data_lifecycle`, surfaced here as exit 1). In contrast
`sync sharepoint` APPLIES by default; pass `--dry-run` to list
without writing.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from palimpsesto.db.session import db

app = typer.Typer(
    name="palimpsesto",
    help="Base de conhecimento com memória temporal para documentos versionados",
    add_completion=True,
)

console = Console()


def _emit_json(data: Any) -> None:
    """Print `data` as a single JSON line on stdout.

    Deliberately plain `typer.echo(json.dumps(...))` instead of Rich's
    `console.print_json`: lifecycle payloads (retention candidate
    lists) can reach 10k entries, where print_json's highlighting and
    pretty-printing cost seconds of CPU for output scripts only parse.
    """
    typer.echo(json.dumps(data, ensure_ascii=False, default=str))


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
    """Ingest a document file or a folder of documents as a new version.

    A directory is ingested via `ingest_folder` (one new version per
    document found; `version_no` is ignored there), a file via
    `ingest_document` with the explicit `version_no` (auto-assigned
    when omitted). Runs in the default-tenant session; an
    `IngestionError` prints the failure and exits 1.

    Args:
        path: Document file or folder to ingest.
        doc: Document title for the new version(s).
        valid_from: First valid day of the new version (required).
        valid_to: Optional last-valid bound passed to the pipeline.
        source_uri: Optional source URI recorded on the version.
        version_no: Explicit version number for single-file ingest.
    """
    from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline

    console.print(f"[bold]Ingesting:[/bold] {escape(str(path))}")
    console.print(f"[bold]Document:[/bold] {escape(doc)}")
    console.print(f"[bold]Valid from:[/bold] {valid_from}")
    if valid_to:
        console.print(f"[bold]Valid to:[/bold] {valid_to}")

    is_directory = path.is_dir()  # blocking check done before the event loop

    async def run_ingest() -> None:
        """Async body of the `ingest` command."""
        folder_failure: str | None = None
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
                console.print(f"[red]✗[/red] Ingestion failed: {escape(str(e))}")
                if is_directory:
                    # ingest_folder only raises after attempting every
                    # file; the successes are flushed in savepoints and
                    # must commit — defer the nonzero exit until after
                    # the session block instead of rolling them back.
                    folder_failure = str(e)
                else:
                    raise typer.Exit(1) from None
        if folder_failure is not None:
            raise typer.Exit(1)

    asyncio.run(run_ingest())


@app.command()
def ask(
    question: str = typer.Argument(..., help="Question to ask"),
    as_of: date | None = typer.Option(
        None, "--as-of", help="Date for temporal filtering (YYYY-MM-DD)"
    ),
) -> None:
    """Ask a question and print the answer with its sources.

    Delegates to the API `ask` route function in the default-tenant
    session (temporal filtering via `--as-of`); failures print and
    exit 1.

    Args:
        question: Natural-language question.
        as_of: Optional validity date for temporal filtering.
    """
    console.print(f"[bold]Question:[/bold] {escape(question)}")
    if as_of:
        console.print(f"[bold]As of:[/bold] {as_of}")

    async def run_ask() -> None:
        """Async body of the `ask` command."""
        async with db.session() as session:
            from palimpsesto.api.routes.ask import ask as ask_endpoint
            from palimpsesto.api.schemas import AskRequest

            try:
                # Construction inside the try: an overlong question is a
                # clean exit-1 failure, not a raw validation traceback.
                request = AskRequest(
                    question=question,
                    as_of=as_of,
                    confidence_threshold=None,
                    known_as_of=None,
                )
                response = await ask_endpoint(request=request, db=session)
                display_ask_response(response)
            except typer.Exit:
                raise
            except Exception as e:
                console.print(f"[red]✗[/red] Ask failed: {escape(str(e))}")
                raise typer.Exit(1) from None
            # Degraded 200 (internal_error warning) is still a failure for
            # scripts/CI: exit non-zero instead of reporting success.
            if response.metadata.get("error") or any(w.type == "error" for w in response.warnings):
                console.print("[red]✗[/red] Ask degraded to internal_error (see above)")
                raise typer.Exit(1)

    asyncio.run(run_ask())


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query"),
    as_of: date | None = typer.Option(
        None, "--as-of", help="Date for temporal filtering (YYYY-MM-DD)"
    ),
    top_k: int | None = typer.Option(
        None, "--top-k", "-k", min=1, max=100, help="Number of results (default: settings)"
    ),
    min_score: float | None = typer.Option(
        None, "--min-score", min=0.0, max=1.0, help="Minimum score (default: settings)"
    ),
) -> None:
    """Search for relevant chunks and print them as a scored table.

    Delegates to the API `search` route function in the
    default-tenant session; failures print and exit 1.

    Args:
        query: Search text.
        as_of: Optional validity date for temporal filtering.
        top_k: Maximum results to return (default: settings).
        min_score: Minimum relevance score (default: settings).
    """
    from palimpsesto.config import settings

    resolved_top_k = top_k if top_k is not None else settings.retrieval_top_k
    resolved_min_score = min_score if min_score is not None else settings.retrieval_min_score
    console.print(f"[bold]Query:[/bold] {escape(query)}")
    if as_of:
        console.print(f"[bold]As of:[/bold] {as_of}")

    async def run_search() -> None:
        """Async body of the `search` command."""
        async with db.session() as session:
            from palimpsesto.api.routes.search import search as search_endpoint

            try:
                # Every route parameter is passed explicitly: the
                # route's FastAPI Query(...) defaults are not values a
                # direct function call can rely on.
                response = await search_endpoint(
                    q=query,
                    as_of=as_of,
                    top_k=resolved_top_k,
                    min_score=resolved_min_score,
                    hybrid_alpha=settings.hybrid_alpha,
                    known_as_of=None,
                    db=session,
                )
                display_search_response(response)
            except Exception as e:
                console.print(f"[red]✗[/red] Search failed: {escape(str(e))}")
                raise typer.Exit(1) from None

    asyncio.run(run_search())


@app.command()
def diff(
    doc: str = typer.Argument(..., help="Document title"),
    from_version: int | None = typer.Option(None, "--from", help="From version number"),
    to_version: int | None = typer.Option(None, "--to", help="To version number"),
    as_of_a: date | None = typer.Option(
        None, "--as-of-a", help="Valid-time date (YYYY-MM-DD) resolving the from version"
    ),
    as_of_b: date | None = typer.Option(
        None, "--as-of-b", help="Valid-time date (YYYY-MM-DD) resolving the to version"
    ),
    known_as_of: datetime | None = typer.Option(
        None,
        "--known-as-of",
        help="Knowledge-time ISO8601 datetime (UTC): what the system believed then",
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Show nli_ab/nli_ba/nli_score/similarity/summary"
    ),
) -> None:
    """Compare two versions of a document (looked up by exact title).

    Resolves the document by title in the default-tenant session,
    then calls the API `diff` route function. Exactly one selection
    pair is required: `--from`/`--to` version numbers or
    `--as-of-a`/`--as-of-b` dates (mirroring the API validation;
    neither/both/half a pair prints a red error and exits 1 before
    any session is opened). `--known-as-of` optionally scopes both
    resolutions to versions believed at that instant. A missing
    document or a failed diff prints the error and exits 1.
    `--verbose` adds the per-change NLI/alignment diagnostics (see
    `_show_verbose`).

    Args:
        doc: Exact document title.
        from_version: Old version number (version-number mode).
        to_version: New version number (version-number mode).
        as_of_a: Valid-time date resolving the from version (date mode).
        as_of_b: Valid-time date resolving the to version (date mode).
        known_as_of: Knowledge-time ISO8601 datetime; omitted keeps
            the legacy resolution.
        verbose: Print nli_ab/nli_ba/nli_score/similarity/summary.

    Raises:
        typer.Exit: Code 1 on invalid selection pairs, a missing
            document, or a failed diff.
    """
    # Selection validation mirrors the API (which 422s the same cases).
    if (
        from_version is not None
        and to_version is not None
        and as_of_a is not None
        and as_of_b is not None
    ):
        console.print("[red]✗[/red] provide either version numbers or as_of dates, not both")
        raise typer.Exit(1)
    if (from_version is None) != (to_version is None):
        console.print("[red]✗[/red] from_version and to_version must be provided together")
        raise typer.Exit(1)
    if (as_of_a is None) != (as_of_b is None):
        console.print("[red]✗[/red] as_of_a and as_of_b must be provided together")
        raise typer.Exit(1)
    if from_version is None and as_of_a is None:
        console.print("[red]✗[/red] provide from_version/to_version or as_of_a/as_of_b")
        raise typer.Exit(1)

    console.print(f"[bold]Document:[/bold] {escape(doc)}")
    if from_version is not None and to_version is not None:
        console.print(f"[bold]From:[/bold] v{from_version} → [bold]To:[/bold] v{to_version}")
    else:
        console.print(f"[bold]As of:[/bold] {as_of_a} → [bold]As of:[/bold] {as_of_b}")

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
                console.print(f"[red]✗[/red] Document not found: {escape(doc)}")
                raise typer.Exit(1) from None

            try:
                response = await diff_endpoint(
                    doc=document.id,
                    from_version=from_version,
                    to_version=to_version,
                    as_of_a=as_of_a,
                    as_of_b=as_of_b,
                    known_as_of=known_as_of,
                    db=session,
                )
                display_diff_response(response, verbose=verbose)
            except Exception as e:
                console.print(f"[red]✗[/red] Diff failed: {escape(str(e))}")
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
    """List contradictions or confirm/reject one by ID.

    `list` shows contradictions (optionally filtered by `--status`);
    `confirm`/`reject` require `--id` and map to the PT-PT statuses
    `confirmada`/`rejeitada` via the API update route (the state
    machine validates the transition there). Missing `--id`, an
    unknown action, or any route failure exits 1.

    Args:
        action: `list`, `confirm`, or `reject`.
        contradiction_id: Contradiction ID (required to confirm/reject).
        status: Optional status filter for `list`.
        verbose: Show score/mode/signals/nli_status diagnostics.
    """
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
                        as_of=None,
                        known_as_of=None,
                        skip=0,
                        limit=100,
                        db=session,
                    )
                    display_contradictions(response, verbose=verbose)
                except Exception as e:
                    console.print(f"[red]✗[/red] List failed: {escape(str(e))}")
                    raise typer.Exit(1) from None

            elif action in ("confirm", "reject"):
                if contradiction_id is None:
                    console.print("[red]✗[/red] --id required for confirm/reject")
                    raise typer.Exit(1) from None

                new_status = "confirmada" if action == "confirm" else "rejeitada"

                try:
                    from types import SimpleNamespace

                    await update_contradiction(
                        contradiction_id=contradiction_id,
                        update=ContradictionUpdate(status=new_status),
                        http_request=SimpleNamespace(  # type: ignore[arg-type]
                            state=SimpleNamespace(principal=SimpleNamespace(subject="cli"))
                        ),
                        db=session,
                    )
                    console.print(f"[green]✓[/green] Contradiction {contradiction_id} {new_status}")
                except Exception as e:
                    console.print(f"[red]✗[/red] Update failed: {escape(str(e))}")
                    raise typer.Exit(1) from None

            else:
                console.print(f"[red]✗[/red] Unknown action: {escape(action)}")
                raise typer.Exit(1) from None

    asyncio.run(run_contradictions())


@app.command()
def health() -> None:
    """Probe the database (`SELECT 1`) and the Ollama backend.

    Deliberate asymmetry: a failed DB probe re-raises (non-zero exit
    with traceback — never silent success), while Ollama being down
    or unreachable only prints a warning and the command still exits
    0. Use the exit code for "database usable", the printed lines
    for the full picture.
    """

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
                console.print(f"[red]✗[/red] Database: {escape(str(e))}")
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
                console.print(f"[red]✗[/red] Ollama: {escape(str(e))}")

    asyncio.run(run_health())


def display_ask_response(response: Any) -> None:
    """Print an ask response: answer, confidence, `as_of`, sources, warnings.

    Args:
        response: API ask response (`no_evidence` confidence prints
            the insufficiency notice and stops).
    """
    console.print("\n[bold green]Answer:[/bold green]")
    # Untrusted text (LLM/document-derived) must never parse as markup:
    # a stray "[/red]" would crash or silently mangle the output.
    console.print(response.answer, markup=False)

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
                escape(str(source.document)),
                str(source.version),
                escape(source.section or "N/A"),
                str(source.valid_from),
            )

        console.print(table)

    if response.warnings:
        console.print("\n[yellow]Warnings:[/yellow]")
        for warning in response.warnings:
            console.print(f"  • {escape(str(warning.message))}")


def display_search_response(response: Any) -> None:
    """Print search results as a table (score/document/version/section/text).

    Args:
        response: API search response; result text is preview-truncated
            to 80 chars in the table.
    """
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
            escape(str(result.document_title)),
            str(result.version_no),
            escape(result.section or "N/A"),
            escape(text_preview),
        )

    console.print(table)


def display_diff_response(response: Any, verbose: bool = False) -> None:
    """Print a diff response: summary line plus a type/section/description table.

    Args:
        response: API diff response with version labels and changes.
        verbose: Also print per-change NLI/alignment diagnostics
            (see `_show_verbose`).
    """
    console.print(
        f"\n[bold]Diff: v{response.version_a.version_no} → v{response.version_b.version_no}[/bold]"
    )
    console.print(f"[bold]Summary:[/bold] {escape(str(response.summary))}")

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
            escape(str(change.change_type)),
            escape(str(section)),
            escape(str(change.description)),
        )

    console.print(table)
    if verbose:
        _show_verbose(response)


def _show_verbose(response: Any) -> None:
    """Print per-change verbose diagnostics (to stdout, like all CLI output).

    Shows nli_ab/nli_ba, nli_score, similarity, nli_available/
    nli_status, the coarse alignment mode, and the summary for every
    change so a human can judge whether a classification looks
    trustworthy (missing values render as `—`/`None`, never as 0).

    Args:
        response: API diff response.
    """
    console.print("\n[bold]Sinais (nli_ab, nli_ba, nli_score, similarity, summary):[/bold]")
    for change in response.changes:
        sim = change.similarity
        sc = change.nli_score
        section_label = escape(str(change.section_b or change.section_a))
        console.print(
            f"  • [cyan]{section_label}[/cyan] {escape(str(change.change_type))} "
            f"nli_ab={change.nli_ab} nli_ba={change.nli_ba} "
            f"nli_score={sc if sc is not None else '—'} similarity={sim if sim is not None else '—'} "
            f"nli_available={change.nli_available} nli_status={escape(str(change.nli_status))} alignment={escape(str(change.alignment_mode))}"
        )
        console.print(f"    summary={escape(str(change.summary or 'None'))}")


def display_contradictions(response: Any, verbose: bool = False) -> None:
    """Print contradictions as a table (ID/score/status/reviewer).

    Args:
        response: API contradiction-list response.
        verbose: Also print per-row mode/nli_status/as_of/signals.
    """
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
            escape(str(c.status)),
            escape(str(c.reviewed_by or "N/A")),
        )

    console.print(table)

    if verbose:
        console.print("\n[bold]Sinais:[/bold]")
        for c in response.contradictions:
            console.print(
                f"  • id={c.id} nli_score={c.nli_score} mode={escape(str(c.nli_status or '—'))}/{escape(str(getattr(c, 'mode', None) or '—'))} "
                f"nli_status={escape(str(getattr(c, 'nli_status', None) or '—'))} as_of={escape(str(getattr(c, 'as_of', None) or '—'))} "
                f"signals={escape(str(getattr(c, 'signals', None)))}"
            )


# --- Version lifecycle (revoke / reactivate) ------------------------------
versions_app = typer.Typer(help="Ciclo de vida das versões: revogar, reativar")
app.add_typer(versions_app, name="versions")


def _version_transition(doc_title: str, version_no: int, action: str) -> None:
    """Revoke or reactivate one version, resolved by document title + number.

    Args:
        doc_title: Exact document title (default-tenant lookup, like `diff`).
        version_no: ``version_no`` within the document.
        action: ``"revoke"`` or ``"reactivate"``.

    Raises:
        typer.Exit: Code 1 when the document or version is not found,
            or the transition is not allowed for its current status.
    """

    async def _go() -> Any:
        """Resolve doc+version and apply the transition in one session."""
        async with db.session() as session:
            from sqlalchemy import select

            from palimpsesto.db.models import Document, DocumentVersion
            from palimpsesto.ingest.pipeline import IngestionPipeline

            result = await session.execute(select(Document).where(Document.title == doc_title))
            document = result.scalar_one_or_none()
            if document is None:
                raise ValueError(f"Document not found: {doc_title}")
            version_result = await session.execute(
                select(DocumentVersion).where(
                    DocumentVersion.document_id == document.id,
                    DocumentVersion.version_no == version_no,
                )
            )
            version = version_result.scalar_one_or_none()
            if version is None:
                raise ValueError(f"Version {version_no} not found for document: {doc_title}")
            pipeline = IngestionPipeline(session)
            if action == "revoke":
                return await pipeline.revoke_version(version, actor="cli")
            return await pipeline.reactivate_version(version, actor="cli")

    from palimpsesto.ingest.states import InvalidVersionTransitionError

    try:
        version = asyncio.run(_go())
    except (ValueError, InvalidVersionTransitionError) as e:
        console.print(f"[red]✗[/red] {escape(str(e))}")
        raise typer.Exit(1) from e
    status = getattr(version.status, "value", version.status)
    console.print(
        f"[green]✓[/green] Version {version.version_no} {escape(action)} -> {escape(str(status))}"
    )


@versions_app.command("revoke")
def versions_revoke(
    doc: str = typer.Argument(..., help="Document title"),
    version_no: int = typer.Option(..., "--version", help="Version number to revoke"),
) -> None:
    """Revoke a version so it never matches retrieval again.

    Only ``agendada``/``vigente`` versions can be revoked; revoking an
    already-revoked version is a no-op. The validity interval is left
    untouched, so `versions reactivate` restores the version losslessly.

    Args:
        doc: Exact document title.
        version_no: Version number within the document.
    """
    _version_transition(doc, version_no, "revoke")


@versions_app.command("reactivate")
def versions_reactivate(
    doc: str = typer.Argument(..., help="Document title"),
    version_no: int = typer.Option(..., "--version", help="Version number to reactivate"),
) -> None:
    """Reactivate a revoked version to its date-derived status.

    Only ``revogada`` versions can be reactivated; the restored status
    follows the version's validity dates (future -> ``agendada``,
    ended -> ``substituida``, otherwise ``vigente``).

    Args:
        doc: Exact document title.
        version_no: Version number within the document.
    """
    _version_transition(doc, version_no, "reactivate")


# --- Documents (list / show / timeline) -----------------------------------
documents_app = typer.Typer(help="Documentos: listar, mostrar, linha do tempo")
app.add_typer(documents_app, name="documents")


def _fmt_temporal(value: Any) -> str:
    """Render an optional date/datetime cell (``—`` when unset/open-ended).

    Args:
        value: Date or datetime value from a version row, or ``None``.

    Returns:
        ``str(value)`` for set values, ``"—"`` for ``None``.
    """
    return str(value) if value is not None else "—"


async def _resolve_document(session: Any, title: str) -> Any:
    """Resolve one document by exact title in ``session``'s tenant scope.

    Args:
        session: Session to query (the default-tenant CLI session, like
            the `diff` command's lookup).
        title: Exact document title.

    Returns:
        The matching ``Document`` row.

    Raises:
        typer.Exit: Code 1 when no document carries ``title`` (the
            not-found message is printed first).
    """
    from sqlalchemy import select

    from palimpsesto.db.models import Document

    result = await session.execute(select(Document).where(Document.title == title))
    document = result.scalar_one_or_none()
    if document is None:
        console.print(f"[red]✗[/red] Document not found: {escape(title)}")
        raise typer.Exit(1) from None
    return document


@documents_app.command("list")
def documents_list_cmd() -> None:
    """List documents with their version counts (default tenant).

    Prints ``No documents found.`` when the tenant has no documents.
    """
    rows = asyncio.run(_documents_list())

    if not rows:
        console.print("[yellow]No documents found.[/yellow]")
        return

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("ID", justify="right")
    table.add_column("Title")
    table.add_column("Versions", justify="right")
    for document, count in rows:
        table.add_row(str(document.id), escape(str(document.title)), str(count))
    console.print(table)


async def _documents_list() -> list[tuple[Any, int]]:
    """Fetch ``(document, version_count)`` pairs ordered by document id."""
    async with db.session() as session:
        from sqlalchemy import func, select

        from palimpsesto.db.models import Document, DocumentVersion

        stmt = (
            select(Document, func.count(DocumentVersion.id))
            .outerjoin(DocumentVersion, DocumentVersion.document_id == Document.id)
            .group_by(Document.id)
            .order_by(Document.id)
        )
        result = await session.execute(stmt)
        return [(row[0], int(row[1])) for row in result.all()]


@documents_app.command("show")
def documents_show_cmd(
    title: str = typer.Argument(..., help="Document title"),
) -> None:
    """Show one document (by exact title) with its versions table.

    The table carries each version's number, status, and both temporal
    ranges (valid and known). A missing title prints the error and
    exits 1.

    Args:
        title: Exact document title.
    """
    document, versions = asyncio.run(_document_versions(title, timeline=False))
    console.print(f"[bold]Document:[/bold] {escape(str(document.title))}")
    console.print(f"[bold]ID:[/bold] {document.id}")

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("No.", justify="right")
    table.add_column("Status")
    table.add_column("Valid from")
    table.add_column("Valid to")
    table.add_column("Known from")
    table.add_column("Known to")
    for version in versions:
        status = str(getattr(version.status, "value", version.status))
        table.add_row(
            str(version.version_no),
            escape(status),
            _fmt_temporal(version.valid_from),
            _fmt_temporal(version.valid_to),
            _fmt_temporal(version.known_from),
            _fmt_temporal(version.known_to),
        )
    console.print(table)


@documents_app.command("timeline")
def documents_timeline_cmd(
    title: str = typer.Argument(..., help="Document title"),
) -> None:
    """Show one document's bitemporal timeline events (built from DB rows).

    One row per version, ordered by knowledge time: ``known_from``,
    ``valid_from``, ``known_to``, ``valid_to`` — read directly from the
    stored rows. A missing title prints the error and exits 1.

    Args:
        title: Exact document title.
    """
    document, versions = asyncio.run(_document_versions(title, timeline=True))
    console.print(f"[bold]Timeline:[/bold] {escape(str(document.title))}")

    table = Table(show_header=True, header_style="bold blue")
    table.add_column("Version", justify="right")
    table.add_column("Known from")
    table.add_column("Valid from")
    table.add_column("Known to")
    table.add_column("Valid to")
    for version in versions:
        table.add_row(
            str(version.version_no),
            _fmt_temporal(version.known_from),
            _fmt_temporal(version.valid_from),
            _fmt_temporal(version.known_to),
            _fmt_temporal(version.valid_to),
        )
    console.print(table)


async def _document_versions(title: str, *, timeline: bool) -> tuple[Any, list[Any]]:
    """Resolve ``title`` and load its versions in the default-tenant session.

    Args:
        title: Exact document title.
        timeline: When True order by knowledge time (events view);
            otherwise by version number (show view).

    Returns:
        ``(document, versions)`` with versions as a list of rows.
        ``typer.Exit`` code 1 propagates from :func:`_resolve_document`
        when the document is not found.
    """
    async with db.session() as session:
        from sqlalchemy import select

        from palimpsesto.db.models import DocumentVersion

        document = await _resolve_document(session, title)
        if timeline:
            stmt = (
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.known_from, DocumentVersion.version_no)
            )
        else:
            stmt = (
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.version_no)
            )
        result = await session.execute(stmt)
        return document, list(result.scalars().all())


# --- Data lifecycle (export / erase / retention) -------------------------
data_app = typer.Typer(help="Ciclo de vida dos dados: exportar, eliminar, retenção")
app.add_typer(data_app, name="data")


def _run_lifecycle(coro_fn: Any) -> Any:
    """Run a lifecycle coroutine, mapping `ValueError` to a clean exit 1.

    Args:
        coro_fn: Zero-arg callable returning the coroutine to run
            (the tenant-scoped session is opened inside it).

    Returns:
        Whatever the coroutine returns (a manifest/counts dict).

    Raises:
        typer.Exit: Code 1 when the lifecycle layer raises
            `ValueError` (e.g. a missing/wrong `--confirm` token) —
            the message is printed first. Other exceptions propagate.
    """

    async def _wrap() -> Any:
        """Await the lifecycle coroutine."""
        return await coro_fn()

    try:
        return asyncio.run(_wrap())
    except ValueError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc


@data_app.command("export")
def data_export(
    tenant: str = typer.Option(..., "--tenant", help="Tenant to export"),
    out: Path = typer.Option(..., "--out", help="JSONL output file"),
) -> None:
    """Export a tenant's data as JSONL and print its manifest as JSON.

    Runs in a session scoped to `--tenant`. The export streams into a
    sibling temp file that is atomically renamed over `--out` only on
    success, so a failing export never truncates a previous good one.

    Args:
        tenant: Tenant to export (required).
        out: JSONL output file path (required).
    """
    import os
    import tempfile

    from palimpsesto.data_lifecycle import export_tenant

    async def _go() -> dict[str, Any]:
        """Run the export in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            fd, tmp_name = tempfile.mkstemp(
                dir=str(out.parent), prefix=f".{out.name}.", suffix=".part"
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    manifest = await export_tenant(session, tenant, handle)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
            tmp_path.replace(out)
            return manifest

    manifest = _run_lifecycle(_go)
    _emit_json(manifest)


@data_app.command("erase")
def data_erase(
    tenant: str = typer.Option(..., "--tenant"),
    document_id: int | None = typer.Option(None, "--document-id"),
    confirm: str | None = typer.Option(None, "--confirm", help="Confirmation token"),
    apply: bool = typer.Option(False, "--apply", help="Apply (default: dry-run)"),
) -> None:
    """Erase a tenant (or one document) — dry-run unless `--apply` + `--confirm`.

    DRY-RUN BY DEFAULT: without `--apply` nothing is deleted and the
    printed JSON reports counts only. Applying requires `--confirm`
    exactly `ERASE <tenant>` (tenant erase) or
    `ERASE <tenant> <document_id>` (document erase); a wrong token
    exits 1 via `_run_lifecycle` and deletes nothing.

    Args:
        tenant: Tenant to erase from (required).
        document_id: When given, erase only this document.
        confirm: Confirmation token (see above).
        apply: Actually erase; default False (dry-run).
    """
    from palimpsesto.data_lifecycle import erase_document, erase_tenant

    async def _go() -> dict[str, Any]:
        """Run the erasure in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            if document_id is not None:
                return await erase_document(
                    session, tenant, document_id, actor="cli", dry_run=not apply, confirm=confirm
                )
            return await erase_tenant(
                session, tenant, actor="cli", dry_run=not apply, confirm=confirm
            )

    _emit_json(_run_lifecycle(_go))


@data_app.command("retention")
def data_retention(
    tenant: str = typer.Option(..., "--tenant"),
    older_than_days: int | None = typer.Option(
        None, "--older-than-days", min=0, help="Retention window in days (default: settings)"
    ),
    confirm: str | None = typer.Option(None, "--confirm"),
    apply: bool = typer.Option(False, "--apply", help="Apply (default: dry-run)"),
) -> None:
    """Retire fully expired documents beyond the retention window.

    DRY-RUN BY DEFAULT: without `--apply` the command only reports
    candidates. Applying requires `--confirm` exactly
    `RETENTION <tenant> <older-than-days>`; a wrong token exits 1
    and retires nothing.

    Args:
        tenant: Tenant to apply retention to (required).
        older_than_days: Retention window in days (default: settings).
        confirm: Confirmation token (see above).
        apply: Actually retire; default False (dry-run).
    """
    from palimpsesto.config import settings
    from palimpsesto.data_lifecycle import apply_retention

    resolved_days = (
        older_than_days if older_than_days is not None else settings.retention_default_days
    )

    async def _go() -> dict[str, Any]:
        """Run the retention pass in a tenant-scoped session."""
        async with db.session(tenant_id=tenant) as session:
            return await apply_retention(
                session, tenant, resolved_days, actor="cli", dry_run=not apply, confirm=confirm
            )

    _emit_json(_run_lifecycle(_go))


# --- External source sync (SharePoint/Graph) -----------------------------
sync_app = typer.Typer(help="Sincronização de fontes externas (SharePoint/Graph)")
app.add_typer(sync_app, name="sync")


@sync_app.command("sharepoint")
def sync_sharepoint_cmd(
    site_id: str | None = typer.Option(None, "--site-id", envvar="PALIMPSESTO_GRAPH_SITE_ID"),
    drive_id: str | None = typer.Option(None, "--drive-id", envvar="PALIMPSESTO_GRAPH_DRIVE_ID"),
    tenant: str | None = typer.Option(None, "--tenant", envvar="PALIMPSESTO_TENANT_ID"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Listar sem escrever"),
) -> None:
    """Sincroniza uma biblioteca SharePoint via Graph para a ingestão normal.

    NOTE the inverted default vs. the `data` commands: this sync
    APPLIES by default (delta state is persisted and content
    ingested); pass `--dry-run` to list what would happen without
    writing. Requires `PALIMPSESTO_GRAPH_TOKEN` in the environment —
    without it the command prints where to find it, does nothing,
    and exits 2. Site/drive IDs and the tenant may come from options
    or the `PALIMPSESTO_GRAPH_SITE_ID` / `PALIMPSESTO_GRAPH_DRIVE_ID`
    / `PALIMPSESTO_TENANT_ID` environment variables.

    Args:
        site_id: SharePoint site ID (option or env var).
        drive_id: Document library (drive) ID (option or env var).
        tenant: Tenant scope for the sync session (default
            `"default"`, or `PALIMPSESTO_TENANT_ID`).
        dry_run: List without writing (default False — applies).

    Raises:
        typer.Exit: Code 2 when `PALIMPSESTO_GRAPH_TOKEN` is unset
            (message printed first; nothing is attempted).
    """
    import os

    from palimpsesto.config import settings as app_settings
    from palimpsesto.connectors.graph import GraphClient, GraphError
    from palimpsesto.connectors.sharepoint import DbSyncState, SharePointDeltaSource
    from palimpsesto.ingest.pipeline import IngestionError, IngestionPipeline
    from palimpsesto.ingest.sharepoint_sync import sync_sharepoint

    # Options/env win; settings (which also read `.env`) fill the gaps,
    # so PALIMPSESTO_GRAPH_* placed in `.env` works like every other
    # PALIMPSESTO_* variable instead of crashing/invisible.
    resolved_site = site_id or app_settings.graph_site_id
    resolved_drive = drive_id or app_settings.graph_drive_id
    resolved_tenant = tenant or app_settings.graph_tenant_id or "default"
    if not resolved_site or not resolved_drive:
        console.print(
            "[yellow]Falta site/drive Graph.[/yellow] Define --site-id/--drive-id ou "
            "PALIMPSESTO_GRAPH_SITE_ID/PALIMPSESTO_GRAPH_DRIVE_ID. Nada foi feito."
        )
        raise typer.Exit(2)
    site_id = resolved_site
    drive_id = resolved_drive
    tenant = resolved_tenant

    token = os.environ.get("PALIMPSESTO_GRAPH_TOKEN") or app_settings.graph_token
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
                    """Download one item version's content bytes from Graph."""
                    from urllib.parse import quote

                    url = (
                        f"{source.base_url}/items/{quote(item.item_id, safe='')}"
                        f"/versions/{quote(version.version_id, safe='')}/content"
                    )
                    return await client.get_bytes(url)

                report = await sync_sharepoint(source, state, pipeline, fetch, dry_run=dry_run)
                await session.commit()
                return report

    try:
        console.print(asyncio.run(_go()))
    except (GraphError, IngestionError) as exc:
        console.print(f"[red]✗[/red] SharePoint sync failed: {escape(str(exc))}")
        raise typer.Exit(1) from exc


@app.command()
def watch(
    folder: Path = typer.Argument(..., help="Folder to watch for new documents"),
    doc: str = typer.Option(..., "--doc", help="Document title"),
    valid_from: date = typer.Option(
        ..., "--valid-from", help="Date when version becomes valid (YYYY-MM-DD)"
    ),
    valid_to: date | None = typer.Option(
        None, "--valid-to", help="Date when version stops being valid"
    ),
    interval: float = typer.Option(5.0, "--interval", min=0.1, help="Poll interval in seconds"),
) -> None:
    """Watch a folder and ingest each settled file as a new version.

    Delegates to ``watch_folder`` in the default-tenant session: a file is
    ingested only after its size/mtime signature is unchanged across two
    polls (see ``palimpsesto.ingest.watch``). Runs until interrupted
    (Ctrl+C); a missing folder prints the error and exits 1.

    Args:
        folder: Folder to watch recursively.
        doc: Document title applied to every ingested file.
        valid_from: First valid day of each ingested version (required).
        valid_to: Optional last-valid bound passed to the pipeline.
        interval: Seconds between folder polls (minimum 0.1).

    Raises:
        typer.Exit: Code 1 when the watch folder does not exist.
    """
    from palimpsesto.ingest.watch import watch_folder

    console.print(f"[bold]Watching:[/bold] {escape(str(folder))}")
    console.print(f"[bold]Document:[/bold] {escape(doc)}")
    try:
        result = asyncio.run(
            watch_folder(
                lambda: db.session(),
                folder,
                doc,
                valid_from,
                valid_to,
                poll_interval=interval,
            )
        )
    except ValueError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    console.print(
        f"[green]✓[/green] Watch finished: {result['polls']} poll(s), "
        f"{len(result['ingested'])} ingested, {len(result['failed'])} failed"
    )
    for ingested_path in result["ingested"]:
        console.print(f"  ingested: {escape(str(ingested_path))}")
    for failed_path in result["failed"]:
        console.print(f"[red]✗[/red] failed: {escape(str(failed_path))}")


if __name__ == "__main__":
    app()
