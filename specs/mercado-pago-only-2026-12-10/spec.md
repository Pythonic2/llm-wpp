# Liberação inicial de checkout comercial apenas com Mercado Pago

Risco: alto (pagamentos, credenciais, webhooks e publicação). Complementa `specs/merchant-checkout-2026-12-08/` sem alterar a cobrança de assinaturas Gest Tech.

## Objetivo

Disponibilizar ao administrador da empresa o cadastro manual da própria conta Mercado Pago e o checkout comercial em sandbox. A conta Asaas da empresa fica indisponível neste lançamento. Cobranças de produção permanecem bloqueadas.

## Regras e limites

- O CRM nunca apresenta Asaas como integração comercial nova nem como opção para pedido. As assinaturas Gest Tech no Asaas continuam intactas.
- O backend rejeita conexão e novos checkouts comerciais Asaas, inclusive por chamadas diretas à API. A conciliação de registros Asaas preexistentes, se houver, continua disponível para não perder histórico financeiro.
- Mercado Pago usa Access Token e segredo de webhook da mesma aplicação, armazenados cifrados por empresa. OAuth fica oculto até que a aplicação da plataforma esteja configurada e validada.
- Ao conectar ou testar a conta, o backend exige os indicadores de usuário de teste retornados pelo Mercado Pago quando o ambiente selecionado é sandbox. Uma conta de teste também não pode ser cadastrada como produção; o prefixo do token não identifica o ambiente.
- As credenciais de sandbox não entram em código, comando, log, documento, Compose ou banco de produção. Por autorização específica do proprietário, o par informado foi gravado em arquivo privado fora do Git e será revogado após a validação; recomenda-se substituí-lo antes de uso contínuo por ter sido compartilhado na conversa.
- `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false` permanece no ambiente publicado; sandbox pode criar cobrança de teste somente após validação real do provedor.

## Aceitação e verificação

1. Dado um administrador, quando abre Configurações, vê somente Mercado Pago comercial e pode testar a conexão manual de sandbox; teste de frontend e API.
2. Dado um usuário de outra empresa ou sem papel administrador, a API não expõe nem altera a conexão; testes de autorização e isolamento.
3. Dado um pedido, a opção Asaas não aparece e a API rejeita nova cobrança Asaas mesmo com conexão histórica; testes de frontend e backend.
4. Dado webhook Mercado Pago, assinatura inválida, conta, referência, valor ou meio divergente não criam venda; webhook válido e duplicado resultam em uma venda; testes de regressão e ensaio externo em sandbox.
5. Após pagamento de teste, consultar a cobrança no provedor, conferir status no CRM e a mensagem WhatsApp dentro da janela permitida; validação manual explícita sem cobrança real.
6. Antes do deploy, restaurar backup isolado, ensaiar migrations `0039`–`0041` sobre cópia histórica, confirmar Neon, testes, imagens por digest e recuperação. Sem esses gates, não alterar as stacks.

## Fora do escopo

- Cobranças comerciais de produção, cadastro de conta Asaas comercial, criação de recursos pagos, alteração de credenciais de assinaturas Gest Tech e restauração sobre o banco de produção.
