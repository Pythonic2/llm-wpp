# Publicação no Raspberry Pi — pedidos vinculados ao catálogo (03/12/2026)

- Escopo: stack `saas` (`backend`, `worker`, `billing-scheduler`). Frontend e Redis não foram alterados.
- Código funcional: `45ad753ca722c56c1ec8fdf882e6192196d5deb4`. Compose GitOps: `a4b72ac`.
- Imagem ARM64 validada e em execução nos três serviços: `ghcr.io/pythonic2/llm-wpp@sha256:b29f302ef352965803be4f8aaca4cc67e367519caf83749e41b8a59f07e8d96a`. Workflow de publicação `47181476934` concluído com sucesso.
- Imagem anterior para recuperação: `ghcr.io/pythonic2/llm-wpp@sha256:cbbf7989848cfca440929e7b22a341c9b61d2e34c50818635a635d418341f6be`.
- Backup novo do schema `crm`: `/home/pi/gesttech-release-20261127/backup/crm-pre-catalog-orders-20261203-190350.dump`, SHA-256 `08f1f8aaf5aa51cf99dd4297c0bc835a1722ad11a3adf7ce4570b023c9fbe157`. Arquivo `pg_dump -Fc` lido com `pg_restore --list` e `pg_restore --file=/dev/null`; cópia remota conferida por tamanho e SHA-256. Nenhuma restauração foi executada.
- Compose anterior preservado em `/home/pi/gesttech-release-20261127/backup/saas-compose-pre-catalog-orders-20261203-1905.yml`, SHA-256 `3bbbeec8b919cb5c255957ca80925ad51f4b0961627110fb28c2ec533b35c7e5`.
- Banco Neon respondeu a `SELECT 1` antes e depois. Migration final permaneceu `saas.0033_order_notification_preference`; não há migration nova.
- Validação local: 205 testes passaram na suíte completa e 23 testes focados passaram em PostgreSQL/pgvector temporário. `manage.py check`, `makemigrations --check --dry-run`, `docker compose config --quiet` e `git diff --check` passaram. A suíte emitiu seis warnings já existentes sobre a transição do Django 6.
- Pós-deploy: backend e frontend HTTP 200, Redis `PONG` e saudável, worker Celery `pong`, três serviços na revisão esperada com zero reinícios e zero linhas de erro recentes. A primeira consulta HTTP durante a inicialização retornou conexão encerrada; a checagem após estabilização respondeu 200.

## Recuperação

Se houver regressão, restaurar o Compose anterior na fonte GitOps/Portainer, fixar o digest antigo e recriar apenas `backend`, `worker` e `billing-scheduler` com o ambiente privado da stack. A mudança não exige reversão de migration. Não restaurar o backup do banco sobre dados novos sem diagnóstico e autorização específica. Verificar novamente API, worker, Redis e revisão dos contêineres após a troca.
