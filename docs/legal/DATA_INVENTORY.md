# Data inventory (generated)

> Gerado por `make gdpr-inventory`. **Não é aconselhamento jurídico** e não
> constitui uma alegação de conformidade. A classificação final é humana.
> Colunas marcadas `candidate` são heurísticas pelo nome; confirmar com o DPIA.

| tabela | coluna | tipo | classificação candidata |
|---|---|---|---|
| audit_log | id | BIGINT | unknown |
| audit_log | tenant_id | VARCHAR(64) | unknown |
| audit_log | actor | VARCHAR(200) | unknown |
| audit_log | action | VARCHAR(50) | unknown |
| audit_log | scope | VARCHAR(200) | unknown |
| audit_log | counts | JSON | unknown |
| audit_log | request_id | VARCHAR(100) | unknown |
| audit_log | created_at | DATETIME | unknown |
| chunks | id | BIGINT | unknown |
| chunks | version_id | BIGINT | unknown |
| chunks | tenant_id | VARCHAR(64) | unknown |
| chunks | section | VARCHAR(100) | unknown |
| chunks | position | INTEGER | unknown |
| chunks | page | INTEGER | unknown |
| chunks | text | TEXT | candidate PII |
| chunks | embedding | VECTOR(1024) | unknown |
| contradictions | id | BIGINT | unknown |
| contradictions | chunk_a_id | BIGINT | unknown |
| contradictions | chunk_b_id | BIGINT | unknown |
| contradictions | tenant_id | VARCHAR(64) | unknown |
| contradictions | nli_score | FLOAT | unknown |
| contradictions | nli_label | VARCHAR(20) | unknown |
| contradictions | status | VARCHAR(10) | unknown |
| contradictions | reviewed_by | VARCHAR(255) | unknown |
| contradictions | reviewed_at | DATETIME | unknown |
| contradictions | nli_status | VARCHAR(20) | unknown |
| contradictions | mode | VARCHAR(20) | unknown |
| contradictions | nli_score_ab | FLOAT | unknown |
| contradictions | nli_score_ba | FLOAT | unknown |
| contradictions | as_of | DATE | unknown |
| contradictions | signals | JSON | unknown |
| contradictions | created_at | DATETIME | unknown |
| contradictions | updated_at | DATETIME | unknown |
| document_versions | id | BIGINT | unknown |
| document_versions | document_id | BIGINT | unknown |
| document_versions | tenant_id | VARCHAR(64) | unknown |
| document_versions | version_no | INTEGER | unknown |
| document_versions | content_hash | VARCHAR(64) | candidate PII |
| document_versions | valid_from | DATE | unknown |
| document_versions | valid_to | DATE | unknown |
| document_versions | ingested_at | DATETIME | unknown |
| document_versions | known_from | DATETIME | unknown |
| document_versions | known_to | DATETIME | unknown |
| document_versions | supersedes_id | BIGINT | unknown |
| document_versions | status | VARCHAR(11) | unknown |
| document_versions | raw_path | TEXT | unknown |
| documents | id | BIGINT | unknown |
| documents | title | VARCHAR(500) | unknown |
| documents | tenant_id | VARCHAR(64) | unknown |
| documents | source_uri | TEXT | unknown |
| documents | created_at | DATETIME | unknown |
| documents | updated_at | DATETIME | unknown |
| eval_runs | id | BIGINT | unknown |
| eval_runs | config_json | TEXT | unknown |
| eval_runs | metrics_json | TEXT | unknown |
| eval_runs | git_sha | VARCHAR(40) | unknown |
| eval_runs | created_at | DATETIME | unknown |
| sharepoint_sync_state | id | BIGINT | unknown |
| sharepoint_sync_state | tenant_id | VARCHAR(64) | unknown |
| sharepoint_sync_state | drive_id | VARCHAR(200) | unknown |
| sharepoint_sync_state | delta_token | TEXT | unknown |
| sharepoint_sync_state | item_keys | JSON | unknown |
| sharepoint_sync_state | updated_at | DATETIME | unknown |
