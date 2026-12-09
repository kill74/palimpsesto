# TLS, domínio e reverse proxy (gate `tls_domain`)

> Estado: **NOT_VERIFIED**. Não há domínio nem certificados públicos aqui.

## Pré-requisitos
- DNS do domínio a apontar para o ingress/proxy.
- Certificado válido (Let's Encrypt, ACME ou corporativo).
- Proxy/ingress (Caddy, Traefik, nginx, Ingress) a terminar TLS e a redireccionar HTTP→HTTPS.

## Comandos
```bash
make verify-tls HOST=palimpsesto.example.org
```

## O que o comando prova
- cadeia TLS válida para o host e certificado com mais de 15 dias de validade;
- `http://host/` redirecciona para `https://`;
- `Strict-Transport-Security` e `X-Content-Type-Options` presentes;
- `/metrics` **não** está público (esperado 401/403/404).

## Templates
Exemplo mínimo de Caddy:
```
palimpsesto.example.org {
  reverse_proxy 127.0.0.1:8000
}
```
Exemplo de Ingress: `deploy/k8s/` (adicionar `tls:` com o secret do certificado).

## Evidência a guardar
Saída de `make verify-tls` em `docs/hardening/`.
