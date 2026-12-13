# Manter a informação atualizada (systemd)

A informação chega à base por duas vias de fundo (além da ingestão manual
pela CLI/API/UI). Estas units são **exemplos comentados** — ajuste
utilizador, caminhos e parâmetros à instalação antes de ativar.

| Ficheiro | Efeito |
|---|---|
| `palimpsesto-watch.service` | Serviço contínuo: vigia uma pasta (`palimpsesto watch`); ficheiros novos/alterados com assinatura estável em 2 polls são ingeridos automaticamente como novas versões. |
| `palimpsesto-sharepoint-sync.service` + `.timer` | Passagem delta ao SharePoint/Microsoft Graph de hora em hora (com atraso aleatório até 5 min; `Persistent=true` corre após acordar se a hora passou). |

Instalação (exemplo):

```bash
sudo cp deploy/systemd/palimpsesto-watch.service \
        deploy/systemd/palimpsesto-sharepoint-sync.{service,timer} \
        /etc/systemd/system/
# Edite os paths/argumentos (User, WorkingDirectory, ExecStart) e crie o
# /opt/palimpsesto/.env com as definições PALIMPSESTO_* (ver .env.example).
sudo systemctl daemon-reload
sudo systemctl enable --now palimpsesto-watch.service
sudo systemctl enable --now palimpsesto-sharepoint-sync.timer
journalctl -u palimpsesto-watch -f   # acompanhar
```

Notas:

- O watch aplica **um** `--valid-from` e um título a todos os ficheiros da
  pasta; use uma pasta dedicada por documento/título quando os inícios de
  validade diferem. Alterações são detetadas por `(tamanho, mtime_ns)`.
- A sincronização SharePoint exige tenant Graph real credenciado
  (`make verify-graph`; ver `docs/ops/sharepoint-graph.md`). Sem
  credenciais, o serviço falha de forma visível no journal — não inventa dados.
- Em Kubernetes, o equivalente é um `CronJob` a correr
  `palimpsesto sync sharepoint` com as mesmas variáveis (ver
  `deploy/k8s/migration-job.yaml` como padrão de job).
- A página web (`/ui`) confirma documentos e contradições a cada 30 s
  enquanto está visível e mostra "Atualizado …" por painel; respostas e
  resultados de pesquisa ficam estáveis até nova pergunta.
