# Preparação de implantação — 26/11/2026

## Evidência local

- Backend: Django com PostgreSQL/pgvector, Redis e Celery worker/Beat; frontend React/Vite em repositório irmão `/home/igorm/frontend-llm-wpp`.
- Migrações aditivas `0023` (estado do aviso de pedido), `0024` (uso de IA) e `0025` (cancelamento de assinatura). `makemigrations --check --dry-run` detectou zero alterações; `manage.py check` sem problemas.
- Suíte Django usa SQLite em memória e settings isolados em `/tmp`: **186 passaram, 1 ignorado, 1 excluído** (backfill histórico dependente de PostgreSQL). Testes de integração real com Meta/Asaas não foram executados.
- Frontend: **38 testes**, lint, TypeScript e build passaram após a última mudança. O build exibiu apenas avisos de comentários `@__PURE__` de dependência no Rollup.

## Raspberry Pi

1. Identificar host SSH e stack ativa; os registros anteriores indicam usuário `pi`, Portainer e imagem construída no próprio ARM64. Confirmar tags e Compose em execução, pois o arquivo local é uma referência antiga.
2. Preservar Compose, ambiente privado e versão das imagens. Fazer backup verificável do schema `crm` antes da migração. Não copiar segredos para o repositório nem imprimir variáveis.
3. Transferir código backend/frontend e construir imagens ARM64 com tags únicas. Validar `manage.py check` e `docker compose config` no host.
4. Parar backend, worker e Beat; aplicar `0023`–`0025` uma vez; verificar `showmigrations`; recriar os três serviços e frontend. Redis permanece compartilhado.
5. Confirmar HTTP local/público, login, rota de preços, fila Celery, mensagens de erro e logs recentes sem dados privados. Evitar envio real, checkout ou cancelamento como smoke.
6. Em falha de aplicação, restaurar Compose/imagens anteriores. Não reverter as migrations aditivas nem restaurar banco automaticamente; conferir compatibilidade e registros gerados após o backup.

O host não está identificado nos registros versionados. Duas tentativas de leitura por SSH com endereços LAN usados anteriormente falharam: `192.168.0.6` recusou a porta 22 e `192.168.0.7` expirou. Nenhuma configuração, dado ou serviço do Raspberry foi alterado.

## Cloud Run

- Não há serviço Gest Tech no projeto `gestcloud-500200` configurado. O usuário informou que ainda não existe projeto Cloud Run deste SaaS; destino e autorização de criação de recursos permanecem pendentes.
- O frontend atual do Raspberry encaminha `/api/` para um endereço LAN fixo. Para Cloud Run, `nginx.cloudrun.conf` foi preparado no repositório frontend; construir `Dockerfile.production` com `--build-arg NGINX_CONFIG=nginx.cloudrun.conf` e implantar Nginx na porta 8080 com o Django como sidecar na porta 8123. A [documentação oficial de sidecars](https://docs.cloud.google.com/run/docs/deploying) confirma o proxy por `localhost`. Validar startup probe do Django antes de enviar tráfego.
- A sintaxe de `nginx.cloudrun.conf` passou em `nginx -t` dentro do container local `nginx:alpine`; o serviço Cloud Run e imagens de produção ainda não foram construídos/publicados.
- Um serviço HTTP isolado não cobre o produto: são necessários worker Celery, agendador, Redis persistente/gerenciado, PostgreSQL com pgvector, armazenamento de mídia, segredos e HTTPS/domínio. O [Cloud Run worker pool](https://docs.cloud.google.com/run/docs/resource-model) é adequado para o processo Celery contínuo; [Cloud Scheduler com job](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule) pode substituir o Beat, desde que as tarefas periódicas sejam adaptadas e haja somente um agendador ativo. O [filesystem do Cloud Run é descartável](https://docs.cloud.google.com/run/docs/overview/what-is-cloud-run), então mídia exige armazenamento externo.
- Após definição, gerar plano específico com custo, permissões mínimas, health check, rollback por revisão/imagem e teste de webhook seguro. Não apontar o Cloud Run para o banco de produção do Raspberry sem decisão explícita de topologia e exclusividade do agendador.
