# Kubernetes (manifests validados, deploy NÃO verificado)

> Manifests em `deploy/k8s/` (kustomize). **Validados com `kubeconform -strict` (12/12 válidos, 0 skipped) e `trivy config` (0 HIGH/CRITICAL)**. Deploy real, rolling update e rollback **NÃO VERIFICADOS** neste ambiente (sem `kind`/cluster).

## O que existe
- `deployment.yaml`: 2 réplicas, `RollingUpdate` (`maxUnavailable: 0`), securityContext não-root/`readOnlyRootFilesystem`/`seccomp RuntimeDefault`/drop ALL caps, probes liveness `/health` + readiness `/ready` + startup, resources requests/limits.
- `migration-job.yaml`: `alembic upgrade head` como job pré-sync (nunca no arranque da app).
- `service/ingress/hpa/pdb/networkpolicy/pvc/configmap`; `secret.example.yaml` (exemplo, **nunca** valores reais).
- Secrets montados em `/run/secrets` (`PALIMPSESTO_SECRETS_DIR`), ficheiros nomeados por campo (`api_key`, `database_url`, `oidc_jwks_url`).

## Como aplicar (quando houver cluster)
```bash
kubectl -n palimpsesto create secret generic palimpsesto-secrets \
  --from-file=api_key=./secrets/api_key \
  --from-file=database_url=./secrets/database_url \
  --from-file=oidc_jwks_url=./secrets/oidc_jwks_url
kubectl -n palimpsesto create secret generic palimpsesto-migrator \
  --from-file=database_url=./secrets/migrator_database_url
kubectl apply -k deploy/k8s
```
A imagem tem de ser publicada num registry acessível (hoje `palimpsesto:latest` é local/placeholder).

## Não verificado (honesto)
- Deploy num cluster real, rolling update e rollback (sem `kind`).
- HPA/PDB/NetworkPolicy a funcionar de facto; PVC `ReadWriteMany` depende do storage class.
- Ingress/TLS reais; ServiceMonitor requer CRDs do Prometheus Operator.
