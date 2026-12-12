"""One-command verifiers for the human/external readiness gates.

Every verifier follows the same contract:

* **PASS** (exit 0) only after a real, successful check;
* **FAIL** (exit 1) when the check ran and the target is wrong/unreachable;
* **NOT_VERIFIED** (exit 3) when the human/external input is missing, with
  the exact list of missing inputs.

Nothing is ever assumed verified. No secret or token is printed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # make `scripts.*` importable when run as a file
    sys.path.insert(0, str(ROOT))

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_NOT_VERIFIED = 3
GATE = 40

# PII candidates: column-name heuristics only. Classification is the human's job.
PII_HINTS = ("email", "name", "content", "text", "ip", "user_agent", "author", "phone", "nif")


def emit(status: str, message: str, details: list[str] | None = None) -> NoReturn:
    """Print a verifier result and exit with its code."""
    print(f"[{status}] {message}")
    for line in details or []:
        print(f"  - {line}")
    code = {"PASS": EXIT_PASS, "FAIL": EXIT_FAIL, "NOT_VERIFIED": EXIT_NOT_VERIFIED}[status]
    raise SystemExit(code)


def not_verified(message: str, missing: list[str]) -> NoReturn:
    """Exit NOT_VERIFIED listing exactly what the human must provide."""
    emit("NOT_VERIFIED", message, missing)


def fail(message: str, details: list[str] | None = None) -> NoReturn:
    """Exit FAIL for a real, unsuccessful check."""
    emit("FAIL", message, details)


def done(message: str, details: list[str] | None = None) -> NoReturn:
    """Exit PASS after a real, successful check."""
    emit("PASS", message, details)


def _is_llm_id(value: str) -> bool:
    return str(value).strip().lower().startswith("llm:")


# ---------------------------------------------------------------------------
# H1/H2 - human annotations and kappa
# ---------------------------------------------------------------------------
def gate_b8_annotations(args: argparse.Namespace) -> None:
    """H1: report real human progress toward the 40-pair B8 gate."""
    root = Path(args.root)
    from scripts.data.annotate import load_state, progress

    state = load_state(root, args.profile)
    info = progress(state)
    llm_ids = [
        str(r.get("annotator"))
        for r in state.get("reviews", {}).values()
        if _is_llm_id(r.get("annotator", ""))
    ]
    if llm_ids:
        fail("LLM ids cannot count as human annotations", sorted(set(llm_ids)))
    # Count only genuinely human-verified gold pairs: label_source must
    # say human_verified, a non-LLM annotator + date must be present,
    # synthetic pairs never count, and the pair id must cross-match a
    # real human review in this profile's state. (Counting raw rows
    # let a copy of the synthetic gold plus a hand-made state pass.)
    human_review_ids = {
        str(item_id)
        for item_id, r in state.get("reviews", {}).items()
        if str(r.get("annotator") or "")
        and r.get("date")
        and not _is_llm_id(r.get("annotator", ""))
    }
    gold = root / "benchmark/data/contradiction_gold.yaml"
    pairs = 0
    if gold.exists():
        import yaml

        data = yaml.safe_load(gold.read_text(encoding="utf-8")) or {}
        counted_ids: set[str] = set()
        for pair in data.get("pairs", []):
            if not isinstance(pair, dict):
                continue
            annotator = str(pair.get("annotator") or "")
            pair_id = str(pair.get("id"))
            review = state.get("reviews", {}).get(pair_id, {})
            try:
                from datetime import date as _date

                _date.fromisoformat(str(pair.get("date") or ""))
                date_ok = True
            except ValueError:
                date_ok = False
            if (
                pair.get("label_source") == "human_verified"
                and not pair.get("synthetic")
                and annotator
                and annotator == str(review.get("annotator") or "")
                and not _is_llm_id(annotator)
                and date_ok
                and pair_id in human_review_ids
                and pair_id not in counted_ids
                and pair.get("gold_label") == review.get("label")
            ):
                counted_ids.add(pair_id)
                pairs += 1
    human_verified_reviews = len(human_review_ids)
    details = [
        f"{human_verified_reviews}/{info['gate']} human-reviewed "
        f"(class balance: {info['class_balance']})",
        f"gold file: {pairs} human_verified pairs ({gold.relative_to(root)})",
        f"ESTIMATE: ~{info['estimated_minutes_left']} min left ({info['estimate_note']})",
    ]
    if human_verified_reviews < GATE or pairs < GATE:
        not_verified(
            f"B8 gate not met ({human_verified_reviews}/{GATE} reviewed, {pairs}/{GATE} in gold)",
            [
                "make annotate-sample N=40",
                f"make annotate-contradictions ANNOTATOR=<human-id> PROFILE={args.profile}",
                f"make annotate-contradictions ANNOTATOR=<human-id> PROFILE={args.profile} ARGS=--export",
            ],
        )
    done(f"B8 gate met: {pairs} human_verified pairs", details)


def gate_second_reviewer(args: argparse.Namespace) -> None:
    """H2: Cohen's kappa from two human reviewer profiles (never LLM ids)."""
    root = Path(args.root)
    from scripts.data.annotate import kappa_humans, load_state

    first = load_state(root, "reviewer1")
    second = load_state(root, args.profile)
    for name, state in (("reviewer1", first), (args.profile, second)):
        ids = {str(r.get("annotator")) for r in state.get("reviews", {}).values()}
        llm = sorted(i for i in ids if _is_llm_id(i))
        if llm:
            fail(f"profile {name} uses LLM annotator ids", llm)
    kappa = kappa_humans(first, second)
    overlap = len(set(first.get("reviews", {})) & set(second.get("reviews", {})))
    if kappa is None:
        not_verified(
            f"kappa not measurable (overlap {overlap} reviewed pairs; need >= 2)",
            [
                "make annotate-contradictions ANNOTATOR=<second-human-id> PROFILE=reviewer2 ARGS=--blind",
                "overlap with reviewer1 on at least 2 pairs",
            ],
        )
    done(f"Cohen's kappa = {kappa} on {overlap} overlapping pairs", ["two human annotators only"])


