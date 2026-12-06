# Observabilidade (traces, métricas, alertas)

> Configuração real; nada aqui afirma prontidão de produção. Sem SLO medido.

## Traces (OpenTelemetry)
- Instrumentação pela **API** `opentelemetry-api` (já é dependência): spans no-op até existir provider.
- Ativar: `PALIMPSESTO_OTEL_ENABLED=true` (+ opcional `PALIMPSESTO_OTEL_SERVICE_NAME`, `PALIMPSESTO_OTEL_EXPORTER_ENDPOINT`) e instalar o extra:
  ```bash
  pip install -e ".[otel]"
  ```
- Middleware `TracingMiddleware` cria um span por pedido HTTP (método, rota, status). Sem endpoint configurado, não há exportação.

## Métricas
- `MetricsMiddleware` regista sempre; exposição só com `PALIMPSESTO_METRICS_ENABLED=true` em `GET /metrics` (Prometheus text).
- Métricas: `palimpsesto_http_requests_total{method,path,status}` e `palimpsesto_http_request_duration_seconds_sum/_count{method,path}`.

## Alertas e dashboard
- `deploy/observability/prometheus.yml` (scrape de `/metrics`), `alerts.yml` (taxa 5xx, latência média, ausência de tráfego, 429 sustentados), `grafana-dashboard.json`.
- Limiares são **pontos de partida**, não SLOs medidos; ajustar por implantação. Testados quanto a validade e a referirem métricas reais.

## Limitações
- Sem tracing distribuído entre serviços (monólito); sem exportador testado contra um backend OTLP real.
- Latência é média (sum/count), não percentis (sem histograma).
- Alertas não foram testados contra um Prometheus real nem um incidente real.
