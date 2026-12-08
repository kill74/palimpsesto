# IdP OIDC real (gate `oidc_idp`)

> Estado: **NOT_VERIFIED**. É preciso um IdP real; não há credenciais neste ambiente.

## Pré-requisitos
- Um IdP (Entra ID, Keycloak, Auth0, …) com um client para o Palimpsesto.
- `issuer`, `audience` e o URL do JWKS.

## Variáveis (nunca em `.env` de produção)
```bash
export PALIMPSESTO_AUTH_MODE=oidc
export PALIMPSESTO_OIDC_ISSUER=https://idp.example/realms/palimpsesto
export PALIMPSESTO_OIDC_AUDIENCE=palimpsesto
export PALIMPSESTO_OIDC_JWKS_URL=https://idp.example/realms/palimpsesto/protocol/openid-connect/certs
# opcional: valida também um token concreto (nunca é impresso)
export PALIMPSESTO_VERIFY_TOKEN=<token-de-teste>
make verify-oidc
```

## O que o comando prova
- `/.well-known/openid-configuration` responde e o `issuer` coincide;
- o JWKS é acessível e tem chaves;
- se houver token: `alg` permitido, `iss/aud/exp/nbf` válidos.
- Nunca imprime o token. `PASS` só depois de tudo verificado.

## Evidência a guardar
Saída de `make verify-oidc` (sem token) em `docs/hardening/`.

## Exemplos por IdP
- **Entra ID:** issuer `https://login.microsoftonline.com/<tenant>/v2.0`, audience = Application ID URI.
- **Keycloak:** issuer `https://<host>/realms/<realm>`, JWKS em `.../protocol/openid-connect/certs`.
- **Auth0:** issuer `https://<tenant>.auth0.com/`, audience = API identifier.