# ---------------------------------------------------------------------------
# H3/H4 - questions and licences
# ---------------------------------------------------------------------------
def _load_yaml(path: Path) -> Any:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


def gate_question_review(args: argparse.Namespace) -> None:
    """H3: build questions.yaml only from human-reviewed draft items."""
    root = Path(args.root)
    draft_path = root / "data/benchmark/questions.draft.yaml"
    review_path = root / "data/benchmark/questions.review.yaml"
    out_path = root / "data/benchmark/questions.yaml"
    if not draft_path.exists():
        not_verified("questions draft missing", [str(draft_path)])
    draft = _load_yaml(draft_path) or {}
    items = draft.get("questions", [])
    if not review_path.exists():
        not_verified(
            "no human review file",
            [f"create {review_path} with one decision per item: accept | reject | edit"],
        )
    review = _load_yaml(review_path) or {}
    decisions = review.get("decisions", review) if isinstance(review, dict) else {}
    missing = [
        str(i.get("id"))
        for i in items
        if not (decisions.get(str(i.get("id"))) or {}).get("decision")
    ]
    invalid = [
        str(i.get("id"))
        for i in items
        if (decisions.get(str(i.get("id"))) or {}).get("decision")
        not in (None, "accept", "reject", "edit")
    ]
    if invalid:
        fail("invalid review decisions (accept|reject|edit only)", invalid)
    if missing:
        not_verified(
            f"{len(missing)}/{len(items)} items still need a human decision",
            [
                f"fill decisions for: {', '.join(missing[:10])}"
                + (" ..." if len(missing) > 10 else "")
            ],
        )
    # A decision without a named human reviewer (or an llm:* reviewer)
    # is not human-reviewed, whatever it decides.
    bad_reviewer = [
        str(i.get("id"))
        for i in items
        if not str((decisions.get(str(i.get("id"))) or {}).get("reviewer") or "").strip()
        or _is_llm_id(str((decisions.get(str(i.get("id"))) or {}).get("reviewer") or ""))
    ]
    if bad_reviewer:
        not_verified(
            f"{len(bad_reviewer)}/{len(items)} decisions lack a named human reviewer",
            [f"name a human reviewer (never llm:*) for: {', '.join(bad_reviewer[:10])}"],
        )
    accepted = []
    for item in items:
        decision = decisions[str(item.get("id"))] or {}
        if decision.get("decision") == "reject":
            continue
        reviewed = dict(item)
        if decision.get("decision") == "edit":
            reviewed.update(decision.get("changes") or {})
        reviewed["review_status"] = "human_reviewed"  # never human_verified
        reviewed["reviewer"] = decision.get("reviewer", "")
        accepted.append(reviewed)
    out_path.write_text(
        _dump_yaml(
            {
                "version": 1,
                "note": "human-reviewed items only; answer correctness is not certified",
                "source": str(draft_path.relative_to(root)),
                "n_items": len(accepted),
                "questions": accepted,
            }
        ),
        encoding="utf-8",
    )
    done(f"wrote {out_path.relative_to(root)} with {len(accepted)} human-reviewed items")


