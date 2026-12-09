# Matriz de testes e trabalho

| Área | Caso positivo | Falha obrigatória |
| --- | --- | --- |
| Itens | Produto e serviço múltiplos, Decimal | Unidade errada, quantidade/preço inválido, evidência inventada |
| Aprovação | Todas as linhas conferidas | Pendente, sem preço, alteração posterior |
| Integração | Conexão própria por empresa | Credencial da outra empresa, ambiente divergente, segredo em resposta |
| Cobrança | Primeiro envio e reuso | Clique duplicado, timeout, divergência na resposta |
| WhatsApp | Texto com dados estruturados | Janela fechada, 4xx, timeout/estado incerto |
| Checkout | Token válido e status | Token inválido, pago/cancelado/expirado |
| Webhook | Pagamento verificado | Assinatura inválida, valor/referência/conta errados, evento duplicado |
| Financeiro | Uma venda com N linhas e um recebimento | Estorno, evento fora de ordem, dupla contabilização |

Executar migrations/check, testes de backend e frontend, build/lint, revisão do diff e documentação de limitações externas.
