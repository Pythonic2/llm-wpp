# Publicação em 01/12/2026

- Backend, worker e scheduler: `e41c4893d09742cbafe4ca0e578a2f69fa0251e6`, imagem `ghcr.io/pythonic2/llm-wpp@sha256:e6e645387149d31b682431cbe8d2c0ebd29b61f404b2a3badf60f0ca4324a406`.
- Frontend: `262948237321f9d96750fa7b1cbd30632f2e8b32`, imagem `ghcr.io/pythonic2/llm-wpp-frontend@sha256:086d761ee107417a8a574a8f69d4c25b3959c565c7c2ef9dd8d5cef0b1616cf6`.
- Migration `saas.0033_order_notification_preference` aplicada no schema `crm`. Backup `pg_dump -Fc` validado com `pg_restore --list` e restauração para `/dev/null`: `/home/pi/gesttech-release-20261127/backup/crm-pre-order-alerts-20261201.dump`.
- Compose anteriores: `/home/pi/gesttech-release-20261127/backup/saas-compose-before-order-alerts-20261201.yml` e `/home/pi/gesttech-release-20261127/backup/front-compose-before-order-alerts-20261201.yml`. Para recuperar o código, usar esses Compose e recriar as stacks `saas` e `front-saas`; a migration é aditiva e pode permanecer. Restaurar o banco somente se houver necessidade comprovada e autorização específica.
- Verificação: URL pública e preços HTTP 200, webhook sem assinatura HTTP 403, migration aplicada, quatro containers em execução com zero reinícios e sem linhas de erro nos logs recentes.
