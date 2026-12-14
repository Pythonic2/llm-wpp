# Deploy dos pedidos no Raspberry Pi em 14/12/2026

O backend, o worker e o agendador da stack `saas` executam a revisão `de5c33478716d8ea2588caf6e39aca0db49301d8`, com imagem `ghcr.io/pythonic2/llm-wpp@sha256:d2b76fb71a84971876388dddfd5cf3e98ee6fb8156fc18f8efe49e309464a625`. A stack `front-saas` executa a revisão `bf7652d858c487f95f2ad8482b1eefd9e2311bba`, com imagem `ghcr.io/pythonic2/llm-wpp-frontend@sha256:689bd1452ef2e055972e991bced0a33e5510a08bd3e67e4c90f8a491435f7c2b`. As revisões OCI e a plataforma ARM64 foram conferidas no host.

## Verificações

- Backend com 312 testes aprovados no PostgreSQL descartável, incluindo o teste de concorrência. O SQL da migration conserva o padrão JSON no banco.
- Frontend com 81 testes aprovados, ESLint e build Vite.
- A migration `saas.0043_order_request_context` foi a única aplicada. O PostgreSQL confirmou a coluna com padrão no banco. A verificação final de migrations passou.
- Backend, worker, agendador e frontend executam os digests fixados. Redis e Celery responderam, o Nginx passou na validação e as rotas públicas de pedidos e preços retornaram HTTP 200.

## Recuperação

O backup privado pré-migration fica em `/home/pi/gesttech-order-release-20261214.08yT0f/pre-0043.dump`. O catálogo contém dados das 53 tabelas e o arquivo foi lido integralmente. O SHA-256 é `5fb4e21a2ba66cd6d5c1aa9411fca78be6e0d2c4426ddb827a5694ae1e4727fc`.

Para recuperar por imagens, usar `saas.before.yml`, `front-saas.before.yml` e `saas.runtime.env` no diretório privado `/home/pi/gesttech-order-release-20261214.08yT0f`. Os digests anteriores eram `sha256:0216bcbaf3d08cf1e5e8556e942d40ee65ae26e2525082dffcf12a05678ca914` para `saas` e `sha256:0f6bb652ac698e253d47ee59a8583a95af7048fb4d6a972098f52b1face0aa90` para `front-saas`. Alinhar o Compose versionado e o cache do Portainer aos digests restaurados. Preservar a coluna e os registros da migration 0043 durante uma reversão de imagem.
