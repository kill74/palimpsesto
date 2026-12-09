# Kind deployment drill (rolling update + rollback)

> **Drill only, not a production proof.** It runs on a throwaway `kind` cluster
> with an in-cluster Postgres and a development configuration. The production
> DB-role/RLS proof is the human gate `prod_db_role` (`make verify-db-role`).

## Prerequisites (user space)
```bash
# kind + kubectl in ~/.local/bin, Docker running
kind create cluster --name palimpsesto --wait 120s
docker build -t palimpsesto:latest .
docker tag palimpsesto:latest palimpsesto:v2
kind load docker-image palimpsesto:latest palimpsesto:v2 --name palimpsesto
kind load docker-image pgvector/pgvector:pg16 --name palimpsesto
```

## Secrets (drill-only values; never reuse them)
```bash
kubectl create namespace palimpsesto --dry-run=client -o yaml | kubectl apply -f -
kubectl -n palimpsesto create secret generic palimpsesto-secrets \
  --from-literal=database_url='postgresql+asyncpg://palimpsesto:palimpsesto_dev@postgres:5432/palimpsesto'
kubectl -n palimpsesto create secret generic palimpsesto-migrator \
  --from-literal=database_url='postgresql+asyncpg://palimpsesto:palimpsesto_dev@postgres:5432/palimpsesto'
```

## Deploy + migrate
```bash
kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/k8s/overlays/kind | kubectl apply -f -
kubectl -n palimpsesto rollout status deployment/postgres
kubectl -n palimpsesto wait --for=condition=complete job/palimpsesto-migrate --timeout=300s
kubectl -n palimpsesto rollout status deployment/palimpsesto-api
```

## Rolling update + rollback
```bash
kubectl -n palimpsesto set image deployment/palimpsesto-api api=palimpsesto:v2
kubectl -n palimpsesto rollout status deployment/palimpsesto-api
kubectl -n palimpsesto rollout history deployment/palimpsesto-api
kubectl -n palimpsesto rollout undo deployment/palimpsesto-api
kubectl -n palimpsesto rollout status deployment/palimpsesto-api
```

## What to record
`docs/ops/k8s-verification.md`: real command output, pod security context
(non-root, read-only root FS), PDB allowed disruptions, NetworkPolicy applied.
Delete the cluster afterwards: `kind delete cluster --name palimpsesto`.
