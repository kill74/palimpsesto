"""ANN-vs-exact recall/latency benchmark on REAL production embeddings.

Builds a clustered PT-PT corpus (seeded templates over 20 HR/legal
topics), embeds it with the production model (bge-m3 via Ollama unless
``--model`` says otherwise), loads it into a disposable PostgreSQL
table, and compares:

- exact cosine search (sequential scan, the current behaviour),
- HNSW (`vector_cosine_ops`, ef_search swept),
- IVFFlat (lists=100, probes swept),

reporting recall@10 against the exact ground truth, median/p95
latency, index build time and on-disk size for each strategy.

Safety: refuses non-localhost databases unless `--allow-remote`;
the bench table is dropped on exit. Re-running rebuilds everything.

Run: `python scripts/bench_ann.py [--database-url URL] [--out PATH]`
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
SEED = 42
TOPICS: dict[str, dict[str, Any]] = {
    "ferias": {
        "sentences": [
            "Os trabalhadores têm direito a 22 dias úteis de férias.",
            "O período de férias pode ser dividido em dois períodos.",
            "As férias devem ser gozadas até 30 de abril do ano seguinte.",
            "O subsídio de férias é pago antes do início do descanso.",
            "Faltas justificadas não contam para o mapa de férias.",
            "O plano anual de férias é aprovado pela direção.",
            "Trabalhadores com filhos têm prioridade em agosto.",
            "O descanso anual não pode ser acumulado sem acordo escrito.",
        ],
        "queries": ["quantos dias de férias tem um trabalhador", "prazo para gozar as férias"],
    },
    "teletrabalho": {
        "sentences": [
            "O teletrabalho exige acordo escrito entre as partes.",
            "O trabalhador em teletrabalho tem direito a subsídio de rede.",
            "A empresa deve fornecer o equipamento necessário ao teletrabalho.",
            "O regime de teletrabalho pode ser revogado com aviso prévio.",
            "Horário de teletrabalho deve respeitar o direito ao descanso.",
            "O local de teletrabalho deve ser comunicado à entidade empregadora.",
            "Custos de energia no teletrabalho são compensados mensalmente.",
            "Avaliação de desempenho aplica-se também em teletrabalho.",
        ],
        "queries": ["regras do teletrabalho e equipamentos", "subsídio para teletrabalho em casa"],
    },
    "avaliacao": {
        "sentences": [
            "A avaliação de desempenho ocorre uma vez por ano.",
            "Objetivos individuais são definidos no início do ciclo.",
            "A nota final da avaliação influencia a progressão salarial.",
            "Feedback contínuo faz parte do processo de avaliação.",
            "Recursos hierárquicos podem ser apresentados em 10 dias.",
            "A avaliação inclui competências técnicas e comportamentais.",
            "Planos de desenvolvimentoresultam da avaliação anual.",
            "Autoavaliação é preenchida pelo trabalhador em janeiro.",
        ],
        "queries": [
            "quando acontece a avaliação de desempenho",
            "consequências da avaliação anual",
        ],
    },
    "formacao": {
        "sentences": [
            "A formação profissional mínima é de 40 horas anuais.",
            "Cursos obrigatórios incluem segurança e proteção de dados.",
            "O plano de formação é revisto trimestralmente.",
            "Certificações técnicas são financiadas pela empresa.",
            "Horas de formação contam como tempo de trabalho efetivo.",
            "Trabalhadores podem propor ações de formação novas.",
            "Relatórios de formação são arquivados no processo individual.",
            "Formação à distância usa plataforma de aprendizagem interna.",
        ],
        "queries": ["horas mínimas de formação por ano", "cursos obrigatórios para trabalhadores"],
    },
    "recrutamento": {
        "sentences": [
            "O recrutamento segue critérios de mérito e transparência.",
            "Anúncios de vaga indicam salário e regime de trabalho.",
            "Testes técnicos fazem parte do processo de seleção.",
            "Entrevistas são agendadas com pelo menos 48 horas de aviso.",
            "Candidatos recebem resposta no prazo de duas semanas.",
            "O período experimental dura 90 dias para funções gerais.",
            "Referências profissionais são verificadas com consentimento.",
            "Processos de recrutamento conservam dados por um ano.",
        ],
        "queries": ["duração do período experimental", "etapas do processo de recrutamento"],
    },
    "orcamento": {
        "sentences": [
            "O orçamento anual é aprovado pelo conselho de administração.",
            "Despesas acima de mil euros exigem dupla autorização.",
            "Relatórios orçamentais são apresentados trimestralmente.",
            "O fundo de contingência cobre despesas emergenciais.",
            "Reembolsos devem ser pedidos no prazo de 30 dias.",
            "Faturas são processadas pelo departamento financeiro.",
            "O plano orçamental inclui reservas para formação.",
            "Auditoria externa verifica as contas anualmente.",
        ],
        "queries": ["limite de despesas sem autorização dupla", "prazo para pedir reembolso"],
    },
    "viagens": {
        "sentences": [
            "Viagens de trabalho exigem autorização prévia da chefia.",
            "Ajudas de custo cobrem alojamento e alimentação em viagem.",
            "Reservas de voos devem ser feitas com duas semanas de antecedência.",
            "Seguro de viagem é obrigatório em deslocações internacionais.",
            "Relatório de viagem deve ser entregue em cinco dias úteis.",
            "Classes económicas são regra em voos europeus curtos.",
            "Despesas de hotel têm teto diário definido por destino.",
            "Viagens prolongadas dão direito a dias de recuperação.",
        ],
        "queries": ["autorização para viagens de trabalho", "ajudas de custo em deslocações"],
    },
    "seguranca_dados": {
        "sentences": [
            "Dados pessoais são tratados conforme o RGPD europeu.",
            "Senhas devem ser alteradas a cada noventa dias.",
            "Acesso a sistemas sensíveis requer autenticação multifator.",
            "Incidentes de segurança são reportados em 24 horas.",
            "Cópias de segurança são verificadas mensalmente.",
            "Dados de clientes não podem sair da rede interna.",
            "Formação em cibersegurança é obrigatória para todos.",
            "Dispositivos perdidos devem ser reportados de imediato.",
        ],
        "queries": [
            "regras de senhas e autenticação multifator",
            "prazo para reportar incidentes de segurança",
        ],
    },
    "contratos": {
        "sentences": [
            "Contratos sem termo são a regra na empresa.",
            "Renovação de contratos a termo exige fundamentação escrita.",
            "Cláusulas de não concorrência têm duração máxima de dois anos.",
            "Alterações contratuais são comunicadas com 30 dias de aviso.",
            "Trabalho temporário só é permitido em picos de atividade.",
            "O contrato indica categoria, retribuição e horário.",
            "Despedimento coletivo segue procedimento legal específico.",
            "Rescisão por mútuo acordo exige documento assinado.",
        ],
        "queries": [
            "duração máxima da cláusula de não concorrência",
            "regras para contratos a termo",
        ],
    },
    "salarios": {
        "sentences": [
            "Salários são pagos até ao último dia útil do mês.",
            "Recibos de vencimento estão disponíveis na plataforma interna.",
            "Horas extraordinárias são pagas com acréscimo de 50 por cento.",
            "Subsídio de refeição é de seis euros por dia trabalhado.",
            "Retenções fiscais são calculadas mensalmente sobre o salário.",
            "Aumentos salariais entram em vigor em janeiro.",
            "Adiantamentos de salário exigem autorização da direção.",
            "Pensões complementares podem ser subscritas voluntariamente.",
        ],
        "queries": ["data de pagamento dos salários", "valor do subsídio de refeição"],
    },
    "feriados": {
        "sentences": [
            "Feriados nacionais obrigam ao encerramento dos escritórios.",
            "Trabalho em feriado é compensado com descanso adicional.",
            "Pontes entre feriado e fim de semana são negociadas anualmente.",
            "Feriados municipais variam conforme o local de trabalho.",
            "Calendário de feriados é publicado em novembro.",
            "Escalas de serviço cobrem feriados essenciais.",
            "Dispensa em véspera de feriado depende da chefia direta.",
            "Feriados que coincidem com férias não são recuperáveis.",
        ],
        "queries": ["trabalho em feriados e compensações", "calendário anual de feriados"],
    },
    "saude": {
        "sentences": [
            "Seguro de saúde cobre consultas e exames aos trabalhadores.",
            "Baixas médicas exigem certificado nos primeiros cinco dias.",
            "Medicina no trabalho realiza exames bienais de saúde.",
            "Apoio psicológico está disponível no programa de bem-estar.",
            "Acidentes de trabalho devem ser comunicados de imediato.",
            "Licenças de maternidade duram 120 dias consecutivos.",
            "Pausas para amamentação são de uma hora diária.",
            "Vigilância médica é reforçada em funções de risco.",
        ],
        "queries": [
            "licença de maternidade e duração",
            "procedimento em caso de acidente de trabalho",
        ],
    },
    "beneficios": {
        "sentences": [
            "Benefícios incluem seguro de vida e plano de pensões.",
            "Cartão de refeição substitui o subsídio em numerário.",
            "Descontos em parceiros estão disponíveis na intranet.",
            "Formação financiada conta como benefício negociado.",
            "Dias extra de férias são atribuídos por antiguidade.",
            "Veículo de serviço é atribuído a funções comerciais.",
            "Apoio à infância subsidia creches até aos três anos.",
            "Programas de bem-estar incluem ginásio comparticipado.",
        ],
        "queries": ["benefícios de antiguidade e dias extra", "apoio à infância e creches"],
    },
    "horarios": {
        "sentences": [
            "Horário normal é das nove às dezoito com pausa de uma hora.",
            "Banco de horas compensa dias com horários mais longos.",
            "Trabalho noturno tem acréscimo salarial de 25 por cento.",
            "Escalas rotativas são publicadas com um mês de antecedência.",
            "Flexibilidade de horário requer acordo com a chefia direta.",
            "Registos de ponto são obrigatórios em todos os locais.",
            "Horas de almoço não contam como tempo de trabalho.",
            "Turnos da manhã começam às seis horas em produção.",
        ],
        "queries": ["horário normal de trabalho e pausa", "regras do banco de horas"],
    },
    "disciplina": {
        "sentences": [
            "Processo disciplinar garante direito de audiência prévia.",
            "Advertências escritas ficam registadas no processo individual.",
            "Suspensão disciplinar pode durar até 30 dias.",
            "Sanções devem ser proporcionais à gravidade da infração.",
            "Faltas injustificadas repetidas podem motivar despedimento.",
            "Inquéritos internos apuram factos antes de qualquer sanção.",
            "Trabalhadores podem ser assistidos por representantes sindicais.",
            "Decisões disciplinares são comunicadas por escrito fundamentado.",
        ],
        "queries": [
            "direito de audiência em processo disciplinar",
            "sanções por faltas injustificadas",
        ],
    },
    "sindicato": {
        "sentences": [
            "Representantes sindicais têm crédito de horas mensal.",
            "Reuniões com sindicatos ocorrem trimestralmente.",
            "Greves exigem pré-aviso mínimo de cinco dias úteis.",
            "Comissão de trabalhadores negocia acordos coletivos.",
            "Descontos sindicais são retidos no salário a pedido do trabalhador.",
            "Quadros de informação sindical estão afixados nos locais de trabalho.",
            "Negociações coletivas decorrem com atas assinadas.",
            "Proteção legal abrange delegados sindicais eleitos.",
        ],
        "queries": ["crédito de horas dos representantes sindicais", "pré-aviso para greves"],
    },
    "ambiente": {
        "sentences": [
            "Política ambiental visa reduzir emissões de carbono.",
            "Separação de resíduos é obrigatória em todos os escritórios.",
            "Veículos elétricos compõem a frota da empresa.",
            "Metas de reciclagem são revistas semestralmente.",
            "Auditorias energéticas ocorrem a cada dois anos.",
            "Impressões desnecessárias devem ser evitadas por política interna.",
            "Programas de reflorestação são patrocinados pela direção.",
            "Relatório de sustentabilidade é publicado anualmente.",
        ],
        "queries": ["metas ambientais e reciclagem", "relatório anual de sustentabilidade"],
    },
    "tecnologia": {
        "sentences": [
            "Atualizações de software são instaladas fora do horário de produção.",
            "Suporte técnico responde em 24 horas úteis para incidentes graves.",
            "Redes privadas virtuais protegem acessos remotos.",
            "Equipamentos antigos são reciclados por empresas certificadas.",
            "Ferramentas colaborativas incluem mensagens e documentos partilhados.",
            "Formação digital acompanha cada nova ferramenta lançada.",
            "Palavras-passe de administrador são guardadas em cofre digital.",
            "Sistemas legados serão substituídos até ao próximo ano.",
        ],
        "queries": ["suporte técnico e tempos de resposta", "acessos remotos seguros por VPN"],
    },
    "clientes": {
        "sentences": [
            "Reclamações de clientes são registadas em sistema próprio.",
            "Taxa de resolução à primeira consegue 85 por cento.",
            "Inquéritos de satisfação são enviados após cada projeto.",
            "Gestor de conta acompanha clientes principais mensalmente.",
            "SLA contratual define tempos máximos de resposta.",
            "Escalamento de reclamações segue cadeia definida de responsabilidade.",
            "Base de conhecimento apoia respostas rápidas a clientes.",
            "Clientes estratégicos têm reuniões trimestrais de acompanhamento.",
        ],
        "queries": [
            "tempos de resposta definidos em SLA",
            "como são tratadas reclamações de clientes",
        ],
    },
    "qualidade": {
        "sentences": [
            "Sistema de gestão da qualidade segue a norma ISO 9001.",
            "Auditorias internas de qualidade são anuais e independentes.",
            "Não conformidades geram ações corretivas com prazos definidos.",
            "Indicadores de qualidade são revistos em reunião mensal.",
            "Formação em qualidade é obrigatória para novos trabalhadores.",
            "Feedback de clientes alimenta melhorias de processo.",
            "Documentação de procedimentos é controlada por versão.",
            "Certificação externa renova-se de três em três anos.",
        ],
        "queries": [
            "auditorias de qualidade e não conformidades",
            "norma ISO e certificação externa",
        ],
    },
}


def build_corpus(docs_per_topic: int = 50) -> tuple[list[str], list[str]]:
    """Return (chunk_texts, chunk_topics) — 3 chunks per synthetic doc."""
    rng = random.Random(SEED)
    texts: list[str] = []
    topics: list[str] = []
    for topic, spec in TOPICS.items():
        sentences: list[str] = spec["sentences"]
        for doc in range(docs_per_topic):
            for _chunk in range(3):
                picked = rng.sample(sentences, k=min(3, len(sentences)))
                year = 2023 + (doc % 3)
                texts.append(" ".join(picked) + f" Edição de {year}, documento {doc}.")
                topics.append(topic)
    return texts, topics


def build_queries() -> list[tuple[str, str]]:
    """(query_text, expected_topic) pairs straight from the topic specs."""
    queries: list[tuple[str, str]] = []
    for topic, spec in TOPICS.items():
        for q in spec["queries"]:
            queries.append((q, topic))
    return queries


def embed_texts(texts: list[str], base_url: str, model: str) -> list[list[float]]:
    """Embed via Ollama /api/embed in batches of 32 (real model)."""
    vectors: list[list[float]] = []
    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        for start in range(0, len(texts), 32):
            batch = texts[start : start + 32]
            resp = client.post("/api/embed", json={"model": model, "input": batch})
            resp.raise_for_status()
            embeddings = resp.json()["embeddings"]
            if len(embeddings) != len(batch):
                raise RuntimeError(f"embed batch size mismatch at {start}")
            vectors.extend(embeddings)
    return vectors


def recall_at_k(retrieved: list[int], exact: list[int], k: int) -> float:
    """|retrieved ∩ exact| / k for one query."""
    return len(set(retrieved[:k]) & set(exact[:k])) / k


def median_ms(samples: list[float]) -> float:
    """Median of millisecond samples, rounded for the report."""
    return round(statistics.median(samples) * 1000.0, 3)


def p95_ms(samples: list[float]) -> float:
    """95th-percentile of millisecond samples, rounded for the report."""
    ordered = sorted(samples)
    return round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))] * 1000.0, 3)


def run_pg_bench(
    database_url: str,
    vectors: list[list[float]],
    chunk_topics: list[str],
    queries: list[list[float]],
) -> dict[str, Any]:
    """Exact vs HNSW vs IVFFlat on a scratch PG table (dropped after)."""
    import psycopg2

    dim = len(vectors[0])
    conn = psycopg2.connect(database_url)
    conn.autocommit = True
    results: dict[str, Any] = {"dim": dim, "chunks": len(vectors), "strategies": {}}
    try:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS ann_bench_chunks")
            cur.execute(
                f"CREATE TABLE ann_bench_chunks "
                f"(id int PRIMARY KEY, topic text, embedding vector({dim}))"
            )
            from io import StringIO

            buf = StringIO()
            for idx, (vec, topic) in enumerate(zip(vectors, chunk_topics, strict=True)):
                buf.write(f"{idx}\t{topic}\t{vec}\n")
            buf.seek(0)
            cur.copy_from(buf, "ann_bench_chunks", columns=("id", "topic", "embedding"))
            cur.execute("ANALYZE ann_bench_chunks")

            def _exact_ids(qvec: list[float], k: int = 10) -> list[int]:
                cur.execute(
                    "SELECT id FROM ann_bench_chunks ORDER BY embedding <=> %s::vector LIMIT %s",
                    (str(qvec), k),
                )
                return [int(r[0]) for r in cur.fetchall()]

            def _bench(label: str, setup_sql: str | None, settings_sql: list[str]) -> None:
                build_ms: float | None = None
                if setup_sql:
                    t0 = time.perf_counter()
                    cur.execute(setup_sql)
                    build_ms = (time.perf_counter() - t0) * 1000.0
                    cur.execute("ANALYZE ann_bench_chunks")
                size_bytes: int | None = None
                if setup_sql:
                    cur.execute("SELECT pg_relation_size('ann_bench_chunks_embedding_idx')")
                    size_bytes = int(cur.fetchone()[0])
                recalls: list[float] = []
                latencies: list[float] = []
                for setting in settings_sql:
                    cur.execute(setting)
                for qvec in queries:
                    t0 = time.perf_counter()
                    got = _exact_ids(qvec)
                    latencies.append(time.perf_counter() - t0)
                    recalls.append(recall_at_k(got, exact_by_query[id(qvec)], 10))
                for setting in settings_sql:
                    cur.execute(f"RESET {setting.split()[1]}")
                results["strategies"][label] = {
                    "recall@10_mean": round(statistics.fmean(recalls), 4),
                    "latency_median_ms": median_ms(latencies),
                    "latency_p95_ms": p95_ms(latencies),
                    "index_build_ms": round(build_ms, 1) if build_ms is not None else None,
                    "index_bytes": size_bytes,
                }

            exact_by_query: dict[int, list[int]] = {id(q): _exact_ids(q) for q in queries}
            # Exact baseline latency (no index).
            exact_lat: list[float] = []
            for qvec in queries:
                t0 = time.perf_counter()
                _exact_ids(qvec)
                exact_lat.append(time.perf_counter() - t0)
            results["strategies"]["exact"] = {
                "recall@10_mean": 1.0,
                "latency_median_ms": median_ms(exact_lat),
                "latency_p95_ms": p95_ms(exact_lat),
                "index_build_ms": None,
                "index_bytes": None,
            }
            _bench(
                "hnsw_ef40",
                "CREATE INDEX ann_bench_chunks_embedding_idx ON ann_bench_chunks "
                "USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64)",
                ["SET hnsw.ef_search = 40"],
            )
            _bench(
                "hnsw_ef100",
                None,
                ["SET hnsw.ef_search = 100"],
            )
            cur.execute("DROP INDEX ann_bench_chunks_embedding_idx")
            _bench(
                "ivfflat_probes1",
                "CREATE INDEX ann_bench_chunks_embedding_idx ON ann_bench_chunks "
                "USING ivfflat (embedding vector_cosine_ops) WITH (lists=100)",
                ["SET ivfflat.probes = 1"],
            )
            _bench("ivfflat_probes10", None, ["SET ivfflat.probes = 10"])
    finally:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS ann_bench_chunks")
        conn.close()
    return results


def main() -> None:
    """CLI entry point: embed corpus, run PG bench, write report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default="")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="bge-m3")
    parser.add_argument("--docs-per-topic", type=int, default=50)
    parser.add_argument("--out", default=str(ROOT / "docs" / "perf" / "ann-benchmark.md"))
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()

    if (
        not args.allow_remote
        and args.database_url
        and "localhost" not in args.database_url
        and "127.0.0.1" not in args.database_url
    ):
        raise SystemExit("refusing non-localhost database without --allow-remote")

    texts, chunk_topics = build_corpus(args.docs_per_topic)
    queries_spec = build_queries()
    print(f"embedding {len(texts)} chunks + {len(queries_spec)} queries with {args.model}…")
    vectors = embed_texts(texts, args.base_url, args.model)
    query_vectors = embed_texts([q for q, _t in queries_spec], args.base_url, args.model)

    if not args.database_url:
        print("no --database-url given; embedding sanity only (no PG bench)", file=sys.stderr)
        print(json.dumps({"chunks": len(vectors), "dim": len(vectors[0])}))
        return

    results = run_pg_bench(args.database_url, vectors, chunk_topics, query_vectors)
    results["model"] = args.model
    results["seed"] = SEED
    lines = [
        "# ANN vs exact (real embeddings)",
        "",
        f"> Model `{args.model}`, dim {results['dim']}, {results['chunks']} chunks "
        f"({args.docs_per_topic}/topic x 20 topics x 3 chunks), {len(queries_spec)} queries, "
        f"seed {SEED}, recall@10 vs exact top-10.",
        "",
        "| strategy | recall@10 | median ms | p95 ms | build ms | index bytes |",
        "|---|---|---|---|---|---|",
    ]
    for label, row in results["strategies"].items():
        lines.append(
            f"| `{label}` | {row['recall@10_mean']} | {row['latency_median_ms']} | "
            f"{row['latency_p95_ms']} | {row['index_build_ms']} | {row['index_bytes']} |"
        )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
