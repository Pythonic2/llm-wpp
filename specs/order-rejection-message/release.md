# Publicação no Raspberry Pi — aviso de pedido rejeitado (03/12/2026)

- Escopo: stack `saas` (`backend`, `worker`, `billing-scheduler`). Frontend e Redis não foram alterados.
- Código funcional: `d521cfd19cd3a96242ba6802e0986418619ce589`; Compose GitOps: `2f7798b`.
- Imagem ARM64 em execução nos três serviços: `ghcr.io/pythonic2/llm-wpp@sha256:242d5b52ecf242d288c4e78f35f6128b58da946c40a7375bd6d8edd1d504248c`. Workflow de publicação `47195041090` concluiu com sucesso.
- Imagem anterior para recuperação: `ghcr.io/pythonic2/llm-wpp@sha256:b29f302ef352965803be4f8aaca4cc67e367519caf83749e41b8a59f07e8d96a`.
- Backup novo do schema `crm`: `/home/pi/gesttech-release-20261127/backup/crm-pre-order-rejection-20261203-202032.dump`, SHA-256 `a53af7f27c6e2356d321ed33e3db241e3bab0f54ba6b04a95c190c26232ca70b`. O arquivo `pg_dump -Fc` foi lido por `pg_restore --list` e `pg_restore --file=/dev/null`; cópia remota conferida por tamanho e SHA-256. Nenhuma restauração foi feita.
- Compose anterior: `/home/pi/gesttech-release-20261127/backup/saas-compose-pre-order-rejection-20261203-2020.yml`, SHA-256 `0c3e6675d645c40066c48c0349c327bd868a3bd40a36418b369e9e2fa1fca697`.
- Neon respondeu a `SELECT 1` antes e após o deploy. Migration final `saas.0033_order_notification_preference`; sem migration nova.
- Testes locais: 9 focados e 207 na suíte completa passaram em PostgreSQL/pgvector temporário. `manage.py check`, `makemigrations --check --dry-run`, `docker compose config --quiet` e `git diff --check` passaram. Seis warnings de transição do Django 6 apareceram na suíte.
- Pós-deploy: API e frontend HTTP 200, Redis `PONG`, Celery `pong`, três serviços na revisão esperada com zero reinícios e zero linhas de erro recentes. Nenhum WhatsApp real foi enviado como teste.

## Recuperação

Se o novo texto causar regressão, restaurar o Compose anterior na fonte GitOps/Portainer, fixar o digest anterior e recriar apenas `backend`, `worker` e `billing-scheduler` com o ambiente privado da stack. Não há migration a reverter. Não restaurar o banco sobre dados novos sem diagnóstico e autorização específica. Mensagens já entregues não podem ser retiradas; pedidos já notificados não são reenviados automaticamente.
