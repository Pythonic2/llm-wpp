# Troca da cobrança para Asaas e exclusão no Admin

## Estado observado

Em 03/12/2026, o Neon contém quatro checkouts Mercado Pago de produção: um `paid` e três `pending`. A API do provedor informa `pending` para as quatro assinaturas. A consulta de pagamentos autorizados retornou HTTP 400, portanto ainda não há prova suficiente de ausência de pagamento. O usuário afirmou que eram testes e autorizou a remoção após cancelar as cobranças externas.

## Objetivo

Criar novas assinaturas mensais pelo checkout hospedado do Asaas e receber eventos autenticados em `/api/webhooks/asaas/`. Preservar o acesso e a conciliação dos registros Mercado Pago até a limpeza ser comprovadamente segura. Permitir a superusuários excluir registros pelo Admin, inclusive financeiros, após encerrar cobranças externas e respeitar dependências do banco.

## Cenários e critérios de aceitação

1. Novo checkout usa Asaas de produção com `externalReference` local, preço do plano, recorrência mensal e URL de retorno HTTPS. O callback não concede acesso.
2. Falha ambígua na criação não faz uma segunda assinatura automaticamente. A mesma chave idempotente retorna o mesmo checkout.
3. Webhook só aceita token correto no cabeçalho `asaas-access-token`; evento repetido não reaplica efeitos. Pagamento só concede acesso após conferir checkout, assinatura e cobrança com o Asaas.
4. Eventos de cancelamento, inadimplência e estorno retiram ou limitam acesso de acordo com a regra existente. Conciliação periódica cobre eventos perdidos.
5. Assinaturas Mercado Pago existentes continuam identificáveis e conciliáveis durante a transição. Nenhum checkout de um provedor é interpretado como do outro.
6. Superusuário pode solicitar exclusão individual e em lote no Admin. Exclusão de empresa com cobrança externa ativa é precedida por cancelamento e confirmação, sem apagar auditoria financeira prematuramente. Usuários sem superpoderes mantêm o escopo atual.
7. Credenciais ficam apenas em ambiente privado; nenhuma credencial ou dado pessoal aparece em Git, logs ou resposta.

## Matriz de testes

| Área | Cenários |
| --- | --- |
| Checkout | configuração, payload, chave repetida, resposta ambígua, URL segura |
| Webhook | token ausente/inválido, duplicação, referência divergente, evento pago sem cobrança confirmada |
| Acesso | compra pendente, paga, atraso, estorno, isolamento por empresa e provedor |
| Admin | superusuário e staff, exclusão individual/lote, dependências protegidas e assinatura ativa |
| Operação | migrations aditivas, Neon saudável, backup recuperável, digests, rotas e containers após deploy |

## Plano e recuperação

Implementar suporte dual no modelo e serviços, validar com banco local e clientes simulados, configurar segredos privados, conferir conta/webhook e executar gates de produção. Criar backup validado do Neon e Compose antes da virada. Publicar imagem por digest; na falha, voltar ao digest e Compose anteriores e conciliar checkouts Asaas criados após a publicação. A limpeza dos quatro registros Mercado Pago é etapa separada e só ocorre depois de verificar pagamentos e cancelamento externo.

## Fontes oficiais

- [Asaas Checkout](https://docs.asaas.com/docs/checkout-asaas)
- [Checkout com assinatura](https://docs.asaas.com/docs/checkout-with-subscription-recurring)
- [Eventos de Checkout](https://docs.asaas.com/docs/checkout-events)
- [Webhooks](https://docs.asaas.com/docs/receive-asaas-events-at-your-webhook-endpoint)
- [Dados do pagador](https://docs.asaas.com/docs/como-informar-os-dados-do-cliente)
