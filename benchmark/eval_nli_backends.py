"""NLI backend benchmark (Fase 2.x): transformers vs Ollama on same pairs.

Compares `TransformersNLIClassifier` (mDeBERTa-v3 xnli multilingual, CPU)
against `OllamaNLIClassifier` on identical pairs. Reports AGREEMENT (label
match rate, simple Cohen-kappa-style agreement) + TIME/PAIR (ms p50/p95) +
nli_status. Runs with ONE backend if the other is unavailable (no hard fail).

Usage: python benchmark/eval_nli_backends.py [--backend transformers|ollama]
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time

from palimpsesto.llm.nli import NLIResult, OllamaNLIClassifier
from palimpsesto.llm.nli_transformers import TransformersNLIClassifier

SEED = 42

# Same pairs for both backends (PT-PT + the 4 adversarial cases).
PAIRS: list[tuple[str, str]] = [
    # entailment / reformulation
    (
        "Os trabalhadores têm direito a 22 dias úteis de férias.",
        "Cada colaborador usufrui de 22 dias úteis de férias.",
    ),
    ("1º de janeiro", "primeiro de janeiro"),
    ("O trabalhador não tem direito a férias.", "O trabalhador não tem direito a férias."),
    # contradiction
    (
        "O período de férias corresponde a 22 dias úteis.",
        "O período de férias corresponde a 25 dias úteis.",
    ),
    ("é permitido faltar", "não é permitido faltar"),
    ("O horário é das 9h às 18h.", "O horário é das 8h às 20h."),
    # neutral
    ("O trabalhador tem direito a férias.", "O café da cantina é servido ao meio-dia."),
    (
        "O regulamento aplica-se a contratos por tempo indeterminado.",
        "O pagamento é feito no dia 25.",
    ),
    # adversarial
    ("22 dias úteis", "22 dias corridos"),
    ("é permitido", "não é permitido"),
    ("O período começa em 2024-09-01.", "O período começa em primeiro de setembro de 2024."),
]


def _percentiles(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


async def _run_backend(classifier, name: str) -> dict:
    labels: list[str] = []
    statuses: list[str] = []
    times_ms: list[float] = []

    for premise, hypothesis in PAIRS:
        t0 = time.perf_counter()
        try:
            result: NLIResult = await classifier.predict(premise, hypothesis)
            labels.append(result.label if result.nli_status == "ok" else "unavailable")
            statuses.append(result.nli_status)
        except Exception:  # noqa: BLE001
            labels.append("unavailable")
            statuses.append("unavailable")
        times_ms.append((time.perf_counter() - t0) * 1000.0)

    ok = sum(1 for s in statuses if s == "ok")
    return {
        "backend": name,
        "labels": labels,
        "nli_status_counts": {"ok": ok, "unavailable": len(statuses) - ok},
        "time_ms_p50": round(_percentiles(times_ms, 0.5), 2),
        "time_ms_p95": round(_percentiles(times_ms, 0.95), 2),
        "time_ms_mean": round(statistics.mean(times_ms), 2) if times_ms else 0.0,
        "n_pairs": len(PAIRS),
    }


def _agreement(a: list[str], b: list[str]) -> dict:
    """Simple agreement between two label sequences."""
    n = len(a)
    match = sum(1 for x, y in zip(a, b, strict=False) if x == y)
    p_o = match / n if n else 0.0
    # Cohen kappa-style: adjust for chance on observed marginals.
    labels = sorted(set(a) | set(b))
    p_e = 0.0
    for lab in labels:
        pa = sum(1 for x in a if x == lab) / n if n else 0.0
        pb = sum(1 for y in b if y == lab) / n if n else 0.0
        p_e += pa * pb
    kappa = (p_o - p_e) / (1 - p_e) if (1 - p_e) > 1e-9 else 1.0
    return {"n": n, "match": match, "agreement": round(p_o, 4), "kappa": round(kappa, 4)}


# A3: compare current model vs alternate multilingue XNLI model (both CPU eval + seeds fixed).
NLI_MODEL_A = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
NLI_MODEL_B = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"


async def run() -> dict:
    """CLI entry point."""
    results = []

    # Transformers model A (optional [nli] extra; unavailable if not installed)
    t_result = await _run_backend(
        TransformersNLIClassifier(model=NLI_MODEL_A), "transformers:" + NLI_MODEL_A.split("/")[-1]
    )
    results.append(t_result)

    # Transformers model B (multilingual NLI 2.7M; CPU eval + seeds fixed)
    t2_result = await _run_backend(
        TransformersNLIClassifier(model=NLI_MODEL_B), "transformers:" + NLI_MODEL_B.split("/")[-1]
    )
    results.append(t2_result)

    # Ollama backend (configured service; unavailable if down/no model)
    o_result = await _run_backend(OllamaNLIClassifier(), "ollama")
    results.append(o_result)

    table = {"seed": SEED, "backends": results}

    # Agreement only if BOTH backends have results.
    if t_result["nli_status_counts"]["ok"] > 0 and o_result["nli_status_counts"]["ok"] > 0:
        table["agreement"] = _agreement(t_result["labels"], o_result["labels"])
    else:
        table["agreement"] = None  # can't compare if one backend unavailable

    return table


def main() -> None:
    """CLI entry point."""
    table = asyncio.run(run())
    print(json.dumps(table, ensure_ascii=False, indent=2))

    print("\nBackend benchmark:")
    for b in table["backends"]:
        print(
            f"  {b['backend']:13s} ok={b['nli_status_counts']['ok']}/{b['n_pairs']} "
            f"unavailable={b['nli_status_counts']['unavailable']} "
            f"p50={b['time_ms_p50']}ms p95={b['time_ms_p95']}ms mean={b['time_ms_mean']}ms"
        )
    a = table.get("agreement")
    print(f"\nAgreement: {a}" if a else "\nAgreement: n/a (one backend unavailable)")


if __name__ == "__main__":
    main()
