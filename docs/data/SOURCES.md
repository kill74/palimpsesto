# Fontes de dados — verificação legal e técnica (DA0)

> Verificado em **2026-12-05** com `curl` identificado como
> `Palimpsesto-DataFetch/0.1 (contact: palimpsesto@example.invalid)`.
> Isto **não** é aconselhamento jurídico. Onde a licença é incerta, **não usamos** a fonte.

| Fonte | URL de termos / reutilização | Licença e atribuição | Redistribuição | API / dump | Decisão |
|---|---|---|---|---|---|
| **EUR-Lex** (textos consolidados PT) | [Aviso jurídico](https://eur-lex.europa.eu/content/legal-notice/legal-notice.html); [Decisão 2011/833/EU](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32011D0833) | textos legislativos reutilizáveis por decisão da Comissão; conteúdo editorial e **textos consolidados CC BY 4.0**; metadados **CC0 1.0**. Atribuição: «European Union, EUR-Lex, CELEX:<id>, <versão>». | Texto **não** é commitado: fica em `data/` (gitignored). Atribuição registada no manifesto. | `/legal-content/PT/TXT/?uri=CELEX:…` (HTML); **robots: `Crawl-delay: 10`** → 1 pedido/10 s. | **NÃO USAR** neste ambiente: após os primeiros pedidos o site passou a servir desafio **AWS WAF** (HTTP 202 + `challenge.js`). Resolver o desafio seria contornar proteção anti-bot — **não tentámos**. O fetcher existe mas reporta o bloqueio. Ver Q17. |
| **Wikipédia PT** (histórico de revisões) | [Termos de Utilização](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use) §7; [robots.txt](https://pt.wikipedia.org/robots.txt) | **CC BY-SA 4.0** / GFDL; atribuição: «Wikipédia, <artigo>, autores, <permalink>». Partilha por igual: derivados redistribuídos herdam CC BY-SA → texto **nunca** commitado. | Não redistribuir no repo; manter em `data/`. | **robots desautoriza `/w/api.php` e `/api/` para `User-agent: *`** → API MediaWiki **não utilizada**. Usar apenas **dumps** em `dumps.wikimedia.org/ptwiki/latest/` (`pages-meta-history`, streaming, 1 pedido/10 s). | **USAR (apenas dumps)**; API **NÃO USAR** |
| **DRE — Diário da República Eletrónico** | `https://diariodarepublica.pt/dr/home` | `robots.txt` devolve **SPA HTML sem diretivas**; não foi possível verificar termos/reutilização. | — | — | **NÃO USAR** até confirmação (ver `docs/hardening/QUESTIONS.md`, Q13). |
| **ASSIN / ASSIN 2** (nilc-nlp) | [cartão HF](https://huggingface.co/datasets/nilc-nlp/assin) | `license: unknown` no cartão e `_LICENSE = ""` no script original; NILC não publica licença de dados. | Indeterminada | HF datasets | **NÃO USAR** (Q14). Nota: ASSIN 1 tem config `ptpt`, mas rótulos `NONE/ENTAILMENT/PARAPHRASE` **não mapeiam** para contradição; ASSIN 2 é apenas pt-BR. |
| **PORTULAN / MNLI-PT** | — | Não verificada; tradução automática (ruído conhecido) e licença incerta. | — | — | **NÃO USAR** sem verificação (Q15). |

## Regras aplicadas a todas as fontes
- `User-Agent` identificador com `PALIMPSESTO_CONTACT` (config);sem scrape de conteúdo pagado/autenticado.
- ≤ 1 pedido/s (EUR-Lex: 10 s por `Crawl-delay`); espera exponencial com jitter; `Retry-After` honrado; cache ETag / `If-Modified-Since`.
- Preferir dumps/APIs oficiais; nada de HTML renderizado quando existe formato oficial.
- Todo o texto obtido passa por `scripts/data/pii.py` (e-mails, telefones, NIF com checksum, IBAN); itens sinalizados são excluídos e registados em `docs/data/EXCLUDED.md`.
- `data/manifest.yaml` guarda apenas metadados (URL, revisão, timestamp UTC, licença, atribuição, SHA-256, variante, PII) — **nunca texto**.
