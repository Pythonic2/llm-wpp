# Pedidos e checkout das empresas — 08/12/2026

## Objetivo

Converter uma intenção de compra expressa no WhatsApp em pedido conferido por humano, cobrança na conta da própria empresa, checkout público e venda financeira somente após pagamento confirmado. Esta especificação complementa e prevalece sobre `specs/event-driven-notifications-2026-12-08/` nos fluxos de pedidos.

## Limites e contratos

- A conta financeira pertence à empresa vendedora. As credenciais, cobranças, webhooks e vendas comerciais são separados das assinaturas Gest Tech.
- Aprovar não cria cobrança nem envia WhatsApp. A ação explícita **Enviar pedido ao cliente** cria ou reutiliza a cobrança e envia a mensagem. **Copiar link** pode criar a cobrança sem envio.
- Um pedido contém qualquer combinação de produtos e serviços da mesma empresa e unidade; o backend calcula cada linha e o total com `Decimal`.
- Cada sugestão da IA guarda o ID e um trecho literal de uma mensagem recebida. Toda linha precisa de associação e conferência humana antes de aprovar. Alterações reabrem a conferência.
- Checkout público exige token aleatório; mostra valores aprovados e leva ao checkout hospedado no provedor. Nenhum dado de cartão entra no Gest Tech.
- Requisições duplicadas de envio e webhooks não criam cobrança, mensagem ou venda duplicada. Resultado incerto de criação/envio bloqueia repetição automática até conciliação.
- Confirmação financeira só ocorre após assinatura/token do webhook e consulta autenticada ao provedor da conta vendedora, verificando referência, valor e titularidade.
- Mensagem WhatsApp usa janela de atendimento ou template aprovado, quando necessário. Falha preserva a cobrança.

## Cenários de aceitação

1. Pedido com dois serviços e um produto, quantidades e descontos produz uma venda e três linhas após pagamento confirmado.
2. Sugestão sem catálogo ou sem evidência real permanece pendente; aprovação falha. Atendente corrige, adiciona, remove e confirma cada linha.
3. Sem preço ou integração ativa, aprovação/envio falha sem criar cobrança. O atendente pode escolher Pix ou cartão e parcelas suportadas.
4. Ao aprovar, não há cobrança nem mensagem. Ao enviar, link é criado/reutilizado e a mensagem é registrada. Reenvio após rejeição definitiva usa a mesma cobrança; estado incerto requer conciliação.
5. Checkout público não permite alterar valores; pagamento confirmado uma vez cria uma venda com linhas e recebimento; evento repetido é inofensivo.
6. Empresa A não consegue ler/usar pedidos ou credenciais da B; unidade de um pedido não pode receber item de outra unidade.
7. Configurações mostram conexão, data de validação, tutorial e links oficiais. Segredos ficam criptografados, mascarados e ausentes das respostas e logs.
8. Métricas financeiras existentes incorporam a venda sem dupla contagem; vendas manuais continuam possíveis.

## Dependências e implantação

- OAuth Mercado Pago requer aplicação e redirect URI HTTPS; renovação e revogação precisam de tratamento de falhas.
- Asaas requer chave da empresa e webhook autenticado, preferencialmente cadastrado via API.
- Ambientes de teste e produção são explicitamente distintos. Nenhuma cobrança real é disparada por testes.
- Migrações aditivas, com rollback pelo digest anterior; manter dados gravados para conciliação. Antes de publicar: backup recuperável, Neon, migrations, testes, imagens por digest e plano de recuperação.

## Fontes de API consultadas

- Mercado Pago: [OAuth](https://www.mercadopago.com.br/developers/pt/docs/security/oauth/creation), [preferência Checkout Pro](https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-pro-preferences/create-preference/post), [notificações](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/optional-notifications).
- Asaas: [checkout hospedado](https://docs.asaas.com/reference/create-new-checkout), [eventos do checkout](https://docs.asaas.com/docs/checkout-events), [criação de webhook](https://docs.asaas.com/docs/create-new-webhook-via-api).
