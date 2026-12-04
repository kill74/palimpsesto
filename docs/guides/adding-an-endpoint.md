# Adicionar endpoint

1. rota em `api/routes/*`. 2. `Pydantic` schemas + `Field(description/examples)`. 3. **auth role `ENDPOINT_ROLES`** (fail-closed!). 4. `get_db`. 5. **tenant scoping** (ORM+raw+RLS; `_bind_rls_tenant`...). 6. erros → `HTTPException`. 7. testes (incl **cross-tenant** + papel×endpoint + app não-...; hermético). 8. `make docs-openapi` + docs + `docs-check`.
