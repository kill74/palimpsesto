"""Live provider verification: Ollama, Transformers NLI, Microsoft Graph.

Each provider is reported independently as PASS / FAIL / BLOCKED with
bounded evidence (model ids, latency, embedding dimension). BLOCKED
means the environment cannot run the check (no server, missing
extra, no credentials) — it is never reported as PASS. Secrets are
never printed; Graph credentials are reported as present/absent only.

Run: `python scripts/check_live_providers.py [--ollama-url URL]`
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time


async def _check_ollama(base_url: str) -> dict[str, object]:
    """Live Ollama: tags, embed (bge-m3), generate (small model), dead-port degradation."""
    from palimpsesto.llm.client import LLMError, OllamaClient

    result: dict[str, object] = {"provider": "ollama", "base_url": base_url}
    client = OllamaClient(base_url=base_url)
    try:
        models = await asyncio.wait_for(client.list_models(), timeout=10.0)
    except Exception as exc:  # noqa: BLE001 - reported, not hidden
        result.update(status="BLOCKED", reason=f"list_models failed: {type(exc).__name__}")
        return result
    result["models"] = models

    start = time.perf_counter()
    try:
        vec = await asyncio.wait_for(client.embed("quantos dias de férias?"), timeout=60.0)
    except Exception as exc:  # noqa: BLE001 - reported below
        result.update(status="FAIL", reason=f"embed failed: {type(exc).__name__}: {exc}")
        return result
    result["embed_dim"] = len(vec)
    result["embed_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
    if len(vec) != 1024:
        result.update(status="FAIL", reason=f"unexpected embed dim {len(vec)} (want 1024)")
        return result

    generate_model = next((m for m in models if m.startswith("qwen2.5:0.5b")), None)
    if generate_model is None:
        result.update(status="PARTIAL", reason="no qwen2.5:0.5b pulled for generate check")
        return result
    try:
        start = time.perf_counter()
        resp = await asyncio.wait_for(
            client.generate(prompt="Responde só: quantos dias de férias?", model=generate_model),
            timeout=120.0,
        )
        result["generate_model"] = generate_model
        result["generate_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
        result["generate_text_preview"] = resp.text[:80]
    except Exception as exc:  # noqa: BLE001 - reported below
        result.update(status="FAIL", reason=f"generate failed: {type(exc).__name__}: {exc}")
        return result

    # Failure degradation: dead port must surface LLMError, not hang/crash.
    dead = OllamaClient(base_url="http://127.0.0.1:9")
    try:
        await asyncio.wait_for(dead.embed("x"), timeout=35.0)
        result["dead_port"] = "unexpected success"
    except LLMError:
        result["dead_port"] = "LLMError as expected"
    except Exception as exc:  # noqa: BLE001 - wrong failure mode is a finding
        result["dead_port"] = f"unexpected {type(exc).__name__}: {exc}"

    result["status"] = "PASS" if result.get("dead_port") == "LLMError as expected" else "FAIL"
    return result


async def _check_transformers() -> dict[str, object]:
    """Live Transformers NLI backend on CPU with the production model id."""
    result: dict[str, object] = {"provider": "transformers"}
    try:
        import torch
        import transformers  # noqa: F401
    except ImportError as exc:
        result.update(status="BLOCKED", reason=f"missing extra: {exc.name}")
        return result
    result["torch"] = torch.__version__

    from palimpsesto.llm.nli_transformers import TransformersNLIClassifier

    start = time.perf_counter()
    clf = TransformersNLIClassifier()
    try:
        res = await asyncio.wait_for(
            clf.predict(
                "Os trabalhadores têm direito a 22 dias úteis de férias por ano.",
                "Cada trabalhador usufrui de 22 dias de férias anuais.",
            ),
            timeout=600.0,
        )
    except Exception as exc:  # noqa: BLE001 - reported below
        result.update(status="FAIL", reason=f"predict failed: {type(exc).__name__}: {exc}")
        return result
    result["model"] = clf.model
    result["first_predict_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
    result["label"] = res.label
    result["score"] = res.score
    result["nli_status"] = res.nli_status
    result["status"] = "PASS" if res.nli_status == "ok" else "FAIL"
    return result


async def _check_graph() -> dict[str, object]:
    """Live Microsoft Graph: BLOCKED without credentials (never fake-PASS)."""
    result: dict[str, object] = {"provider": "microsoft_graph"}
    token_present = bool(os.environ.get("PALIMPSESTO_GRAPH_TOKEN"))
    site_present = bool(os.environ.get("PALIMPSESTO_GRAPH_SITE_ID"))
    drive_present = bool(os.environ.get("PALIMPSESTO_GRAPH_DRIVE_ID"))
    result["credentials_present"] = {
        "token": token_present,
        "site_id": site_present,
        "drive_id": drive_present,
    }
    if not (token_present and site_present and drive_present):
        result.update(
            status="BLOCKED",
            reason="PALIMPSESTO_GRAPH_TOKEN/SITE_ID/DRIVE_ID not all set (human gate H9)",
        )
        return result

    from urllib.parse import quote

    from palimpsesto.connectors.graph import GraphClient

    client = GraphClient(os.environ["PALIMPSESTO_GRAPH_TOKEN"])
    url = (
        "https://graph.microsoft.com/v1.0/sites/"
        f"{quote(os.environ['PALIMPSESTO_GRAPH_SITE_ID'], safe='')}"
        f"/drives/{quote(os.environ['PALIMPSESTO_GRAPH_DRIVE_ID'], safe='')}/root"
    )
    try:
        root = await asyncio.wait_for(client.get_json(url), timeout=60.0)
    except Exception as exc:  # noqa: BLE001 - reported below, token never logged
        result.update(status="FAIL", reason=f"drive root fetch failed: {type(exc).__name__}")
        return result
    result["drive_root_name"] = root.get("name")
    result["status"] = "PASS"
    return result


async def main() -> None:
    """Run all provider checks and print one JSON object per provider."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--skip-transformers", action="store_true")
    args = parser.parse_args()

    print(json.dumps(await _check_ollama(args.ollama_url), ensure_ascii=False))
    if not args.skip_transformers:
        print(json.dumps(await _check_transformers(), ensure_ascii=False))
    print(json.dumps(await _check_graph(), ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
