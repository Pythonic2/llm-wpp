# Preparação de publicação — pedidos e cobranças

Estado em 09/12/2026: implementação e testes locais concluídos; publicação **não executada**. Cadastro de contas de produção e geração de cobranças reais têm permissões separadas.

## Reavaliação em 10/12/2026 — NO-GO

- Backend: 275 testes passaram com PostgreSQL/pgvector e Redis descartáveis locais; 8 avisos de transição de `URLField` do Django. Os 12 testes focais de checkout passaram. `manage.py check`, `makemigrations --check --dry-run` e `git diff --check` passaram.
- Frontend: 69 testes, ESLint e build Vite passaram. O build foi gerado em `/tmp/merchant-frontend-build`.
- Produção: backend, worker, scheduler, frontend e Redis permanecem ativos com os digests anteriores citados abaixo. O Neon respondeu à consulta de migrations e está em `saas.0038`; `0039`–`0041` ainda não foram aplicadas.
- Backup: o dump pré-publicação foi restaurado em PostgreSQL temporário no Raspberry Pi, sem rede e sem acesso ao Neon. Após instalar a extensão `vector` no schema `crm`, a restauração terminou sem erro e 48 tabelas foram verificadas. O dump não inclui essa extensão; o procedimento de recuperação precisa criá-la antes do restore. O container temporário foi removido.
- Bloqueios: não há credenciais de sandbox das contas vendedoras para validar conexão, checkout, webhook, estorno e WhatsApp de ponta a ponta nas duas plataformas. `MERCADO_PAGO_APP_ID`, `MERCADO_PAGO_APP_SECRET` e `MERCADO_PAGO_WEBHOOK_SECRET` não estão configurados no arquivo privado preparado para esta stack; o fluxo OAuth não pode ser validado. Falta também ensaiar `0039`–`0041` sobre uma cópia dos registros anteriores.
- Decisão: **não publicar** até concluir os gates externos e de migration. Não houve push, migration no Neon, troca de digest, cadastro de credencial de cliente ou cobrança real nesta reavaliação. `MERCHANT_PAYMENTS_ALLOW_PRODUCTION` continua desabilitado.

## Evidências locais

- Backend: `pytest -q --tb=short` com PostgreSQL e Redis locais após separar conexão e cobrança de produção: 275 testes aprovados, 8 avisos de transição de `URLField` do Django. `pytest -q tests/test_merchant_checkout.py --tb=short`: 12 aprovados.
- Frontend: TypeScript, ESLint e 69 testes aprovados; build Vite gerado em `/tmp/merchant-frontend-build`.
- `manage.py check`, `makemigrations --check --dry-run` e `git diff --check` sem erros. Plano local de migrations identifica 0039, 0040 e 0041, todas aditivas ou de escolhas de campo.
- Nenhuma credencial de cliente, cobrança, envio real de WhatsApp, push ou deploy foi executado neste trabalho.

## Evidências de produção antes da publicação

- Host ED25519 confirmado pelo proprietário; backend, worker, scheduler, frontend e Redis estavam ativos. Imagens anteriores: backend `sha256:89c75313f5fc89dd781e70a4219d2dfad8e9a28d0927b092f6410137460c1236`; frontend `sha256:132b61cc529bbbddb9e57e0432389b600d3ecb841a9e64f280fc1052b2c1569d`.
- `showmigrations` remoto confirmou `saas.0038_conversationreadstate` aplicada. As migrations 0039–0041 ainda não foram aplicadas.
- Backup pré-publicação `/home/pi/gesttech-release-20261127/backup/crm-pre-merchant-checkout-20261209-015751.dump` (809856 bytes) criado com `pg_dump -Fc` e lido por `pg_restore -l`. Ainda não houve ensaio de restauração completa.
- Chave Fernet nova, `MERCHANT_CONNECTIONS_ALLOW_PRODUCTION=true` e `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false` preparados em `/home/pi/gesttech-secrets/merchant-payments.env` com modo 0600; cópia de recuperação restrita no diretório de backup. Nenhum token de cliente foi configurado.

## Configuração exigida antes de habilitar

- Manter `MERCHANT_CREDENTIAL_ENCRYPTION_KEY` Fernet exclusiva e persistente no backend. A perda dessa chave impede ler credenciais já cifradas; guardar cópia em cofre externo ao Pi após a publicação.
- Configurar `MERCADO_PAGO_APP_ID`, `MERCADO_PAGO_APP_SECRET` e `MERCADO_PAGO_WEBHOOK_SECRET` da aplicação da plataforma; registrar URI HTTPS de callback OAuth e webhook no provedor.
- Configurar `GESTTECH_PUBLIC_URL` HTTPS para o link público, callbacks e webhooks. Verificar roteamento `/api/` e `/order/` no frontend e `events` ASGI/SSE no backend.
- A autorização do proprietário para disponibilizar a entrada de tokens de produção em 09/12/2026 permite `MERCHANT_CONNECTIONS_ALLOW_PRODUCTION=true` na nova stack. Manter `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false` até testes externos das duas plataformas; a autorização de cadastro não dispensa validação do fluxo financeiro.
- Cada empresa conecta sua própria conta Asaas ou Mercado Pago. As chaves de assinatura do Gest Tech não participam deste fluxo.

## Gate antes da publicação

1. Confirmar saúde do PostgreSQL/Neon, migrations aplicadas e backup recuperável testado sem restaurar produção.
2. Validar em sandbox das duas plataformas: conexão/OAuth e renovação, checkout Pix e cartão, parcelamento, desconto, vencimento, cancelamento, webhook pago/duplicado/estornado/contestado, resposta incerta e confirmação via WhatsApp na janela Meta.
3. Confirmar em ambiente de ensaio a aplicação de 0039–0041 e a leitura dos registros anteriores. Não há remoção de colunas ou dados nessas migrations.
4. Revisar isolamento por empresa/unidade, restrições de mídia pública e credenciais cifradas. Validar política de retenção da chave Fernet e reprocessamento de eventos em `review`.
5. Antes de fixar novos digests nas stacks `saas` e `front-saas`, conferir testes finais, saúde dos contêineres, digest publicado e imagem anterior para recuperação.

## Recuperação

- Se a aplicação falhar após publicação, voltar os dois Compose aos digests anteriores e verificar containers e APIs. Manter migrations 0039–0041, pois as colunas novas são aditivas e podem coexistir com a versão anterior.
- Se houver checkout em `review`, conciliar a referência externa no provedor antes de permitir nova tentativa. Nunca apagar checkout ou recriar cobrança às cegas.
- Se webhook de pagamento falhar, preservar evento e consultar o provedor com a credencial da empresa; não marcar venda paga só pelo payload recebido.
