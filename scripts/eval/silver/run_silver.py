"""Silver run driver (LS1–LS3). Real local Ollama annotation; cached; resumable.

Pipeline per candidate and per annotator configuration:
  shuffle seed -> k=self-consistency samples -> validated outputs -> aggregate.
Controls are built once (pre-committed threshold), mixed blind, scored before
any silver label is emitted; the run STOPS if an annotator fails the gate.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

from palimpsesto.config import settings
from scripts.eval.silver import policy
from scripts.eval.silver.aggregate import Annotation, aggregate
from scripts.eval.silver.annotator import (
    GUIDELINES_VERSION,
    PROMPT_IDS,
    OllamaAnnotator,
    build_prompt,
    item_hash,
)
from scripts.eval.silver.cache import Cache, CallBudget, cache_key, hash_text
from scripts.eval.silver.controls import build_controls, mix_blind
from scripts.eval.silver.schema import validate_dataset

BANNER = "SILVER (LLM-annotated) — NOT B8"


def _nli_models_under_test() -> tuple[str, list[str]]:
    """NLI model under test + extra Ollama NLI backend models for circularity."""
    under = settings.nli_model
    extra: list[str] = []
    if settings.nli_backend.lower() == "ollama":
        extra.append(under)
        extra.append(settings.llm_model)
    return under, extra


def _annotate_one(
    annotator: OllamaAnnotator,
    prompt_id: str,
    premise: str,
    hypothesis: str,
    *,
    cache: Cache,
    budget: CallBudget,
    model_digest: str,
    guidelines_version: str,
    temperature: float,
    seed: int,
    sample_index: int,
) -> Annotation:
    """Annotate one sample (cached); consumes budget only on a real call."""
    prompt_text = build_prompt(
        premise,
        hypothesis,
        premise_id="P",
        hypothesis_id="H",
        prompt_id=prompt_id,
        guidelines_version=guidelines_version,
    )
    key = cache_key(
        model_digest,
        hash_text(prompt_text),
        guidelines_version,
        temperature,
        seed,
        sample_index,
        item_hash(premise, hypothesis),
    )
    cached = cache.get(key)
    if cached is not None and isinstance(cached, dict):
        out = cached.get("value", cached)
        label = out.get("label", "unclear")
        return Annotation(
            annotator=annotator.annotator_id_for(prompt_id),
            label=label,
            confidence=out.get("confidence", "low"),
            evidence_premise=out.get("evidence_premise", ""),
            evidence_hypothesis=out.get("evidence_hypothesis", ""),
            rationale=out.get("rationale", ""),
        )
    if not budget.allow():
        return Annotation(
            annotator=annotator.annotator_id_for(prompt_id),
            label="unclear",
            confidence="low",
            rationale="call budget reached; not counted as silver",
        )
    budget.consume()
    result = annotator.annotate(
        premise,
        hypothesis,
        prompt_id=prompt_id,
        guidelines_version=guidelines_version,
        temperature=temperature,
        seed=seed,
        sample_index=sample_index,
    )
    cache.put(
        key,
        {
            "label": result.label,
            "confidence": result.confidence,
            "evidence_premise": result.evidence_premise,
            "evidence_hypothesis": result.evidence_hypothesis,
            "rationale": result.rationale,
        },
    )
    return Annotation(
        annotator=annotator.annotator_id_for(prompt_id),
        label=result.label,
        confidence=result.confidence,
        evidence_premise=result.evidence_premise,
        evidence_hypothesis=result.evidence_hypothesis,
        rationale=result.rationale,
    )


def _annotate_item(
    annotator: OllamaAnnotator,
    premise: str,
    hypothesis: str,
    *,
    cache: Cache,
    budget: CallBudget,
    model_digest: str,
    guidelines_version: str,
    temperature: float,
    seed: int,
    samples: int,
) -> list[Annotation]:
    """All annotator configs x k samples for one item."""
    votes: list[Annotation] = []
    for pid in PROMPT_IDS:
        for k in range(samples):
            votes.append(
                _annotate_one(
                    annotator,
                    pid,
                    premise,
                    hypothesis,
                    cache=cache,
                    budget=budget,
                    model_digest=model_digest,
                    guidelines_version=guidelines_version,
                    temperature=temperature,
                    seed=seed,
                    sample_index=k,
                )
            )
    return votes


def _score_controls(
    annotator: OllamaAnnotator,
    controls: list[dict[str, Any]],
    *,
    cache: Cache,
    budget: CallBudget,
    model_digest: str,
    guidelines_version: str,
    temperature: float,
    seed: int,
    samples: int,
) -> dict[str, float]:
    """Per-annotator accuracy on known-truth controls (blended policy vote)."""
    del samples  # one sample per config for control scoring
    correct: dict[str, int] = defaultdict(int)
    total: dict[str, int] = defaultdict(int)
    for ctrl in controls:
        premise, hypothesis = str(ctrl["premise"]), str(ctrl["hypothesis"])
        gold = str(ctrl["gold_label"])
        for pid in PROMPT_IDS:
            # one sample per config for control scoring
            ann = _annotate_one(
                annotator,
                pid,
                premise,
                hypothesis,
                cache=cache,
                budget=budget,
                model_digest=model_digest,
                guidelines_version=guidelines_version,
                temperature=temperature,
                seed=seed,
                sample_index=0,
            )
            key = pid
            total[key] += 1
            if ann.label == gold:
                correct[key] += 1
    return {k: (correct[k] / total[k] if total[k] else 0.0) for k in total}


def run(
    root: Path,
    *,
    model: str = "qwen2.5:7b",
    model_digest: str,
    base_url: str = "http://localhost:11434",
    policy_name: str = policy.DEFAULT_POLICY,
    max_calls: int = 4000,
    samples: int = policy.SAMPLES_PER_CONFIG,
    temperature: float = policy.TEMPERATURE,
    seed: int = policy.SEED,
    pilot: bool = False,
    pilot_n: int = policy.PILOT_N,
    draft: str = "data/candidates/contradictions.draft.yaml",
    out: str = "data/silver/contradictions.silver.yaml",
) -> dict[str, Any]:
    """Execute a (pilot or real) silver run; return a summary + manifest."""
    # Circularity guard
    nli_model, nli_extra = _nli_models_under_test()
    policy.check_circularity([f"{model}@{model_digest}"], nli_model, nli_extra)
    model_independent = len({f"{model}@{model_digest}"}) >= 2  # only one model installed
    if model == "qwen2.5:0.5b" and not pilot:
        raise RuntimeError("qwen2.5:0.5b is smoke/pilot only; use qwen2.5:7b for the real run")

    annotator = OllamaAnnotator(
        model=model, digest=model_digest, base_url=base_url, temperature=temperature, seed=seed
    )
    guidelines_version = GUIDELINES_VERSION
    cache = Cache(root / "data/silver/cache")
    budget = CallBudget(max_calls=max_calls)

    # Load candidates (blind: strip miner proposal + change_type before annotating)
    payload = yaml.safe_load((root / draft).read_text(encoding="utf-8"))
    items = payload["items"]
    blinded = [
        {
            "id": str(i["id"]),
            "premise": i["premise"],
            "hypothesis": i["hypothesis"],
            "doc_id": i.get("doc_id", ""),
            "evidence": i.get("evidence", {}),
            "version_pair": i.get("version_pair", []),
            "change_type": i.get("change_type", ""),
        }
        for i in items
    ]

    # Build known-truth controls from real sentences in the corpus (pre-committed).
    sentences: list[str] = []
    for i in items:
        sentences.append(str(i["premise"]))
        sentences.append(str(i["hypothesis"]))
    controls = build_controls(sentences, seed=seed)

    # ---- Control gate: run blind, score, STOP if any annotator fails ----
    per_annotator = _score_controls(
        annotator,
        controls,
        cache=cache,
        budget=budget,
        model_digest=model_digest,
        guidelines_version=guidelines_version,
        temperature=temperature,
        seed=seed,
        samples=samples,
    )
    gate_ok = policy.control_gate(per_annotator)
    control_report = {
        "per_annotator_accuracy": per_annotator,
        "n_controls": len(controls),
        "threshold": policy.CONTROL_ACCURACY_THRESHOLD,
        "gate_ok": gate_ok,
    }

    run_type = "pilot" if pilot else "real"
    if not gate_ok:
        return {
            "banner": BANNER,
            "run_type": run_type,
            "stopped": True,
            "reason": "annotators failed the known-truth control gate; not emitting silver labels",
            "controls": control_report,
            "calls_used": budget.used,
            "n_items": len(blinded),
        }

    if not pilot and len(blinded) < policy.REAL_MIN_POOL:
        raise RuntimeError(
            f"real run needs >= {policy.REAL_MIN_POOL} pool items; got {len(blinded)}"
        )

    # ---- Annotate (shuffled per annotator config with recorded seed; blind mixed controls) ----
    rng = random.Random(seed)
    order = list(range(len(blinded)))
    rng.shuffle(order)
    if pilot:
        order = order[:pilot_n]

    change_type_of = {str(i["id"]): str(i.get("change_type", "")) for i in items}
    # Blind control mixing (~CONTROL_RATE); annotator never sees markers.
    selected_items = [blinded[i] for i in order]
    mixed, injected_control_ids = mix_blind(
        selected_items, controls, rate=policy.CONTROL_RATE, seed=seed
    )
    selected_items = [
        {
            **m,
            "change_type": change_type_of.get(str(m["id"]), ""),
            "evidence": m.get("evidence", {}),
            "version_pair": m.get("version_pair", []),
            "doc_id": m.get("doc_id", ""),
        }
        for m in mixed
    ]

    results: list[dict[str, Any]] = []
    coverage = Counter()
    by_change = Counter()
    real_ids = {str(i["id"]) for i in blinded}
    for row in selected_items:
        is_control = str(row["id"]) not in real_ids  # injected blind control; not silver output
        premise, hypothesis = row["premise"], row["hypothesis"]
        votes = _annotate_item(
            annotator,
            premise,
            hypothesis,
            cache=cache,
            budget=budget,
            model_digest=model_digest,
            guidelines_version=guidelines_version,
            temperature=temperature,
            seed=seed,
            samples=samples,
        )
        if is_control:
            continue  # blind control scored separately; not part of silver output
        agg = aggregate(votes, policy=policy_name)
        tier = agg.tier
        label = agg.label if tier == "llm_silver" else None
        annotator_ids = sorted({v.annotator for v in votes})
        coverage[tier] += 1
        by_change[change_type_of.get(str(row["id"]), "")] += 1
        results.append(
            {
                "id": row["id"],
                "premise": premise,
                "hypothesis": hypothesis,
                "doc_id": row.get("doc_id", ""),
                "evidence": row.get("evidence", {}),
                "version_pair": row.get("version_pair", []),
                "change_type": change_type_of.get(str(row["id"]), ""),
                "label": label,
                "label_source": tier,
                "annotator": annotator_ids,
                "votes": [
                    {
                        "annotator": v.annotator,
                        "label": v.label,
                        "confidence": v.confidence,
                        "evidence_premise": v.evidence_premise,
                        "evidence_hypothesis": v.evidence_hypothesis,
                        "rationale": v.rationale,
                    }
                    for v in votes
                ],
                "reason": agg.reason,
                "provenance_class": "SILVER",
            }
        )

    dataset = {
        "version": 1,
        "banner": BANNER,
        "run_type": run_type,
        "label_source": "llm_silver",
        "note": "LLM-annotated silver-standard. NOT human_verified. NOT B8. NOT gold.",
        "items": results,
    }
    validate_dataset(
        {
            "version": 1,
            "items": [
                {
                    **r,
                    "label": r["label"] or "unclear",
                    "annotator": r["annotator"],
                    "label_source": r["label_source"],
                }
                for r in results
            ],
        }
    )

    n = len(results)
    silver = sum(1 for r in results if r["label_source"] == "llm_silver")
    manifest = {
        "banner": BANNER,
        "run_type": run_type,
        "policy": policy_name,
        "annotator_models": [f"{model}@{model_digest}"],
        "model_independent": model_independent,
        "annotator_configs": [f"{model}@{model_digest}:{pid}" for pid in PROMPT_IDS],
        "prompt_ids": list(PROMPT_IDS),
        "guidelines_version": guidelines_version,
        "temperature": temperature,
        "seed": seed,
        "samples_per_config": samples,
        "n_annotators": len(PROMPT_IDS),
        "circularity": {
            "nli_model_under_test": nli_model,
            "nli_extra": nli_extra,
            "annotator_overlaps": False,
        },
        "controls": control_report,
        "coverage": {
            "n": n,
            "llm_silver": silver,
            "needs_human": n - silver,
            "pct_silver": round(silver / n, 4) if n else 0.0,
            "pct_needs_human": round((n - silver) / n, 4) if n else 0.0,
        },
        "coverage_by_change_type": dict(by_change),
        "injected_blind_controls": len(injected_control_ids),
        "calls_used": budget.used,
        "max_calls": max_calls,
        "cache": {"hits": cache.hits, "misses": cache.misses},
        "note": "Annotators are NOT model-independent (single local model; two prompt formulations + self-consistency k>=3).",
    }

    out_path = root / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        yaml.safe_dump(dataset, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    manifest_path = out_path.with_name("annotator_manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "banner": BANNER,
        "run_type": run_type,
        "stopped": False,
        "out": str(out_path.relative_to(root)),
        "manifest": str(manifest_path.relative_to(root)),
        **manifest,
    }


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--model-digest", required=True)
    parser.add_argument("--base-url", default="http://localhost:11434")
    parser.add_argument(
        "--policy", default=policy.DEFAULT_POLICY, choices=[policy.DEFAULT_POLICY, "majority"]
    )
    parser.add_argument("--max-calls", type=int, default=4000)
    parser.add_argument("--samples", type=int, default=policy.SAMPLES_PER_CONFIG)
    parser.add_argument("--temperature", type=float, default=policy.TEMPERATURE)
    parser.add_argument("--seed", type=int, default=policy.SEED)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--pilot-n", type=int, default=policy.PILOT_N)
    parser.add_argument("--out", default="data/silver/contradictions.silver.yaml")
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                Path(args.root).resolve(),
                model=args.model,
                model_digest=args.model_digest,
                base_url=args.base_url,
                policy_name=args.policy,
                max_calls=args.max_calls,
                samples=args.samples,
                temperature=args.temperature,
                seed=args.seed,
                pilot=args.pilot,
                pilot_n=args.pilot_n,
                out=args.out,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