def _dump_yaml(data: Any) -> str:
    import yaml

    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def gate_licences(args: argparse.Namespace) -> None:
    """H4: a source is usable only when approved with an evidence URL."""
    root = Path(args.root)
    path = root / "docs/data/LICENCE_DECISIONS.yaml"
    if not path.exists():
        not_verified(
            "no licence decisions recorded",
            [f"create {path} (template in docs/QUESTIONS.md Q13-Q17) with decision + evidence_url"],
        )
    data = _load_yaml(path) or {}
    sources = data.get("sources", data)
    if not isinstance(sources, dict) or not sources:
        fail("malformed licence decisions file", [str(path)])
    pending, approved_no_evidence, denied, approved = [], [], [], []
    for name, entry in sources.items():
        entry = entry or {}
        decision = str(entry.get("decision", "pending"))
        if decision == "pending":
            pending.append(str(name))
        elif decision == "approve":
            if entry.get("evidence_url") and entry.get("date"):
                approved.append(str(name))
            else:
                approved_no_evidence.append(str(name))
        elif decision == "deny":
            denied.append(str(name))
        else:
            fail(f"unknown decision {decision!r} for {name} (approve|deny|pending)")
    if approved_no_evidence:
        fail("approved without evidence_url/date", approved_no_evidence)
    if pending:
        not_verified(
            f"{len(pending)} sources still undecided (default: do not use)",
            [f"decide: {', '.join(pending)}", "docs/QUESTIONS.md Q13-Q17"],
        )
    done(
        f"all {len(sources)} sources decided ({len(approved)} approved, {len(denied)} denied)",
        ["unapproved sources must not be used"],
    )


