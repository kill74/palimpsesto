#!/usr/bin/env python3
"""Generate `docs/openapi.json` from the app factory (production-safe config).

No HTTP calls; no secrets. Committed; CI fails on drift. Even though docs
routes are disabled in production, the script exports the API schema
directly, not via HTTP. Run: `python scripts/gen_openapi.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "openapi.json"


def main() -> None:
    """Render app.openapi() to docs/openapi.json. Returns nothing."""
    from palimpsesto.api.main import app

    schema = app.openapi()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
