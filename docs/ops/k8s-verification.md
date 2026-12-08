# Verificação Kubernetes em kind (2026-12-08)

> Executado num cluster `kind` local descartável (`kind v0.24.0`, node v1.31.0,
> kubectl v1.31.0), com Postgres+pgvector no cluster e configuração de
> desenvolvimento. **Não é uma prova de produção** (o gate `prod_db_role` é humano/externo).
> Manifestos: `deploy/k8s/overlays/kind/` (README com os comandos).

## Resultados reais

| verificação | comando | resultado |
|---|---|---|
| cluster | `kind create cluster --name palimpsesto` | Ready em 17s |
| build | `docker build -t palimpsesto:latest .` | OK (`palimpsesto:v2` = mesma imagem para o rollout) |
| carga das imagens | `ctr images import` (kind load falhou em imagens multi-plataforma) | OK |
| deploy | `kubectl apply -k deploy/k8s/overlays/kind` | Namespace/ConfigMap/Service/PVC/Deployment/PDB/Job/NetworkPolicy criados |
| Postgres | `kubectl rollout status deployment/postgres` | rolled out |
| migração | `kubectl wait --for=condition=complete job/palimpsesto-migrate` | **condition met** (001→009, incluindo `009_chunk_provenance`) |
| API | `kubectl rollout status deployment/palimpsesto-api` | **successfully rolled out** |
| rolling update | `kubectl set image ... api=palimpsesto:v2` + `rollout status` | **successfully rolled out** |
| histórico | `kubectl rollout history` | revisões 1..3 |
| rollback | `kubectl rollout undo` + `rollout status` | **successfully rolled out** (ReplicaSet antigo a 0, novo 2/2 Ready) |
| pod security | `kubectl get pod -o jsonpath ...` | `runAsNonRoot: true`, `runAsUser: 1000`, `readOnlyRootFilesystem: true`, `capabilities.drop: [ALL]`, `seccompProfile: RuntimeDefault` |
| utilizador real | `kubectl exec -- id` | `uid=1000(app) gid=1000(app)` |
| root FS | `kubectl exec -- touch /x` | falha (exit 1) → root FS só de leitura |
| PDB | `kubectl get pdb` | `ALLOWED DISRUPTIONS 1` |
| NetworkPolicy | `kubectl get networkpolicy` | `palimpsesto-api` aplicada |
| Service | `kubectl get endpoints palimpsesto-api` | 2 endpoints `:8000` |

## Corrigido nos manifestos graças a este drill
- `migration-job.yaml`: faltava `imagePullPolicy: IfNotPresent` (com `:latest` o kind tentava pull e falhava `ErrImagePull`).
- `deployment.yaml` + `migration-job.yaml`: `automountServiceAccountToken: false` (com `readOnlyRootFilesystem: true` o kubelet não conseguia montar o token e o pod falhava com `StartError`).

## O que este drill NÃO prova
- RLS/role de produção não-superuser (gate humano `prod_db_role`).
- Ingress TLS, HPA/métricas (sem ingress controller nem metrics-server no kind).
- Persistência real do PVC em produção (no drill o Postgres usa volume efémero).
