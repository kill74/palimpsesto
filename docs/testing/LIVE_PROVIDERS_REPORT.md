# Live provider verification report

Date: 2026-12-12 · Harness: `scripts/check_live_providers.py`
(bounded requests, secrets never printed — Graph credentials are
reported present/absent only).

| Provider | Status | Evidence |
|---|---|---|
| Ollama (local server 0.40.22 under /tmp) | PASS | `list_models` → `bge-m3`, `qwen2.5:0.5b`; `embed` → 1024-d vector (14.9 s incl. model warm-up); `generate` with qwen2.5:0.5b → 994 ms response; dead-port embed → `LLMError` as expected (no hang). |
| Transformers NLI (CPU) | PASS | `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` loaded via the repo classifier; PT entailment pair → label `entailment`, score 0.980, `nli_status=ok`; first predict 48.5 s incl. download/load. torch 2.15.0+cpu, transformers 4.57.6. |
| Microsoft Graph | BLOCKED | `PALIMPSESTO_GRAPH_TOKEN/SITE_ID/DRIVE_ID` not set in this environment (human gate H9). Mocked-Graph lifecycle is covered by the integration suite; live verification requires real tenant credentials. |

## Caveats

- Generate was verified with `qwen2.5:0.5b` (small, pulled locally),
  not the production default `qwen2.5:14b` (≈9 GB). Transport,
  streaming-free generation path and error degradation are exercised
  identically; model quality is not assessed here.
- The repo's `nli` extra allows `transformers>=4.40` unbounded.
  Verification used 4.57.6 (latest 4.x at run time). Transformers
  5.x was not verified against `nli_transformers.py` — recommend
  pinning `<5` in the extra or running this harness on 5.x before
  allowing it.
- Ollama embedding latency (14.9 s first call) is model warm-up on
  CPU; steady-state bge-m3 embeds measured during the ANN benchmark
  were far faster in batches.
