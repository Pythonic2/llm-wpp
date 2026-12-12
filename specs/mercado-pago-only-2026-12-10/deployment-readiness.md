# Preparação de publicação — Mercado Pago comercial

Estado em 10/12/2026: **NO-GO para checkout completo**. Código local preparado; produção ainda executa os digests anteriores e o Neon permanece em `saas.0038`.

## Reavaliação em 12/12/2026 — NO-GO para recebimentos reais

- Backend: 277 testes passaram em PostgreSQL/pgvector descartável, com 8 avisos de transição de `URLField`; os 26 testes focais de checkout e pedidos também passaram. `manage.py check` e `git diff --check` passaram. `makemigrations --check --dry-run` não encontrou alteração de modelo, mas não conseguiu consultar o histórico do Neon a partir do ambiente local.
- Frontend: 69 testes, ESLint, TypeScript e build Vite passaram. O cache e o build foram gravados em `/tmp` porque o repositório frontend está somente leitura neste ambiente.
- Produção: backend, worker, scheduler, Redis e frontend estão ativos; o Django leu o Neon com sucesso. A última migration aplicada ainda é `saas.0038`. A stack atual não possui `MERCHANT_CREDENTIAL_ENCRYPTION_KEY` nem as flags de conexão e cobrança de produção. O domínio HTTPS respondeu nas rotas `/login`, `/settings` e `/api/v1/auth/csrf/`, mas a rota de integrações comerciais retornou HTTP 404; o cadastro funcional da conta não está publicado.
- Backup: o arquivo pré-publicação de 09/12 continua legível por `pg_restore -l` em contêiner isolado; seu diretório tem modo `0700`. A restauração e o ensaio de `0039`–`0041` foram feitos em cópia isolada em 10/12. Um novo backup recuperável deve ser confirmado imediatamente antes de qualquer publicação.
- Falta validar compra com Comprador de teste, entrega de webhook, evento duplicado/estorno e efeito no CRM antes de ativar `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=true`. Não houve push, migration no Neon, troca de digest ou cobrança real nesta reavaliação.

## Escopo da publicação solicitada em 12/12/2026

O usuário solicitou publicar a alteração atual para que o administrador da empresa cadastre e valide seu próprio Access Token de produção. A liberação mantém `MERCHANT_CONNECTIONS_ALLOW_PRODUCTION=true` e `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false`; o CRM deve informar que cobranças reais ainda estão bloqueadas. A compra de teste, o webhook real e o estorno continuam sendo gates para habilitar recebimentos.

O dump pré-publicação é `crm-pre-merchant-registration-20261212-212204.dump` (SHA-256 `5c78ad8e1df1687b37f8ea9ce855cb542f67863c624aea2f06faa5b0dd9c3343`), no diretório privado de backup do Raspberry. A restauração isolada confirmou 48 tabelas. O plano da imagem nova continha somente `0039`–`0041`, que foram aplicadas ao Neon em 12/12/2026. Os candidatos de Compose foram validados com o digest backend `sha256:1b6172fc089c1a300a7a2aad10d8109f682041d10c2b5830f2263936d70c16a3` e frontend `sha256:ac6d91c605b65f60564ef2b963b38aa8d919ad762e55722b2484bafd23e51c84`, ambos ARM64. As cópias anteriores estão em `saas-compose-pre-merchant-registration-20261212.yml` e `front-saas-compose-pre-merchant-registration-20261212.yml`, no mesmo diretório privado. Em caso de falha, restaurar esses Compose e os digests anteriores; manter as migrations aditivas e não restaurar dados de produção sem diagnóstico e autorização específica.

## Evidências concluídas

- Backend: suíte Django final com PostgreSQL/pgvector e Redis descartáveis passou com 277 testes e 8 avisos. `manage.py check` e `makemigrations --check --dry-run` passaram; não há migration nova.
- Frontend: 69 testes, ESLint, TypeScript e build Vite passaram. Os diffs dos dois repositórios foram revisados.
- Mercado Pago: `GET /users/me` retornou HTTP 200 para a conta de teste; criação de preferência Pix e cartão parcelado retornou HTTP 201, referência correta e URL HTTPS de sandbox. Não houve pagamento ou dado real de cliente.
- Backup pré-publicação restaurado em container PostgreSQL isolado no Raspberry, com 48 tabelas. A extensão `vector` precisa ser instalada no schema `crm` antes do restore. Sobre essa cópia histórica, as migrations `0039`–`0041` aplicaram sem erro e preservaram a contagem de empresas.
- Credenciais de sandbox estão em arquivo privado fora do Git e do Compose, modo `0600`. `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false` deve continuar na stack.

## Gates pendentes

1. Configurar webhook de Pagamentos no painel de teste Mercado Pago e concluir compra com conta Comprador de teste; verificar assinatura, consulta financeira, evento duplicado/estorno e efeito no CRM. Sem endpoint publicado, esta verificação exigirá ambiente de ensaio HTTPS ou rollout backend controlado antes do frontend.
2. Confirmar saúde atual do Neon, migrations, backup, imagens ARM64 por digest e plano de recuperação imediatamente antes de trocar as stacks.
3. Manter cobranças de produção bloqueadas. As credenciais compartilhadas nesta conversa devem ser revogadas após os testes.

## Recuperação

Se o rollout futuro falhar, voltar os dois Compose aos digests anteriores registrados em `specs/merchant-checkout-2026-12-08/deployment-readiness.md`, verificar backend, worker, scheduler, frontend e Redis e preservar as migrations aditivas para conciliação. Não apagar pedidos ou repetir cobranças em estado incerto.
