# Publicação em 01/12/2026

- Backend, worker e scheduler no Raspberry Pi `192.168.0.3`: revisão `de2e9785f898196b1d3d6bc991607a716869ba09`, imagem ARM64 `ghcr.io/pythonic2/llm-wpp@sha256:cbbf7989848cfca440929e7b22a341c9b61d2e34c50818635a635d418341f6be`.
- Nenhuma migration nova. Produção permanece em `saas.0033_order_notification_preference`.
- Backup privado e validado do schema `crm`: `/home/pi/gesttech-release-20261127/backup/crm-pre-admin-user-trials-20261201.dump`.
- Compose anterior preservado em `/home/pi/gesttech-release-20261127/backup/saas-compose-pre-admin-trial-20261201.yml`. Recuperação do código: recolocar esse Compose no Portainer e executar `docker compose -p saas up -d --no-deps backend worker billing-scheduler` com as variáveis privadas da stack. Restaurar dados exige diagnóstico e autorização separados.
- Validação: três serviços em execução com zero reinícios, Admin de usuários registrado com ações de 7, 14 e 30 dias, login do Admin e preços públicos HTTP 200, sem erros recentes de backend/worker/scheduler. A primeira checagem de preços expirou durante a estabilização; a rota respondeu HTTP 200 em duas checagens posteriores.