# ---------------------------------------------------------------------------
# H5 - OIDC
# ---------------------------------------------------------------------------
def gate_oidc(_args: argparse.Namespace) -> None:
    """H5: check a real IdP discovery + JWKS (and a token when supplied)."""
    issuer = os.environ.get("PALIMPSESTO_OIDC_ISSUER")
    audience = os.environ.get("PALIMPSESTO_OIDC_AUDIENCE")
    jwks_url = os.environ.get("PALIMPSESTO_OIDC_JWKS_URL")
    missing = [
        name
        for name, value in (
            ("PALIMPSESTO_OIDC_ISSUER", issuer),
            ("PALIMPSESTO_OIDC_AUDIENCE", audience),
            ("PALIMPSESTO_OIDC_JWKS_URL", jwks_url),
        )
        if not value
    ]
    if missing:
        not_verified("OIDC IdP settings missing", missing)
    import httpx
    import jwt
    from jwt import PyJWK

    if not issuer or not audience or not jwks_url:  # narrowed above; keeps mypy honest
        not_verified("OIDC IdP settings missing", ["PALIMPSESTO_OIDC_*"])
    try:
        with httpx.Client(timeout=10.0) as client:
            discovery = client.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
            discovery.raise_for_status()
            meta = discovery.json()
            if str(meta.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
                fail(
                    "discovery issuer does not match PALIMPSESTO_OIDC_ISSUER",
                    [str(meta.get("issuer"))],
                )
            jwks_uri = str(meta.get("jwks_uri") or jwks_url)
            jwks = client.get(jwks_uri)
            jwks.raise_for_status()
            keys = jwks.json().get("keys", [])
            if not keys:
                fail("JWKS has no keys", [jwks_uri])
    except httpx.HTTPError as exc:
        fail(f"IdP unreachable: {type(exc).__name__}", [issuer])
    token = os.environ.get("PALIMPSESTO_VERIFY_TOKEN")
    details = [f"issuer {issuer}", f"jwks keys {len(keys)}"]
    if not token:
        # Discovery+JWKS alone does not prove token validation works;
        # the gate's expected evidence includes token claims.
        not_verified(
            "no PALIMPSESTO_VERIFY_TOKEN supplied: token claims not checked",
            ["PALIMPSESTO_VERIFY_TOKEN=<a real token issued by this IdP>"],
        )
    header = jwt.get_unverified_header(token)
    allowed = {"RS256", "RS384", "RS512", "ES256", "PS256"}
    if str(header.get("alg")) not in allowed:
        fail(f"token alg {header.get('alg')!r} is not allowed")
    kid = header.get("kid")
    key_entry = next((k for k in keys if isinstance(k, dict) and k.get("kid") == kid), None)
    if key_entry is None and kid is None and len(keys) == 1:
        key_entry = keys[0]
    if key_entry is None:
        fail(f"token kid {kid!r} not found in JWKS (rotation selects by kid, never keys[0])")
    key = PyJWK.from_dict(key_entry).key
    try:
        jwt.decode(token, key, algorithms=sorted(allowed), audience=audience, issuer=issuer)
    except jwt.InvalidTokenError as exc:
        fail(f"token rejected: {type(exc).__name__}")  # never echoes the token
    details.append("token claims validated (not printed)")
    done("IdP discovery, JWKS and token claims verified", details)


# ---------------------------------------------------------------------------
# H6 - production DB role + RLS
# ---------------------------------------------------------------------------
def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


def gate_db_role(args: argparse.Namespace) -> None:
    """H6: non-superuser, NOBYPASSRLS, FORCE RLS and an empty cross-tenant probe."""
    url = args.database_url or os.environ.get("PALIMPSESTO_DATABASE_URL")
    if not url:
        not_verified("no database URL", ["PALIMPSESTO_DATABASE_URL=postgresql+asyncpg://..."])
    import asyncpg

    async def check() -> tuple[list[str], list[str]]:
        conn = await asyncpg.connect(_dsn(str(url)))
        try:
            role = await conn.fetchrow(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
            problems = []
            if role["rolsuper"]:
                problems.append("role is SUPERUSER")
            if role["rolbypassrls"]:
                problems.append("role has BYPASSRLS")
            forced = await conn.fetch(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
                WHERE c.relkind = 'r' AND a.attname = 'tenant_id' AND NOT a.attisdropped
                """
            )
            if not forced:
                problems.append("no tenant tables found (wrong database?)")
            for row in forced:
                if not row["relrowsecurity"]:
                    problems.append(f"{row['relname']}: RLS not enabled")
                if not row["relforcerowsecurity"]:
                    problems.append(f"{row['relname']}: RLS not FORCED")
            if await conn.fetchval("SELECT pg_has_role(current_user, 'rls_bypass', 'member')"):
                problems.append("role is a member of rls_bypass")
            tables = [r["relname"] for r in forced]
            leaked = []
            for table in tables:
                try:
                    async with conn.transaction():
                        await conn.execute(
                            "SELECT set_config('app.tenant_id', $1, true)",
                            "00000000-0000-0000-0000-000000000000",
                        )
                        n = await conn.fetchval(f'SELECT count(*) FROM "{table}"')  # noqa: S608 - table from pg_class
                        if n:
                            leaked.append(f"{table}: {n} rows")
                except asyncpg.PostgresError as exc:
                    leaked.append(f"{table}: probe error {type(exc).__name__}")
            return problems, leaked
        finally:
            await conn.close()

    try:
        problems, leaked = asyncio.run(check())
    except (OSError, asyncpg.PostgresError) as exc:
        fail(f"database unreachable: {type(exc).__name__}")
    if os.environ.get("PALIMPSESTO_REQUIRE_RLS", "").lower() not in ("1", "true", "yes"):
        problems.append("PALIMPSESTO_REQUIRE_RLS is not true")
    if leaked:
        fail("cross-tenant probe returned rows", leaked)
    if problems:
        fail("database role/RLS configuration is not production-safe", problems)
    done("non-superuser role, FORCE RLS and empty cross-tenant probe")


# ---------------------------------------------------------------------------
# H7 - TLS / domain
# ---------------------------------------------------------------------------
def gate_tls(args: argparse.Namespace) -> None:
    """H7: certificate chain/expiry, HTTPS redirect, headers, /metrics not public."""
    host = args.host or os.environ.get("VERIFY_TLS_HOST")
    if not host:
        not_verified("no host", ["make verify-tls HOST=<public-host>"])
    import socket
    import ssl

    import httpx

    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((host, 443), timeout=10) as sock,
            context.wrap_socket(sock, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert()
    except (OSError, ssl.SSLError) as exc:
        fail(f"TLS connection failed: {type(exc).__name__}")
    if not cert:
        fail("TLS peer sent no certificate")
    expiry = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
    days = (expiry - datetime.now(UTC)).days
    problems = []
    if days < 15:
        problems.append(f"certificate expires in {days} days")
    try:
        with httpx.Client(timeout=10.0) as client:
            https = client.get(f"https://{host}/health")
            plain = client.get(f"http://{host}/", follow_redirects=False)
            metrics = client.get(f"https://{host}/metrics")
    except httpx.HTTPError as exc:
        fail(f"HTTPS target unreachable: {type(exc).__name__}")
    if plain.status_code not in (301, 302, 307, 308) or not str(
        plain.headers.get("location", "")
    ).startswith("https://"):
        problems.append(f"HTTP does not redirect to HTTPS (got {plain.status_code})")
    for header in ("strict-transport-security", "x-content-type-options"):
        if not https.headers.get(header):
            problems.append(f"missing security header {header}")
    if metrics.status_code == 200:
        problems.append("/metrics is publicly reachable")
    if problems:
        fail("TLS/domain checks failed", problems)
    done(
        "TLS chain valid, HTTPS redirect and security headers present",
        [f"certificate expires in {days} days", f"/metrics status {metrics.status_code}"],
    )


# ---------------------------------------------------------------------------
# H8 - remote restore drill
# ---------------------------------------------------------------------------
def gate_restore(_args: argparse.Namespace) -> None:
    """H8: run the restore drill against remote URLs and capture timings."""
    required = {
        "SOURCE_URL": os.environ.get("SOURCE_URL"),
        "ADMIN_URL": os.environ.get("ADMIN_URL"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        not_verified("remote restore inputs missing", missing + ["docs/ops/restore-drill.md"])
    cmd = [
        sys.executable,
        "-m",
        "scripts.ops.backup_restore",
        "--source-url",
        str(required["SOURCE_URL"]),
        "--admin-url",
        str(required["ADMIN_URL"]),
        "--tenant",
        os.environ.get("TENANT", "benchmark"),
    ]
    started = time.monotonic()
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603 - fixed argv
    elapsed = round(time.monotonic() - started, 2)
    tail = (result.stdout or result.stderr or "").strip().splitlines()[-5:]
    if result.returncode != 0:
        fail(f"restore drill failed (exit {result.returncode})", tail)
    done(
        f"remote restore drill passed in {elapsed}s",
        tail + ["fill docs/ops/rpo-rto.md with measured RPO/RTO"],
    )


# ---------------------------------------------------------------------------
# H9 - live Graph contract test
# ---------------------------------------------------------------------------
def gate_graph(_args: argparse.Namespace) -> None:
    """H9: run the live Graph contract test when credentials exist."""
    required = {
        "PALIMPSESTO_GRAPH_TOKEN": os.environ.get("PALIMPSESTO_GRAPH_TOKEN"),
        "PALIMPSESTO_GRAPH_SITE_ID": os.environ.get("PALIMPSESTO_GRAPH_SITE_ID"),
        "PALIMPSESTO_GRAPH_DRIVE_ID": os.environ.get("PALIMPSESTO_GRAPH_DRIVE_ID"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        not_verified("Graph credentials missing", missing + ["docs/ops/sharepoint-graph.md"])
    result = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-m", "pytest", "-q", "-m", "live", "tests/test_sharepoint_graph.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    tail = (result.stdout or result.stderr or "").strip().splitlines()[-5:]
    if result.returncode != 0:
        fail(f"live Graph contract test failed (exit {result.returncode})", tail)
    done("live Graph contract test passed", tail)


# ---------------------------------------------------------------------------
# H10 - GDPR inventory
# ---------------------------------------------------------------------------
def gate_gdpr(args: argparse.Namespace) -> None:
    """H10: generate the data inventory and check the human decisions exist."""
    root = Path(args.root)
    from palimpsesto.db.models import Base

    lines = [
        "# Data inventory (generated)",
        "",
        "> Gerado por `make gdpr-inventory`. **Não é aconselhamento jurídico** e não",
        "> constitui uma alegação de conformidade. A classificação final é humana.",
        "> Colunas marcadas `candidate` são heurísticas pelo nome; confirmar com o DPIA.",
        "",
        "| tabela | coluna | tipo | classificação candidata |",
        "|---|---|---|---|",
    ]
    tables = sorted(Base.metadata.tables.values(), key=lambda t: t.name)
    for table in tables:
        for column in table.columns:
            hint = next((h for h in PII_HINTS if h in column.name.lower()), "")
            kind = "candidate PII" if hint else "unknown"
            lines.append(f"| {table.name} | {column.name} | {column.type} | {kind} |")
    out = root / "docs/legal/DATA_INVENTORY.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    decisions = root / "docs/legal/RETENTION_DECISIONS.yaml"
    if not decisions.exists():
        not_verified(
            "inventory generated, human retention/DPIA decisions missing",
            [
                f"{out.relative_to(root)} ({len(tables)} tables) generated",
                f"create {decisions.relative_to(root)} from docs/legal/RETENTION_DECISIONS.template.yaml",
            ],
        )
    data = _load_yaml(decisions) or {}
    tables_decided = data.get("tables", {})
    if not isinstance(tables_decided, dict):
        tables_decided = {}
    missing = [t.name for t in tables if t.name not in tables_decided]
    if missing:
        not_verified(
            f"{len(missing)} tables still need a retention decision",
            [", ".join(missing[:10])],
        )
    # Key presence is not a decision: every entry must carry actual
    # values (purpose/legal_basis/retention/owner), template blanks fail.
    blank = [
        name
        for name, entry in tables_decided.items()
        if not isinstance(entry, dict)
        or not str(entry.get("retention") or "").strip()
        or not str(entry.get("legal_basis") or "").strip()
        or not str(entry.get("purpose") or "").strip()
        or not str(entry.get("owner") or "").strip()
    ]
    if blank:
        not_verified(
            f"{len(blank)} tables have empty retention/legal_basis values",
            [", ".join(sorted(blank)[:10])],
        )
    done(f"retention decisions present for {len(tables)} tables", ["not legal advice"])


HANDLERS = {
    "b8_annotations": gate_b8_annotations,
    "second_reviewer": gate_second_reviewer,
    "question_review": gate_question_review,
    "licences": gate_licences,
    "oidc_idp": gate_oidc,
    "prod_db_role": gate_db_role,
    "tls_domain": gate_tls,
    "prod_restore": gate_restore,
    "sharepoint": gate_graph,
    "gdpr": gate_gdpr,
}


def main() -> None:
    """CLI entry point: `python scripts/verify_gate.py <gate> [options]`."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", choices=sorted(HANDLERS))
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--profile", default="reviewer1")
    parser.add_argument("--host")
    parser.add_argument("--database-url")
    args = parser.parse_args()
    HANDLERS[args.gate](args)


if __name__ == "__main__":
    main()
