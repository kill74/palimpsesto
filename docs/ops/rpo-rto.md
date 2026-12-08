# RPO / RTO (a preencher pelo humano)

> **Não preencher com estimativas.** Só com medições do drill remoto (`make restore-drill-remote`).

| campo | valor | como foi medido |
|---|---|---|
| RPO (perda máxima aceitável) | _a decidir_ | intervalo de backup/WAL + decisão de negócio |
| RTO (tempo máximo de recuperação) | _a medir_ | tempo medido do drill remoto |
| último drill | _data_ | saída de `make restore-drill-remote` |
| responsável | _nome_ | quem aprova a janela |

Decisão de retenção de backups: ver `docs/legal/RETENTION_DECISIONS.template.yaml`.
