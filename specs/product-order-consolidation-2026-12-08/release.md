# Publicação e recuperação — 08/12/2026

- Escopo: consolidação de compra de produto, deduplicação de alerta de lead e avisos internos de pedidos e mensagens não lidas.
- Verificação local: 258 testes backend em PostgreSQL/pgvector; 67 testes frontend, lint e build. `makemigrations --check --dry-run` não identificou alterações extras; `migrate --plan` mostrou apenas `saas.0038_conversationreadstate` (criação de tabela).
- Neon/PostgreSQL respondeu à consulta de saúde e a migration `0037` estava aplicada antes da publicação. A migration `0038` é aditiva; rollback de código pode manter a tabela.
- Backup privado antes da migration: `/home/pi/gesttech-release-20261127/backup/crm-pre-order-alerts-20261208-211804.dump`, 795681 bytes, SHA-256 `83bd5bc93f67dfd839c7dbb8cddb54bfc61d683c5a8aa5a2be08af3f18227e51`. `pg_restore --list` e leitura integral passaram. Restauração de dados exige autorização específica e análise de eventos posteriores.
- Compose de recuperação guardados no Raspberry: `/home/pi/gesttech-release-20261127/backup/saas-compose-pre-order-alerts-20261208.yml` (SHA-256 `c1cdeb89b9f6016d8b155fc5e82070b96b4b0ffa2b1e26a1c45b736219d2c297`) e `/home/pi/gesttech-release-20261127/backup/front-saas-compose-pre-order-alerts-20261208.yml` (SHA-256 `1405ebac270d32a8f73d4db4d42f7e63975a56d2ad9d86043e10850645d3a4f6`). Permissões 0600. Os digests anteriores constam desses arquivos.
- Em falha de aplicação, restaurar os Compose e digests anteriores; verificar containers e API. Não restaurar o banco automaticamente. A nova tabela de leitura pode permanecer.
