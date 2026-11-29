# Deploy automático Gest Tech no Raspberry Pi

Host: `pi@192.168.0.3`. Stacks: `saas` (backend, worker, scheduler) e `front-saas` (frontend). Os workflows em `main` constroem imagens ARM64 no GHCR. A publicação usa digests fixos.

## Gates obrigatórios

1. Validar testes backend e frontend, build e `nginx -t`.
2. Verificar PostgreSQL/Neon, estado atual e plano de migrations. Confirmar que não há checkout antigo pago nem ID de assinatura externa.
3. Criar dump novo do schema `crm`, validar `pg_restore --list` e hash SHA-256, com arquivos privados no host.
4. Registrar Compose, ambientes e digests em execução para recuperação. Confirmar saúde de backend, worker, scheduler e frontend.
5. Configurar token e assinatura Mercado Pago em arquivo privado dos serviços, com `MERCADO_PAGO_MODE=production` e `MERCADO_PAGO_ALLOW_PRODUCTION=true` somente após obter credenciais de produção. Remover variáveis e webhooks do provedor anterior do ambiente e do painel, após confirmar que não há cobranças ativas. Confirmar webhook HTTPS `/pag` no painel e no proxy.

## Sequência automática após os gates

1. Enviar commits revisados para `main` dos dois repositórios e esperar os builds GHCR.
2. Resolver e registrar os novos digests ARM64; atualizar os Compose das duas stacks por digest, sem tag móvel.
3. Aplicar migrations com imagem nova. A limpeza de dados é destrutiva e só pode rodar com backup validado e autorização específica já recebida para apagar as tentativas e IDs antigos.
4. Atualizar as stacks e conferir digests, migrations, login, preços, webhook e saúde dos containers.
5. Se o serviço falhar, restaurar Compose e digests anteriores. A restauração de dados requer análise e autorização própria; não rodar automaticamente sobre novos dados.

O token fornecido até agora foi descrito como credencial de teste. Não ativar compras públicas com esse ambiente nem publicar o fluxo de cobrança real sem credenciais de produção e teste ponta a ponta.
