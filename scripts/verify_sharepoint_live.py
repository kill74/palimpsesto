"""Live SharePoint/Microsoft Graph preflight (pilot go/no-go evidence).

Checks the real Graph variables the connector and the live gate already
use -- ``PALIMPSESTO_GRAPH_TOKEN``, ``PALIMPSESTO_GRAPH_SITE_ID`` and
``PALIMPSESTO_GRAPH_DRIVE_ID`` (see ``scripts/check_live_providers.py`` and
``scripts/verify_gate.py``). ``PALIMPSESTO_GRAPH_TENANT_ID`` is optional and
only scopes local sync state; it defaults to ``default`` here exactly as in
the CLI sync command. No client-id/client-secret flow exists in the code:
the connector consumes a ready bearer token, so none is required here.

Exit codes: 0 only when the drive-root metadata call and a real delta fetch
both succeed against the live tenant; 2 when required variables are missing
(``NOT_VERIFIED`` -- never a pass); 1 when a live call fails. Secrets are
never printed; failures report the exception type only.

Run:
    python scripts/verify_sharepoint_live.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from urllib.parse import quote

#: Required Graph variables, in the order they are reported when missing.
REQUIRED_VARS = (
    "PALIMPSESTO_GRAPH_TOKEN",
    "PALIMPSESTO_GRAPH_SITE_ID",
    "PALIMPSESTO_GRAPH_DRIVE_ID",
)


async def _preflight(token: str, site_id: str, drive_id: str, tenant_id: str) -> None:
    """Prove token/metadata/delta against the live tenant (raises on failure).

    Args:
        token: Bearer token for Microsoft Graph (never printed).
        site_id: SharePoint site ID forming the Graph URL path.
        drive_id: Drive/library ID forming the Graph URL path.
        tenant_id: Local sync-state scope only; ``InMemorySyncState`` here,
            so nothing is persisted and no sync progress is advanced.
    """
    from palimpsesto.connectors.graph import GraphClient
    from palimpsesto.connectors.sharepoint import InMemorySyncState, SharePointDeltaSource

    base = (
        "https://graph.microsoft.com/v1.0/sites/"
        f"{quote(site_id, safe='')}/drives/{quote(drive_id, safe='')}"
    )
    async with GraphClient(token) as client:
        root = await asyncio.wait_for(client.get_json(f"{base}/root"), timeout=60.0)
        name = root.get("name")
        print(f"PASS: metadados da raiz da biblioteca obtidos (nome: {name!r})")
        source = SharePointDeltaSource(
            client, site_id=site_id, drive_id=drive_id, tenant_id=tenant_id
        )
        page = await asyncio.wait_for(source.delta(InMemorySyncState(), commit=False), timeout=60.0)
    print(f"PASS: delta obtido ({len(page.items)} item(ns) nesta pagina)")
    print(f"PASS: token de delta presente: {page.delta_token is not None}")


def main() -> int:
    """Run the preflight and return the process exit code (see module doc)."""
    missing = [name for name in REQUIRED_VARS if not os.environ.get(name, "").strip()]
    if missing:
        print(f"NOT_VERIFIED: variáveis em falta: {', '.join(missing)}")
        return 2
    tenant_id = os.environ.get("PALIMPSESTO_GRAPH_TENANT_ID", "").strip() or "default"
    try:
        asyncio.run(
            _preflight(
                token=os.environ["PALIMPSESTO_GRAPH_TOKEN"].strip(),
                site_id=os.environ["PALIMPSESTO_GRAPH_SITE_ID"].strip(),
                drive_id=os.environ["PALIMPSESTO_GRAPH_DRIVE_ID"].strip(),
                tenant_id=tenant_id,
            )
        )
    except Exception as exc:  # noqa: BLE001 - reported as FAIL evidence, never traceback-with-secrets
        print(f"FAIL: verificação ao vivo falhou ({type(exc).__name__})")
        return 1
    print("PASS: SharePoint/Graph verificado ao vivo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
